import { useEffect, useMemo, useState, type ReactNode } from "react";

import { type ChatRequest, type ChatResponse, type ProductScope, type TagCategory } from "../../api/types";
import { ElapsedTimer } from "../../components/ElapsedTimer";
import { ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { CheckIcon, CopyIcon, InfoIcon, RetryIcon, SparkIcon } from "../../components/Icons";
import { findCategory, labelFor } from "../tags/useTags";
import { answerBlocks } from "./answerBlocks";
import { citedNumbers, splitCitations, type AnswerPart } from "./citations";
import { previewElementId, revealSource, SourceList } from "./SourceList";

/** The server's fixed reply (NO_ANSWER in src/rag/generation/prompts.py): the box's title already says it. */
const NO_ANSWER = "I don't know based on the available documents.";

export type Turn = { id: number; request: ChatRequest; startedAt: number } & (
  | { status: "waiting" }
  | { status: "answered"; response: ChatResponse }
  | { status: "failed"; error: ErrorText }
  | { status: "cancelled" }
  | { status: "interrupted" } // still waiting when the page was reloaded or the sign-in ended
);

interface Props {
  turn: Turn;
  categories?: TagCategory[]; // the master lists, to show filters by their labels
  onCancel: () => void;
  onRetry: (request: ChatRequest) => void;
  canRetry: boolean;
  defaultPassages?: number; // the server's number of passages, used when the question set none
  showTechnical?: boolean; // the number of passages, their distances and the model's name (administrators)
}

/** The search scope a question was asked with, as chips, with the master lists' labels. A version comparison uses
 * only the product filter and reads the prepared release-note changes, so it shows just those. */
function scopeChips(
  request: ChatRequest, categories: TagCategory[], comparison: boolean, passages: number | undefined, named: string[],
  namedVersion?: string | null,
): string[] {
  const label = (key: string, code: string) => labelFor(categories, key, code);
  if (comparison) {
    return [...(request.product ? [`product ${label("product", request.product)}`] : []), "release notes"];
  }
  const version = request.version || namedVersion;
  const chips = [
    request.product
      ? `product ${label("product", request.product)}`
      : named.length > 0 && `${named.length === 1 ? "product" : "products"} ${joinNames(named)}`,
    version && `version ${label("version", version)}`,
    request.doc_type && `type ${label("doc_type", request.doc_type)}`,
    ...Object.entries(request.tags ?? {}).map(
      ([key, codes]) =>
        `${(findCategory(categories, key)?.label ?? key).toLowerCase()} ${codes.map((code) => label(key, code)).join(" or ")}`,
    ),
  ];
  const filters = chips.filter((chip): chip is string => Boolean(chip));
  return [...(filters.length ? filters : ["all documents"]), ...(passages ? [`top ${passages}`] : [])];
}

function joinNames(names: string[]): string {
  return names.length < 2 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

export function turnElementId(id: number): string {
  return `turn-${id}`;
}

/** One question and what came back for it: waiting, an answer with sources, an error, cancelled or interrupted. */
export function ChatTurn({ turn, categories = [], onCancel, onRetry, canRetry, defaultPassages, showTechnical = true }: Props) {
  const passages = showTechnical ? (turn.request.k ?? defaultPassages) : undefined;
  const comparison = turn.status === "answered" && Boolean(turn.response.comparison);
  const named = turn.status === "answered" ? (turn.response.product_scope?.products ?? []).map((p) => p.label) : [];
  const namedVersion = turn.status === "answered" ? turn.response.question_version : null;
  // A question back about the product: nothing was searched, so there is no scope to show.
  const askedBack = turn.status === "answered" && turn.response.model_used === false && !turn.response.comparison;
  const retry = (
    <button type="button" className="button button-ghost" onClick={() => onRetry(turn.request)} disabled={!canRetry}>
      <RetryIcon />
      Ask again
    </button>
  );

  return (
    <article className="turn" id={turnElementId(turn.id)} aria-label={`Question: ${turn.request.question}`}>
      <header className="turn-head">
        <h2 className="turn-question">{turn.request.question}</h2>
        {!askedBack && (
          <ul className="scope" aria-label="Search scope">
            {scopeChips(turn.request, categories, comparison, passages, named, namedVersion).map((chip) => (
              <li key={chip} className="tag">
                {chip}
              </li>
            ))}
          </ul>
        )}
      </header>

      {turn.status === "waiting" && (
        <div className="waiting" role="status">
          <div className="waiting-row">
            <span className="dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span>
              Searching your documents and writing the answer… <ElapsedTimer startedAt={turn.startedAt} />
            </span>
            <button type="button" className="button button-ghost button-small" onClick={onCancel}>
              Cancel
            </button>
          </div>
          <div className="skeleton" aria-hidden="true">
            <span />
            <span />
            <span />
          </div>
        </div>
      )}

      {turn.status === "answered" && (
        <Answer
          turnId={turn.id}
          response={turn.response}
          versionChosen={Boolean(turn.request.version)}
          showTechnical={showTechnical}
        />
      )}

      {turn.status === "failed" && (
        <div className="turn-problem">
          <ErrorMessage error={turn.error} />
          {retry}
        </div>
      )}

      {turn.status === "cancelled" && (
        <div className="turn-problem">
          <p className="banner banner-muted">
            <InfoIcon />
            <span className="banner-body">
              Stopped waiting. The server may still finish this answer in the background. It then still counts
              as a question, and you may have to wait a moment before asking the next one.
            </span>
          </p>
          {retry}
        </div>
      )}

      {turn.status === "interrupted" && (
        <div className="turn-problem">
          <p className="banner banner-muted">
            <InfoIcon />
            <span className="banner-body">
              The page was reloaded or your session ended before this answer arrived, so it can't be shown.
            </span>
          </p>
          {retry}
        </div>
      )}
    </article>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // clipboard not available (insecure context, permissions): nothing to do
    }
  };
  return (
    <button type="button" className="button button-ghost button-small" onClick={copy}>
      {copied ? <CheckIcon /> : <CopyIcon />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

/** With no version chosen, which versions the passages came from: guides repeat across versions but some facts (a
 * planned removal date, supported platforms) differ, so the reader should know the answer may combine them. */
function versionHint(response: ChatResponse): string | null {
  if (response.comparison || response.question_version) return null;
  const versions = [...new Set(response.sources.map((source) => source.version).filter((v): v is string => !!v))].sort(
    (a, b) => a.localeCompare(b, undefined, { numeric: true }),
  );
  if (versions.length === 0) return null;
  if (versions.length === 1) return `No version selected: these passages are all from ${versions[0]}.`;
  return `No version selected: these passages come from ${joinNames(versions)}. Choose a version for exact facts.`;
}

const MAX_SEARCHED_FOR = 120; // characters: about one line; a longer text would push the answer down

/** A follow-up the server rewrote into a complete question: what it searched for, so a wrong rewrite is visible and
 * the person can ask again in full. Left out when it is long. Plain text (React escapes it). */
function SearchedFor({ question }: { question?: string | null }) {
  if (!question || question.length > MAX_SEARCHED_FOR) return null;
  return <p className="hint searched-for">Searched for: “{question}”</p>;
}

const CHOSEN_BY: Record<ProductScope["chosen_by"], string> = {
  filter: "as set in the Product filter",
  question: "as named in your question",
  conversation: "as this conversation is about",
};

/** Which product's documents were searched, and what the question names that wasn't. */
function ScopeNote({ scope }: { scope?: ProductScope | null }) {
  if (!scope) return null;
  const { overruled, unrecognised } = scope;
  return (
    <p className="hint answer-scope">
      Searched only {joinNames(scope.products.map((product) => product.label))} documents, {CHOSEN_BY[scope.chosen_by]}.
      {overruled.length > 0 && ` Your question also mentions ${joinNames(overruled)}: change the filter to search there.`}
      {unrecognised.length > 0 &&
        ` ${joinNames(unrecognised)} ${unrecognised.length === 1 ? "isn't a product" : "aren't products"} in this library.`}
    </p>
  );
}

/** The version the question named, so only its documents were searched. */
function VersionNote({ version }: { version?: string | null }) {
  if (!version) return null;
  return <p className="hint answer-scope">Searched only version {version}, the one your question is about.</p>;
}

function Answer({ turnId, response, versionChosen, showTechnical }: {
  turnId: number;
  response: ChatResponse;
  versionChosen: boolean;
  showTechnical: boolean;
}) {
  const [selected, setSelected] = useState<number | null>(null);
  const [revealRequest, setRevealRequest] = useState(0); // counts selections, so each one scrolls and focuses
  // Citations map to the numbers the API gave the sources (they match the [n] in the prompt), not to list positions.
  const sourceNumbers = useMemo(() => new Set(response.sources.map((source) => source.number)), [response.sources]);
  const blocks = useMemo(
    () => answerBlocks(response.answer).map((block) => ({ ...block, parts: splitCitations(block.text, sourceNumbers) })),
    [response.answer, sourceNumbers],
  );
  const cited = useMemo(() => citedNumbers(response.answer, sourceNumbers), [response.answer, sourceNumbers]);
  const fileNames = useMemo(
    () => new Map(response.sources.map((source) => [source.number, source.source?.split("/").pop() ?? ""])),
    [response.sources],
  );

  // After the selected passage has rendered, bring it into view and move focus to it.
  useEffect(() => {
    if (revealRequest > 0 && selected !== null) revealSource(turnId, selected);
  }, [revealRequest, selected, turnId]);

  const hint = versionChosen ? null : versionHint(response);
  const seconds = (response.elapsed_ms / 1000).toFixed(1);
  // A fixed reply (which product is meant, or no release notes for it): nothing was compared.
  const nothingCompared = response.model_used === false && !response.comparison?.versions_covered.length;
  const listed = `From the prepared release-note changes${showTechnical ? " (no model call)" : ""} in ${seconds} s`;
  const written = `Answered ${showTechnical ? `by ${response.model} ` : ""}in ${seconds} s`;
  const meta = nothingCompared ? "" : response.model_used === false ? listed : written;

  const products = joinNames((response.product_scope?.products ?? []).map((product) => product.label));
  const scoped = [products, response.question_version].filter(Boolean).join(" ");

  if (response.no_answer) {
    return (
      <div className="answer answer-none">
        <div className="answer-none-head">
          <InfoIcon />
          <p className="answer-title">
            No answer found in the {scoped && `${scoped} `}documents.
          </p>
        </div>
        <SearchedFor question={response.standalone_question} />
        <ScopeNote scope={response.product_scope} />
        <VersionNote version={response.question_version} />
        {response.answer.trim() !== NO_ANSWER && <p>{response.answer}</p>}
        <p className="hint">
          {showTechnical
            ? "Try different wording, remove a filter, or check that the documents for that version are indexed."
            : "Try different wording, or remove a filter."}
        </p>
        {showTechnical && <p className="answer-meta">{meta}</p>}
      </div>
    );
  }

  const select = (number: number) => {
    setSelected(number);
    setRevealRequest((n) => n + 1); // reveal even when the same source is chosen again
  };

  const renderParts = (parts: AnswerPart[]) =>
    parts.map((part, index) =>
      "cite" in part ? (
        <button
          key={index}
          type="button"
          className={part.cite === selected ? "cite cite-active" : "cite"}
          onClick={() => select(part.cite)}
          aria-label={`Show source ${part.cite}`}
          aria-controls={previewElementId(turnId)}
          title={fileNames.get(part.cite)}
        >
          <span className="cite-bracket">[</span>
          {part.cite}
          <span className="cite-bracket">]</span>
        </button>
      ) : (
        <span key={index}>{part.text}</span>
      ),
    );

  // Headings, list items (consecutive ones share one <ul>) and paragraphs, each through the citation buttons.
  const renderBlocks = () => {
    const out: ReactNode[] = [];
    let items: ReactNode[] = [];
    const flushItems = () => {
      if (items.length) out.push(<ul key={`ul-${out.length}`} className="answer-list">{items}</ul>);
      items = [];
    };
    blocks.forEach((block, index) => {
      if (block.kind === "item") {
        items.push(<li key={index}>{renderParts(block.parts)}</li>);
        return;
      }
      flushItems();
      if (block.kind === "heading") out.push(<h4 key={index} className="answer-heading">{renderParts(block.parts)}</h4>);
      else out.push(<p key={index} className="answer-text">{renderParts(block.parts)}</p>);
    });
    flushItems();
    return out;
  };

  return (
    <>
      {response.sources.length > 0 && (
        <SourceList
          turnId={turnId}
          sources={response.sources}
          cited={cited}
          selected={selected}
          onSelect={select}
          showDistance={showTechnical}
        />
      )}
      <section className="answer" aria-label="Answer">
        <div className="section-head">
          <h3>
            <SparkIcon />
            Answer
          </h3>
        </div>
        <SearchedFor question={response.standalone_question} />
        <ScopeNote scope={response.product_scope} />
        <VersionNote version={response.question_version} />
        {response.comparison && !nothingCompared && (
          <p className="hint answer-scope">
            Compared {response.comparison.from} → {response.comparison.to} ({response.comparison.versions_covered.length}{" "}
            {response.comparison.versions_covered.length === 1 ? "release" : "releases"})
            {response.comparison.versions_missing.length > 0 &&
              `, ${response.comparison.versions_missing.length} not covered`}
          </p>
        )}
        {renderBlocks()}
        {hint && <p className="hint answer-scope">{hint}</p>}
        <footer className="answer-foot">
          <span className="answer-meta">{meta}</span>
          <CopyButton text={response.answer} />
        </footer>
      </section>
    </>
  );
}
