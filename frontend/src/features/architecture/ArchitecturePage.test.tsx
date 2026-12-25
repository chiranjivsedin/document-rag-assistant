import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Architecture, ArchitectureComponent } from "../../api/types";
import { ArchitecturePage } from "./ArchitecturePage";

function component(id: string, name: string, connections: ArchitectureComponent["connections"] = []) {
  return {
    id, name, tagline: `${name} tagline`, status: "built", what: `${name} what`, why: `${name} why`,
    how: [`${name} how`], receives: `${name} receives`, produces: `${name} produces`, connections,
    files: [`src/${id}.py`],
  } satisfies ArchitectureComponent;
}

const CONTENT: Architecture = {
  sections: ["overview", "ingestion", "database"].map((id) => ({
    id, name: id[0].toUpperCase() + id.slice(1),
  })),
  overview: {
    summary: ["It answers questions."],
    layers: [
      { name: "Server", components: [
        component("answering", "Answering", [{ to: "language-model", how: "Sends the question." }]),
        component("indexing", "Indexing", [{ to: "database", how: "Stores passages." }]),
      ] },
      { name: "Storage", components: [component("database", "Database"), component("language-model", "Model")] },
    ],
    outside: ["Questions go to Claude."],
    features: [
      { name: "Citations", status: "built", note: "Every answer." },
      { name: "Audit log", status: "planned", note: "No record yet." },
    ],
  },
  flows: [{
    id: "ingestion", name: "Ingestion", intro: "How a file becomes searchable.",
    steps: ["Read", "Cut", "Store"].map((name) => ({ ...component(name, name), example: `${name} example` })),
    safeguards: [{ problem: "A file is damaged", handling: "Only that file fails." }],
    folders: { title: "Folders", intro: "Labels come from folders.", lines: ["Uploading: you choose."],
      tree: [{ depth: 0, name: "docs/", note: "" }, { depth: 1, name: "24.4/", note: "Version" }] },
    grids: [{ title: "Roles", columns: ["Action", "User"], rows: [["Ask", "Yes"], ["Delete", "No"]] }],
    features: [{ name: "Lockout", status: "planned", note: "Not yet." }],
  }],
  database: {
    intro: "Two tables.",
    groups: [{ name: "People", tables: ["users", "sessions"].map((name) => ({
      name, tagline: `${name} tagline`, what: `${name} what`, why: `${name} why`,
      columns: [{ name: "id", note: `${name} id` }],
      links: name === "sessions" ? [{ to: "users", kind: "foreign_key", how: "One user each." }] : [],
      written_by: "Sign-in.", read_by: "Every request.", files: [`src/${name}.py`],
    })) }],
    notes: [{ title: "What is not here", lines: ["Chats."] }],
  },
};

const detail = () => within(screen.getByRole("region", { name: "Explanation" }));
const box = (name: string) => within(document.querySelector<HTMLElement>(".arch-diagram")!)
  .getByRole("button", { name: new RegExp(`^${name}`) });

describe("ArchitecturePage", () => {
  it("asks for its text only once it is opened", async () => {
    const fetch = vi.fn(async (_url: string) => Response.json(CONTENT));
    vi.stubGlobal("fetch", fetch);
    const { rerender } = render(<ArchitecturePage active={false} />);
    expect(fetch).not.toHaveBeenCalled();
    rerender(<ArchitecturePage active />);
    expect(await screen.findByText("It answers questions.")).toBeTruthy();
    rerender(<ArchitecturePage active={false} />);
    rerender(<ArchitecturePage active />);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe("/architecture");
  });

  it("explains the selected component and marks what it works with", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(CONTENT)));
    render(<ArchitecturePage active answeringModel="claude-x" />);
    await screen.findByText("It answers questions.");
    expect(detail().getByRole("heading", { level: 3 }).textContent).toBe("Answering"); // the first, to start with
    expect(box("Model").textContent).toContain("Now: claude-x");
    expect(box("Model").className).toContain("arch-node-linked");
    expect(box("Database").className).not.toContain("arch-node-linked");
    expect(document.querySelectorAll(".arch-links path")).toHaveLength(2);
    expect(document.querySelectorAll(".arch-link-on")).toHaveLength(1);

    await userEvent.click(box("Database"));
    expect(box("Database").getAttribute("aria-pressed")).toBe("true");
    for (const part of ["what", "why", "how", "receives", "produces"]) {
      expect(detail().getByText(`Database ${part}`)).toBeTruthy();
    }
    expect(detail().getByText("src/database.py")).toBeTruthy();

    // It is used by Indexing: the connection is shown from this side too, and leads there.
    await userEvent.click(detail().getByRole("button", { name: "Indexing" }));
    expect(detail().getByRole("heading", { level: 3 }).textContent).toBe("Indexing");
  });

  it("separates what is built from what is planned", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(CONTENT)));
    render(<ArchitecturePage active />);
    const planned = (await screen.findByText("Planned")).parentElement!;
    expect(within(planned).getByText("Audit log")).toBeTruthy();
    expect(within(planned).queryByText("Citations")).toBeNull();
  });

  it("goes through a process step by step", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(CONTENT)));
    render(<ArchitecturePage active />);
    const menu = within(await screen.findByRole("navigation", { name: "Architecture sections" }));
    expect(menu.getByRole("button", { name: "Overview" }).getAttribute("aria-current")).toBe("true");
    await userEvent.click(menu.getByRole("button", { name: "Ingestion" }));
    expect(screen.queryByText("It answers questions.")).toBeNull();
    expect(screen.getByText("Only that file fails.")).toBeTruthy();

    const button = (name: string) => detail().getByRole<HTMLButtonElement>("button", { name });
    expect(detail().getByText("Read example")).toBeTruthy();
    expect(button("Previous").disabled).toBe(true);
    await userEvent.click(button("Next"));
    expect(detail().getByText("Cut example")).toBeTruthy();
    expect(box("2").getAttribute("aria-pressed")).toBe("true");
    await userEvent.click(box("3"));
    expect(detail().getByText("Store example")).toBeTruthy();
    expect(button("Next").disabled).toBe(true);
  });

  async function open(section: string) {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(CONTENT)));
    render(<ArchitecturePage active />);
    await userEvent.click(await screen.findByRole("button", { name: section }));
  }

  it("shows a process's table and what is still missing", async () => {
    await open("Ingestion");
    const row = within(screen.getByRole("table", { name: "Roles" })).getByRole("row", { name: "Delete No" });
    expect(within(row).getByRole("rowheader").textContent).toBe("Delete");
    expect(screen.getByRole("heading", { name: "Still missing" })).toBeTruthy();
  });

  it("shows how documents are organised", async () => {
    await open("Ingestion");
    const tree = within(screen.getByRole("list", { name: "Example folders" }));
    expect(tree.getAllByRole("listitem").map((item) => item.textContent)).toEqual(["docs/", "24.4/Version"]);
    expect(screen.getByText("Uploading: you choose.")).toBeTruthy();
  });

  it("explains a table and follows its links from both sides", async () => {
    await open("Database");
    expect(document.querySelector(".arch-join-foreign_key")?.textContent).toBe("Foreign key");
    expect(detail().getByRole("heading", { level: 3 }).textContent).toBe("users");
    expect(detail().getByText("users id")).toBeTruthy();
    await userEvent.click(detail().getByRole("button", { name: "sessions" }));
    expect(box("sessions").getAttribute("aria-pressed")).toBe("true");
    expect(detail().getByText(/One user each/)).toBeTruthy();
    expect(detail().getByRole("button", { name: "users" })).toBeTruthy();
    expect(screen.getByText("Chats.")).toBeTruthy();
  });

  it("shows a failure and tries again", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(Response.json({ detail: "Only an administrator can do this." }, { status: 403 }))
      .mockResolvedValueOnce(Response.json(CONTENT)));
    render(<ArchitecturePage active />);
    expect(await screen.findByText(/Only an administrator can do this/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("It answers questions.")).toBeTruthy();
  });
});
