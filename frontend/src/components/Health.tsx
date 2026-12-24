import { useCallback, useEffect, useId, useRef, useState } from "react";

import { getHealth } from "../api/client";
import type { HealthResponse } from "../api/types";
import { AlertIcon } from "./Icons";

export type HealthState =
  | { kind: "checking" }
  | { kind: "ok" | "unavailable"; health: HealthResponse }
  | { kind: "error"; message: string };

export interface Health {
  state: HealthState;
  checking: boolean; // a check is running; `state` keeps the last result meanwhile, so the notice doesn't flicker
  recheck: () => void;
  recheckIfDown: () => void;
}

/**
 * GET /health on load and on demand, for the problem notice and the model shown in the top bar. `recheckIfDown` asks again
 * only when the last check didn't say all is well, so a notice disappears once an answer shows services are back.
 */
export function useHealth(): Health {
  const [state, setState] = useState<HealthState>({ kind: "checking" });
  const [checking, setChecking] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setChecking(true); // can take ~12 s when the database is down (its connection timeout)
    getHealth(controller.signal)
      .then((health) => {
        if (!controller.signal.aborted) setState({ kind: health.status, health });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState({ kind: "error", message: error instanceof Error ? error.message : String(error) });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false);
      });
    return () => controller.abort();
  }, [attempt]);

  const recheck = useCallback(() => setAttempt((n) => n + 1), []);
  const kind = useRef(state.kind); // read when an answer arrives, long after the callback was handed out
  kind.current = state.kind;
  const recheckIfDown = useCallback(() => {
    if (kind.current === "unavailable" || kind.current === "error") recheck();
  }, [recheck]);
  return { state, checking, recheck, recheckIfDown };
}

/**
 * The notice above the page when answers aren't available, in words anyone can act on. The technical reasons (service
 * names, addresses, settings) are for administrators (`showDetails`), who open them when they need them.
 */
export function HealthAlert({ health, showDetails }: {
  health: Health;
  showDetails: boolean;
}) {
  const { state, checking, recheck } = health;
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  if (state.kind !== "unavailable" && state.kind !== "error") return null;

  const unreachable = state.kind === "error";
  const reasons = state.kind === "error" ? [state.message] : state.health.problems;
  return (
    <div className="banner banner-warn" role="alert">
      <AlertIcon />
      <div className="banner-body">
        <strong>{unreachable ? "Can't reach Docs Assistant." : "Answers are temporarily unavailable."}</strong>{" "}
        {unreachable
          ? "Check your connection, then try again."
          : showDetails
            ? "Open the details to see what needs fixing."
            : "Try again in a few minutes. If it continues, tell your administrator."}
        {showDetails && open && (
          <ul id={detailsId}>
            {reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="banner-actions">
        {showDetails && reasons.length > 0 && (
          <button
            type="button"
            className="button button-ghost"
            aria-expanded={open}
            aria-controls={open ? detailsId : undefined}
            onClick={() => setOpen((was) => !was)}
          >
            {open ? "Hide details" : "Show details"}
          </button>
        )}
        {/* aria-disabled, not disabled: a disabled button would lose the keyboard focus while it checks. */}
        <button
          type="button"
          className="button button-ghost"
          aria-disabled={checking}
          onClick={() => {
            if (!checking) recheck();
          }}
        >
          {checking ? "Checking…" : "Check again"}
        </button>
      </div>
    </div>
  );
}
