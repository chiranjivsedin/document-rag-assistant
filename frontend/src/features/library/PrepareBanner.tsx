import { useCallback, useEffect, useState, type FormEvent } from "react";

import { ApiError, getComparisonStatus, getPrepareJob, startPrepare } from "../../api/client";
import type { PendingNote, PrepareJob } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { AlertIcon, CheckIcon } from "../../components/Icons";
import { ADMIN_DISABLED, storedKey, storeKey } from "../tags/adminKey";

type Phase =
  | { kind: "idle" }
  | { kind: "key"; wrong: boolean } // the admin key is needed (none stored, or the stored one was refused)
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

function KeyForm({ wrong, onKey }: { wrong: boolean; onKey: (key: string) => void }) {
  const [key, setKey] = useState("");
  function submit(event: FormEvent) {
    event.preventDefault();
    if (key) onKey(key);
  }
  return (
    <form className="admin-key" onSubmit={submit}>
      {wrong && <p className="field-problem">Wrong admin key. Enter the admin key again.</p>}
      <label className="form-field">
        <span>Admin key</span>
        <input type="password" autoComplete="off" value={key} onChange={(event) => setKey(event.target.value)} />
      </label>
      <button type="submit" className="button button-primary button-small" disabled={!key}>
        Prepare
      </button>
      <p className="hint">Preparing uses Claude and costs money, so it needs the admin key (kept in this browser tab only).</p>
    </form>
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
 * On the Documents screen: release notes whose changes are not extracted yet, with a "Prepare" button (admin key;
 * runs the extraction job with Claude) that follows the job until it finishes. Shows nothing when all is prepared.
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

  async function start(key: string) {
    setPhase({ kind: "starting" });
    try {
      const { job_id } = await startPrepare(key);
      setPhase({ kind: "running", jobId: job_id, job: null });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        storeKey(null);
        setPhase({ kind: "key", wrong: true });
      } else if (error instanceof ApiError && error.status === 403) {
        const detail = error.detail || "Preparing needs ADMIN_KEY set on the server.";
        setPhase({ kind: "error", error: { title: ADMIN_DISABLED, detail } });
      } else {
        setPhase({ kind: "error", error: describeError(error) });
      }
    }
  }

  function prepare() {
    const key = storedKey();
    if (key) void start(key);
    else setPhase({ kind: "key", wrong: false });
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
      {phase.kind === "key" && (
        <KeyForm
          wrong={phase.wrong}
          onKey={(key) => {
            storeKey(key);
            void start(key);
          }}
        />
      )}
      {showPending && phase.kind !== "key" && (
        <p className="banner banner-warn" role="status">
          <AlertIcon />
          <span className="banner-body">
            {plural(pending.length, "release note")} not prepared for comparison ({versionsOf(pending)}) ·{" "}
            <button type="button" className="button button-primary button-small" onClick={prepare}>
              Prepare
            </button>{" "}
            · about {dollars(total)}
          </span>
        </p>
      )}
    </section>
  );
}
