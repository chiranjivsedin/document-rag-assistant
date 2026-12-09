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

  it("turns # to #### lines into headings", () => {
    expect(answerBlocks("# Summary\n### Removed\n#### Search\n##### Too deep")).toEqual([
      { kind: "heading", text: "Summary" },
      { kind: "heading", text: "Removed" },
      { kind: "heading", text: "Search" },
      { kind: "paragraph", text: "##### Too deep" },
    ]);
  });

  it("turns * lines into items", () => {
    expect(answerBlocks("* Feature A [1]\n* Feature B [2]")).toEqual([
      { kind: "item", text: "Feature A [1]" },
      { kind: "item", text: "Feature B [2]" },
    ]);
    expect(answerBlocks("*Not an item*\n1.5 is a version")).toEqual([
      { kind: "paragraph", text: "*Not an item*\n1.5 is a version" },
    ]);
  });

  it("keeps numbered steps as written, numbers included", () => {
    // Ordinary answers list steps as "1. …"; turning them into bullets would lose the order readers rely on.
    expect(answerBlocks("To upgrade:\n1. Stop the service [1]\n2. Run the installer [2]\n12. Restart [3]")).toEqual([
      { kind: "paragraph", text: "To upgrade:\n1. Stop the service [1]\n2. Run the installer [2]\n12. Restart [3]" },
    ]);
  });

  it("strips paired bold markers and keeps the citations", () => {
    expect(answerBlocks("## **Removed**\n- **Tempo Box**: removed in 22.4 [3]\n**Note** see [1], [2].")).toEqual([
      { kind: "heading", text: "Removed" },
      { kind: "item", text: "Tempo Box: removed in 22.4 [3]" },
      { kind: "paragraph", text: "Note see [1], [2]." },
    ]);
  });

  it("leaves underscores and lone asterisks in ordinary text alone", () => {
    expect(answerBlocks("Edit __init__.py and match **/*.xml [1]")).toEqual([
      { kind: "paragraph", text: "Edit __init__.py and match **/*.xml [1]" },
    ]);
  });

  it("keeps a citation-only line as a paragraph", () => {
    expect(answerBlocks("[1]")).toEqual([{ kind: "paragraph", text: "[1]" }]);
  });
});
