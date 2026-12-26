import { useLayoutEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, changeOwnPassword } from "../../api/client";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";

const MIN_PASSWORD = 12; // the server's rule (rag.auth.passwords.MIN_LENGTH)

/** Choose a new password for your own account: the current one, then the new one twice. */
export function PasswordForm({
  username,
  currentLabel = "Current password",
  hint = "",
  submitLabel = "Change password",
  onBusy,
  onChanged,
  onCancel,
}: {
  username: string;
  currentLabel?: string;
  hint?: string; // after the length rule
  submitLabel?: string;
  onBusy?: (busy: boolean) => void;
  onChanged: () => void;
  onCancel?: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusyState] = useState(false);
  const [error, setError] = useState<ErrorText | null>(null);
  const first = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => first.current?.focus(), []);

  const setBusy = (value: boolean) => {
    setBusyState(value);
    onBusy?.(value);
  };

  const problem =
    next.length < MIN_PASSWORD
      ? `At least ${MIN_PASSWORD} characters.`
      : next.trim().toLowerCase() === username.toLowerCase()
        ? "Can't be your username."
        : next === current
          ? `Must be different from the ${currentLabel === "Current password" ? "current" : "temporary"} one.`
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
      setBusy(false);
      onChanged();
    } catch (failure) {
      setError(
        failure instanceof ApiError && (failure.status === 400 || failure.status === 429) // wrong, or too many wrong
          ? { title: "Not changed", detail: failure.detail }
          : describeError(failure),
      );
      setCurrent("");
      setBusy(false);
    }
  }

  return (
    <form className="password-form" onSubmit={submit} noValidate>
      <div className="form-field">
        <label htmlFor="current-password">{currentLabel}</label>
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
        {next && problem ? problem : `At least ${MIN_PASSWORD} characters.${hint ? ` ${hint}` : ""}`}
      </p>
      {error && <ErrorMessage error={error} />}
      <div className="confirm-buttons">
        <button type="submit" className="button button-primary" disabled={!!problem || !current || busy}>
          {busy ? "Saving…" : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="button button-ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
