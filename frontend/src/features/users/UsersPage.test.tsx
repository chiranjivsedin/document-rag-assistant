import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UserRecord } from "../../api/types";
import { UsersPage } from "./UsersPage";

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
const IN_THREE_DAYS = new Date(Date.now() + 3 * 24 * 3600_000).toISOString();
const PASSWORD = "Kp7m-Tq4x-Wn9c";
const issued = (user: UserRecord, password = PASSWORD) =>
  ({ user: { ...user, temporary_password_expires_at: IN_THREE_DAYS }, temporary_password: password });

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

  it("adds a user and shows their temporary password once, until Done", async () => {
    const api = server({
      "GET /users": [json({ users: [LEAD] }), json({ users: [issued(ASHA).user, LEAD] })],
      "POST /users": json(issued(ASHA), 201),
    });
    const user = userEvent.setup(); // also gives the page a clipboard to write to
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Team Lead");

    await user.click(screen.getByRole("button", { name: "Add user" }));
    expect(screen.getByText(/3 to 64 characters/)).toBeTruthy();
    expect(api.sent("POST /users")).toEqual([]);

    await user.type(screen.getByLabelText("Username"), " Asha ");
    await user.type(screen.getByLabelText("Name"), "Asha Rao");
    await user.click(screen.getByRole("button", { name: "Add user" }));
    const dialog = await screen.findByRole("dialog", { name: "Asha Rao has been added" });
    expect(api.sent("POST /users")).toEqual([{ username: "asha", display_name: "Asha Rao", role: "user" }]);
    expect((within(dialog).getByLabelText("Temporary password") as HTMLInputElement).value).toBe(PASSWORD);
    expect(dialog.textContent).toContain("It won't be shown again.");

    await user.click(within(dialog).getByRole("button", { name: "Copy password" }));
    expect(await within(dialog).findByRole("button", { name: "Copied" })).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe(PASSWORD);

    await user.keyboard("{Escape}");
    await user.click(dialog.parentElement as HTMLElement); // outside it
    expect(screen.getByRole("dialog")).toBeTruthy(); // neither closes it
    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.innerHTML).not.toContain(PASSWORD);
    expect(within(rowOf("asha")).getByText(/^Temporary password until /)).toBeTruthy();
  });

  it("selects the password when the browser refuses to copy", async () => {
    server({ "GET /users": json({ users: [ASHA, LEAD] }), "POST /users/2/temporary-password": json(issued(ASHA)) });
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("not allowed"));
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    await user.click(screen.getByRole("button", { name: "Reset the password of asha" }));
    await user.click(screen.getByRole("button", { name: "Reset password" }));
    await user.click(await screen.findByRole("button", { name: "Copy password" }));
    expect(await screen.findByText(/press Ctrl\+C/)).toBeTruthy();
    const field = screen.getByLabelText("Temporary password") as HTMLInputElement;
    expect(field.value.slice(field.selectionStart ?? 0, field.selectionEnd ?? 0)).toBe(PASSWORD);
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

  it("resets a password only after confirming, never the administrator's own", async () => {
    const api = server({
      "GET /users": json({ users: [ASHA, LEAD] }),
      "POST /users/2/temporary-password": [json(issued(ASHA)), json(issued(ASHA, "Zz9y-Xx8w-Vv7u"))],
    });
    const resets = () => api.calls.filter((c) => c.key.endsWith("/temporary-password")).length;
    const user = userEvent.setup();
    render(<UsersPage active currentUsername="lead" />);
    await screen.findByText("Asha Rao");
    expect(screen.queryByRole("button", { name: "Reset the password of lead" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Reset the password of asha" }));
    expect(screen.getByText(/current password stops working/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(resets()).toBe(0);

    for (const password of [PASSWORD, "Zz9y-Xx8w-Vv7u"]) {
      await user.click(screen.getByRole("button", { name: "Reset the password of asha" }));
      await user.click(screen.getByRole("button", { name: "Reset password" }));
      const dialog = await screen.findByRole("dialog", { name: "New temporary password for Asha Rao" });
      expect((within(dialog).getByLabelText("Temporary password") as HTMLInputElement).value).toBe(password);
      await user.click(within(dialog).getByRole("button", { name: "Done" }));
    }
    expect(resets()).toBe(2);
  });

  it("marks a temporary password that has expired", async () => {
    server({ "GET /users": json({ users: [{ ...ASHA, temporary_password_expires_at: "2026-01-01T00:00:00Z" }, LEAD] }) });
    render(<UsersPage active currentUsername="lead" />);
    expect(await screen.findByText("Temporary password expired: reset it")).toBeTruthy();
    expect(within(rowOf("lead")).queryByText(/Temporary password/)).toBeNull();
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
