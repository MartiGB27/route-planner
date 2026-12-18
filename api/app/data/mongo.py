"""MongoDB implementations of Store and UserStore.

One collection per record type. Each document's _id is the record's natural
key, so upserts are idempotent by construction. A content_hash (the record
without fetched_at) tells a real change from a re-fetch of the same data,
which keeps the 'stored' count of an ETL run honest.

The client is created with tz_aware=True so datetimes come back in UTC.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient, ReplaceOne
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError, OperationFailure

from app.auth.models import RefreshToken, User
from app.auth.store import DuplicateEmailError
from app.data.models import (
    Airport,
    EtlRun,
    MetarObservation,
    Record,
    Route,
    Sigmet,
    SourceStatus,
    TafForecast,
)
from app.data.store import DATA_KINDS, interrupted, natural_key

logger = logging.getLogger(__name__)

COLLECTIONS: dict[type[Record], str] = {
    Airport: "airports",
    Route: "routes",
    MetarObservation: "metar",
    TafForecast: "taf",
    Sigmet: "sigmet",
}
INTERNAL_FIELDS = ("_id", "content_hash")


def create_client(url: str, timeout_ms: int = 5000) -> AsyncMongoClient:
    return AsyncMongoClient(
        url,
        tz_aware=True,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=timeout_ms,
        appname="route-planner",
    )


def key_string(record: Record) -> str:
    """Natural key as a readable _id, for example 'LEBL|2026-12-09T22:00:00+00:00'."""
    return "|".join(v.isoformat() if isinstance(v, datetime) else str(v) for v in natural_key(record))


def content_hash(record: Record) -> str:
    content = record.model_dump(mode="json", exclude={"fetched_at"})
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def to_document(record: Record, _id: str) -> dict:
    return {"_id": _id, **record.model_dump(mode="python")}


def from_document(model: type, doc: dict | None) -> Any:
    if doc is None:
        return None
    return model.model_validate({k: v for k, v in doc.items() if k not in INTERNAL_FIELDS})


async def _page(collection, query: dict, sort: list, page: int, limit: int) -> tuple[list[dict], int]:
    cursor = collection.find(query).sort(sort).skip((page - 1) * limit).limit(limit)
    return await cursor.to_list(), await collection.count_documents(query)


DAY = 86_400
TAF_SIGMET_KEEP_DAYS = 7  # kept this long after they stop being valid


async def ttl_index(collection, field: str, seconds: int) -> None:
    """MongoDB deletes a document `seconds` after the date in `field`.
    If the index exists with another duration (the setting changed), update it."""
    try:
        await collection.create_index(field, expireAfterSeconds=seconds, name=f"ttl_{field}")
    except OperationFailure as exc:
        if exc.code not in (85, 86):  # IndexOptionsConflict, IndexKeySpecsConflict
            raise
        await collection.database.command(
            "collMod", collection.name, index={"name": f"ttl_{field}", "expireAfterSeconds": seconds})


class MongoStore:
    def __init__(self, db: AsyncDatabase, metar_retention_days: int = 35) -> None:
        self.db = db
        self.metar_retention_days = metar_retention_days
        self.runs = db["etl_runs"]
        self.statuses = db["source_status"]

    async def init(self) -> None:
        """Create the indexes the queries use. Safe to run at every startup."""
        await self.db["airports"].create_index([("country_code", ASCENDING), ("iata", ASCENDING)])
        await self.db["metar"].create_index([("icao", ASCENDING), ("obs_time", DESCENDING)])
        await self.db["taf"].create_index([("icao", ASCENDING), ("issue_time", DESCENDING)])
        await self.db["sigmet"].create_index([("valid_to", ASCENDING), ("valid_from", ASCENDING)])
        for name in COLLECTIONS.values():
            await self.db[name].create_index([("fetched_at", DESCENDING)])
        await self.runs.create_index([("source", ASCENDING), ("created_at", DESCENDING)])
        await self.runs.create_index([("status", ASCENDING)])
        # Retention: old observations go, and forecasts and warnings a week after they expire.
        # The analytics allow 31-day ranges, so METARs are kept a little longer than that.
        await ttl_index(self.db["metar"], "obs_time", self.metar_retention_days * DAY)
        await ttl_index(self.db["taf"], "valid_to", TAF_SIGMET_KEEP_DAYS * DAY)
        await ttl_index(self.db["sigmet"], "valid_to", TAF_SIGMET_KEEP_DAYS * DAY)

    # --- data -----------------------------------------------------------------

    async def upsert(self, records: Sequence[Record]) -> int:
        changed = 0
        by_type: dict[type, dict[str, Record]] = {}
        for record in records:
            by_type.setdefault(type(record), {})[key_string(record)] = record  # last one wins

        for kind, batch in by_type.items():
            collection = self.db[COLLECTIONS[kind]]
            hashes = {key: content_hash(r) for key, r in batch.items()}
            existing = {
                doc["_id"]: doc.get("content_hash")
                async for doc in collection.find({"_id": {"$in": list(batch)}}, {"content_hash": 1})
            }
            changed += sum(1 for key, h in hashes.items() if existing.get(key) != h)
            await collection.bulk_write(
                [
                    ReplaceOne({"_id": key}, to_document(r, key) | {"content_hash": hashes[key]}, upsert=True)
                    for key, r in batch.items()
                ],
                ordered=False,
            )
        return changed

    async def get_airport(self, iata: str) -> Airport | None:
        return from_document(Airport, await self.db["airports"].find_one({"_id": iata.upper()}))

    async def list_airports(self, country_code: str | None = None) -> list[Airport]:
        query = {"country_code": country_code.upper()} if country_code else {}
        docs = await self.db["airports"].find(query).sort("iata", ASCENDING).to_list()
        return [from_document(Airport, d) for d in docs]

    async def get_route(self, origin: str, dest: str) -> Route | None:
        doc = await self.db["routes"].find_one({"_id": f"{origin.upper()}|{dest.upper()}"})
        return from_document(Route, doc)

    async def latest_metar(self, icao: str) -> MetarObservation | None:
        doc = await self.db["metar"].find_one({"icao": icao.upper()}, sort=[("obs_time", DESCENDING)])
        return from_document(MetarObservation, doc)

    async def metar_series(self, icao: str, start: datetime, end: datetime) -> list[MetarObservation]:
        query = {"icao": icao.upper(), "obs_time": {"$gte": start, "$lte": end}}
        docs = await self.db["metar"].find(query).sort("obs_time", ASCENDING).to_list()
        return [from_document(MetarObservation, d) for d in docs]

    async def latest_taf(self, icao: str) -> TafForecast | None:
        doc = await self.db["taf"].find_one({"icao": icao.upper()}, sort=[("issue_time", DESCENDING)])
        return from_document(TafForecast, doc)

    async def _latest_per_icao(self, name: str, model: type, icaos: Sequence[str], time_field: str) -> dict:
        """The newest document of each airport in two round trips, whatever the
        number of airports, instead of one query per airport.

        1. The newest time per airport. The $group only takes the first value of
           an indexed field after sorting like the (icao, time) index, so MongoDB
           answers it from the index alone (DISTINCT_SCAN): one index entry per
           airport, however much history is stored.
        2. Exactly those documents, by (icao, time).

        Grouping whole documents ($first: "$$ROOT") would read every stored
        observation of every airport, which grows with the retained history."""
        codes = sorted({i.upper() for i in icaos if i})
        if not codes:
            return {}
        collection = self.db[name]
        cursor = await collection.aggregate([
            {"$match": {"icao": {"$in": codes}}},
            {"$sort": {"icao": 1, time_field: -1}},
            {"$group": {"_id": "$icao", "newest": {"$first": f"${time_field}"}}},
        ])
        newest = await cursor.to_list()
        if not newest:
            return {}
        docs = await collection.find(
            {"$or": [{"icao": row["_id"], time_field: row["newest"]} for row in newest]}
        ).to_list()
        # (icao, time) is the natural key, so there is one document per airport.
        return {doc["icao"]: from_document(model, doc) for doc in docs}

    async def latest_metars(self, icaos: Sequence[str]) -> dict[str, MetarObservation]:
        return await self._latest_per_icao("metar", MetarObservation, icaos, "obs_time")

    async def latest_tafs(self, icaos: Sequence[str]) -> dict[str, TafForecast]:
        return await self._latest_per_icao("taf", TafForecast, icaos, "issue_time")

    async def routes_from(self, origin: str) -> dict[str, Route]:
        docs = await self.db["routes"].find({"origin": origin.upper()}).to_list()
        return {d["dest"]: from_document(Route, d) for d in docs}

    async def active_sigmets(self, at: datetime, firs: Sequence[str] | None = None) -> list[Sigmet]:
        query: dict = {"valid_from": {"$lte": at}, "valid_to": {"$gte": at}}
        if firs:
            query["fir_id"] = {"$in": [f.upper() for f in firs]}
        return [from_document(Sigmet, d) for d in await self.db["sigmet"].find(query).to_list()]

    async def list_records(self, kind: str, page: int, limit: int) -> tuple[list[Record], int]:
        model = DATA_KINDS[kind]
        docs, total = await _page(self.db[COLLECTIONS[model]], {}, [("fetched_at", DESCENDING)], page, limit)
        return [from_document(model, d) for d in docs], total

    # --- ETL runs -------------------------------------------------------------

    async def save_run(self, run: EtlRun) -> None:
        await self.runs.replace_one({"_id": run.run_id}, to_document(run, run.run_id), upsert=True)

    async def get_run(self, run_id: str) -> EtlRun | None:
        return from_document(EtlRun, await self.runs.find_one({"_id": run_id}))

    async def last_run(self, source: str) -> EtlRun | None:
        doc = await self.runs.find_one({"source": source}, sort=[("created_at", DESCENDING)])
        return from_document(EtlRun, doc)

    async def active_run(self, source: str) -> EtlRun | None:
        doc = await self.runs.find_one(
            {"source": source, "status": {"$in": ["queued", "running"]}},
            sort=[("created_at", DESCENDING)],
        )
        return from_document(EtlRun, doc)

    async def list_runs(self, source: str, page: int, limit: int) -> tuple[list[EtlRun], int]:
        docs, total = await _page(self.runs, {"source": source}, [("created_at", DESCENDING)], page, limit)
        return [from_document(EtlRun, d) for d in docs], total

    async def fail_interrupted_runs(self, at: datetime) -> int:
        docs = await self.runs.find({"status": {"$in": ["queued", "running"]}}).to_list()
        for doc in docs:
            await self.save_run(interrupted(from_document(EtlRun, doc), at))
        return len(docs)

    # --- source health --------------------------------------------------------

    async def save_status(self, status: SourceStatus) -> None:
        await self.statuses.replace_one({"_id": status.source}, to_document(status, status.source), upsert=True)

    async def get_status(self, source: str) -> SourceStatus | None:
        return from_document(SourceStatus, await self.statuses.find_one({"_id": source}))

    async def all_statuses(self) -> list[SourceStatus]:
        docs = await self.statuses.find().sort("_id", ASCENDING).to_list()
        return [from_document(SourceStatus, d) for d in docs]

    async def ping(self) -> bool:
        await self.db.command("ping")
        return True


class MongoUserStore:
    def __init__(self, db: AsyncDatabase) -> None:
        self.users = db["users"]
        self.refresh = db["refresh_tokens"]

    async def init(self) -> None:
        await self.users.create_index("email", unique=True)
        await self.users.create_index([("role", ASCENDING), ("created_at", ASCENDING)])
        await self.refresh.create_index("family_id")
        await self.refresh.create_index("user_id")
        # MongoDB deletes expired refresh tokens by itself.
        await self.refresh.create_index("expires_at", expireAfterSeconds=0)

    async def add_user(self, user: User) -> None:
        try:
            await self.users.insert_one(to_document(user, user.id))
        except DuplicateKeyError:
            raise DuplicateEmailError(user.email) from None

    async def save_user(self, user: User) -> None:
        try:
            await self.users.replace_one({"_id": user.id}, to_document(user, user.id), upsert=True)
        except DuplicateKeyError:
            raise DuplicateEmailError(user.email) from None

    async def get_user(self, user_id: str) -> User | None:
        return from_document(User, await self.users.find_one({"_id": user_id}))

    async def get_user_by_email(self, email: str) -> User | None:
        return from_document(User, await self.users.find_one({"email": email.lower()}))

    async def list_users(self, role: str | None, page: int, limit: int) -> tuple[list[User], int]:
        query: dict = {"deleted_at": None}
        if role:
            query["role"] = role
        docs, total = await _page(self.users, query, [("created_at", ASCENDING)], page, limit)
        return [from_document(User, d) for d in docs], total

    async def count_admins(self) -> int:
        return await self.users.count_documents({"role": "admin", "deleted_at": None})

    async def save_refresh(self, token: RefreshToken) -> None:
        await self.refresh.replace_one({"_id": token.token_hash}, to_document(token, token.token_hash), upsert=True)

    async def get_refresh(self, token_hash: str) -> RefreshToken | None:
        return from_document(RefreshToken, await self.refresh.find_one({"_id": token_hash}))

    async def revoke_family(self, family_id: str, at: datetime) -> None:
        await self.refresh.update_many({"family_id": family_id, "revoked_at": None}, {"$set": {"revoked_at": at}})

    async def revoke_user_tokens(self, user_id: str, at: datetime) -> None:
        await self.refresh.update_many({"user_id": user_id, "revoked_at": None}, {"$set": {"revoked_at": at}})
