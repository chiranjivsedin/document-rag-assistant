import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../../App";

const ME = { username: "lead", display_name: "Team Lead", role: "admin" };
const OK = { status: "ok", llm_model: "gemma3:4b", embedding_model: "nomic-embed-text", problems: [] };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    Response.json(url === "/auth/me" ? ME : url === "/health" ? OK : url === "/tags" ? { categories: [] } : {})));
});

afterEach(() => {
  delete document.documentElement.dataset.theme;
  localStorage.clear();
});

async function openMenu() {
  const user = userEvent.setup();
  render(<App />);
  const button = await screen.findByRole("button", { name: "Account: Team Lead" });
  await user.click(button);
  return { user, button, panel: screen.getByRole("group", { name: "Account" }) };
}

const panelShown = () => screen.queryByRole("group", { name: "Account" }) !== null;

describe("Account menu", () => {
  it("is in the top bar, closed at first, and holds everything about the account", async () => {
    render(<App />);
    const button = await screen.findByRole("button", { name: "Account: Team Lead" });
    expect(screen.getByRole("banner").contains(button)).toBe(true);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(panelShown()).toBe(false);

    await userEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const panel = screen.getByRole("group", { name: "Account" });
    for (const text of ["Team Lead", "Signed in as lead"]) expect(within(panel).getByText(text)).toBeTruthy();
    expect(within(panel).getByRole("radiogroup", { name: "Theme" })).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Change password" })).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Sign out" })).toBeTruthy();
  });

  it("leaves no account or theme controls in the sidebar", async () => {
    render(<App />);
    const sidebar = await screen.findByRole("complementary", { name: "Main menu" });
    expect(within(sidebar).queryByText("Team Lead")).toBeNull();
    expect(within(sidebar).queryByRole("radiogroup")).toBeNull();
    expect(within(sidebar).queryByRole("button", { name: /Sign out|Change password/ })).toBeNull();
  });

  it("closes with Escape and returns focus to its button", async () => {
    const { user, button } = await openMenu();
    await user.tab();
    await user.keyboard("{Escape}");
    expect(panelShown()).toBe(false);
    expect(document.activeElement).toBe(button);
  });

  it("closes on a click outside or a second click, but not on a click inside", async () => {
    const { user, button, panel } = await openMenu();
    await user.click(within(panel).getByText("Signed in as lead"));
    expect(panelShown()).toBe(true);
    await user.click(screen.getByRole("heading", { level: 1 }));
    expect(panelShown()).toBe(false);
    await user.click(button);
    await user.click(button);
    expect(panelShown()).toBe(false);
  });

  it("closes when Tab leaves it", async () => {
    const { user, panel } = await openMenu();
    within(panel).getByRole("button", { name: "Sign out" }).focus();
    await user.tab();
    expect(panelShown()).toBe(false);
  });

  it("stays open while choosing a theme", async () => {
    const { user, panel } = await openMenu();
    await user.click(within(panel).getByRole("radio", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(panelShown()).toBe(true);
  });

  it("closes for the password dialog, and focus comes back to its button afterwards", async () => {
    const { user, button } = await openMenu();
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(panelShown()).toBe(false);
    expect(screen.getByRole("dialog", { name: "Change your password" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(button);
  });
});
