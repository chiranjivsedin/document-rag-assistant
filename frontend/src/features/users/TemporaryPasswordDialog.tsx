import { useLayoutEffect, useRef, useState } from "react";

import type { TemporaryPassword } from "../../api/types";
import { CheckIcon, CopyIcon } from "../../components/Icons";
import { formatDate } from "../library/format";

/**
 * A user's temporary password, shown this once for the administrator to pass on. Only Done closes it: neither Escape
 * nor a click outside, so it can't be lost by accident.
 */
export function TemporaryPasswordDialog({ issued, added, onDone }: {
  issued: TemporaryPassword;
  added: boolean; // a new user, rather than a reset
  onDone: () => void;
}) {
  const { user, temporary_password: password } = issued;
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const copyButton = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement>(null);

  useLayoutEffect(() => copyButton.current?.focus(), []);

  async function copyPassword() {
    try {
      await navigator.clipboard.writeText(password);
      setCopy("copied");
    } catch {
      // Browsers allow this only on https or this computer: select it, so Ctrl+C works.
      field.current?.focus();
      field.current?.select();
      setCopy("failed");
    }
  }

  return (
    <div className="dialog-backdrop">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="temporary-password-title">
        <h2 id="temporary-password-title">
          {added ? `${user.display_name} has been added` : `New temporary password for ${user.display_name}`}
        </h2>
        <dl className="issued-account">
          <dt>Username</dt>
          <dd>{user.username}</dd>
        </dl>
        <div className="form-field">
          <label htmlFor="temporary-password">Temporary password</label>
          <div className="password-row">
            <input
              id="temporary-password"
              ref={field}
              className="issued-password"
              readOnly
              autoComplete="off"
              value={password}
              onFocus={(event) => event.target.select()}
            />
            <button ref={copyButton} type="button" className="button button-ghost" onClick={() => void copyPassword()}>
              {copy === "copied" ? <CheckIcon /> : <CopyIcon />}
              {copy === "copied" ? "Copied" : "Copy password"}
            </button>
          </div>
          <span className="hint" role="status">
            {copy === "failed" && "The browser didn't allow copying. The password is selected: press Ctrl+C."}
          </span>
        </div>
        <p className="hint">
          Share it privately. It won't be shown again.
          {user.temporary_password_expires_at && ` It works until ${formatDate(user.temporary_password_expires_at)}.`}{" "}
          {user.display_name} must choose their own password when they first sign in with it.
        </p>
        <div className="confirm-buttons">
          <button type="button" className="button button-primary" onClick={onDone}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
