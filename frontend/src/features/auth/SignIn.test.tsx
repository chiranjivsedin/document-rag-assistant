import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../../App";

const ME = { username: "asha", display_name: "Asha Rao", role: "user" };
const ADMIN = { username: "lead", display_name: "Team Lead", role: "admin" };
const OK = { status: "ok", llm_model: "gemma3:4b", embedding_model: "nomic-embed-text", problems: [] };
const TAGS = { categories: [] };
const SIGN_IN_REQUIRED = { detail: "Sign in required." };
const PASSWORD = "correct horse battery";

/**
 * A stand-in server with a session: /auth/login with PASSWORD signs in, /auth/logout signs out, and while nobody is
 * signed in every other request gets the server's 401 "Sign in required.". `routes` answers the rest when signed in.
 */
function server(options: { signedIn?: boolean; user?: typeof ME; routes?: Record<string, () => Response> } = {}) {
  const state = { signedIn: options.signedIn ?? false };
  const user = options.user ?? ME;
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/auth/login") {
      const body = JSON.parse(String(init?.body));
      if (body.username === user.username && body.password === PASSWORD) {
        state.signedIn = true;
        return Response.json(user);
      }
      return Response.json({ detail: "Wrong username or password." }, { status: 401 });
    }
    if (url === "/auth/logout") {
      state.signedIn = false;
      return new Response(null, { status: 204 });
    }
    if (url === "/health") return Response.json(state.signedIn ? OK : { status: "ok" });
    if (!state.signedIn) return Response.json(SIGN_IN_REQUIRED, { status: 401 });
    if (url === "/auth/me") return Response.json(user);
    if (url === "/tags") return Response.json(TAGS);
    return options.routes?.[url]?.() ?? Response.json({ detail: "Not Found" }, { status: 404 });
  });
  vi.stubGlobal("fetch", fetch);
  return { fetch, state };
}

const urls = (fetch: ReturnType<typeof vi.fn>) => fetch.mock.calls.map(([url]) => url as string);

async function signInAs(user: ReturnType<typeof userEvent.setup>, username: string, password: string) {
  await user.type(screen.getByLabelText("Username"), username);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

beforeEach(() => {
  window.location.hash = "";
});

describe("Signing in", () => {
  it("shows only the sign-in page when nobody is signed in, and asks for nothing else", async () => {
    const { fetch } = server();
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("complementary", { name: "Main menu" })).toBeNull();
    expect(urls(fetch)).toEqual(["/auth/me"]); // no documents, tags or health requested before signing in
    expect(document.activeElement).toBe(screen.getByLabelText("Username"));
    const password = screen.getByLabelText("Password") as HTMLInputElement;
    expect(password.type).toBe("password");
    expect(password.autocomplete).toBe("current-password");
  });

  it("signs in and shows the app with the user's name", async () => {
    server();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in" });
    await signInAs(user, " asha ", PASSWORD);
    await user.click(await screen.findByRole("button", { name: "Account: Asha Rao" }));
    const account = within(screen.getByRole("group", { name: "Account" }));
    expect(account.getByText("Asha Rao")).toBeTruthy();
    expect(account.getByText("Signed in as asha")).toBeTruthy();
  });

  it("shows the server's message for a wrong password and clears the password", async () => {
    const { fetch } = server();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in" });
    await signInAs(user, "asha", "wrong password!");
    expect((await screen.findByRole("alert")).textContent).toContain("Wrong username or password.");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Username") as HTMLInputElement).value).toBe("asha");
    expect(document.activeElement).toBe(screen.getByLabelText("Password"));
    expect(screen.queryByRole("complementary", { name: "Main menu" })).toBeNull();
    const sent = JSON.parse(String(fetch.mock.calls.find(([url]) => url === "/auth/login")?.[1]?.body));
    expect(sent).toEqual({ username: "asha", password: "wrong password!" });
  });

  it("can't be submitted until both fields are filled", async () => {
    const { fetch } = server();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in" });
    const submit = screen.getByRole("button", { name: "Sign in" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await user.type(screen.getByLabelText("Username"), "asha");
    expect(submit.disabled).toBe(true);
    await user.type(screen.getByLabelText("Password"), "x");
    expect(submit.disabled).toBe(false);
    await user.clear(screen.getByLabelText("Username"));
    await user.type(screen.getByLabelText("Username"), "   ");
    expect(submit.disabled).toBe(true);
    expect(urls(fetch)).not.toContain("/auth/login");
  });

  it("says so when sign-in is unavailable or the server can't be reached", async () => {
    server();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in" });
    const unavailable = { detail: "Sign-in is unavailable right now. Try again shortly." };
    vi.mocked(globalThis.fetch).mockImplementationOnce(async () => Response.json(unavailable, { status: 503 }));
    await signInAs(user, "asha", PASSWORD);
    expect((await screen.findByRole("alert")).textContent).toContain("Sign-in is unavailable right now.");

    vi.mocked(globalThis.fetch).mockImplementationOnce(async () => {
      throw new TypeError("Failed to fetch");
    });
    await user.type(screen.getByLabelText("Password"), PASSWORD);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Can't reach the server."));
  });

  it("says how long to wait after too many wrong passwords", async () => {
    server();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: "Sign in" });
    const refused = { detail: "Too many failed sign-in attempts. Try again in 15 minutes." };
    vi.mocked(globalThis.fetch).mockImplementationOnce(async () =>
      Response.json(refused, { status: 429, headers: { "Retry-After": "900" } }),
    );
    await signInAs(user, "asha", PASSWORD);
    expect((await screen.findByRole("alert")).textContent).toContain(refused.detail);
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });

  it("opens straight into the app when the session is still valid", async () => {
    const { fetch } = server({ signedIn: true });
    render(<App />);
    expect(await screen.findByRole("complementary", { name: "Main menu" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
    expect(urls(fetch)[0]).toBe("/auth/me");
  });

  it("shows an administrator the same account details as anyone else, without a role", async () => {
    server({ signedIn: true, user: ADMIN });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: /^Account: / }));
    const account = within(screen.getByRole("group", { name: "Account" }));
    expect(account.getByText("Signed in as lead")).toBeTruthy();
    expect(account.queryByText(/administrator/i)).toBeNull();
  });

  it("offers to try again when the session can't be checked", async () => {
    let reachable = false;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (!reachable) throw new TypeError("Failed to fetch");
      return url === "/auth/me" ? Response.json(ME) : Response.json(url === "/health" ? OK : TAGS);
    }));
    const user = userEvent.setup();
    render(<App />);
    expect((await screen.findByRole("alert")).textContent).toContain("Can't check your session.");
    reachable = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("complementary", { name: "Main menu" })).toBeTruthy();
  });
});

describe("Signing out and sessions ending", () => {
  it("signs out from the account menu and returns to the sign-in page", async () => {
    const { fetch, state } = server({ signedIn: true });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("complementary", { name: "Main menu" });
    await user.click(screen.getByRole("button", { name: /^Account: / }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(state.signedIn).toBe(false);
    expect(urls(fetch)).toContain("/auth/logout");
    expect(screen.queryByText(/session has ended/)).toBeNull(); // the user chose to leave
  });

  it("stays signed in and says so when signing out can't reach the server", async () => {
    server({ signedIn: true });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("complementary", { name: "Main menu" });
    vi.mocked(globalThis.fetch).mockImplementationOnce(async () => {
      throw new TypeError("Failed to fetch");
    });
    await user.click(screen.getByRole("button", { name: /^Account: / }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect((await screen.findByRole("alert")).textContent).toContain("You are still signed in.");
    expect(screen.getByRole("complementary", { name: "Main menu" })).toBeTruthy();
  });

  it("returns to sign-in with a message when the session ends while the app is open", async () => {
    const { state } = server({ signedIn: true, routes: { "/documents": () => Response.json({ documents: [] }) } });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("complementary", { name: "Main menu" });
    state.signedIn = false; // e.g. the 8 hours are over, or an administrator disabled the account
    await user.click(screen.getByRole("tab", { name: "Documents" })); // its first request now gets 401
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByText("Your session has ended. Please sign in again.")).toBeTruthy();

    await signInAs(user, "asha", PASSWORD);
    expect(await screen.findByRole("complementary", { name: "Main menu" })).toBeTruthy();
    expect(screen.queryByText(/session has ended/)).toBeNull();
  });

  it("an administrator demoted while the app is open stays signed in; refusals are not a session ending", async () => {
    server({
      signedIn: true,
      user: ADMIN,
      routes: {
        "/comparison/status": () => Response.json({ detail: "Only an administrator can do this." }, { status: 403 }),
        "/documents": () => Response.json({ documents: [] }),
      },
    });
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("complementary", { name: "Main menu" });
    await user.click(screen.getByRole("tab", { name: "Documents" }));
    await waitFor(() => expect(vi.mocked(globalThis.fetch).mock.calls.some(([url]) => url === "/comparison/status")).toBe(true));
    expect(screen.getByRole("complementary", { name: "Main menu" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Sign in" })).toBeNull();
  });
});

describe("The saved chat when signing out", () => {
  const REPLY = { answer: "Private answer.", no_answer: false, sources: [], model: "m", elapsed_ms: 5 };
  const routes = { "/chat": () => Response.json(REPLY), "/documents": () => Response.json({ documents: [] }) };

  async function openAndAsk(user: ReturnType<typeof userEvent.setup>) {
    render(<App />);
    await screen.findByRole("complementary", { name: "Main menu" });
    await user.type(screen.getByLabelText("Question"), "Q?{Enter}");
    await screen.findByText("Private answer.");
  }

  it("is erased by Sign out, so signing in again starts empty", async () => {
    server({ signedIn: true, routes });
    const user = userEvent.setup();
    await openAndAsk(user);
    await user.click(screen.getByRole("button", { name: /^Account: / }));
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Sign in" });
    expect(sessionStorage).toHaveLength(0);
    await signInAs(user, "asha", PASSWORD);
    expect(await screen.findByText("What would you like to know?")).toBeTruthy();
    expect(screen.queryByText("Private answer.")).toBeNull();
  });

  it("is erased when the user signs out in another tab", async () => {
    server({ signedIn: true, routes });
    await openAndAsk(userEvent.setup());
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "rag-assistant-signed-out", newValue: "1" }));
    });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(sessionStorage).toHaveLength(0);
  });

  it("comes back when the session expired and the same user signs in again", async () => {
    const { state } = server({ signedIn: true, routes });
    const user = userEvent.setup();
    await openAndAsk(user);
    state.signedIn = false;
    await user.click(screen.getByRole("tab", { name: "Documents" }));
    await screen.findByRole("heading", { name: "Sign in" });
    await signInAs(user, "asha", PASSWORD);
    await screen.findByRole("complementary", { name: "Main menu" });
    await user.click(screen.getByRole("tab", { name: "Chat" }));
    expect(screen.getByText("Private answer.")).toBeTruthy();
  });
});
