import { describe, expect, it } from "vitest";

import { answerBlocks } from "./answerBlocks";

describe("answerBlocks", () => {
  it("turns ## lines into headings", () => {
    expect(answerBlocks("## Removed\n## New and changed: Search")).toEqual([
      { kind: "heading", text: "Removed" },
      { kind: "heading", text: "New and changed: Search" },
    ]);
  });

  it("turns - lines into items", () => {
    expect(answerBlocks("- Feature A [1]\n- Feature B [2]")).toEqual([
      { kind: "item", text: "Feature A [1]" },
      { kind: "item", text: "Feature B [2]" },
    ]);
  });

  it("keeps other text as a paragraph, lines of one run together", () => {
    expect(answerBlocks("Classic Desktop is deprecated [1].")).toEqual([
      { kind: "paragraph", text: "Classic Desktop is deprecated [1]." },
    ]);
    expect(answerBlocks("First line\nsecond line")).toEqual([{ kind: "paragraph", text: "First line\nsecond line" }]);
  });

  it("ignores blank lines and splits paragraphs at them", () => {
    expect(answerBlocks("\n## Removed\n\n- A\n\nOne\n\nTwo\n")).toEqual([
      { kind: "heading", text: "Removed" },
      { kind: "item", text: "A" },
      { kind: "paragraph", text: "One" },
      { kind: "paragraph", text: "Two" },
    ]);
  });

  it("treats ##Heading without a space as a paragraph", () => {
    expect(answerBlocks("##Heading")).toEqual([{ kind: "paragraph", text: "##Heading" }]);
  });

  it("skips empty headings and items", () => {
    expect(answerBlocks("## \n- \n- A")).toEqual([{ kind: "item", text: "A" }]);
  });

  it("handles Windows line endings", () => {
    expect(answerBlocks("## Removed\r\n- A [1]\r\n\r\nText\r\n")).toEqual([
      { kind: "heading", text: "Removed" },
      { kind: "item", text: "A [1]" },
      { kind: "paragraph", text: "Text" },
    ]);
  });

  it("keeps a citation-only line as a paragraph", () => {
    expect(answerBlocks("[1]")).toEqual([{ kind: "paragraph", text: "[1]" }]);
  });
});
