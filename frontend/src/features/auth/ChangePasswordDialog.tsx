import { useEffect, useState } from "react";

import { CheckIcon } from "../../components/Icons";
import { PasswordForm } from "./PasswordForm";

/** Change your own password from the account menu. Your other sessions end; this one stays. */
export function ChangePasswordDialog({ username, onClose }: { username: string; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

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
          <PasswordForm
            username={username}
            hint="Your other sessions will end."
            onBusy={setBusy}
            onChanged={() => setDone(true)}
            onCancel={onClose}
          />
        )}
      </div>
    </div>
  );
}
