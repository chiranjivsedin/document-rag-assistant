import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ComparisonStatus, PrepareJob } from "../../api/types";
import { PrepareBanner } from "./PrepareBanner";

const PENDING: ComparisonStatus = {
  pending: [
    { source: "documentum/25.4/release-notes/a.pdf", version: "25.4", reason: "new", estimated_cost: 0.3 },
    { source: "documentum/26.2/release-notes/b.pdf", version: "26.2", reason: "changed", estimated_cost: 0.25 },
  ],
  total_estimated_cost: 0.55,
  last_job: null,
};
const NOTHING: ComparisonStatus = { pending: [], total_estimated_cost: 0, last_job: null };

function job(overrides: Partial<PrepareJob>): PrepareJob {
  return {
    job_id: "job-1", status: "running", done: 0, total: 2, results: [], error: null,
    started_at: "2026-11-23T10:00:00Z", finished_at: null, ...overrides,
  };
}

type Handler = (init: RequestInit | undefined, call: number) => Response;

function server(routes: Record<string, Handler | Handler[]>) {
  const calls: Array<{ key: string; init?: RequestInit }> = [];
  const counts: Record<string, number> = {};
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? "GET"} ${url}`;
      calls.push({ key, init });
      const route = routes[key];
      if (!route) throw new Error(`unexpected request: ${key}`);
      const call = (counts[key] = (counts[key] ?? 0) + 1);
      const handlers = Array.isArray(route) ? route : [route];
      return handlers[Math.min(call, handlers.length) - 1](init, call);
    }),
  );
  return { calls, count: (key: string) => calls.filter((c) => c.key === key).length };
}

const json = (body: unknown, status = 200): Handler => () => Response.json(body, { status });

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Press Prepare, then confirm the cost. */
async function prepare(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Prepare" }));
  await user.click(screen.getByRole("button", { name: "Start preparing" }));
}

describe("PrepareBanner", () => {
  it("no banner when nothing is pending", async () => {
    const api = server({ "GET /comparison/status": json(NOTHING) });
    const { container } = render(<PrepareBanner active />);
    await waitFor(() => expect(api.count("GET /comparison/status")).toBe(1));
    expect(screen.queryByRole("button", { name: "Prepare" })).toBeNull();
    expect(container.textContent).toBe("");
  });

  it("shows pending versions and cost", async () => {
    server({ "GET /comparison/status": json(PENDING) });
    render(<PrepareBanner active />);
    expect(await screen.findByText(/2 release notes not prepared for comparison \(25\.4, 26\.2\)/)).toBeTruthy();
    expect(screen.getByText(/about \$0\.55/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Prepare" })).toBeTruthy();
  });

  it("asks to confirm the cost before calling Claude; Cancel sends nothing", async () => {
    const api = server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ job_id: "job-1" }, 202),
      "GET /comparison/prepare/job-1": json(job({ status: "succeeded", done: 2, results: [] })),
    });
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    const confirm = screen.getByRole("group", { name: "Confirm preparing" });
    expect(confirm.textContent).toContain("Prepare 2 release notes (25.4, 26.2) with Claude? This costs about $0.55");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.count("POST /comparison/prepare")).toBe(0);
    expect(screen.queryByRole("group", { name: "Confirm preparing" })).toBeNull();

    await prepare(user);
    await screen.findByText(/Nothing needed preparing/);
    expect(api.count("POST /comparison/prepare")).toBe(1);
    const headers = (api.calls.find((c) => c.key === "POST /comparison/prepare")?.init?.headers ?? {}) as Record<string, string>;
    expect("X-Admin-Key" in headers).toBe(false); // the session's role decides, no key
  });

  it("polls the job and shows results", async () => {
    server({
      "GET /comparison/status": [json(PENDING), json(NOTHING)],
      "POST /comparison/prepare": json({ job_id: "job-1" }, 202),
      "GET /comparison/prepare/job-1": [
        json(job({ done: 1 })),
        json(job({
          status: "succeeded", done: 2,
          results: [
            { source: "documentum/25.4/release-notes/a.pdf", changes: 12, platforms: 2, dropped: 3, error: null,
              input_tokens: 41000, output_tokens: 9500 },
            { source: "documentum/26.2/release-notes/b.pdf", changes: 0, platforms: 0, dropped: 0,
              error: "Claude's answer was cut off, even for a single page; see the server log.",
              input_tokens: 1500, output_tokens: 128000 },
          ],
        })),
      ],
    });
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await prepare(user);
    await screen.findByText(/Preparing 1 of 2/);
    await screen.findByText(/Prepared 1 of 2 release notes: 12 changes found, 3 rows dropped, 1 failed/);
    expect(screen.getByText(/Claude usage: 42,500 input \/ 137,500 output tokens\./)).toBeTruthy();
    expect(screen.getByText(/b\.pdf: Claude's answer was cut off, even for a single page/)).toBeTruthy();
  });

  it("shows the 409 of a preparation running in another process", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ detail: "A preparation is already running (another process)." }, 409),
    });
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await prepare(user);
    expect(await screen.findByText(/A preparation is already running \(another process\)\./)).toBeTruthy();
  });

  it("shows the 409 message", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ detail: "An ingestion job is running; wait for it to finish.", job_id: "x" }, 409),
    });
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await prepare(user);
    expect(await screen.findByText(/An ingestion job is running; wait for it to finish\./)).toBeTruthy();
  });

  it("says so when nothing needed preparing", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ job_id: "job-1" }, 202),
      "GET /comparison/prepare/job-1": json(job({ status: "succeeded", results: [] })),
    });
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await prepare(user);
    expect(await screen.findByText("Nothing needed preparing.")).toBeTruthy();
  });

  it.each([
    [403, "Only an administrator can do this."],
    [503, "Claude is not configured."],
  ])("shows the server's detail on %i", async (status, detail) => {
    server({ "GET /comparison/status": json(PENDING), "POST /comparison/prepare": json({ detail }, status) });
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await prepare(user);
    expect(await screen.findByText(detail)).toBeTruthy();
  });

});
