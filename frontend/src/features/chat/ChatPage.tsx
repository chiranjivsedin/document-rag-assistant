import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { postChat } from "../../api/client";
import {
  BUILTIN_KEYS,
  MAX_HISTORY_ANSWER,
  MAX_HISTORY_TURNS,
  type ChatRequest,
  type HistoryTurn,
  type TagCategory,
} from "../../api/types";
import { describeError, isUnavailable, type ErrorText } from "../../components/ErrorMessage";
import { FilterChips, type FilterSelection } from "../../components/FilterChips";
import { AlertIcon, ArrowUpIcon, ChecklistIcon, SparkIcon, TagIcon } from "../../components/Icons";
import { activeValues, findCategory, labelFor, useTags } from "../tags/useTags";
import { ChatTurn, turnElementId, type Turn } from "./ChatTurn";
import { loadChat, saveChat } from "./savedChat";

const MAX_QUESTION = 2000; // same limit as ChatRequest in src/rag/api/schemas.py
const ALWAYS_SHOWN = [...BUILTIN_KEYS]; // the chips always in the composer; extra categories come via More filters

const MAIN_PRODUCT = "content-management"; // the product version comparisons cover (DEFAULT_COMPARISON_PRODUCT)

interface Example {
  icon: typeof TagIcon;
  title: string;
  question: string;
  filters?: FilterSelection; // set when it is picked, so the answer is about the product and release it names
}

/** The newest version on the list, and the newest at least two years older (else the one before it). */
function versionsToName(categories: TagCategory[]): { newest?: string; older?: string } {
  const category = findCategory(categories, "version");
  const versions = (category ? activeValues(category) : [])
    .map((value) => value.code)
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const newest = versions.pop();
  const older = versions.filter((version) => parseInt(version) <= parseInt(newest ?? "") - 2).pop() ?? versions.pop();
  return { newest, older };
}

/** The example questions on the empty chat: about the chosen product and version, else the newest release. */
function exampleQuestions(filters: FilterSelection, categories: TagCategory[]): Example[] {
  const { newest, older } = versionsToName(categories);
  const [chosen] = filters.version ?? [];
  const [product = chosen ? undefined : MAIN_PRODUCT] = filters.product ?? [];
  const version = chosen ?? (product === MAIN_PRODUCT ? newest : undefined);
  const about = [product ? labelFor(categories, "product", product) : "version", version].filter(Boolean).join(" ");
  const picked = !chosen && product && version ? { product: [product], version: [version] } : undefined;
  const comparable = (filters.product?.[0] ?? MAIN_PRODUCT) === MAIN_PRODUCT && newest && older;
  return [
    comparable
      ? {
          icon: SparkIcon,
          title: "Compare releases",
          question: `What changed in ${labelFor(categories, "product", MAIN_PRODUCT)}, ${older} to ${newest}?`,
          filters: filters.product?.[0] ? undefined : { product: [MAIN_PRODUCT] },
        }
      : { icon: SparkIcon, title: "What's new", question: `What is new in ${about}?`, filters: picked },
    {
      icon: TagIcon,
      title: "Deprecated features",
      question: `Which features are deprecated in ${about}?`,
      filters: picked,
    },
    {
      icon: ChecklistIcon,
      title: "Requirements",
      question: `What are the system requirements for ${about}?`,
      filters: picked,
    },
  ];
}

// The reasons the server gives name services and settings: administrators find them in the notice above the page.
const UNAVAILABLE: ErrorText = {
  title: "Not answered",
  detail: "The service was unavailable.",
};

export interface HistoryItem {
  id: number;
  question: string;
}

interface Props {
  username?: string; // whose chat this is: it is kept in the browser tab for them. Without it nothing is kept
  onHistoryChange?: (items: HistoryItem[]) => void;
  defaultPassages?: number; // how many the server uses unless the settings say otherwise (from /health)
  showTechnical?: boolean; // administrators: the gear (passages per answer), "top 3", "distance" and the model's name
  unavailable?: boolean; // the last health check failed: questions can be written but not sent
  checking?: boolean; // a health check is running
  onUnavailable?: () => void; // a question failed because a service is down, or "Check again": check the services
  onAnswered?: () => void;
}

/**
 * The open chat's last answered turns, oldest first, sent with a follow-up so the server can tell what it refers to.
 * Failed, cancelled and waiting questions are left out: they have no answer to refer to.
 */
export function recentTurns(turns: Turn[]): HistoryTurn[] {
  return turns
    .flatMap((turn): HistoryTurn[] => {
      if (turn.status !== "answered") return [];
      const { answer, product_scope: scope } = turn.response;
      // A product the filter chose ends with the filter: clearing it is how a person widens the search again.
      const products = scope && scope.chosen_by !== "filter" ? { products: scope.products.map(({ code }) => code) } : {};
      return [{ question: turn.request.question, answer, ...products }];
    })
    .slice(-MAX_HISTORY_TURNS)
    .map((turn) => ({ ...turn, answer: turn.answer.slice(0, MAX_HISTORY_ANSWER) }));
}

/** Ask questions through POST /chat. The open chat is kept in this browser tab only (see savedChat.ts). */
export function ChatPage({
  username,
  defaultPassages,
  showTechnical = true,
  onHistoryChange,
  unavailable = false,
  checking = false,
  onUnavailable,
  onAnswered,
}: Props) {
  const [saved] = useState(() => (username ? loadChat(username) : null)); // the chat from before a reload
  const [question, setQuestion] = useState("");
  const [filters, setFilters] = useState<FilterSelection>(saved?.filters ?? {}); // category key -> chosen codes; kept for the session
  const tags = useTags();
  const [k, setK] = useState<string | null>(saved?.k ?? null); // passages typed in the settings; null = the server's default
  const [formError, setFormError] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>(saved?.turns ?? []); // oldest first, like a conversation
  const controller = useRef<AbortController | null>(null);
  const nextId = useRef((saved?.turns.at(-1)?.id ?? 0) + 1);
  const questionBox = useRef<HTMLTextAreaElement>(null);
  const latestId = turns.at(-1)?.id;

  useEffect(() => () => controller.current?.abort(), []);

  useEffect(() => {
    if (username) saveChat(username, { turns, filters, k });
  }, [username, turns, filters, k]);

  // Report the asked questions (for the sidebar's Recent list); only new questions change it.
  const historyKey = turns.map((turn) => turn.id).join(",");
  useEffect(() => {
    onHistoryChange?.(turns.map((turn) => ({ id: turn.id, question: turn.request.question })));
  }, [historyKey]);

  useEffect(() => {
    if (latestId) document.getElementById(turnElementId(latestId))?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [latestId]);

  // Grow the question box with its content (up to the max-height set in CSS).
  useLayoutEffect(() => {
    const box = questionBox.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${box.scrollHeight}px`;
  }, [question]);

  const waiting = turns.some((turn) => turn.status === "waiting");

  const update = (id: number, change: Partial<Turn>) =>
    setTurns((all) => all.map((turn) => (turn.id === id ? ({ ...turn, ...change } as Turn) : turn)));

  async function send(request: ChatRequest) {
    const id = nextId.current++;
    const abort = new AbortController();
    controller.current = abort;
    setTurns((all) => [...all, { id, request, startedAt: Date.now(), status: "waiting" }]);
    try {
      const response = await postChat(request, abort.signal);
      update(id, { status: "answered", response });
      onAnswered?.();
    } catch (error) {
      if (abort.signal.aborted) update(id, { status: "cancelled" });
      else if (isUnavailable(error)) {
        update(id, { status: "failed", error: UNAVAILABLE });
        onUnavailable?.();
      } else update(id, { status: "failed", error: describeError(error) });
    } finally {
      if (controller.current === abort) controller.current = null;
    }
  }

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (waiting || unavailable) return; // Enter gets here too; what was typed stays
    const text = question.trim();
    const topK = k === null ? null : Number(k);
    if (!text) {
      setFormError("Type a question first.");
      return;
    }
    if (topK !== null && (!Number.isInteger(topK) || topK < 1 || topK > 20)) {
      setFormError("Top-k must be a whole number from 1 to 20.");
      return;
    }
    setFormError(null);
    const request: ChatRequest = { question: text };
    if (topK !== null) request.k = topK;
    // The built-in categories take one value each; extra categories go in `tags` (any of a category's codes).
    const [product] = filters.product ?? [];
    const [version] = filters.version ?? [];
    const [docType] = filters.doc_type ?? [];
    if (product) request.product = product;
    if (version) request.version = version;
    if (docType) request.doc_type = docType;
    const chosen = Object.fromEntries(
      Object.entries(filters).filter(([key, codes]) => !(BUILTIN_KEYS as readonly string[]).includes(key) && codes.length > 0),
    );
    if (Object.keys(chosen).length > 0) request.tags = chosen;
    const history = recentTurns(turns);
    if (history.length > 0) request.history = history;
    setQuestion("");
    void send(request);
    setTimeout(() => questionBox.current?.focus(), 0); // the composer moves when the first question is sent
  }

  function onQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter starts a new line; never while an input method is composing text.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  function changeFilters(next: FilterSelection) {
    // An example question still as it was placed follows the filters, so it never asks about another release. With a
    // filter it needs cleared it goes: it would name a product or release that is no longer filtered on.
    const placed = exampleQuestions(filters, tags.categories).findIndex((example) => example.question === question);
    if (placed >= 0) {
      const example = exampleQuestions(next, tags.categories)[placed];
      setQuestion(example.filters ? "" : example.question);
    }
    setFilters(next);
  }

  function pickExample(example: Example) {
    setQuestion(example.question);
    if (example.filters) setFilters({ ...filters, ...example.filters });
    questionBox.current?.focus();
  }

  const composer = (
    <div className="composer-wrap">
      {/* noValidate: our own checks show one consistent message instead of the browser's validation bubble. */}
      <form className="composer" onSubmit={submit} aria-label="Ask a question" noValidate>
        <label className="sr-only" htmlFor="chat-question">
          Question
        </label>
        <textarea
          id="chat-question"
          ref={questionBox}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={onQuestionKeyDown}
          maxLength={MAX_QUESTION}
          rows={1}
          placeholder={turns.length ? "Ask a follow-up question…" : "Ask about your documents…"}
        />
        <div className="composer-row">
          <FilterChips
            categories={tags.categories}
            selected={filters}
            onChange={changeFilters}
            alwaysShown={ALWAYS_SHOWN}
            includeRetired
            settings={showTechnical && (
              <>
                <label className="settings-field">
                  <span>Passages</span>
                  <input
                    aria-label="Top-k"
                    type="number"
                    value={k ?? defaultPassages ?? ""}
                    onChange={(e) => setK(e.target.value)}
                    min={1}
                    max={20}
                    step={1}
                  />
                </label>
                <p className="hint">How many passages the answer is based on (1–20).</p>
              </>
            )}
          />
          <button
            type="submit"
            className="send"
            aria-label="Ask"
            title="Ask (Enter). Shift+Enter starts a new line."
            aria-describedby={unavailable ? "sending-off" : undefined}
            disabled={waiting || unavailable || !question.trim()}
          >
            <ArrowUpIcon />
          </button>
        </div>
        {tags.error && <p className="hint">Couldn't load the tag lists ({tags.error}).</p>}
      </form>
      {formError && (
        <p className="banner banner-error" role="alert">
          <AlertIcon />
          <span className="banner-body">{formError}</span>
        </p>
      )}
      {unavailable && (
        <div className="sending-off">
          <p id="sending-off">You can't send questions right now.</p>
          {/* In a conversation the notice at the top of the page, with the same button, may be out of view. */}
          {turns.length > 0 && (
            <button
              type="button"
              className="button button-ghost"
              aria-disabled={checking}
              onClick={() => !checking && onUnavailable?.()}
            >
              {checking ? "Checking…" : "Check again"}
            </button>
          )}
        </div>
      )}
      {/* Always shown, on every screen size. */}
      <p className="ai-notice">
        AI answers can be wrong. Check the cited passage before you rely on one.
      </p>
    </div>
  );

  if (turns.length === 0) {
    return (
      <div className="chat-home">
        <div className="home-hero">
          <h2>What would you like to know?</h2>
          <p>Every answer cites the passages it came from.</p>
        </div>
        {composer}
        <ul className="suggestions" aria-label="Example questions">
          {exampleQuestions(filters, tags.categories).map(({ icon: Icon, ...example }) => (
            <li key={example.title}>
              <button type="button" className="suggestion" onClick={() => pickExample({ icon: Icon, ...example })}>
                <span className="suggestion-icon">
                  <Icon />
                </span>
                <span className="suggestion-title">{example.title}</span>
                <span className="suggestion-text">{example.question}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }

  return (
    <div className="chat-thread">
      <div className="thread">
        {turns.map((turn) => (
          <ChatTurn
            key={turn.id}
            turn={turn}
            categories={tags.categories}
            onCancel={() => controller.current?.abort()}
            onRetry={(request) => void send(request)}
            canRetry={!waiting && !unavailable}
            showTechnical={showTechnical}
            defaultPassages={defaultPassages}
          />
        ))}
      </div>
      <div className="dock">{composer}</div>
    </div>
  );
}
