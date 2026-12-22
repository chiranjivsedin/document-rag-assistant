import { useCallback, useEffect, useState } from "react";

import { ApiError, getComparisonStatus, getPrepareJob, startPrepare } from "../../api/client";
import type { PendingNote, PrepareJob } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { AlertIcon, CheckIcon } from "../../components/Icons";

type Phase =
  | { kind: "idle" }
  | { kind: "confirm" } // Prepare was pressed: it costs money, so the cost is shown and confirmed first
  | { kind: "starting" }
  | { kind: "running"; jobId: string; job: PrepareJob | null }
  | { kind: "done"; job: PrepareJob }
  | { kind: "error"; error: ErrorText };

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
/** "$0.55": two decimals, as the estimate is rough anyway. */
const dollars = (cost: number) => `$${cost.toFixed(2)}`;

function versionsOf(pending: PendingNote[]): string {
  return [...new Set(pending.map((p) => p.version))].join(", "); // in the order the server lists them (master order)
}

function ConfirmPrepare({ pending, total, onStart, onCancel }: {
  pending: PendingNote[];
  total: number;
  onStart: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="confirm-prepare" role="group" aria-label="Confirm preparing">
      <p>
        Prepare {plural(pending.length, "release note")} ({versionsOf(pending)}) with Claude? This costs about{" "}
        {dollars(total)} and takes a few minutes per note.
      </p>
      <div className="confirm-buttons">
        <button type="button" className="button button-primary button-small" onClick={onStart}>
          Start preparing
        </button>
        <button type="button" className="button button-ghost button-small" onClick={onCancel} autoFocus>
          Cancel
        </button>
      </div>
    </div>
  );
}

function DoneView({ job }: { job: PrepareJob }) {
  if (job.status === "failed") {
    return <ErrorMessage error={{ title: "Preparing failed", detail: job.error ?? "See the server log." }} />;
  }
  if (job.results.length === 0) {
    return (
      <p className="banner banner-ok" role="status">
        <CheckIcon />
        <span className="banner-body">Nothing needed preparing.</span>
      </p>
    );
  }
  const failed = job.results.filter((r) => r.error);
  const changes = job.results.reduce((sum, r) => sum + r.changes, 0);
  const dropped = job.results.reduce((sum, r) => sum + r.dropped, 0);
  const inputTokens = job.results.reduce((sum, r) => sum + r.input_tokens, 0);
  const outputTokens = job.results.reduce((sum, r) => sum + r.output_tokens, 0);
  return (
    <div>
      <p className="banner banner-ok" role="status">
        <CheckIcon />
        <span className="banner-body">
          Prepared {job.results.length - failed.length} of {plural(job.results.length, "release note")}:{" "}
          {plural(changes, "change")} found, {plural(dropped, "row")} dropped, {failed.length} failed. Claude usage:{" "}
          {inputTokens.toLocaleString("en-US")} input / {outputTokens.toLocaleString("en-US")} output tokens.
        </span>
      </p>
      {failed.length > 0 && (
        <ul className="hint">
          {failed.map((r) => (
            <li key={r.source}>
              {r.source}: {r.error}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * On the Documents screen, for administrators: release notes whose changes are not extracted yet, with a "Prepare"
 * button (confirmed first, as it costs money: runs the extraction job with Claude) that follows the job until it
 * finishes. Shows nothing when all is prepared.
 */
export function PrepareBanner({ active = true, pollIntervalMs = 2000 }: { active?: boolean; pollIntervalMs?: number }) {
  const [pending, setPending] = useState<PendingNote[]>([]);
  const [total, setTotal] = useState(0);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });

  const loadStatus = useCallback(async (follow: boolean) => {
    try {
      const status = await getComparisonStatus();
      setPending(status.pending);
      setTotal(status.total_estimated_cost);
      const last = status.last_job;
      if (follow && last && last.status === "running") {
        setPhase((p) => (p.kind === "idle" ? { kind: "running", jobId: last.job_id, job: last } : p));
      }
    } catch {
      // The banner is a convenience: when the status can't be read it simply stays hidden.
    }
  }, []);

  useEffect(() => {
    if (active) void loadStatus(true);
  }, [active, loadStatus]);

  const runningId = phase.kind === "running" ? phase.jobId : null;

  useEffect(() => {
    if (!runningId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const job = await getPrepareJob(runningId, controller.signal);
        if (controller.signal.aborted) return;
        if (job.status === "running") {
          setPhase((p) => (p.kind === "running" && p.jobId === runningId ? { ...p, job } : p));
          timer = setTimeout(poll, pollIntervalMs);
        } else {
          setPhase({ kind: "done", job });
          void loadStatus(false);
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 404) {
          setPhase({
            kind: "error",
            error: { title: "Lost track of the preparation job", detail: "The server no longer knows it (it may have restarted)." },
          });
          void loadStatus(false);
          return;
        }
        timer = setTimeout(poll, pollIntervalMs); // a blip: keep trying
      }
    };
    timer = setTimeout(poll, pollIntervalMs);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [runningId, pollIntervalMs, loadStatus]);

  async function start() {
    setPhase({ kind: "starting" });
    try {
      const { job_id } = await startPrepare();
      setPhase({ kind: "running", jobId: job_id, job: null });
    } catch (error) {
      setPhase({ kind: "error", error: describeError(error) });
    }
  }

  const busy = phase.kind === "starting" || phase.kind === "running";
  const showPending = pending.length > 0 && !busy;

  if (!showPending && phase.kind === "idle") return null;

  return (
    <section className="panel-card prepare-banner" aria-label="Prepare for comparison">
      {phase.kind === "starting" && (
        <p role="status" className="hint">
          Starting…
        </p>
      )}
      {phase.kind === "running" && (
        <p role="status">
          Preparing {phase.job?.done ?? 0} of {phase.job?.total ?? pending.length}…
        </p>
      )}
      {phase.kind === "done" && <DoneView job={phase.job} />}
      {phase.kind === "error" && <ErrorMessage error={phase.error} />}
      {phase.kind === "confirm" && (
        <ConfirmPrepare
          pending={pending}
          total={total}
          onStart={() => void start()}
          onCancel={() => setPhase({ kind: "idle" })}
        />
      )}
      {showPending && phase.kind !== "confirm" && (
        <p className="banner banner-warn" role="status">
          <AlertIcon />
          <span className="banner-body">
            {plural(pending.length, "release note")} not prepared for comparison ({versionsOf(pending)}) ·{" "}
            <button type="button" className="button button-primary button-small" onClick={() => setPhase({ kind: "confirm" })}>
              Prepare
            </button>{" "}
            · about {dollars(total)}
          </span>
        </p>
      )}
    </section>
  );
}
