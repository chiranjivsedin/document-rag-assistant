import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ComparisonStatus, PrepareJob } from "../../api/types";
import { PrepareBanner } from "./PrepareBanner";
import { storeKey } from "../tags/adminKey";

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

beforeEach(() => {
  storeKey(null); // the key a test typed may be kept in memory too
  sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
});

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

  it("asks for the admin key once and reuses it", async () => {
    const api = server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ job_id: "job-1" }, 202),
      "GET /comparison/prepare/job-1": json(job({ status: "succeeded", done: 2, results: [] })),
    });
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    await user.type(screen.getByLabelText("Admin key"), "secret");
    await user.click(screen.getByRole("button", { name: "Prepare" }));
    await screen.findByText(/Nothing needed preparing/);
    expect(api.calls.find((c) => c.key === "POST /comparison/prepare")?.init?.headers).toMatchObject({
      "X-Admin-Key": "secret",
    });
    // A second run: no key form, the stored key is sent straight away.
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    await waitFor(() => expect(api.count("POST /comparison/prepare")).toBe(2));
    expect(screen.queryByLabelText("Admin key")).toBeNull();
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
    sessionStorage.setItem("rag.adminKey", "secret");
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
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
    sessionStorage.setItem("rag.adminKey", "secret");
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    expect(await screen.findByText(/A preparation is already running \(another process\)\./)).toBeTruthy();
  });

  it("shows the 409 message", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ detail: "An ingestion job is running; wait for it to finish.", job_id: "x" }, 409),
    });
    sessionStorage.setItem("rag.adminKey", "secret");
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    expect(await screen.findByText(/An ingestion job is running; wait for it to finish\./)).toBeTruthy();
  });

  it("clears a wrong key and asks again on 401", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ detail: "Invalid admin key." }, 401),
    });
    sessionStorage.setItem("rag.adminKey", "bad");
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    expect(await screen.findByText(/Wrong admin key/)).toBeTruthy();
    expect(screen.getByLabelText("Admin key")).toBeTruthy();
    expect(sessionStorage.getItem("rag.adminKey")).toBeNull();
  });

  it("says so when nothing needed preparing", async () => {
    server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ job_id: "job-1" }, 202),
      "GET /comparison/prepare/job-1": json(job({ status: "succeeded", results: [] })),
    });
    sessionStorage.setItem("rag.adminKey", "secret");
    const user = userEvent.setup();
    render(<PrepareBanner active pollIntervalMs={10} />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    expect(await screen.findByText("Nothing needed preparing.")).toBeTruthy();
  });

  it.each([
    [403, "Admin is disabled for this deployment."],
    [503, "Claude is not configured."],
  ])("shows the server's detail on %i", async (status, detail) => {
    server({ "GET /comparison/status": json(PENDING), "POST /comparison/prepare": json({ detail }, status) });
    sessionStorage.setItem("rag.adminKey", "secret");
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    expect(await screen.findByText(detail)).toBeTruthy();
  });

  it("keeps the key in memory when session storage is blocked", async () => {
    const api = server({
      "GET /comparison/status": json(PENDING),
      "POST /comparison/prepare": json({ detail: "busy" }, 409),
    });
    const blocked = () => {
      throw new Error("blocked");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked);
    const user = userEvent.setup();
    render(<PrepareBanner active />);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    await user.type(screen.getByLabelText("Admin key"), "secret");
    await user.click(screen.getByRole("button", { name: "Prepare" }));
    await screen.findByText(/busy/);
    await user.click(await screen.findByRole("button", { name: "Prepare" }));
    await waitFor(() => expect(api.count("POST /comparison/prepare")).toBe(2));
    expect(screen.queryByLabelText("Admin key")).toBeNull();
  });
});
