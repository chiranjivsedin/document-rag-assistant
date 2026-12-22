import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { getCurrentUser, onSessionEnded, signIn as postSignIn, signOut as postSignOut } from "../../api/client";
import type { CurrentUser } from "../../api/types";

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

  const signIn = useCallback(async (username: string, password: string) => {
    const user = await postSignIn(username, password);
    setState({ kind: "signed-in", user });
  }, []);

  const signOut = useCallback(async () => {
    await postSignOut();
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
