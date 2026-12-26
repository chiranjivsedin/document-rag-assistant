import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ChangePasswordDialog } from "./ChangePasswordDialog";

const CURRENT = "my current password";
const NEXT = "my brand new password";

function reply(status: number, body?: unknown) {
  const fetch = vi.fn(async () => (body === undefined ? new Response(null, { status }) : Response.json(body, { status })));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function fill(user: ReturnType<typeof userEvent.setup>, current: string, next: string, again = next) {
  await user.type(screen.getByLabelText("Current password"), current);
  await user.type(screen.getByLabelText("New password"), next);
  await user.type(screen.getByLabelText("New password again"), again);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ChangePasswordDialog", () => {
  it("changes the password and says other sessions ended", async () => {
    const fetch = reply(204);
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha" onClose={onClose} />);
    expect(document.activeElement).toBe(screen.getByLabelText("Current password"));
    await fill(user, CURRENT, NEXT);
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText(/Password changed\. You are signed out everywhere else\./)).toBeTruthy();
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, JSON.parse(String(init.body))]).toEqual(
      ["/auth/password", "PUT", { current_password: CURRENT, new_password: NEXT }]);
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalled();
  });

  it.each([
    ["short", "short", "At least 12 characters."],
    [NEXT, "something else entirely", "The two new passwords don't match."],
    [CURRENT, CURRENT, "Must be different from the current one."],
    ["ASHA", "ASHA", "At least 12 characters."],
  ])("checks the new password in the browser first (%s)", async (next, again, message) => {
    const fetch = reply(204);
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha" onClose={() => {}} />);
    await fill(user, CURRENT, next, again);
    expect(screen.getByText(message)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Change password" }) as HTMLButtonElement).disabled).toBe(true);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("refuses the username as the password", async () => {
    reply(204);
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha.rao.long" onClose={() => {}} />);
    await fill(user, CURRENT, "Asha.Rao.Long");
    expect(screen.getByText("Can't be your username.")).toBeTruthy();
  });

  it("says when the current password is wrong, and clears it", async () => {
    reply(400, { detail: "Your current password is wrong." });
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha" onClose={() => {}} />);
    await fill(user, "not my password", NEXT);
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Your current password is wrong.");
    expect((screen.getByLabelText("Current password") as HTMLInputElement).value).toBe("");
  });

  it("says how long to wait after too many wrong current passwords", async () => {
    reply(429, { detail: "Too many wrong passwords. Try again in 15 minutes." });
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha" onClose={() => {}} />);
    await fill(user, "not my password", NEXT);
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Not changed. Too many wrong passwords. Try again in 15 minutes.",
    );
  });

  it("closes with Cancel or Escape", async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<ChangePasswordDialog username="asha" onClose={onClose} />);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
