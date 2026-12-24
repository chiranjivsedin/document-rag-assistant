import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../../App";

const TEMPORARY = "Kp7m-Tq4x-Wn9c";
const CHOSEN = "asha's own password";
const EXPIRED = "This temporary password has expired. Ask an administrator for a new one.";

/** A server whose user "asha" has a temporary password: until it is changed, everything else is refused. */
function server({ expired = false } = {}) {
  const state = { signedIn: false, mustChange: true };
  const me = () => ({ username: "asha", display_name: "Asha Rao", role: "user", must_change_password: state.mustChange });
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if (url === "/auth/login") {
      if (expired) return Response.json({ detail: EXPIRED }, { status: 401 });
      state.signedIn = true;
      return Response.json(me());
    }
    if (url === "/auth/logout") {
      state.signedIn = false;
      return new Response(null, { status: 204 });
    }
    if (!state.signedIn) return Response.json({ detail: "Sign in required." }, { status: 401 });
    if (url === "/auth/me") return Response.json(me());
    if (url === "/auth/password") {
      if (body.current_password !== TEMPORARY) return Response.json({ detail: "Your current password is wrong." }, { status: 400 });
      state.mustChange = false;
      return new Response(null, { status: 204 });
    }
    if (state.mustChange) return Response.json({ detail: "Choose a new password first." }, { status: 403 });
    if (url === "/health") return Response.json({ status: "ok", llm_model: "m", embedding_model: "e", problems: [] });
    return Response.json({ categories: [] });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function signIn() {
  const user = userEvent.setup();
  render(<App />);
  await user.type(await screen.findByLabelText("Username"), "asha");
  await user.type(screen.getByLabelText("Password"), TEMPORARY);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return user;
}

beforeEach(() => {
  window.location.hash = "";
});

describe("Signing in with a temporary password", () => {
  it("shows only the new-password page, and the app once a password is chosen", async () => {
    const fetch = server();
    const user = await signIn();
    expect(await screen.findByRole("heading", { name: "Choose a new password" })).toBeTruthy();
    expect(screen.queryByRole("tab")).toBeNull();
    const asked = new Set(fetch.mock.calls.map(([url]) => url));
    expect([...asked].sort()).toEqual(["/auth/login", "/auth/me"]); // nothing of the app was requested

    const save = screen.getByRole("button", { name: "Save and continue" }) as HTMLButtonElement;
    await user.type(screen.getByLabelText("Temporary password"), TEMPORARY);
    await user.type(screen.getByLabelText("New password"), TEMPORARY);
    expect(screen.getByText("Must be different from the temporary one.")).toBeTruthy();
    expect(save.disabled).toBe(true);
    await user.clear(screen.getByLabelText("New password"));
    await user.type(screen.getByLabelText("New password"), CHOSEN);
    await user.type(screen.getByLabelText("New password again"), CHOSEN);
    await user.click(save);
    expect(await screen.findByRole("tab", { name: "Chat" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Choose a new password" })).toBeNull();
  });

  it("can sign out instead", async () => {
    server();
    const user = await signIn();
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("says when it has expired", async () => {
    server({ expired: true });
    await signIn();
    expect((await screen.findByRole("alert")).textContent).toContain(EXPIRED);
  });
});
