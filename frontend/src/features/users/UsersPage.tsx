import { useCallback, useEffect, useState, type FormEvent } from "react";

import { addUser, changeUser, listUsers, setUserPassword } from "../../api/client";
import type { UserRecord } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { CheckIcon, PlusIcon, RetryIcon } from "../../components/Icons";
import { formatDate } from "../library/format";

const MIN_PASSWORD = 12; // the server's rule (rag.auth.passwords.MIN_LENGTH)
const USERNAME = /^[a-z0-9][a-z0-9._-]{2,63}$/; // the server's rule (rag.auth.store), after trimming and lower case

type Notice = { kind: "ok"; text: string } | { kind: "error"; error: ErrorText } | null;
type Load = { kind: "loading" } | { kind: "loaded"; users: UserRecord[] } | { kind: "error"; error: ErrorText };

/** A random first password, for the administrator to hand over privately: 18 characters from a clear alphabet. */
export function generatePassword(): string {
  const alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = new Uint32Array(18);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (n) => alphabet[n % alphabet.length]).join("");
}

function passwordProblem(password: string, username: string): string | null {
  if (password.length < MIN_PASSWORD) return `At least ${MIN_PASSWORD} characters.`;
  if (!password.trim()) return "Can't be only spaces.";
  if (username && password.trim().toLowerCase() === username.trim().toLowerCase()) return "Can't be the username.";
  return null;
}

function AddUserForm({ onAdded }: { onAdded: (user: UserRecord) => void }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<"user" | "admin">("user");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorText | null>(null);
  const [tried, setTried] = useState(false);

  const name = username.trim().toLowerCase();
  const problems = {
    username: USERNAME.test(name) ? null : "3 to 64 characters: letters, digits, dots, dashes or underscores.",
    displayName: displayName.trim() ? null : "Enter the person's name.",
    password: passwordProblem(password, name),
  };
  const valid = !problems.username && !problems.displayName && !problems.password;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    if (!valid || busy) return;
    setBusy(true);
    setError(null);
    try {
      const user = await addUser({ username: name, display_name: displayName.trim(), role, password });
      onAdded(user);
      setUsername("");
      setDisplayName("");
      setRole("user");
      setPassword("");
      setShowPassword(false);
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
        <div className="form-field password-field">
          <label htmlFor="new-password">First password</label>
          <div className="password-row">
            <input
              id="new-password"
              type={showPassword ? "text" : "password"}
              autoComplete="new-password"
              maxLength={256}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              aria-invalid={shown(problems.password) ? true : undefined}
              aria-describedby="new-password-hint"
            />
            <button
              type="button"
              className="button button-ghost button-small"
              onClick={() => {
                setPassword(generatePassword());
                setShowPassword(true);
              }}
            >
              Generate
            </button>
            <button
              type="button"
              className="button button-ghost button-small"
              onClick={() => setShowPassword((shown) => !shown)}
              aria-pressed={showPassword}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </div>
          <span className="hint" id="new-password-hint">
            At least {MIN_PASSWORD} characters. Give it to the person privately; they can change it after signing in.
          </span>
          {shown(problems.password) && <span className="field-problem">{problems.password}</span>}
        </div>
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

function SetPasswordForm({ user, onDone, onCancel }: { user: UserRecord; onDone: () => void; onCancel: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorText | null>(null);
  const problem = passwordProblem(password, user.username);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (problem || busy) return;
    setBusy(true);
    setError(null);
    try {
      await setUserPassword(user.id, password);
      onDone();
    } catch (failure) {
      setError(describeError(failure));
      setBusy(false);
    }
  }

  return (
    <form className="set-password" onSubmit={submit} aria-label={`New password for ${user.username}`}>
      <div className="password-row">
        <input
          type="text"
          autoComplete="new-password"
          aria-label={`New password for ${user.username}`}
          maxLength={256}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          autoFocus
        />
        <button type="button" className="button button-ghost button-small" onClick={() => setPassword(generatePassword())}>
          Generate
        </button>
      </div>
      <span className="hint">
        {problem && password ? problem : "Their current sessions end; they sign in with this password."}
      </span>
      <div className="confirm-buttons">
        <button type="submit" className="button button-primary button-small" disabled={!!problem || busy}>
          {busy ? "Saving…" : "Set password"}
        </button>
        <button type="button" className="button button-ghost button-small" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
      {error && <ErrorMessage error={error} />}
    </form>
  );
}

function UserRow({
  user,
  isMe,
  onChanged,
  onNotice,
}: {
  user: UserRecord;
  isMe: boolean;
  onChanged: (user: UserRecord) => void;
  onNotice: (notice: Notice) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [settingPassword, setSettingPassword] = useState(false);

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
      <td data-label="Status">{user.active ? "Active" : "Disabled"}</td>
      <td data-label="Last sign-in">
        {user.last_login_at ? <time dateTime={user.last_login_at}>{formatDate(user.last_login_at)}</time> : "Never"}
      </td>
      <td className="doc-actions-cell">
        {settingPassword ? (
          <SetPasswordForm
            user={user}
            onCancel={() => setSettingPassword(false)}
            onDone={() => {
              setSettingPassword(false);
              onNotice({ kind: "ok", text: `Set a new password for ${user.display_name}.` });
            }}
          />
        ) : (
          <div className="doc-actions">
            <button
              type="button"
              className="button button-ghost button-small"
              onClick={() => setSettingPassword(true)}
              aria-label={`Set a new password for ${user.username}`}
            >
              Set password
            </button>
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
        onAdded={(user) => {
          setNotice({ kind: "ok", text: `Added ${user.display_name} (${user.username}).` });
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
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
