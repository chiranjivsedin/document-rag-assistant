import { useCallback, useEffect, useId, useRef, useState } from "react";

import { getHealth } from "../api/client";
import type { HealthResponse } from "../api/types";
import { AlertIcon, RetryIcon } from "./Icons";

export type HealthState =
  | { kind: "checking" }
  | { kind: "ok" | "unavailable"; health: HealthResponse }
  | { kind: "error"; message: string };

/**
 * GET /health on load and on demand. Shared by the status indicator and the problem notice. `recheckIfDown` asks again
 * only when the last check didn't say all is well, so a notice disappears once an answer shows services are back.
 */
export function useHealth(): { state: HealthState; recheck: () => void; recheckIfDown: () => void } {
  const [state, setState] = useState<HealthState>({ kind: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "checking" });
    getHealth(controller.signal)
      .then((health) => {
        if (!controller.signal.aborted) setState({ kind: health.status, health });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState({ kind: "error", message: error instanceof Error ? error.message : String(error) });
        }
      });
    return () => controller.abort();
  }, [attempt]);

  const recheck = useCallback(() => setAttempt((n) => n + 1), []);
  const kind = useRef(state.kind); // read when an answer arrives, long after the callback was handed out
  kind.current = state.kind;
  const recheckIfDown = useCallback(() => {
    if (kind.current === "unavailable" || kind.current === "error") recheck();
  }, [recheck]);
  return { state, recheck, recheckIfDown };
}

const LABELS: Record<HealthState["kind"], string> = {
  checking: "Checking services…", // can take ~12 s when the database is down (its connection timeout)
  ok: "All services running",
  unavailable: "Services unavailable",
  error: "API unreachable",
};

/** Compact status for the sidebar (administrators only, as it names services): a coloured dot, one line of text and a re-check button. */
export function HealthStatus({ state, onRecheck }: { state: HealthState; onRecheck: () => void }) {
  const detail =
    state.kind === "ok"
      ? state.health.llm_model
        ? `Chat model ${state.health.llm_model}, embedding model ${state.health.embedding_model}`
        : "Details are shown when signed in"
      : state.kind === "unavailable"
        ? `${state.health.problems.length} problem${state.health.problems.length === 1 ? "" : "s"}`
        : state.kind === "error"
          ? "Is uvicorn running?"
          : "The models and the database";

  return (
    <div className={`status status-${state.kind}`} role="status">
      <span className="status-dot" aria-hidden="true" />
      <div className="status-text">
        <span className="status-label">{LABELS[state.kind]}</span>
        <span className="status-detail">{detail}</span>
      </div>
      <button
        type="button"
        className="icon-button"
        onClick={onRecheck}
        disabled={state.kind === "checking"}
        aria-label="Check again"
        title="Check again"
      >
        <RetryIcon />
      </button>
    </div>
  );
}

/**
 * The notice above the page when answers aren't available, in words anyone can act on. The technical reasons (service
 * names, addresses, settings) are for administrators (`showDetails`), who open them when they need them.
 */
export function HealthAlert({ state, onRecheck, showDetails }: {
  state: HealthState;
  onRecheck: () => void;
  showDetails: boolean;
}) {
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
        <button type="button" className="button button-ghost" onClick={onRecheck}>
          Check again
        </button>
      </div>
    </div>
  );
}
