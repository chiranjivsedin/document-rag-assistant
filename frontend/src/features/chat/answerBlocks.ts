// Comparison answers are written as simple markdown-style lines: "## heading", "- item" and plain paragraphs. The
// prompt asks for just those, but a model may still write other heading levels, "*" or numbered list items, or bold
// text, so those are read too. Ordinary answers are one or more plain paragraphs. Nothing here produces HTML: the
// view renders each block as text.

export type Block = { kind: "heading" | "item" | "paragraph"; text: string };

const HEADING = /^#{1,4} (.*)$/;
const ITEM = /^(?:[-*]|\d+\.) (.*)$/;

/** Text without bold markers (`**`, `__`); citations such as [1] are left as they are. */
function plain(text: string): string {
  return text.replace(/\*\*|__/g, "");
}

/** Split an answer into headings (`#` to `####`), list items (`- `, `* `, `1. `) and paragraphs; blank lines only
 * separate blocks. */
export function answerBlocks(answer: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: plain(paragraph.join("\n")) });
    paragraph = [];
  };
  for (const line of answer.split(/\r?\n/)) {
    const heading = HEADING.exec(line);
    const item = heading ? null : ITEM.exec(line);
    if (heading || item) {
      flush();
      const text = plain((heading ?? item)![1]).trim();
      if (text) blocks.push({ kind: heading ? "heading" : "item", text });
    } else if (line.trim() === "") {
      flush();
    } else {
      paragraph.push(line);
    }
  }
  flush();
  return blocks;
}
