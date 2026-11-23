// Comparison answers are written as simple markdown-style lines: "## heading", "- item" and plain paragraphs.
// Ordinary answers are one or more plain paragraphs. Nothing here produces HTML: the view renders each block as text.

export type Block = { kind: "heading" | "item" | "paragraph"; text: string };

/** Split an answer into headings (`## `), list items (`- `) and paragraphs; blank lines only separate blocks. */
export function answerBlocks(answer: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
    paragraph = [];
  };
  for (const line of answer.split(/\r?\n/)) {
    if (line.startsWith("## ")) {
      flush();
      if (line.slice(3).trim()) blocks.push({ kind: "heading", text: line.slice(3).trim() });
    } else if (line.startsWith("- ")) {
      flush();
      if (line.slice(2).trim()) blocks.push({ kind: "item", text: line.slice(2).trim() });
    } else if (line.trim() === "") {
      flush();
    } else {
      paragraph.push(line);
    }
  }
  flush();
  return blocks;
}
