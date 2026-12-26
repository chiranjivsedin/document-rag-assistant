import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App, TABS, tabsFor } from "./App";

const OK = { status: "ok", llm_model: "gemma3:4b", embedding_model: "nomic-embed-text", problems: [] };
const ANSWER = { answer: "Kept answer [1].", no_answer: false, sources: [], model: "gemma3:4b", elapsed_ms: 1000 };
const TAGS = { categories: [
  { key: "version", label: "Version", builtin: true, multiple: false, values: [
    { id: 1, code: "16.2", label: "16.2", active: true }, { id: 2, code: "24.4", label: "24.4", active: true },
  ] },
] };

// The shell tests sign in as an administrator, who sees every tab; "App: roles" covers an ordinary user.
const ME = { username: "lead", display_name: "Team Lead", role: "admin" };
const READER = { username: "asha", display_name: "Asha Rao", role: "user" };

/** fetch for a signed-in user (ME unless `who` says otherwise): /auth/me answers with them, the rest with `handler`. */
function signedIn(handler: (url: string) => Promise<Response>, who: typeof ME = ME) {
  return vi.fn(async (url: string) => (url === "/auth/me" ? Response.json(who) : handler(url)));
}

/** Render the app and wait until it has confirmed the session and shows the shell. */
async function renderApp() {
  render(<App />);
  await screen.findByRole("complementary", { name: "Main menu" });
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    signedIn(async (url) => Response.json(url === "/health" ? OK : url === "/tags" ? TAGS : ANSWER)),
  );
});

afterEach(() => {
  delete document.documentElement.dataset.theme;
  localStorage.clear();
});

function selectedTab() {
  return screen.getAllByRole("tab").find((tab) => tab.getAttribute("aria-selected") === "true");
}

async function askQuestion(user: ReturnType<typeof userEvent.setup>, text: string) {
  await user.type(screen.getByLabelText("Question"), text);
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await screen.findAllByText(/Kept answer/);
}

describe("App shell", () => {
  it("is named Docs Assistant, for OpenText products", async () => {
    await renderApp();
    const brand = screen.getByRole("complementary", { name: "Main menu" }).querySelector(".brand");
    expect(brand?.querySelector(".brand-name")?.textContent).toBe("Docs Assistant");
    expect(brand?.querySelector(".brand-sub")?.textContent).toBe("for OpenText products");
  });

  it("shows one tab per section and opens Chat by default", async () => {
    await renderApp();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(TABS.map((tab) => tab.label));
    expect(selectedTab()?.textContent).toBe("Chat");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Chat");
    expect(screen.getByRole("tabpanel").textContent).toContain("What would you like to know?");
    expect(screen.getByRole("form", { name: "Ask a question" })).toBeTruthy();
    expect((await screen.findByTitle("Chat model answering your questions")).textContent).toBe("gemma3:4b");
  });

  it("switches tabs through the URL hash", async () => {
    await renderApp();
    await userEvent.click(screen.getByRole("tab", { name: "Indexing" }));
    expect(window.location.hash).toBe("#ingestion");
    expect(await screen.findByRole("heading", { level: 1, name: "Indexing" })).toBeTruthy();
    expect(selectedTab()?.textContent).toBe("Indexing");
    expect(screen.getAllByRole("tabpanel")).toHaveLength(1); // the hidden panels don't count
  });

  it("opens the tab named in the hash on load", async () => {
    window.location.hash = "#documents";
    await renderApp();
    expect(selectedTab()?.textContent).toBe("Documents");
  });

  it("falls back to Chat for an unknown hash", async () => {
    window.location.hash = "#nope";
    await renderApp();
    expect(selectedTab()?.textContent).toBe("Chat");
  });

  it("loads the document library when its tab is opened, not before", async () => {
    vi.stubGlobal("fetch", signedIn(async (url) => Response.json(url === "/health" ? OK : { documents: [] })));
    const fetch = vi.mocked(globalThis.fetch);
    await renderApp();
    expect(fetch.mock.calls.some(([url]) => url === "/documents")).toBe(false);

    await userEvent.click(screen.getByRole("tab", { name: "Documents" }));
    expect(await screen.findByText(/No documents yet/)).toBeTruthy();
    expect(fetch.mock.calls.filter(([url]) => url === "/documents")).toHaveLength(1);
  });

  it("shows an administrator a notice with each problem in its details when services are down", async () => {
    const down = { ...OK, status: "unavailable", problems: ["Can't reach Ollama.", "Can't connect to the database."] };
    vi.stubGlobal("fetch", signedIn(async () => Response.json(down, { status: 503 })));
    await renderApp();
    const alert = await screen.findByRole("alert");
    await userEvent.click(within(alert).getByRole("button", { name: "Show details" }));
    expect(within(alert).getAllByRole("listitem").map((li) => li.textContent)).toEqual(down.problems);
    expect(screen.queryByTitle("Chat model answering your questions")).toBeNull();
  });
});

describe("App: a service stops while the app is open", () => {
  const REASON = "Can't reach Ollama at http://127.0.0.1:11434. Start Ollama, or check OLLAMA_BASE_URL.";

  /** Healthy until `down` is set; then /health and /chat give the technical reason, as the server does. */
  function outage(who: typeof ME) {
    const state = { down: false };
    vi.stubGlobal("fetch", signedIn(async (url) => {
      if (url === "/tags") return Response.json(TAGS);
      if (!state.down) return Response.json(url === "/health" ? OK : ANSWER);
      return url === "/health"
        ? Response.json({ ...OK, status: "unavailable", problems: [REASON] }, { status: 503 })
        : Response.json({ detail: REASON }, { status: 503 });
    }, who));
    return state;
  }

  it("a failed question brings up the notice and stops sending until services are back", async () => {
    const state = outage(ME);
    await renderApp();
    await screen.findByTitle("Chat model answering your questions"); // the first check said all is well
    const user = userEvent.setup();
    state.down = true;
    await user.type(screen.getByLabelText("Question"), "Q?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/The service was unavailable/)).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: "Show details" }));
    expect(screen.getByText(REASON)).toBeTruthy();

    // Known to be down: the next question can be written, but neither the button, Enter nor "Ask again" sends it.
    const chats = () => vi.mocked(globalThis.fetch).mock.calls.filter(([url]) => url === "/chat").length;
    const ask = screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement;
    await user.type(screen.getByLabelText("Question"), "Again?{Enter}");
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe("Again?");
    expect(ask.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Ask again" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/You can't send questions right now/)).toBeTruthy();
    expect(chats()).toBe(1);

    state.down = false;
    await user.click(within(screen.getByRole("tabpanel")).getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(ask.disabled).toBe(false));
    expect(screen.queryByRole("button", { name: "Show details" })).toBeNull();
    expect(screen.queryByText(/You can't send questions/)).toBeNull();
    await user.click(ask); // what was typed is still there
    expect(await screen.findAllByText(/Kept answer/)).toBeTruthy();
    expect(chats()).toBe(2);
  });

  it("an ordinary user never sees the technical reason", async () => {
    const state = outage(READER);
    await renderApp();
    const user = userEvent.setup();
    state.down = true;
    await user.type(screen.getByLabelText("Question"), "Q?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/tell your administrator/)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/ollama|127\.0\.0\.1/i);
  });
});

describe("App: chat across the shell", () => {
  it("loads the tag lists once for all screens", async () => {
    const fetch = vi.mocked(globalThis.fetch);
    await renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Documents" }));
    await user.click(screen.getByRole("tab", { name: "Tags" }));
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    expect(fetch.mock.calls.filter(([url]) => url === "/tags")).toHaveLength(1);
  });

  it("opens Chat for an old link to the removed Release notes screen", async () => {
    window.location.hash = "#versions";
    await renderApp();
    expect(selectedTab()?.textContent).toBe("Chat");
  });

  it("keeps the chat history when switching tabs and back", async () => {
    await renderApp();
    const user = userEvent.setup();
    await askQuestion(user, "Q?");
    await user.click(screen.getByRole("tab", { name: "Documents" }));
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    expect(screen.getByText(/Kept answer/)).toBeTruthy();
  });

  it("lists this session's questions in the sidebar and jumps back to one", async () => {
    await renderApp();
    const user = userEvent.setup();
    await askQuestion(user, "First question?");
    await user.click(screen.getByRole("tab", { name: "Indexing" }));
    await user.click(screen.getByRole("button", { name: "First question?" }));
    expect(window.location.hash).toBe("#chat");
  });

  it("lists every question of a long session, newest first (regression)", async () => {
    // Only the last 8 used to be listed, so older questions couldn't be reached from the sidebar.
    await renderApp();
    const user = userEvent.setup();
    for (let n = 1; n <= 10; n++) await askQuestion(user, `Q${n}?`);
    const sidebar = screen.getByRole("complementary", { name: "Main menu" });
    const listed = within(sidebar)
      .getAllByRole("button", { name: /^Q\d+\?$/ })
      .map((item) => item.textContent);
    expect(listed).toEqual(["Q10?", "Q9?", "Q8?", "Q7?", "Q6?", "Q5?", "Q4?", "Q3?", "Q2?", "Q1?"]);
  }, 20_000); // types ten questions key by key: about 3.5–6 s alone, over 10 s beside the other test files

  it("New chat starts an empty conversation and clears the session list", async () => {
    await renderApp();
    const user = userEvent.setup();
    await askQuestion(user, "Old question?");
    expect(screen.getByText("Questions in this chat")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.getByText("What would you like to know?")).toBeTruthy();
    expect(screen.queryByText(/Kept answer/)).toBeNull();
    expect(screen.queryByText("Questions in this chat")).toBeNull();
  });
});

describe("App: the open chat survives a reload", () => {
  /** What a reload does: the page goes away and the app starts again in the same tab. */
  async function reload() {
    cleanup();
    await renderApp();
  }

  const chatBodies = () => vi.mocked(globalThis.fetch).mock.calls
    .filter(([url]) => url === "/chat")
    .map((call) => JSON.parse(String((call as unknown as [string, RequestInit])[1].body)));

  it("brings back the answers, the sidebar list, the filters and the follow-up context", async () => {
    await renderApp();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /^Version: / }));
    await user.click(within(screen.getByRole("listbox", { name: "Version" })).getByRole("option", { name: "24.4" }));
    await askQuestion(user, "First question?");
    await reload();

    expect(screen.getByText(/Kept answer/)).toBeTruthy();
    expect(await screen.findByRole("button", { name: "First question?" })).toBeTruthy();
    await user.type(screen.getByLabelText("Question"), "And then?{Enter}");
    await waitFor(() => expect(screen.getAllByText(/Kept answer/)).toHaveLength(2));
    expect(chatBodies()[1]).toEqual({
      question: "And then?", version: "24.4", history: [{ question: "First question?", answer: ANSWER.answer }],
    });
    expect(document.querySelectorAll("#turn-1, #turn-2")).toHaveLength(2); // the new question has its own id
  });

  it("shows a question that was still waiting as interrupted, and asks it again on request", async () => {
    let answering = false;
    vi.stubGlobal("fetch", signedIn(async (url) => {
      if (url === "/chat" && !answering) return new Promise<Response>(() => {});
      return Response.json(url === "/health" ? OK : url === "/tags" ? TAGS : ANSWER);
    }));
    await renderApp();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Question"), "Slow one?{Enter}");
    await screen.findByRole("button", { name: "Cancel" });
    await reload();
    expect(screen.getByText(/before this answer arrived/)).toBeTruthy();
    expect(chatBodies()).toHaveLength(1); // never asked again by itself: a question costs money
    answering = true;
    await user.click(screen.getByRole("button", { name: "Ask again" }));
    expect(await screen.findByText(/Kept answer/)).toBeTruthy();
  });

  it("stays empty after New chat", async () => {
    await renderApp();
    const user = userEvent.setup();
    await askQuestion(user, "Old question?");
    await user.click(screen.getByRole("button", { name: "New chat" }));
    await reload();
    expect(screen.getByText("What would you like to know?")).toBeTruthy();
    expect(screen.queryByText("Questions in this chat")).toBeNull();
  });
});

describe("App: theme and menu", () => {
  it("switches the theme and remembers it in this browser", async () => {
    await renderApp();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Account: Team Lead" }));
    const themes = screen.getByRole("radiogroup", { name: "Theme" });
    expect(within(themes).getByRole("radio", { name: "System" }).getAttribute("aria-checked")).toBe("true");
    await user.click(within(themes).getByRole("radio", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("rag-assistant-theme")).toBe("dark");
    await user.click(within(themes).getByRole("radio", { name: "System" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem("rag-assistant-theme")).toBeNull();
  });

  it("opens the menu on small screens and closes it with Escape", async () => {
    await renderApp();
    const user = userEvent.setup();
    const open = screen.getByRole("button", { name: "Open menu" });
    await user.click(open);
    expect(open.getAttribute("aria-expanded")).toBe("true");
    await user.keyboard("{Escape}");
    expect(open.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("App: roles", () => {
  const answer = async (url: string) =>
    Response.json(url === "/health" ? OK : url === "/tags" ? TAGS : url === "/users" ? { users: [] } : { documents: [] });

  it("an ordinary user sees only Chat and Documents", async () => {
    vi.stubGlobal("fetch", signedIn(answer, READER));
    await renderApp();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Chat", "Documents"]);
    expect(screen.queryByRole("heading", { name: "Manage" })).toBeNull();
    expect(tabsFor("user").map((tab) => tab.id)).toEqual(["chat", "documents"]);
  });

  it("an administrator also sees Tags, Indexing, Users and Architecture", async () => {
    await renderApp();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(
      ["Chat", "Documents", "Tags", "Indexing", "Users", "Architecture"]);
    const labels = (group: string) =>
      within(screen.getByRole("tablist", { name: group })).getAllByRole("tab").map((tab) => tab.textContent);
    expect(labels("Sections")).toEqual(["Chat", "Documents"]);
    expect(labels("Manage")).toEqual(["Tags", "Indexing", "Users", "Architecture"]);
    expect(screen.getByRole("heading", { name: "Manage" })).toBeTruthy();
    expect(TABS.filter((tab) => tab.adminOnly).map((tab) => tab.id)).toEqual(
      ["tags", "ingestion", "users", "architecture"]);
  });

  it("only an administrator sees the answer settings; an ordinary user asks with the default", async () => {
    await renderApp();
    expect(screen.getByRole("button", { name: "Answer settings" })).toBeTruthy();
    cleanup();

    vi.stubGlobal("fetch", signedIn(async (url) => (url === "/chat" ? Response.json(ANSWER) : answer(url)), READER));
    await renderApp();
    expect(screen.queryByRole("button", { name: "Answer settings" })).toBeNull();
    expect(screen.queryByTitle("Chat model answering your questions")).toBeNull();
    await askQuestion(userEvent.setup(), "Q?");
    const [, init] = vi.mocked(globalThis.fetch).mock.calls.find(([url]) => url === "/chat")!;
    expect(JSON.parse(String(init?.body))).toEqual({ question: "Q?" });
  });

  it.each(["Users", "Architecture"])("an ordinary user who opens %s by its address gets Chat", async (label) => {
    const path = `/${label.toLowerCase()}`;
    vi.stubGlobal("fetch", signedIn(answer, READER));
    window.location.hash = `#${label.toLowerCase()}`;
    await renderApp();
    expect(selectedTab()?.textContent).toBe("Chat");
    expect(screen.queryByRole("heading", { name: label })).toBeNull();
    expect(vi.mocked(globalThis.fetch).mock.calls.some(([url]) => url === path)).toBe(false);
  });

  it("Change password in the account menu opens the dialog, for every role", async () => {
    vi.stubGlobal("fetch", signedIn(answer, READER));
    await renderApp();
    await userEvent.click(screen.getByRole("button", { name: "Account: Asha Rao" }));
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(screen.getByRole("dialog", { name: "Change your password" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("the Users tab lists users for an administrator", async () => {
    const lead = { id: 1, username: "lead", display_name: "Team Lead", role: "admin", active: true,
                   created_at: null, last_login_at: null };
    vi.stubGlobal("fetch", signedIn(async (url) =>
      url === "/users" ? Response.json({ users: [lead] }) : answer(url)));
    window.location.hash = "#users";
    await renderApp();
    expect(await screen.findByText("(you)", { exact: false })).toBeTruthy();
  });
});
