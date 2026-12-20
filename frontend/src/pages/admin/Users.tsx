import { useState, type FormEvent } from "react";
import { api, ApiError, query } from "../../api";
import { useAuth } from "../../auth";
import { Card, ConfirmButton, ErrorBox, Pager } from "../../components/ui";
import { when } from "../../format";
import { useApi } from "../../hooks";
import type { Page, User } from "../../types";

export function UsersPage() {
  const { user: me } = useAuth();
  const [page, setPage] = useState(1);
  const [role, setRole] = useState("");
  const { data, error, reload } = useApi<Page<User>>(`/users${query({ page, limit: 10, role })}`);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState({ name: "", email: "", password: "" });

  function startEdit(u: User) {
    setActionError(null);
    setEditing(u.id);
    setDraft({ name: u.name, email: u.email, password: "" });
  }

  function saveEdit(u: User) {
    // Send only what changed; an empty password keeps the current one.
    const changes: Record<string, string> = {};
    if (draft.name.trim() && draft.name.trim() !== u.name) changes.name = draft.name.trim();
    if (draft.email.trim() && draft.email.trim().toLowerCase() !== u.email) changes.email = draft.email.trim();
    if (draft.password) changes.password = draft.password;
    if (Object.keys(changes).length === 0) {
      setEditing(null);
      return;
    }
    act(async () => {
      await api.put(`/users/${u.id}`, changes);
      setEditing(null);
    });
  }

  async function act(action: () => Promise<unknown>) {
    setActionError(null);
    try {
      await action();
      reload();
    } catch (e) {
      setActionError(e as ApiError);
    }
  }

  return (
    <>
      <Card
        title="Users"
        actions={
          <select value={role} onChange={(e) => { setRole(e.target.value); setPage(1); }} aria-label="Role">
            <option value="">All roles</option>
            <option value="user">Users</option>
            <option value="admin">Admins</option>
          </select>
        }
      >
        <ErrorBox error={error ?? actionError} />
        {data && (
          <>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Created</th><th /></tr></thead>
                <tbody>
                  {data.items.map((u) => editing === u.id ? (
                    <tr key={u.id}>
                      <td><input aria-label="Name" required maxLength={100} value={draft.name}
                                 onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></td>
                      <td><input aria-label="Email" type="email" required value={draft.email}
                                 onChange={(e) => setDraft({ ...draft, email: e.target.value })} /></td>
                      <td>{u.role}</td>
                      <td><input aria-label="New password" type="password" placeholder="New password (optional)"
                                 minLength={8} autoComplete="new-password" value={draft.password}
                                 onChange={(e) => setDraft({ ...draft, password: e.target.value })} /></td>
                      <td>
                        <div className="actions">
                          <button className="small" onClick={() => saveEdit(u)}>Save</button>
                          <button className="secondary small" onClick={() => setEditing(null)}>Cancel</button>
                        </div>
                      </td>
                    </tr>
                  ) : (
                    <tr key={u.id}>
                      <td>{u.name}{u.id === me?.id ? <span className="muted"> (you)</span> : null}</td>
                      <td>{u.email}</td>
                      <td>{u.role}</td>
                      <td>{when(u.created_at)}</td>
                      <td>
                        <div className="actions">
                          <button className="secondary small" onClick={() => startEdit(u)}>Edit</button>
                          <button className="secondary small"
                                  onClick={() => act(() => api.put(`/users/${u.id}/role`, { role: u.role === "admin" ? "user" : "admin" }))}>
                            Make {u.role === "admin" ? "user" : "admin"}
                          </button>
                          <ConfirmButton label="Delete" confirmLabel="Confirm delete"
                                         onConfirm={() => act(() => api.del(`/users/${u.id}`))} />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} limit={data.limit} total={data.total} onPage={setPage} />
          </>
        )}
        <p className="note">Edit changes the name, the email or the password (leave it empty to keep it). Deleting is a soft delete: the account is kept but can no longer log in. The last admin cannot be deleted or demoted.</p>
      </Card>
      <NewUserCard onCreated={reload} />
    </>
  );
}

function NewUserCard({ onCreated }: { onCreated: () => void }) {
  const [form, setForm] = useState({ email: "", name: "", password: "", role: "user" });
  const [error, setError] = useState<ApiError | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setDone(null);
    try {
      await api.post("/auth/register", form);
      setDone(`${form.email} created as ${form.role}.`);
      setForm({ email: "", name: "", password: "", role: "user" });
      onCreated();
    } catch (e) {
      setError(e as ApiError);
    }
  }

  const field = (key: keyof typeof form) => ({
    value: form[key],
    onChange: (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value }),
  });

  return (
    <Card title="Create a user">
      <form className="inline" onSubmit={submit}>
        <label>Email<input type="email" required {...field("email")} /></label>
        <label>Name<input required maxLength={100} {...field("name")} /></label>
        <label>Password<input type="password" required minLength={8} autoComplete="new-password" {...field("password")} /></label>
        <label>Role
          <select {...field("role")}>
            <option value="user">user</option>
            <option value="admin">admin</option>
          </select>
        </label>
        <button type="submit">Create</button>
      </form>
      <ErrorBox error={error} />
      {done && <p className="small">{done}</p>}
    </Card>
  );
}
