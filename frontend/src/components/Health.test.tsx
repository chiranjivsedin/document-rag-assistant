import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { HealthAlert, useHealth } from "./Health";

const OK = { status: "ok", llm_model: "gemma3:4b", embedding_model: "nomic-embed-text", problems: [] };
const DOWN = {
  status: "unavailable",
  llm_model: "gemma3:4b",
  embedding_model: "nomic-embed-text",
  problems: [
    "Can't reach Ollama at http://127.0.0.1:11434. Is it running? Start Ollama, or check OLLAMA_BASE_URL.",
    "Can't connect to the database at 127.0.0.1:5433 (connection timeout expired).",
  ],
};

/** The problem notice wired to useHealth(), as in the app shell; `data-testid` shows the last known state. */
function Harness({ showDetails = true }: { showDetails?: boolean }) {
  const health = useHealth();
  return (
    <>
      <output data-testid="state">{health.checking ? "checking" : health.state.kind}</output>
      <HealthAlert health={health} showDetails={showDetails} />
    </>
  );
}

const settled = (kind: string) => waitFor(() => expect(screen.getByTestId("state").textContent).toBe(kind));

function stubFetch(...replies: Array<() => Promise<Response>>) {
  const fetch = vi.fn();
  for (const reply of replies) fetch.mockImplementationOnce(reply);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("health notice", () => {
  it("shows nothing while checking or when all is well", async () => {
    stubFetch(async () => Response.json(OK));
    render(<Harness />);
    expect(screen.queryByRole("alert")).toBeNull();
    await settled("ok");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("tells an administrator in plain words, with each problem behind Show details", async () => {
    stubFetch(async () => Response.json(DOWN, { status: 503 }));
    render(<Harness />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Answers are temporarily unavailable.");
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    await userEvent.click(within(alert).getByRole("button", { name: "Show details" }));
    expect(within(alert).getByRole("button", { name: "Hide details" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(DOWN.problems);
  });

  it("tells an ordinary user what to do, without technical details", async () => {
    stubFetch(async () => Response.json(DOWN, { status: 503 }));
    render(<Harness showDetails={false} />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Try again in a few minutes. If it continues, tell your administrator.");
    expect(alert.textContent).not.toMatch(/ollama|127\.0\.0\.1|database/i);
    expect(within(alert).queryByRole("button", { name: "Show details" })).toBeNull();
    expect(within(alert).getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("says the server is unreachable when the request fails", async () => {
    stubFetch(async () => Promise.reject(new TypeError("Failed to fetch")));
    render(<Harness />);
    expect((await screen.findByRole("alert")).textContent).toContain("Can't reach Docs Assistant. Check your connection");
  });

  it("checks again on request: the notice stays, says so, and goes when services are back", async () => {
    let answer = (_: Response) => {};
    const fetch = stubFetch(
      async () => Response.json(DOWN, { status: 503 }),
      () => new Promise<Response>((resolve) => { answer = resolve; }),
    );
    render(<Harness />);
    const user = userEvent.setup();
    const alert = await screen.findByRole("alert");
    await settled("unavailable");
    await user.click(within(alert).getByRole("button", { name: "Check again" }));
    const busy = within(alert).getByRole("button", { name: "Checking…" });
    expect(document.activeElement).toBe(busy); // the keyboard focus isn't lost
    await user.click(busy); // no second request while one runs
    expect(fetch).toHaveBeenCalledTimes(2);
    answer(Response.json(OK));
    await settled("ok");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
