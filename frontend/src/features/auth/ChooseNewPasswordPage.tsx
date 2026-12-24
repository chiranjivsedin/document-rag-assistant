import { useState } from "react";

import type { CurrentUser } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { LogoMark } from "../../components/Icons";
import { PasswordForm } from "./PasswordForm";
import { useAuth } from "./useAuth";

/**
 * The only screen for someone signed in with a temporary password: the server refuses everything else until they have
 * chosen their own.
 */
export function ChooseNewPasswordPage({ user }: { user: CurrentUser }) {
  const { recheck, signOut } = useAuth();
  const [error, setError] = useState<ErrorText | null>(null);

  return (
    <main className="signin">
      <div className="signin-card">
        <div className="brand signin-brand">
          <LogoMark />
          <span className="brand-text">
            <span className="brand-name">Docs Assistant</span>
            <span className="brand-sub">for OpenText Content Suite</span>
          </span>
        </div>
        <h1>Choose a new password</h1>
        <p className="signin-help">
          Welcome, {user.display_name}. Your temporary password is only for getting started, so choose your own to
          continue.
        </p>
        <PasswordForm
          username={user.username}
          currentLabel="Temporary password"
          submitLabel="Save and continue"
          onChanged={recheck}
        />
        {error && <ErrorMessage error={error} />}
        <button
          type="button"
          className="button button-ghost"
          onClick={() => {
            setError(null);
            signOut().catch((failure: unknown) => setError(describeError(failure)));
          }}
        >
          Sign out
        </button>
      </div>
    </main>
  );
}
