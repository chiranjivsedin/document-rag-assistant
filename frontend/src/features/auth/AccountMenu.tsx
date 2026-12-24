import { useEffect, useId, useRef, useState, type ComponentType, type FocusEvent, type KeyboardEvent, type RefObject } from "react";

import type { CurrentUser } from "../../api/types";
import { ChevronDownIcon, MonitorIcon, MoonIcon, SunIcon } from "../../components/Icons";
import { useTheme, type Theme } from "../../components/theme";
import { useAuth } from "./useAuth";

const THEMES: Array<{ value: Theme; label: string; icon: ComponentType }> = [
  { value: "system", label: "System", icon: MonitorIcon },
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
];

interface Props {
  user: CurrentUser;
  onChangePassword: () => void;
  /** The button that opens the menu, so the caller can return focus to it when the password dialog closes. */
  buttonRef: RefObject<HTMLButtonElement | null>;
}

/** The signed-in user at the end of the top bar; opens a panel with the theme, Change password and Sign out. */
export function AccountMenu({ user, onChangePassword, buttonRef }: Props) {
  const { signOut } = useAuth();
  const [theme, setTheme] = useTheme();
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!wrap.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const toggle = () => {
    setProblem(null);
    setOpen((was) => !was);
  };

  function onKeyDown(event: KeyboardEvent) {
    if (event.key !== "Escape" || !open) return;
    event.stopPropagation();
    setOpen(false);
    buttonRef.current?.focus();
  }

  // Leaving by Tab closes the panel. No relatedTarget means a click on plain text inside it, or another window.
  function onBlur(event: FocusEvent) {
    if (event.relatedTarget && !wrap.current?.contains(event.relatedTarget as Node)) setOpen(false);
  }

  // The panel stays open while signing out, so a failure is shown next to the button that caused it.
  const leave = () => {
    setProblem(null);
    signOut().catch(() => setProblem("Couldn't sign out: the server can't be reached. You are still signed in."));
  };

  return (
    <div className="account-menu" ref={wrap} onKeyDown={onKeyDown} onBlur={onBlur}>
      <button
        type="button"
        ref={buttonRef}
        className="account-button"
        onClick={toggle}
        aria-label={`Account: ${user.display_name}`}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
      >
        <span className="account-avatar" aria-hidden="true">
          {user.display_name.trim().charAt(0).toUpperCase() || "?"}
        </span>
        <span className="account-button-name">{user.display_name}</span>
        <ChevronDownIcon />
      </button>

      {open && (
        <div className="account-panel" id={panelId} role="group" aria-label="Account">
          <div className="account-who">
            <span className="account-name">{user.display_name}</span>
            <span className="account-detail">Signed in as {user.username}</span>
          </div>
          <div className="account-theme">
            <span className="account-detail" aria-hidden="true">Theme</span>
            <div className="theme-switch" role="radiogroup" aria-label="Theme">
              {THEMES.map(({ value, label, icon: Icon }) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={theme === value}
                  className={theme === value ? "theme-option theme-current" : "theme-option"}
                  onClick={() => setTheme(value)}
                >
                  <Icon />
                  {label}
                </button>
              ))}
            </div>
          </div>
          <button
            type="button"
            className="account-action"
            onClick={() => {
              setOpen(false);
              onChangePassword();
            }}
          >
            Change password
          </button>
          <button type="button" className="account-action" onClick={leave}>
            Sign out
          </button>
          {problem && (
            <p className="field-problem" role="alert">
              {problem}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
