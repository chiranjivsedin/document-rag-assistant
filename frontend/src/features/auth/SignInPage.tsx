import { useLayoutEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, ApiUnreachableError } from "../../api/client";
import { AlertIcon, LogoMark } from "../../components/Icons";
import { useAuth } from "./useAuth";

/** The sign-in form: the only screen shown until the server confirms a session. */
export function SignInPage({ sessionEnded }: { sessionEnded: boolean }) {
  const { signIn } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const usernameInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);

  // Layout effects, so the focus is in place by the time the form is on screen (a plain effect runs a moment later).
  useLayoutEffect(() => usernameInput.current?.focus(), []);
  // After a refusal, back to the (now enabled and emptied) password field.
  useLayoutEffect(() => {
    if (problem) passwordInput.current?.focus();
  }, [problem]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || !username.trim() || !password) return;
    setBusy(true);
    setProblem(null);
    try {
      await signIn(username.trim(), password);
    } catch (error) {
      setPassword(""); // never keep a rejected password in the form
      setProblem(signInProblem(error));
      setBusy(false);
    }
  };

  return (
    <main className="signin">
      <form className="signin-card" onSubmit={submit} aria-labelledby="signin-title" noValidate>
        <div className="brand signin-brand">
          <LogoMark />
          <span className="brand-text">
            <span className="brand-name">Docs Assistant</span>
            <span className="brand-sub">for OpenText products</span>
          </span>
        </div>
        <h1 id="signin-title">Sign in</h1>

        {sessionEnded && !problem && (
          <p className="banner banner-muted signin-note" role="status">
            Your session has ended. Please sign in again.
          </p>
        )}
        {problem && (
          <div className="banner banner-error" role="alert">
            <AlertIcon />
            <div className="banner-body">{problem}</div>
          </div>
        )}

        <div className="form-field">
          <label htmlFor="signin-username">Username</label>
          <input
            id="signin-username"
            ref={usernameInput}
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            disabled={busy}
            required
          />
        </div>
        <div className="form-field">
          <label htmlFor="signin-password">Password</label>
          <input
            id="signin-password"
            ref={passwordInput}
            name="password"
            type="password"
            autoComplete="current-password"
            maxLength={1024}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            disabled={busy}
            required
          />
        </div>
        <button type="submit" className="button button-primary signin-submit" disabled={busy || !username.trim() || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="signin-help">No account yet? Ask an administrator to create one for you.</p>
      </form>
    </main>
  );
}

function signInProblem(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return error.detail; // "Wrong username or password."
    if (error.status === 422) return "Enter a username and a password.";
    return error.detail; // e.g. 429 "Too many failed sign-in attempts. Try again in 15 minutes."
  }
  if (error instanceof ApiUnreachableError) return "Can't reach the server. Check your connection and try again.";
  return "Sign-in failed. Try again.";
}
