import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { getCurrentUser, onSessionEnded, signIn as postSignIn, signOut as postSignOut } from "../../api/client";
import type { CurrentUser } from "../../api/types";
import { clearChat } from "../chat/savedChat";

export type AuthState =
  | { kind: "checking" } // asking the server who is signed in
  | { kind: "signed-out"; sessionEnded: boolean } // sessionEnded: a session ran out, rather than nobody having signed in
  | { kind: "signed-in"; user: CurrentUser }
  | { kind: "error"; message: string }; // the server couldn't say (unreachable, unavailable)

interface Auth {
  state: AuthState;
  /** Throws the server's error (e.g. a 401 "Wrong username or password.") for the sign-in form to show. */
  signIn: (username: string, password: string) => Promise<void>;
  /** Throws when the server can't be reached: the session then still exists, so the app stays signed in. */
  signOut: () => Promise<void>;
  recheck: () => void;
}

// Written on Sign out, so the browser's other tabs (which share the session but not the saved chat) sign out too.
const SIGNED_OUT_KEY = "rag-assistant-signed-out";

const AuthContext = createContext<Auth | null>(null);

/** Who is signed in, for the whole app. The session itself is an HttpOnly cookie this code never sees. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ kind: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "checking" });
    getCurrentUser(controller.signal)
      .then((user) => {
        if (controller.signal.aborted) return;
        setState(user ? { kind: "signed-in", user } : { kind: "signed-out", sessionEnded: false });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState({ kind: "error", message: error instanceof Error ? error.message : String(error) });
        }
      });
    return () => controller.abort();
  }, [attempt]);

  // Any request refused with "Sign in required." (the session expired or the user was disabled) ends the session here.
  useEffect(() => {
    onSessionEnded(() => setState((current) => (current.kind === "signed-in" ? { kind: "signed-out", sessionEnded: true } : current)));
    return () => onSessionEnded(null);
  }, []);

  // Someone signed out in another tab: this tab's chat goes as well.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== SIGNED_OUT_KEY || event.newValue === null) return;
      clearChat();
      setState({ kind: "signed-out", sessionEnded: false });
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const signIn = useCallback(async (username: string, password: string) => {
    const user = await postSignIn(username, password);
    setState({ kind: "signed-in", user });
  }, []);

  const signOut = useCallback(async () => {
    await postSignOut();
    clearChat(); // an expired session keeps the chat for the same user; signing out doesn't
    try {
      localStorage.setItem(SIGNED_OUT_KEY, String(Date.now()));
    } catch {
      // storage blocked: other tabs then find out at their next request
    }
    setState({ kind: "signed-out", sessionEnded: false });
  }, []);

  const recheck = useCallback(() => setAttempt((n) => n + 1), []);

  return <AuthContext.Provider value={{ state, signIn, signOut, recheck }}>{children}</AuthContext.Provider>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside <AuthProvider>");
  return auth;
}
