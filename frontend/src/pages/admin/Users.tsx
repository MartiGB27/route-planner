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
                  {data.items.map((u) => (
                    <tr key={u.id}>
                      <td>{u.name}{u.id === me?.id ? <span className="muted"> (you)</span> : null}</td>
                      <td>{u.email}</td>
                      <td>{u.role}</td>
                      <td>{when(u.created_at)}</td>
                      <td>
                        <div className="actions">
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
        <p className="note">Deleting is a soft delete: the account is kept but can no longer log in. The last admin cannot be deleted or demoted.</p>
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
