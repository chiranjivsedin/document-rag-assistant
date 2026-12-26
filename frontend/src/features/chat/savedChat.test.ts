import { afterEach, describe, expect, it, vi } from "vitest";

import type { Turn } from "./ChatTurn";
import { clearChat, loadChat, saveChat } from "./savedChat";

const KEY = "rag-assistant-chat";

const turn = (id: number, answer = `Answer ${id} [1].`): Turn => ({
  id,
  request: { question: `Q${id}?`, version: "24.4" },
  startedAt: 1,
  status: "answered",
  response: {
    answer,
    no_answer: false,
    model: "m",
    elapsed_ms: 5,
    sources: [{
      number: 1, source: "p/24.4/guide/a.pdf", product: "p", version: "24.4", doc_type: "guide", page: 2,
      distance: 0.1, excerpt: "The passage.",
    }],
    product_scope: { products: [{ code: "p", label: "P" }], chosen_by: "question", overruled: [], unrecognised: [] },
  },
});
const chat = (turns: Turn[]) => ({ turns, filters: { version: ["24.4"] }, k: null });

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the chat saved in the browser tab", () => {
  it("comes back whole: answers with their sources and scope, filters and settings", () => {
    const saved = { turns: [turn(1), turn(2)], filters: { version: ["24.4"], module: ["a", "b"] }, k: "5" };
    saveChat("asha", saved);
    expect(loadChat("asha")).toEqual(saved);
  });

  it("is never given to another user, and is removed when one signs in", () => {
    saveChat("asha", chat([turn(1)]));
    expect(loadChat("ravi")).toBeNull();
    expect(sessionStorage.getItem(KEY)).toBeNull();
  });

  it("marks a question that was still waiting as interrupted", () => {
    const { id, request, startedAt } = turn(1);
    saveChat("asha", chat([{ id, request, startedAt, status: "waiting" }]));
    expect(loadChat("asha")?.turns[0].status).toBe("interrupted");
  });

  it("saves nothing for an empty chat, and clearing removes a saved one", () => {
    saveChat("asha", chat([turn(1)]));
    saveChat("asha", chat([]));
    expect(sessionStorage.getItem(KEY)).toBeNull();
    saveChat("asha", chat([turn(1)]));
    clearChat();
    expect(loadChat("asha")).toBeNull();
  });

  it.each([
    ["not JSON", "{oops"],
    ["null", "null"],
    ["another format", JSON.stringify({ format: 0, username: "asha", ...chat([turn(1)]) })],
    ["an answer without sources", JSON.stringify({ format: 1, username: "asha", ...chat([
      { ...turn(1), response: { answer: "x" } } as unknown as Turn]) })],
    ["no filters", JSON.stringify({ format: 1, username: "asha", turns: [turn(1)], k: null })],
  ])("drops a chat that can't be used: %s", (_name, text) => {
    sessionStorage.setItem(KEY, text);
    expect(loadChat("asha")).toBeNull();
    expect(sessionStorage.getItem(KEY)).toBeNull();
  });

  it("leaves out the oldest questions when the storage is full", () => {
    saveChat("asha", chat([turn(1, "x".repeat(3_000_000)), turn(2, "y".repeat(3_000_000)), turn(3)]));
    expect(loadChat("asha")?.turns.map(({ id }) => id)).toEqual([2, 3]);
  });

  it("keeps no older copy when not even the last question fits", () => {
    saveChat("asha", chat([turn(1)]));
    saveChat("asha", chat([turn(1), turn(2, "x".repeat(6_000_000))]));
    expect(loadChat("asha")).toBeNull();
  });

  it("does without when the browser blocks storage", () => {
    const blocked = () => {
      throw new DOMException("Blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked);
    expect(() => saveChat("asha", chat([turn(1)]))).not.toThrow();
    expect(loadChat("asha")).toBeNull();
  });
});
