import { useCallback, useEffect, useState, type FormEvent } from "react";

import { addUser, changeUser, listUsers, resetUserPassword } from "../../api/client";
import type { TemporaryPassword, UserRecord } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { CheckIcon, PlusIcon, RetryIcon } from "../../components/Icons";
import { formatDate } from "../library/format";
import { TemporaryPasswordDialog } from "./TemporaryPasswordDialog";

const USERNAME = /^[a-z0-9][a-z0-9._-]{2,63}$/; // the server's rule (rag.auth.store), after trimming and lower case

type Notice = { kind: "ok"; text: string } | { kind: "error"; error: ErrorText } | null;
type Load = { kind: "loading" } | { kind: "loaded"; users: UserRecord[] } | { kind: "error"; error: ErrorText };

function AddUserForm({ onAdded }: { onAdded: (issued: TemporaryPassword) => void }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<"user" | "admin">("user");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorText | null>(null);
  const [tried, setTried] = useState(false);

  const name = username.trim().toLowerCase();
  const problems = {
    username: USERNAME.test(name) ? null : "3 to 64 characters: letters, digits, dots, dashes or underscores.",
    displayName: displayName.trim() ? null : "Enter the person's name.",
  };
  const valid = !problems.username && !problems.displayName;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    if (!valid || busy) return;
    setBusy(true);
    setError(null);
    try {
      onAdded(await addUser({ username: name, display_name: displayName.trim(), role }));
      setUsername("");
      setDisplayName("");
      setRole("user");
      setTried(false);
    } catch (failure) {
      setError(describeError(failure));
    } finally {
      setBusy(false);
    }
  }

  const shown = (problem: string | null) => (tried ? problem : null);

  return (
    <section className="panel-card" aria-labelledby="add-user-heading">
      <h3 id="add-user-heading">Add a user</h3>
      <form className="user-form" onSubmit={submit} noValidate>
        <div className="form-field">
          <label htmlFor="new-username">Username</label>
          <input
            id="new-username"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            aria-invalid={shown(problems.username) ? true : undefined}
            aria-describedby={shown(problems.username) ? "new-username-problem" : undefined}
          />
          {shown(problems.username) && (
            <span className="field-problem" id="new-username-problem">
              {problems.username}
            </span>
          )}
        </div>
        <div className="form-field">
          <label htmlFor="new-display-name">Name</label>
          <input
            id="new-display-name"
            autoComplete="off"
            maxLength={100}
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
            aria-invalid={shown(problems.displayName) ? true : undefined}
          />
          {shown(problems.displayName) && <span className="field-problem">{problems.displayName}</span>}
        </div>
        <div className="form-field">
          <label htmlFor="new-role">Role</label>
          <select
            id="new-role"
            className="select-field"
            value={role}
            onChange={(event) => setRole(event.target.value as "user" | "admin")}
          >
            <option value="user">User</option>
            <option value="admin">Administrator</option>
          </select>
        </div>
        <p className="hint user-form-note">
          The app creates a temporary password for you to pass on. They choose their own when they first sign in.
        </p>
        <div className="user-form-actions">
          <button type="submit" className="button button-primary" disabled={busy}>
            <PlusIcon />
            {busy ? "Adding…" : "Add user"}
          </button>
        </div>
      </form>
      {error && <ErrorMessage error={error} />}
    </section>
  );
}

function UserRow({
  user,
  isMe,
  onChanged,
  onNotice,
  onReset,
}: {
  user: UserRecord;
  isMe: boolean;
  onChanged: (user: UserRecord) => void;
  onNotice: (notice: Notice) => void;
  onReset: (issued: TemporaryPassword) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false); // asked to reset the password

  async function change(change: Parameters<typeof changeUser>[1], done: string) {
    setBusy(true);
    onNotice(null);
    try {
      onChanged(await changeUser(user.id, change));
      onNotice({ kind: "ok", text: done });
    } catch (failure) {
      onNotice({ kind: "error", error: describeError(failure) });
    } finally {
      setBusy(false);
    }
  }

  async function reset() {
    setBusy(true);
    onNotice(null);
    try {
      onReset(await resetUserPassword(user.id));
      setConfirming(false);
    } catch (failure) {
      onNotice({ kind: "error", error: describeError(failure) });
    } finally {
      setBusy(false);
    }
  }

  const expires = user.temporary_password_expires_at;

  return (
    <tr className={user.active ? "user-row" : "user-row user-disabled"}>
      <td data-label="User">
        <strong>{user.display_name}</strong>
        {isMe && <span className="you-badge"> (you)</span>}
        <span className="doc-meta">{user.username}</span>
      </td>
      <td data-label="Role">
        <select
          className="select-field"
          aria-label={`Role of ${user.username}`}
          value={user.role}
          disabled={busy || isMe}
          title={isMe ? "Another administrator can change your role." : undefined}
          onChange={(event) => {
            const role = event.target.value as "user" | "admin";
            void change({ role }, `${user.display_name} is now ${role === "admin" ? "an administrator" : "a user"}.`);
          }}
        >
          <option value="user">User</option>
          <option value="admin">Administrator</option>
        </select>
      </td>
      <td data-label="Status">
        {user.active ? "Active" : "Disabled"}
        {expires && (
          <span className="doc-meta">
            {new Date(expires) > new Date()
              ? `Temporary password until ${formatDate(expires)}`
              : "Temporary password expired: reset it"}
          </span>
        )}
      </td>
      <td data-label="Last sign-in">
        {user.last_login_at ? <time dateTime={user.last_login_at}>{formatDate(user.last_login_at)}</time> : "Never"}
      </td>
      <td className="doc-actions-cell">
        {confirming ? (
          <div className="reset-confirm" role="group" aria-label={`Reset the password of ${user.username}`}>
            <span className="hint">
              {user.display_name}'s current password stops working and they are signed out.
            </span>
            <div className="confirm-buttons">
              <button type="button" className="button button-primary button-small" disabled={busy} onClick={() => void reset()}>
                {busy ? "Resetting…" : "Reset password"}
              </button>
              <button
                type="button"
                className="button button-ghost button-small"
                disabled={busy}
                onClick={() => setConfirming(false)}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="doc-actions">
            {!isMe && (
              <button
                type="button"
                className="button button-ghost button-small"
                onClick={() => setConfirming(true)}
                aria-label={`Reset the password of ${user.username}`}
              >
                Reset password
              </button>
            )}
            {!isMe && (
              <button
                type="button"
                className={user.active ? "button button-ghost button-small button-danger-text" : "button button-ghost button-small"}
                disabled={busy}
                onClick={() =>
                  void change(
                    { active: !user.active },
                    user.active
                      ? `Disabled ${user.display_name}: they are signed out and can't sign in.`
                      : `Enabled ${user.display_name}.`,
                  )
                }
                aria-label={`${user.active ? "Disable" : "Enable"} ${user.username}`}
              >
                {user.active ? "Disable" : "Enable"}
              </button>
            )}
          </div>
        )}
      </td>
    </tr>
  );
}

/** Administrators only: who can sign in, with which role. Users are disabled rather than deleted. */
export function UsersPage({ active, currentUsername }: { active: boolean; currentUsername: string }) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [notice, setNotice] = useState<Notice>(null);
  // The one place a temporary password is kept, until the administrator presses Done.
  const [issued, setIssued] = useState<{ password: TemporaryPassword; added: boolean } | null>(null);

  const reload = useCallback(async () => {
    try {
      setLoad({ kind: "loaded", users: await listUsers() });
    } catch (error) {
      setLoad({ kind: "error", error: describeError(error) });
    }
  }, []);

  useEffect(() => {
    if (active) void reload();
  }, [active, reload]);

  const replace = (changed: UserRecord) =>
    setLoad((current) =>
      current.kind === "loaded"
        ? { kind: "loaded", users: current.users.map((u) => (u.id === changed.id ? changed : u)) }
        : current,
    );

  return (
    <div className="page users-page">
      <section className="hero-card hero-compact">
        <div>
          <h2>Users</h2>
          <p>
            Everyone who can sign in. Users ask questions and read documents; administrators also manage documents,
            tags and users. Disable someone to end their access at once.
          </p>
        </div>
      </section>

      <AddUserForm
        onAdded={(password) => {
          setNotice(null);
          setIssued({ password, added: true });
          void reload();
        }}
      />

      <section className="panel-card" aria-labelledby="users-heading">
        <div className="library-toolbar">
          <h3 id="users-heading">All users</h3>
          <button type="button" className="button button-ghost button-small" onClick={() => void reload()}>
            <RetryIcon />
            Refresh
          </button>
        </div>
        <div aria-live="polite">
          {notice?.kind === "ok" && (
            <p className="banner banner-ok" role="status">
              <CheckIcon />
              <span className="banner-body">{notice.text}</span>
            </p>
          )}
        </div>
        {notice?.kind === "error" && <ErrorMessage error={notice.error} />}
        {load.kind === "loading" && (
          <p className="empty-note" role="status">
            Loading users…
          </p>
        )}
        {load.kind === "error" && <ErrorMessage error={load.error} />}
        {load.kind === "loaded" && (
          <div className="doc-table-wrap">
            <table className="doc-table users-table">
              <thead>
                <tr>
                  <th scope="col">User</th>
                  <th scope="col">Role</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last sign-in</th>
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {load.users.map((user) => (
                  <UserRow
                    key={user.id}
                    user={user}
                    isMe={user.username === currentUsername}
                    onChanged={replace}
                    onNotice={setNotice}
                    onReset={(password) => {
                      replace(password.user);
                      setIssued({ password, added: false });
                    }}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {issued && (
        <TemporaryPasswordDialog issued={issued.password} added={issued.added} onDone={() => setIssued(null)} />
      )}
    </div>
  );
}
