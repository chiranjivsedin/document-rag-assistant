import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, changeOwnPassword } from "../../api/client";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { CheckIcon } from "../../components/Icons";

const MIN_PASSWORD = 12; // the server's rule (rag.auth.passwords.MIN_LENGTH)

/** Change your own password: the current one, then the new one twice. Your other sessions end; this one stays. */
export function ChangePasswordDialog({ username, onClose }: { username: string; onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorText | null>(null);
  const [done, setDone] = useState(false);
  const first = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => first.current?.focus(), []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const problem =
    next.length < MIN_PASSWORD
      ? `At least ${MIN_PASSWORD} characters.`
      : next.trim().toLowerCase() === username.toLowerCase()
        ? "Can't be your username."
        : next === current
          ? "Must be different from the current one."
          : next !== again
            ? "The two new passwords don't match."
            : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (problem || !current || busy) return;
    setBusy(true);
    setError(null);
    try {
      await changeOwnPassword(current, next);
      setDone(true);
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status === 400
          ? { title: "Not changed", detail: failure.detail }
          : describeError(failure),
      );
      setCurrent("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="change-password-title">
        <h2 id="change-password-title">Change your password</h2>
        {done ? (
          <>
            <p className="banner banner-ok" role="status">
              <CheckIcon />
              <span className="banner-body">Password changed. You are signed out everywhere else.</span>
            </p>
            <div className="confirm-buttons">
              <button type="button" className="button button-primary" onClick={onClose}>
                Done
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={submit} noValidate>
            <div className="form-field">
              <label htmlFor="current-password">Current password</label>
              <input
                id="current-password"
                ref={first}
                type="password"
                autoComplete="current-password"
                maxLength={1024}
                value={current}
                onChange={(event) => setCurrent(event.target.value)}
                disabled={busy}
              />
            </div>
            <div className="form-field">
              <label htmlFor="new-own-password">New password</label>
              <input
                id="new-own-password"
                type="password"
                autoComplete="new-password"
                maxLength={256}
                value={next}
                onChange={(event) => setNext(event.target.value)}
                disabled={busy}
                aria-describedby="new-own-password-hint"
              />
            </div>
            <div className="form-field">
              <label htmlFor="new-own-password-again">New password again</label>
              <input
                id="new-own-password-again"
                type="password"
                autoComplete="new-password"
                maxLength={256}
                value={again}
                onChange={(event) => setAgain(event.target.value)}
                disabled={busy}
              />
            </div>
            <p className="hint" id="new-own-password-hint">
              {next && problem ? problem : `At least ${MIN_PASSWORD} characters. Your other sessions will end.`}
            </p>
            {error && <ErrorMessage error={error} />}
            <div className="confirm-buttons">
              <button type="submit" className="button button-primary" disabled={!!problem || !current || busy}>
                {busy ? "Changing…" : "Change password"}
              </button>
              <button type="button" className="button button-ghost" onClick={onClose} disabled={busy}>
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
