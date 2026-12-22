import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UserRecord } from "../../api/types";
import { generatePassword, UsersPage } from "./UsersPage";

const LEAD: UserRecord = { id: 1, username: "lead", display_name: "Team Lead", role: "admin", active: true,
  created_at: "2026-12-22T09:00:00Z", last_login_at: "2026-12-22T10:00:00Z" };
const ASHA: UserRecord = { id: 2, username: "asha", display_name: "Asha Rao", role: "user", active: true,
  created_at: "2026-12-22T09:00:00Z", last_login_at: null };

type Handler = (init: RequestInit | undefined) => Response;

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
      return handlers[Math.min(call, handlers.length) - 1](init);
    }),
  );
  const sent = (key: string) => calls.filter((c) => c.key === key).map((c) => JSON.parse(String(c.init?.body)));
  return { calls, sent };
}

const json = (body: unknown, status = 200): Handler => () => Response.json(body, { status });
const noContent: Handler = () => new Response(null, { status: 204 });

function rowOf(username: string) {
  const row = screen.getAllByRole("row").find((r) => within(r).queryByText(username));
  if (!row) throw new Error(`no row for ${username}`);
  return row;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("UsersPage", () => {
  it("lists users with role, status and last sign-in; the administrator's own row is protected", async () => {
    server({ "GET /users": json({ users: [ASHA, LEAD] }) });
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    const asha = rowOf("asha");
    expect(within(asha).getByText("Never")).toBeTruthy();
    expect((within(asha).getByRole("combobox", { name: "Role of asha" }) as HTMLSelectElement).value).toBe("user");
    expect(within(asha).getByRole("button", { name: "Disable asha" })).toBeTruthy();

    const lead = rowOf("lead");
    expect(within(lead).getByText("(you)", { exact: false })).toBeTruthy();
    expect((within(lead).getByRole("combobox", { name: "Role of lead" }) as HTMLSelectElement).disabled).toBe(true);
    expect(within(lead).queryByRole("button", { name: "Disable lead" })).toBeNull();
  });

  it("adds a user, checking the form in the browser first", async () => {
    const api = server({
      "GET /users": [json({ users: [LEAD] }), json({ users: [ASHA, LEAD] })],
      "POST /users": json(ASHA, 201),
    });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Team Lead");

    await user.click(screen.getByRole("button", { name: "Add user" }));
    expect(screen.getByText(/3 to 64 characters/)).toBeTruthy();
    expect(screen.getByText("At least 12 characters.")).toBeTruthy();
    expect(api.sent("POST /users")).toEqual([]);

    await user.type(screen.getByLabelText("Username"), " Asha ");
    await user.type(screen.getByLabelText("Name"), "Asha Rao");
    await user.type(screen.getByLabelText("First password"), "asha's first password");
    await user.click(screen.getByRole("button", { name: "Add user" }));
    expect(await screen.findByText("Added Asha Rao (asha).")).toBeTruthy();
    expect(api.sent("POST /users")).toEqual([
      { username: "asha", display_name: "Asha Rao", role: "user", password: "asha's first password" }]);
    expect((screen.getByLabelText("First password") as HTMLInputElement).value).toBe(""); // not kept on screen
    await screen.findByText("Asha Rao");
  });

  it("generates a first password and shows it to hand over", async () => {
    server({ "GET /users": json({ users: [LEAD] }) });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Team Lead");
    const field = screen.getByLabelText("First password") as HTMLInputElement;
    expect(field.type).toBe("password");
    await user.click(screen.getAllByRole("button", { name: "Generate" })[0]);
    expect(field.value).toHaveLength(18);
    expect(field.type).toBe("text");
  });

  it("shows the server's reason when a user can't be added", async () => {
    server({
      "GET /users": json({ users: [LEAD] }),
      "POST /users": json({ detail: "A user named 'lead' already exists." }, 409),
    });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Team Lead");
    await user.type(screen.getByLabelText("Username"), "lead");
    await user.type(screen.getByLabelText("Name"), "Another Lead");
    await user.type(screen.getByLabelText("First password"), "a long first password");
    await user.click(screen.getByRole("button", { name: "Add user" }));
    expect((await screen.findByRole("alert")).textContent).toContain("already exists");
  });

  it("changes a role and disables a user", async () => {
    const api = server({
      "GET /users": json({ users: [ASHA, LEAD] }),
      "PATCH /users/2": [json({ ...ASHA, role: "admin" }), json({ ...ASHA, role: "admin", active: false })],
    });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    await user.selectOptions(within(rowOf("asha")).getByRole("combobox", { name: "Role of asha" }), "admin");
    expect(await screen.findByText("Asha Rao is now an administrator.")).toBeTruthy();
    await user.click(within(rowOf("asha")).getByRole("button", { name: "Disable asha" }));
    expect(await screen.findByText(/Disabled Asha Rao: they are signed out/)).toBeTruthy();
    expect(within(rowOf("asha")).getByText("Disabled")).toBeTruthy();
    expect(within(rowOf("asha")).getByRole("button", { name: "Enable asha" })).toBeTruthy();
    expect(api.sent("PATCH /users/2")).toEqual([{ role: "admin" }, { active: false }]);
  });

  it("shows a refused change (e.g. the last administrator)", async () => {
    server({
      "GET /users": json({ users: [ASHA, LEAD] }),
      "PATCH /users/2": json({ detail: "At least one active administrator must remain." }, 409),
    });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    await user.click(within(rowOf("asha")).getByRole("button", { name: "Disable asha" }));
    expect((await screen.findByRole("alert")).textContent).toContain("At least one active administrator must remain.");
    expect(within(rowOf("asha")).getByText("Active")).toBeTruthy();
  });

  it("sets a new password for a user", async () => {
    const api = server({ "GET /users": json({ users: [ASHA, LEAD] }), "PUT /users/2/password": noContent });
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    await user.click(screen.getByRole("button", { name: "Set a new password for asha" }));
    const field = screen.getByRole("textbox", { name: "New password for asha" });
    await user.type(field, "short");
    expect((screen.getByRole("button", { name: "Set password" }) as HTMLButtonElement).disabled).toBe(true);
    await user.clear(field);
    await user.type(field, "asha's new password");
    await user.click(screen.getByRole("button", { name: "Set password" }));
    expect(await screen.findByText("Set a new password for Asha Rao.")).toBeTruthy();
    expect(api.sent("PUT /users/2/password")).toEqual([{ password: "asha's new password" }]);
  });

  it("says when the list can't be loaded", async () => {
    server({ "GET /users": json({ detail: "Only an administrator can do this." }, 403) });
    render(<UsersPage active currentUsername="lead" />);
    expect((await screen.findByRole("alert")).textContent).toContain("Only an administrator can do this.");
  });

  it("loads the list only while its tab is open", async () => {
    const api = server({ "GET /users": json({ users: [LEAD] }) });
    const { rerender } = render(<UsersPage active={false} currentUsername="lead" />);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(api.calls).toHaveLength(0);
    rerender(<UsersPage active currentUsername="lead" />);
    await waitFor(() => expect(api.calls).toHaveLength(1));
  });
});

describe("generatePassword", () => {
  it("makes 18 characters from an unambiguous alphabet, different each time", () => {
    const passwords = new Set(Array.from({ length: 20 }, generatePassword));
    expect(passwords.size).toBe(20);
    for (const password of passwords) expect(password).toMatch(/^[a-km-np-zA-HJ-NP-Z2-9]{18}$/);
  });
});
