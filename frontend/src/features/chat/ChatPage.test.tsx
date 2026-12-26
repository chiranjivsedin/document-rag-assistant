import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ReactNode } from "react";

import type { ChatResponse, ProductScope, TagCategory } from "../../api/types";
import { TagsContext, type TagsState } from "../tags/useTags";
import { ChatPage, recentTurns } from "./ChatPage";

// Fixed master lists, provided as the app's TagsProvider would (no GET /tags in these tests).
const TAGS: TagCategory[] = [
  { key: "product", label: "Product", builtin: true, multiple: false, values: [
    { id: 1, code: "acme-dms", label: "Acme DMS", active: true },
    { id: 2, code: "content-management", label: "Content Management", active: true },
  ] },
  { key: "version", label: "Version", builtin: true, multiple: false, values: [
    { id: 10, code: "1.0", label: "1.0", active: true },
    { id: 11, code: "9.9", label: "9.9", active: true },
    { id: 12, code: "16.2", label: "16.2", active: true },
    { id: 13, code: "0.9", label: "0.9", active: false },
  ] },
  { key: "doc_type", label: "Document type", builtin: true, multiple: false, values: [
    { id: 20, code: "release-notes", label: "Release notes", active: true },
  ] },
  { key: "module", label: "Module", builtin: false, multiple: false, values: [
    { id: 30, code: "workflow", label: "Workflow", active: true },
    { id: 31, code: "search", label: "Search", active: false },
  ] },
];
const LISTS: TagsState = { categories: TAGS, loading: false, error: null, refresh: () => {} };

function wrapper({ children }: { children: ReactNode }) {
  return <TagsContext.Provider value={LISTS}>{children}</TagsContext.Provider>;
}

const NO_ANSWER = "I don't know based on the available documents.";

const ANSWERED: ChatResponse = {
  answer: "Classic Desktop is deprecated [1]. Use Acme Web instead [1][2]. See also [7].",
  no_answer: false,
  sources: [
    {
      number: 1,
      source: "acme-dms/1.0/deprecated-features/deprecated-features.md",
      product: "acme-dms",
      version: "1.0",
      doc_type: "deprecated-features",
      page: null,
      distance: 0.2134,
      excerpt: "Classic Desktop client: deprecated in 1.0.",
    },
    {
      number: 2,
      source: "acme-dms/1.0/release-notes/notes.pdf",
      product: "acme-dms",
      version: "1.0",
      doc_type: "release-notes",
      page: 3,
      distance: 0.4,
      excerpt: "Acme Web replaces the desktop client.",
    },
    {
      number: 3,
      source: "acme-dms/1.0/release-notes/other.md",
      product: "acme-dms",
      version: "1.0",
      doc_type: "release-notes",
      page: null,
      distance: 0.55,
      excerpt: "Unrelated passage.",
    },
  ],
  model: "gemma3:4b",
  elapsed_ms: 18_400,
};

/** fetch stand-in answering POST /chat with `body` and recording each request body. */
function answer(body: unknown, status = 200) {
  const requests: unknown[] = [];
  const fetch = vi.fn(async (_url: string, init: RequestInit) => {
    requests.push(JSON.parse(init.body as string));
    return Response.json(body, { status });
  });
  vi.stubGlobal("fetch", fetch);
  return { fetch, requests };
}

/** fetch stand-in that never answers until the request is aborted. */
function neverAnswer() {
  const signals: AbortSignal[] = [];
  const fetch = vi.fn(
    (_url: string, init: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        signals.push(init.signal!);
        init.signal!.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      }),
  );
  vi.stubGlobal("fetch", fetch);
  return { fetch, signals };
}

/** Choose `value` in the filter chip of `category` (its menu closes again for a single-value category). */
async function pick(user: ReturnType<typeof userEvent.setup>, category: string, value: string) {
  await user.click(screen.getByRole("button", { name: new RegExp(`^${category}: `) }));
  await user.click(within(screen.getByRole("listbox", { name: category })).getByRole("option", { name: value }));
}

async function ask(question: string, options: { product?: string; version?: string; k?: string } = {}) {
  const user = userEvent.setup();
  if (options.product) await pick(user, "Product", options.product);
  if (options.version) await pick(user, "Version", options.version);
  if (options.k !== undefined) {
    await user.click(screen.getByRole("button", { name: "Answer settings" }));
    await user.clear(screen.getByLabelText("Top-k"));
    await user.type(screen.getByLabelText("Top-k"), options.k);
  }
  await user.type(screen.getByLabelText("Question"), question);
  await user.click(screen.getByRole("button", { name: "Ask" }));
  return user;
}

/** The chips under the question showing its filters and top-k. */
function scopeChips() {
  return within(screen.getByRole("list", { name: "Search scope" }))
    .getAllByRole("listitem")
    .map((chip) => chip.textContent);
}

/** The source cards in the strip (not the tag chips in the passage preview). */
function sourceCards() {
  return within(screen.getByRole("region", { name: "Sources" }))
    .getAllByRole("listitem")
    .filter((item) => !item.closest('[aria-label="Details"]'));
}

/** The detail tags of the passage preview currently shown. */
function previewTags() {
  return within(screen.getByRole("list", { name: "Details" }))
    .getAllByRole("listitem")
    .map((tag) => tag.textContent);
}

describe("ChatPage: asking", () => {
  it("sends the question with the chosen filters and k, and shows the answer with model and time", async () => {
    const { fetch, requests } = answer(ANSWERED);
    render(<ChatPage defaultPassages={3} />, { wrapper });
    await ask("  What is deprecated?  ", { product: "Acme DMS", version: "1.0", k: "3" });

    expect(await screen.findByText(/See also/)).toBeTruthy();
    expect(fetch).toHaveBeenCalledWith("/chat", expect.objectContaining({ method: "POST" }));
    expect(requests).toEqual([{ question: "What is deprecated?", k: 3, product: "acme-dms", version: "1.0" }]);
    expect(screen.getByText("Answered by gemma3:4b in 18.4 s")).toBeTruthy();
    expect(scopeChips()).toEqual(["product Acme DMS", "version 1.0", "top 3"]); // labels from the lists
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe(""); // ready for the next question
  }); // types a question and picks three filters: ~3.5 s alone, more when every test file runs at once (testTimeout)

  it("leaves out filters left at Any", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage defaultPassages={3} />, { wrapper });
    await ask("Q?");
    await screen.findByText(/See also/);
    expect(requests).toEqual([{ question: "Q?" }]);
    expect(scopeChips()).toEqual(["all documents", "top 3"]);
  });

  it("shows the server's number of passages and sends another only when it is typed", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage defaultPassages={8} />, { wrapper });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Answer settings" }));
    expect((screen.getByLabelText("Top-k") as HTMLInputElement).value).toBe("8");
    await user.keyboard("{Escape}");
    await ask("Q?");
    await screen.findByText(/See also/);
    expect(scopeChips()).toEqual(["all documents", "top 8"]);
    cleanup();

    render(<ChatPage defaultPassages={8} />, { wrapper });
    await ask("Q?", { k: "5" });
    await screen.findByText(/See also/);
    expect(scopeChips()).toEqual(["all documents", "top 5"]);
    expect(requests).toEqual([{ question: "Q?" }, { question: "Q?", k: 5 }]);
  });

  it("shows the number of passages, their distances and the model to administrators only", async () => {
    answer(ANSWERED);
    const { unmount } = render(<ChatPage />, { wrapper });
    await ask("Q?");
    await userEvent.click((await screen.findAllByRole("button", { name: "Show source 1" }))[0]);
    expect(screen.getByText("distance 0.213")).toBeTruthy();
    unmount();

    answer(ANSWERED);
    render(<ChatPage showTechnical={false} />, { wrapper });
    await ask("Q?");
    await userEvent.click((await screen.findAllByRole("button", { name: "Show source 1" }))[0]);
    expect(scopeChips()).toEqual(["all documents"]);
    expect(screen.queryByText(/^distance /)).toBeNull();
    expect(screen.getByText("Answered in 18.4 s")).toBeTruthy();
    expect(document.body.textContent).not.toContain("gemma3");
    expect(screen.getByText("version 1.0")).toBeTruthy(); // where the passage is from stays
  });

  it("offers example questions that fill the composer without sending", async () => {
    const { fetch } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await userEvent.click(screen.getByRole("button", { name: /Which features are deprecated/ }));
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe(
      "Which features are deprecated in Content Management 16.2?",
    );
    expect(document.activeElement).toBe(screen.getByLabelText("Question"));
    expect(fetch).not.toHaveBeenCalled();
  });

  it("makes the example questions follow the Version filter, also one already placed", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    const box = screen.getByLabelText("Question") as HTMLTextAreaElement;
    await pick(user, "Version", "16.2");
    expect(screen.getByRole("button", { name: /system requirements for version 16\.2\?/ })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Which features are deprecated in version 16\.2\?/ }));
    await pick(user, "Version", "9.9");
    expect(box.value).toBe("Which features are deprecated in version 9.9?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    expect(requests[0]).toMatchObject({ question: "Which features are deprecated in version 9.9?", version: "9.9" });
  });

  describe("example questions", () => {
    const questions = () =>
      within(screen.getByRole("list", { name: "Example questions" }))
        .getAllByRole("button")
        .map((button) => button.querySelector(".suggestion-text")?.textContent);
    const box = () => screen.getByLabelText("Question") as HTMLTextAreaElement;

    it("name the newest release on the list, and ask with the filters of the release it names", async () => {
      const { requests } = answer(ANSWERED);
      render(<ChatPage />, { wrapper });
      expect(questions()).toEqual([
        "What changed in Content Management, 9.9 to 16.2?",
        "Which features are deprecated in Content Management 16.2?",
        "What are the system requirements for Content Management 16.2?",
      ]);
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /Which features are deprecated/ }));
      await user.click(screen.getByRole("button", { name: "Ask" }));
      expect(requests[0]).toMatchObject({
        question: "Which features are deprecated in Content Management 16.2?",
        product: "content-management",
        version: "16.2",
      });
    });

    it("ask a comparison about the product it names", async () => {
      const { requests } = answer(ANSWERED);
      render(<ChatPage />, { wrapper });
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /Compare releases/ }));
      await user.click(screen.getByRole("button", { name: "Ask" }));
      expect(requests).toEqual([
        { question: "What changed in Content Management, 9.9 to 16.2?", product: "content-management" },
      ]);
    });

    it("follow the filters, and offer no comparison for another product", async () => {
      answer(ANSWERED);
      render(<ChatPage />, { wrapper });
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /Which features are deprecated/ }));
      await pick(user, "Version", "9.9");
      expect(box().value).toBe("Which features are deprecated in Content Management 9.9?");
      await pick(user, "Product", "Acme DMS");
      expect(box().value).toBe("Which features are deprecated in Acme DMS 9.9?");
      expect(questions()[0]).toBe("What is new in Acme DMS 9.9?");
    });

    it("removes a placed question when its version is cleared", async () => {
      answer(ANSWERED);
      render(<ChatPage />, { wrapper });
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /Which features are deprecated/ }));
      await user.click(screen.getByRole("button", { name: /^Version: / }));
      await user.click(screen.getByRole("button", { name: "Clear" }));
      expect(box().value).toBe("");
    });
  });

  it("leaves a question the user wrote or edited alone when the version changes", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    const box = screen.getByLabelText("Question") as HTMLTextAreaElement;
    await user.click(screen.getByRole("button", { name: /Which features are deprecated/ }));
    await user.type(box, " In detail.");
    await pick(user, "Version", "9.9");
    expect(box.value).toBe("Which features are deprecated in Content Management 16.2? In detail.");
  });

  it("keeps the Ask button disabled for a blank question", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await userEvent.type(screen.getByLabelText("Question"), "   ");
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("rejects a top-k outside 1–20 without calling the API", async () => {
    const { fetch } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await ask("Q?", { k: "25" });
    expect((await screen.findByRole("alert")).textContent).toBe("Top-k must be a whole number from 1 to 20.");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("sends with Enter, and with Ctrl+Enter", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Question"), "First?{Enter}");
    await screen.findByText(/See also/);
    await user.type(screen.getByLabelText("Question"), "Second?");
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(requests).toHaveLength(2));
    expect(requests.map((r) => (r as { question: string }).question)).toEqual(["First?", "Second?"]);
  });

  it("starts a new line with Shift+Enter instead of sending", async () => {
    const { fetch } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await userEvent.type(screen.getByLabelText("Question"), "Line one{Shift>}{Enter}{/Shift}line two");
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe("Line one\nline two");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("reports each asked question for the sidebar's history", async () => {
    answer(ANSWERED);
    const onHistoryChange = vi.fn();
    render(<ChatPage onHistoryChange={onHistoryChange} />, { wrapper });
    await ask("Q?");
    await screen.findByText(/See also/);
    expect(onHistoryChange).toHaveBeenLastCalledWith([{ id: 1, question: "Q?" }]);
  });
});

describe("ChatPage: citations and sources", () => {
  it("turns valid [n] into buttons and leaves unknown numbers as text", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await ask("Q?");
    await screen.findByText(/See also/);
    const buttons = screen.getAllByRole("button", { name: /Show source/ });
    expect(buttons.map((b) => b.textContent)).toEqual(["[1]", "[1]", "[2]"]);
    expect(screen.getByText(/See also \[7\]/)).toBeTruthy();
  });

  it("a citation selects its source and opens and focuses the passage preview", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    expect(screen.getByText("Select a source or a citation to read the passage.")).toBeTruthy();
    await user.click(screen.getAllByRole("button", { name: "Show source 2" })[0]);
    const cards = sourceCards();
    expect(cards[1].getAttribute("aria-current")).toBe("true");
    expect(cards[0].getAttribute("aria-current")).toBeNull();
    const preview = screen.getByLabelText("Source 2");
    expect(preview.textContent).toContain("Acme Web replaces the desktop client.");
    await waitFor(() => expect(document.activeElement).toBe(preview));
  });

  it("shows each source in the strip and its full details in the preview", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    const [first, second, third] = sourceCards();
    expect(first.textContent).toContain("deprecated-features.md");
    expect(first.textContent).toContain("Version 1.0");
    expect(first.textContent).toContain("cited");
    expect(second.textContent).toContain("Version 1.0, page 3");
    expect(third.textContent).toContain("retrieved, not cited");
    expect(screen.getByText("2 of 3 cited")).toBeTruthy();

    await user.click(within(first).getByRole("button"));
    expect(within(first).getByRole("button").getAttribute("aria-pressed")).toBe("true");
    const preview = screen.getByLabelText("Source 1");
    expect(preview.textContent).toContain("acme-dms/1.0/deprecated-features/deprecated-features.md");
    expect(previewTags()).toEqual(["acme-dms", "version 1.0", "deprecated-features", "distance 0.213", "cited"]);
    expect(preview.textContent).toContain("Classic Desktop client: deprecated in 1.0.");

    await user.click(within(third).getByRole("button"));
    expect(previewTags()).toContain("retrieved, not cited");
  });

  it("shows the whole passage in the preview, not a shortened start (regression)", async () => {
    // The API used to send only the first 300 characters, so previews stopped mid-sentence.
    const passage =
      "# Acme DMS 1.0 Deprecated Features\n\n" +
      "- The Classic Desktop client is deprecated in 1.0 and will be removed in 2.0. Use Acme Web instead.\n".repeat(4) +
      "- Basic authentication for the REST API is deprecated in 1.0. Use token authentication instead.";
    const sources = [{ ...ANSWERED.sources[0], excerpt: passage }];
    answer({ ...ANSWERED, answer: "Basic authentication is deprecated in 1.0 [1].", sources });
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await user.click(await screen.findByRole("button", { name: "Show source 1" }));
    const excerpt = screen.getByLabelText("Source 1").querySelector("blockquote")!;
    expect(passage.length).toBeGreaterThan(300);
    expect(excerpt.textContent).toBe(passage);
  });

  it("every citation selects exactly its own source (regression)", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    for (const citation of screen.getAllByRole("button", { name: /^Show source \d+$/ })) {
      const number = Number(citation.textContent!.replace(/\D/g, ""));
      await user.click(citation);
      const selected = sourceCards().filter((card) => card.getAttribute("aria-current") === "true");
      expect(selected).toHaveLength(1);
      expect(within(selected[0]).getByRole("button").textContent).toContain(String(number));
      expect(screen.getByLabelText(`Source ${number}`).textContent).toContain(ANSWERED.sources[number - 1].excerpt);
    }
  });

  it("makes grouped citations like [1, 2] and [1-3] clickable and maps each to its source (regression)", async () => {
    answer({ ...ANSWERED, answer: "Deprecated [1, 2]. Removed [1-3]. Unknown [2, 7]." });
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/Unknown/);
    const citations = screen.getAllByRole("button", { name: /^Show source \d+$/ });
    expect(citations.map((c) => c.getAttribute("aria-label"))).toEqual([
      "Show source 1", "Show source 2", "Show source 1", "Show source 2", "Show source 3", "Show source 2",
    ]);
    expect(screen.getByText(/Unknown/).closest("p")!.textContent).toContain("[7]"); // no source 7: stays text
    await user.click(citations[4]);
    expect(screen.getByLabelText("Source 3").textContent).toContain("Unrelated passage.");
  });

  it.each([
    ["Enter", "{Enter}"],
    ["Space", " "],
  ])("opens the source from the keyboard with %s and moves focus to the passage (regression)", async (_name, keys) => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    screen.getAllByRole("button", { name: "Show source 2" })[0].focus();
    await user.keyboard(keys);
    expect(sourceCards()[1].getAttribute("aria-current")).toBe("true");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Source 2")));
  });

  it("scrolls the Sources block into view on every activation, including another citation of the same source (regression)", async () => {
    answer(ANSWERED);
    const scrolled: Element[] = [];
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    try {
      render(<ChatPage />, { wrapper });
      const user = await ask("Q?");
      await screen.findByText(/See also/);
      const sources = screen.getByRole("region", { name: "Sources" });
      scrolled.length = 0; // ignore the scroll to the new question
      const [citation, further] = screen.getAllByRole("button", { name: "Show source 1" });
      await user.click(citation);
      await waitFor(() => expect(scrolled).toContain(sources));
      scrolled.length = 0;
      await user.click(further);
      expect(screen.getByLabelText("Source 1")).toBeTruthy();
      await waitFor(() => expect(scrolled).toContain(sources));
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it("closes the passage on a second click on its card or citation", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    const citation = screen.getAllByRole("button", { name: "Show source 2" })[0];
    const card = within(sourceCards()[1]).getByRole("button");
    for (const opener of [citation, card]) {
      await user.click(opener);
      expect(screen.getByLabelText("Source 2")).toBeTruthy();
      expect(citation.getAttribute("aria-expanded")).toBe("true");
      await user.click(opener);
      expect(screen.queryByLabelText("Source 2")).toBeNull();
      expect(citation.getAttribute("aria-expanded")).toBe("false");
      expect(card.getAttribute("aria-pressed")).toBe("false");
      expect(screen.getByText("Select a source or a citation to read the passage.")).toBeTruthy();
    }
    await user.click(citation);
    await user.click(card); // the card always closes the open one
    expect(screen.queryByLabelText("Source 2")).toBeNull();
  });

  it.each(["button", "Esc"])("closes the passage with its %s and puts focus back on what opened it", async (how) => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    const citation = screen.getAllByRole("button", { name: "Show source 1" })[1];
    await user.click(citation);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Source 1")));
    if (how === "Esc") await user.keyboard("{Escape}");
    else await user.click(screen.getByRole("button", { name: "Close passage" }));
    expect(screen.queryByLabelText("Source 1")).toBeNull();
    expect(document.activeElement).toBe(citation);
  });

  it("points each citation at the passage it opens and names the file on hover", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    await screen.findByText(/See also/);
    const citation = screen.getAllByRole("button", { name: "Show source 2" })[0];
    const target = citation.getAttribute("aria-controls")!;
    expect(document.getElementById(target)).not.toBeNull(); // the hint before anything is selected
    expect(citation.getAttribute("title")).toBe("notes.pdf");
    await user.click(citation);
    expect(document.getElementById(target)).toBe(screen.getByLabelText("Source 2"));
  });

  it("copies the answer text", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?"); // userEvent.setup() provides a stand-in clipboard
    await screen.findByText(/See also/);
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe(ANSWERED.answer);
  });

  it("shows 'I don't know' answers without sources", async () => {
    answer({ answer: NO_ANSWER, no_answer: true, sources: [], model: "gemma3:4b", elapsed_ms: 900 });
    render(<ChatPage />, { wrapper });
    await ask("Unrelated?", { version: "9.9" });
    expect(await screen.findByText("No answer found in the documents.")).toBeTruthy();
    expect(screen.queryByText(NO_ANSWER)).toBeNull(); // the title already says it
    expect(screen.getByText(/remove a filter, or check that the documents for that version are indexed/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Sources" })).toBeNull();
  });

  it("tells an ordinary user only what they can do about it", async () => {
    answer({ answer: NO_ANSWER, no_answer: true, sources: [], model: "gemma3:4b", elapsed_ms: 900 });
    render(<ChatPage showTechnical={false} />, { wrapper });
    await ask("Unrelated?");
    expect(await screen.findByText("Try different wording, or remove a filter.")).toBeTruthy();
    expect(screen.queryByText(/^Answered/)).toBeNull();
  });
});

describe("ChatPage: waiting and cancelling", () => {
  it("shows the elapsed time and a Cancel button while waiting, and blocks a second question", async () => {
    neverAnswer();
    render(<ChatPage />, { wrapper });
    await ask("Slow question?");
    const status = screen.getByRole("status");
    expect(status.textContent).toContain("Searching your documents and writing the answer");
    expect(status.textContent).toMatch(/\d+ s/);
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    // no fixed timing claims while waiting: they go stale when the setup changes
    expect(screen.queryByText(/seconds|minute|laptop|CPU/)).toBeNull();
    await userEvent.type(screen.getByLabelText("Question"), "Another?");
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("cancel stops waiting, aborts the request and allows asking again", async () => {
    const { signals, fetch } = neverAnswer();
    render(<ChatPage />, { wrapper });
    const user = await ask("Slow question?");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText(/Stopped waiting/)).toBeTruthy();
    expect(signals[0].aborted).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull(); // cancelling is not an error

    await user.click(screen.getByRole("button", { name: "Ask again" }));
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.getAllByRole("article")).toHaveLength(2); // the cancelled question, then the new attempt
  });
});

describe("ChatPage: errors", () => {
  it.each([
    [503, { detail: "Can't reach Ollama at http://127.0.0.1:11434." }, "Not answered. The service was unavailable."],
    [502, { detail: "The model service failed: out of memory" }, "The model couldn't answer. The model service failed: out of memory"],
    [500, { detail: "Internal server error." }, "Something went wrong on the server. The details are in the API server's log."],
    [
      422,
      { detail: [{ loc: ["body", "question"], msg: "String should have at most 2000 characters" }] },
      "Please check the request. question: String should have at most 2000 characters",
    ],
  ])("shows a readable message for HTTP %i", async (status, body, message) => {
    answer(body, status);
    render(<ChatPage />, { wrapper });
    await ask("Q?");
    expect((await screen.findByRole("alert")).textContent).toBe(message);
  });

  it("says the API is unreachable when the request fails, and can retry", async () => {
    const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () =>
      Promise.reject(new TypeError("Failed to fetch")),
    );
    vi.stubGlobal("fetch", fetch);
    render(<ChatPage />, { wrapper });
    const user = await ask("Q?");
    expect((await screen.findByRole("alert")).textContent).toContain("Not answered");
    fetch.mockImplementationOnce(async () => Response.json(ANSWERED));
    await user.click(screen.getByRole("button", { name: "Ask again" }));
    expect(await screen.findByText(/See also/)).toBeTruthy();
  });
});

describe("ChatPage: filters from the master lists", () => {
  function optionsOf(category: string) {
    return within(screen.getByRole("listbox", { name: category })).getAllByRole("option").map((o) => o.textContent);
  }

  it("shows Product, Version and Type as chips with menus; retired values are marked, still usable as filters", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    const filters = screen.getByRole("group", { name: "Filters" });
    expect(within(filters).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "Product: Any", "Version: Any", "Document type: Any", "More filters", "Answer settings"]);
    await user.click(screen.getByRole("button", { name: "Product: Any" }));
    expect(optionsOf("Product")).toEqual(["Acme DMS", "Content Management"]);
    await user.click(screen.getByRole("button", { name: "Version: Any" }));
    expect(optionsOf("Version")).toEqual(["1.0", "9.9", "16.2", "0.9 (retired)"]);
    expect(screen.queryAllByRole("textbox").map((box) => box.getAttribute("id"))).toEqual(["chat-question"]);
  });

  it("sends document type and extra tags chosen in the chips, and shows them by label", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    await pick(user, "Document type", "Release notes");
    await user.click(screen.getByRole("button", { name: "More filters" }));
    await user.click(screen.getByRole("menuitem", { name: "Module" }));
    expect(optionsOf("Module")).toEqual(["Workflow", "Search (retired)"]);
    await user.click(screen.getByRole("option", { name: "Workflow" }));
    expect(screen.getByRole("button", { name: "Module: Workflow" })).toBeTruthy();
    await ask("Q?", { version: "1.0", k: "5" });

    await screen.findByText(/See also/);
    expect(requests).toEqual([
      { question: "Q?", k: 5, version: "1.0", doc_type: "release-notes", tags: { module: ["workflow"] } },
    ]);
    expect(scopeChips()).toEqual(["version 1.0", "type Release notes", "module Workflow", "top 5"]);
    expect(screen.getByRole("button", { name: "Version: 1.0" })).toBeTruthy(); // filters stay for the next question
  });

  it("leaves out tags cleared again", async () => {
    const { requests } = answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "More filters" }));
    await user.click(screen.getByRole("menuitem", { name: "Module" }));
    await user.click(screen.getByRole("option", { name: "Workflow" }));
    await user.click(screen.getByRole("button", { name: "Module: Workflow" }));
    await user.click(screen.getByRole("button", { name: "Clear" }));
    await ask("Q?");
    await screen.findByText(/See also/);
    expect(requests).toEqual([{ question: "Q?" }]);
  });

  it("renders a plain one-paragraph answer unchanged", async () => {
    answer(ANSWERED);
    const { container } = render(<ChatPage />, { wrapper });
    await ask("Q?");
    await screen.findByText(/See also/);
    const text = container.querySelector("p.answer-text");
    expect(text?.textContent).toBe("Classic Desktop is deprecated [1]. Use Acme Web instead [1][2]. See also [7].");
    expect(within(text as HTMLElement).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Show source 1",
      "Show source 1",
      "Show source 2",
    ]);
    expect(container.querySelectorAll("h4, .answer ul")).toHaveLength(0);
    expect(screen.queryByText(/^Compared /)).toBeNull();
  });

  const COMPARISON: ChatResponse = {
    ...ANSWERED,
    answer:
      "## Removed\n- Classic Desktop was removed [1]\n## New and changed: Search\n- Faster search [2]\nOverall note.",
    sources: ANSWERED.sources.map((source) => ({ ...source, distance: null })),
    comparison: {
      from: "16.2",
      to: "24.4",
      versions_covered: Array.from({ length: 22 }, (_, i) => `v${i}`),
      versions_missing: [],
    },
  };

  it('shows "Compared 16.2 → 24.4 (22 releases)" in the scope line', async () => {
    answer(COMPARISON);
    const { container } = render(<ChatPage />, { wrapper });
    await ask("What changed?");
    await screen.findByText("Compared 16.2 → 24.4 (22 releases)");
    expect(screen.getByRole("heading", { level: 4, name: "Removed" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 4, name: "New and changed: Search" })).toBeTruthy();
    const items = container.querySelectorAll(".answer ul li");
    expect(items).toHaveLength(2);
    expect(within(items[0] as HTMLElement).getByRole("button", { name: "Show source 1" })).toBeTruthy();
    expect(screen.getByText("Overall note.")).toBeTruthy();
  });

  it("shows only what a comparison used: the release notes, no top-k chip", async () => {
    answer(COMPARISON);
    render(<ChatPage />, { wrapper });
    await ask("What changed?");
    await screen.findByText(/Compared 16.2/);
    expect(scopeChips()).toEqual(["release notes"]);
    expect(screen.getByText("Answered by gemma3:4b in 18.4 s")).toBeTruthy(); // written by the model
  });

  it("says no model was called when the comparison was listed from the prepared changes", async () => {
    answer({ ...COMPARISON, model_used: false, elapsed_ms: 1000 });
    render(<ChatPage />, { wrapper });
    await ask("What changed?");
    await screen.findByText("From the prepared release-note changes (no model call) in 1.0 s");
    expect(screen.queryByText(/Answered by/)).toBeNull();
  });

  const scope = (more: Partial<ProductScope> = {}): ProductScope => ({
    products: [{ code: "documentum", label: "Documentum" }], chosen_by: "question", overruled: [], unrecognised: [],
    ...more,
  });

  const chip = (text: string) => within(screen.getByRole("list", { name: "Search scope" })).getByText(text);

  it.each([
    [scope(), "product Documentum", "Taken from your question"],
    [scope({ chosen_by: "conversation" }), "product Documentum", "Taken from this conversation"],
    [scope({ products: [...scope().products, { code: "cm", label: "Content Management" }] }),
      "products Documentum and Content Management", "Taken from your question"],
  ])("shows the products searched as a chip that says where they came from, and no line", async (product_scope, text, from) => {
    answer({ ...ANSWERED, product_scope });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("Which databases are supported?");
    await screen.findByText(/^Answered by/);
    expect(chip(text).getAttribute("title")).toBe(from);
    expect(chip(text).textContent).toBe(`${text}, ${from.replace("Taken ", "")}`); // for screen readers
    expect(screen.queryByText("all documents")).toBeNull();
    expect(container.textContent).not.toMatch(/Searched only|filter is set|in this library/);
  });

  it.each([
    [{ product_scope: scope({ chosen_by: "filter", overruled: ["Content Management"] }) },
      "Your question mentions Content Management, but the Product filter is set to Documentum. Change the filter to search there."],
    [{ product_scope: scope({ unrecognised: ["InfoArchive"] }) },
      "InfoArchive isn't a product in this library. Only Documentum documents were searched."],
    [{ version_overruled: "24.4" },
      "Your question mentions version 24.4, but the Version filter is set to 1.0. Change the filter to search there."],
  ])("warns when something the question names was not searched, also without an answer", async (more, text) => {
    answer({ ...ANSWERED, ...more });
    const { unmount } = render(<ChatPage />, { wrapper });
    await ask("Which databases are supported?", { version: "1.0" });
    expect(await screen.findByText(text)).toBeTruthy();
    expect(chip("version 1.0").getAttribute("title")).toBeNull(); // the filter set it
    unmount();

    answer({ ...ANSWERED, ...more, no_answer: true, answer: NO_ANSWER, sources: [] });
    render(<ChatPage />, { wrapper });
    await ask("Which databases are supported?", { version: "1.0" });
    expect(await screen.findByText(text)).toBeTruthy();
  });

  it("names the product when its documents have no answer", async () => {
    answer({ ...ANSWERED, no_answer: true, answer: "I don't know based on the available documents.", sources: [], product_scope: scope() });
    render(<ChatPage />, { wrapper });
    await ask("Which databases does Documentum support?");
    expect(await screen.findByText("No answer found in the Documentum documents.")).toBeTruthy();
  });

  it("shows no product line when the whole library was searched", async () => {
    answer({ ...ANSWERED, product_scope: null });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("What is deprecated?");
    await screen.findByText(/^Answered by/);
    expect(container.textContent).not.toMatch(/Searched only/);
    expect(screen.getByText("all documents")).toBeTruthy();
  });

  it("shows a question back about the product as plain text, not as a comparison", async () => {
    const text = "Which product do you want to compare?";
    answer({ ...ANSWERED, answer: text, sources: [], comparison: null, model_used: false });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("What changed between 16.2 and 24.4?");
    await screen.findByText(text);
    expect(container.textContent).not.toMatch(/Compared|prepared release-note changes|Answered|No version selected/);
    expect(screen.queryByRole("region", { name: "Sources" })).toBeNull();
    expect(screen.queryByRole("list", { name: "Search scope" })).toBeNull(); // nothing was searched
  });

  it("doesn't say versions were compared when the product has no release notes", async () => {
    const text = "There are no Documentum release notes in the library for the releases after 16.2 up to 24.4.";
    const none = { from: "16.2", to: "24.4", versions_covered: [], versions_missing: ["24.4"] };
    answer({ ...ANSWERED, answer: text, sources: [], comparison: none, model_used: false });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("What changed in Documentum between 16.2 and 24.4?");
    await screen.findByText(text);
    expect(container.textContent).not.toMatch(/Compared|prepared release-note changes/);
  });

  it("hides distance when it is null", async () => {
    answer(COMPARISON);
    render(<ChatPage />, { wrapper });
    const user = await ask("What changed?");
    await screen.findByText(/Compared 16.2/);
    await user.click(within(sourceCards()[0]).getByRole("button"));
    expect(previewTags()).toEqual(["acme-dms", "version 1.0", "deprecated-features", "cited"]);
  });

  it("renders each paragraph of a plain answer as its own answer-text block", async () => {
    answer({ ...ANSWERED, answer: "First paragraph [1].\n\nSecond paragraph [2]." });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("Q?");
    await screen.findByText(/Second paragraph/);
    const paragraphs = container.querySelectorAll("p.answer-text");
    expect(Array.from(paragraphs).map((p) => p.textContent)).toEqual(["First paragraph [1].", "Second paragraph [2]."]);
  });

  it("says (1 release) and counts releases without notes", async () => {
    answer({
      ...COMPARISON,
      comparison: { from: "24.1", to: "24.2", versions_covered: ["24.2"], versions_missing: ["24.1", "x", "y"] },
    });
    render(<ChatPage />, { wrapper });
    await ask("What changed?");
    await screen.findByText("Compared 24.1 → 24.2 (1 release), 3 not covered");
  });
});

describe("ChatPage, the version hint", () => {
  const COMPARISON: ChatResponse = {
    ...ANSWERED,
    sources: ANSWERED.sources.map((source) => ({ ...source, distance: null })),
    comparison: { from: "16.2", to: "24.4", versions_covered: ["24.4"], versions_missing: [] },
  };
  const fromVersions = (...versions: string[]): ChatResponse => ({
    ...ANSWERED,
    sources: ANSWERED.sources.map((source, index) => ({ ...source, version: versions[index] ?? versions[0] })),
  });

  it("names the versions an answer without a chosen version drew on, newest last", async () => {
    answer(fromVersions("24.4", "9.4", "16.2"));
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated?");
    await screen.findByText(
      "No version selected: these passages come from 9.4, 16.2 and 24.4. Choose a version for exact facts.",
    );
  });

  it("says when every passage is from one version", async () => {
    answer(fromVersions("26.4", "26.4", "26.4"));
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated?");
    await screen.findByText("No version selected: these passages are all from 26.4.");
  });

  it("stays out of the way when a version was chosen", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated?", { version: "1.0" });
    await screen.findByText("Answered by gemma3:4b in 18.4 s");
    expect(screen.queryByText(/No version selected/)).toBeNull();
  });

  it("says which version was searched when the question named it", async () => {
    answer({ ...fromVersions("24.4"), question_version: "24.4" });
    const { unmount } = render(<ChatPage />, { wrapper });
    await ask("What is deprecated in 24.4?");
    await screen.findByText(/^Answered by/);
    const chip = within(screen.getByRole("list", { name: "Search scope" })).getByText("version 24.4");
    expect(chip.getAttribute("title")).toBe("Taken from your question");
    expect(screen.queryByText(/Searched only/)).toBeNull();
    expect(screen.queryByText(/No version selected/)).toBeNull();
    unmount();

    answer({ ...ANSWERED, no_answer: true, answer: NO_ANSWER, sources: [], question_version: "24.4" });
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated in 24.4?");
    await screen.findByText("No answer found in the 24.4 documents.");
  });

  it("is not shown for a version comparison or a no-answer reply", async () => {
    answer(COMPARISON);
    const { unmount } = render(<ChatPage />, { wrapper });
    await ask("What changed?");
    await screen.findByText(/Compared 16.2/);
    expect(screen.queryByText(/No version selected/)).toBeNull();
    unmount();

    answer({ answer: NO_ANSWER, no_answer: true, sources: [], model: "gemma3:4b", elapsed_ms: 900 });
    render(<ChatPage />, { wrapper });
    await ask("Unrelated?");
    await screen.findByText("No answer found in the documents.");
    expect(screen.queryByText(/No version selected/)).toBeNull();
  });
});

describe("ChatPage, the AI notice", () => {
  const NOTICE =
    "AI answers can be wrong. Check the cited passage before you rely on one.";

  it("is shown under the question box before anything is asked", () => {
    render(<ChatPage />, { wrapper });
    expect(screen.getByText(NOTICE)).toBeTruthy();
  });

  it("stays under the question box during a conversation", async () => {
    answer(ANSWERED);
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated?");
    await screen.findByText("Answered by gemma3:4b in 18.4 s");
    expect(screen.getAllByText(NOTICE)).toHaveLength(1);
  });
});

describe("ChatPage: follow-up questions send the conversation", () => {
  /** fetch stand-in answering each POST /chat with the next of `replies` (an Error = the request fails). */
  function replies(...answers: Array<string | Error>) {
    const requests: Array<Record<string, unknown>> = [];
    let call = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => {
        requests.push(JSON.parse(init.body as string));
        const reply = answers[Math.min(call++, answers.length - 1)];
        if (reply instanceof Error) throw reply;
        return Response.json({ ...ANSWERED, answer: reply });
      }),
    );
    return requests;
  }

  async function askAndWait(user: ReturnType<typeof userEvent.setup>, question: string, settled: RegExp) {
    await user.type(screen.getByLabelText("Question"), question);
    await user.click(screen.getByRole("button", { name: "Ask" }));
    await screen.findAllByText(settled);
  }

  it("sends nothing with the first question, then the earlier turns, oldest first", async () => {
    const requests = replies("First answer [1].", "Second answer [1].", "Third answer [1].");
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    await askAndWait(user, "What is deprecated in 24.4?", /First answer/);
    await askAndWait(user, "And in 23.4?", /Second answer/);
    await askAndWait(user, "Why?", /Third answer/);

    expect(requests[0]).not.toHaveProperty("history");
    expect(requests[1].history).toEqual([{ question: "What is deprecated in 24.4?", answer: "First answer [1]." }]);
    expect(requests[2].history).toEqual([
      { question: "What is deprecated in 24.4?", answer: "First answer [1]." },
      { question: "And in 23.4?", answer: "Second answer [1]." },
    ]);
  }, 15_000);

  it("sends only the last 4 answered turns, each answer cut to 2,000 characters", async () => {
    const long = "x".repeat(2500);
    const requests = replies("A1 [1].", "A2 [1].", "A3 [1].", "A4 [1].", long, "A6 [1].");
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    for (const [n, settled] of [[1, /A1/], [2, /A2/], [3, /A3/], [4, /A4/], [5, /xxxx/], [6, /A6/]] as const) {
      await askAndWait(user, `Question ${n}?`, settled);
    }
    const history = requests[5].history as Array<{ question: string; answer: string }>;
    expect(history.map((turn) => turn.question)).toEqual(["Question 2?", "Question 3?", "Question 4?", "Question 5?"]);
    expect(history[3].answer).toBe("x".repeat(2000));
  }, 30_000);

  it("leaves out questions that failed or were cancelled", async () => {
    const requests = replies("First answer [1].", new TypeError("Failed to fetch"), "Third answer [1].");
    render(<ChatPage />, { wrapper });
    const user = userEvent.setup();
    await askAndWait(user, "What is deprecated?", /First answer/);
    await user.type(screen.getByLabelText("Question"), "Lost question?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    await screen.findByRole("alert");
    await askAndWait(user, "And in 23.4?", /Third answer/);
    expect(requests[2].history).toEqual([{ question: "What is deprecated?", answer: "First answer [1]." }]);
  }, 15_000);

  it("sends the product an answer was searched in with its turn, but not one the filter chose", () => {
    const turn = (id: number, product_scope: ProductScope | null) => ({
      id, startedAt: 0, status: "answered" as const, request: { question: `Question ${id}?` },
      response: { ...ANSWERED, answer: "Answer.", product_scope },
    });
    const scope = (chosen_by: ProductScope["chosen_by"]): ProductScope => ({
      products: [{ code: "documentum", label: "Documentum" }], chosen_by, overruled: [], unrecognised: [],
    });
    const turns = [turn(1, scope("question")), turn(2, scope("conversation")), turn(3, scope("filter")), turn(4, null)];
    expect(recentTurns(turns).map((sent) => sent.products)).toEqual([["documentum"], ["documentum"], undefined, undefined]);
  });

  it("a new chat starts with no history", async () => {
    const requests = replies("First answer [1].", "Fresh answer [1].");
    const { rerender } = render(<ChatPage key={1} />, { wrapper });
    const user = userEvent.setup();
    await askAndWait(user, "What is deprecated?", /First answer/);
    rerender(<ChatPage key={2} />); // what New chat does (App.tsx keys the chat page by its session)
    await askAndWait(user, "And in 23.4?", /Fresh answer/);
    expect(requests[1]).not.toHaveProperty("history");
  }, 15_000);
});

describe("ChatPage, the question a follow-up was searched as", () => {
  const REWRITTEN = "What is deprecated in Content Management 23.4?";

  it("shows what a rewritten follow-up was searched for, with the question as typed kept as the heading", async () => {
    answer({ ...ANSWERED, standalone_question: REWRITTEN });
    render(<ChatPage />, { wrapper });
    await ask("And in 23.4?");
    await screen.findByText(`Searched for: “${REWRITTEN}”`);
    expect(screen.getByRole("heading", { name: "And in 23.4?" })).toBeTruthy();
  });

  it("shows nothing when the question was searched as asked", async () => {
    answer({ ...ANSWERED, standalone_question: null });
    render(<ChatPage />, { wrapper });
    await ask("What is deprecated?");
    await screen.findByText("Answered by gemma3:4b in 18.4 s");
    expect(screen.queryByText(/Searched for/)).toBeNull();
  });

  it("leaves a long one out, so it never pushes the answer down", async () => {
    answer({ ...ANSWERED, standalone_question: `What is deprecated ${"and removed ".repeat(10)}in 23.4?` });
    render(<ChatPage />, { wrapper });
    await ask("And in 23.4?");
    await screen.findByText("Answered by gemma3:4b in 18.4 s");
    expect(screen.queryByText(/Searched for/)).toBeNull();
  });

  it("also shows it on a no-answer reply, where a wrong rewrite matters most", async () => {
    answer({ answer: NO_ANSWER, no_answer: true, sources: [], model: "gemma3:4b", elapsed_ms: 900,
      standalone_question: REWRITTEN });
    render(<ChatPage />, { wrapper });
    await ask("And in 23.4?");
    await screen.findByText("No answer found in the documents.");
    expect(screen.getByText(`Searched for: “${REWRITTEN}”`)).toBeTruthy();
  });

  it("shows the server's text as plain text, never as markup", async () => {
    answer({ ...ANSWERED, standalone_question: '<img src=x onerror="alert(1)"> deprecated?' });
    const { container } = render(<ChatPage />, { wrapper });
    await ask("And that?");
    await screen.findByText('Searched for: “<img src=x onerror="alert(1)"> deprecated?”');
    expect(container.querySelector("img")).toBeNull();
  });
});
