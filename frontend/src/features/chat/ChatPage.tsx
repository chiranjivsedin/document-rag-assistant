import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { postChat } from "../../api/client";
import {
  BUILTIN_KEYS,
  DEFAULT_TOP_K,
  MAX_HISTORY_ANSWER,
  MAX_HISTORY_TURNS,
  type ChatRequest,
  type HistoryTurn,
} from "../../api/types";
import { describeError, isUnavailable, type ErrorText } from "../../components/ErrorMessage";
import { FilterChips, type FilterSelection } from "../../components/FilterChips";
import { AlertIcon, ArrowUpIcon, IndexIcon, SparkIcon, TagIcon } from "../../components/Icons";
import { useTags } from "../tags/useTags";
import { ChatTurn, turnElementId, type Turn } from "./ChatTurn";

const MAX_QUESTION = 2000; // same limit as ChatRequest in src/rag/api/schemas.py
const ALWAYS_SHOWN = [...BUILTIN_KEYS]; // the chips always in the composer; extra categories come via + Filter

/** The example questions on the empty chat, about the version chosen in the filter when there is one. */
function suggestions(version: string | undefined) {
  return [
    {
      icon: TagIcon,
      title: "Deprecated features",
      question: version ? `Which features are deprecated in version ${version}?` : "Which features are deprecated?",
    },
    {
      icon: SparkIcon,
      title: "What's new",
      question: version ? `What is new in version ${version}?` : "What changed in the latest release?",
    },
    {
      icon: IndexIcon,
      title: "Requirements",
      question: version
        ? `What are the system requirements for version ${version}?`
        : "What are the system requirements?",
    },
  ];
}

// The reasons the server gives name services and settings: administrators find them in the notice above the page.
const UNAVAILABLE: ErrorText = {
  title: "Answers are temporarily unavailable",
  detail: "Your question wasn't answered. Try again in a few minutes.",
};

export interface HistoryItem {
  id: number;
  question: string;
}

interface Props {
  onHistoryChange?: (items: HistoryItem[]) => void;
  onUnavailable?: () => void; // a question failed because a service is down
  onAnswered?: () => void;
}

/**
 * The open chat's last answered turns, oldest first, sent with a follow-up so the server can tell what it refers to.
 * Failed, cancelled and waiting questions are left out: they have no answer to refer to.
 */
export function recentTurns(turns: Turn[]): HistoryTurn[] {
  return turns
    .flatMap((turn) => (turn.status === "answered" ? [{ question: turn.request.question, answer: turn.response.answer }] : []))
    .slice(-MAX_HISTORY_TURNS)
    .map((turn) => ({ ...turn, answer: turn.answer.slice(0, MAX_HISTORY_ANSWER) }));
}

/** Ask questions through POST /chat. History lives in memory for this browser session only. */
export function ChatPage({ onHistoryChange, onUnavailable, onAnswered }: Props) {
  const [question, setQuestion] = useState("");
  const [filters, setFilters] = useState<FilterSelection>({}); // category key -> chosen codes; kept for the session
  const tags = useTags();
  const [k, setK] = useState(String(DEFAULT_TOP_K));
  const [formError, setFormError] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]); // oldest first, like a conversation
  const controller = useRef<AbortController | null>(null);
  const nextId = useRef(1);
  const questionBox = useRef<HTMLTextAreaElement>(null);
  const latestId = turns.at(-1)?.id;

  useEffect(() => () => controller.current?.abort(), []);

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
    if (waiting) return;
    const text = question.trim();
    const topK = Number(k);
    if (!text) {
      setFormError("Type a question first.");
      return;
    }
    if (!Number.isInteger(topK) || topK < 1 || topK > 20) {
      setFormError("Top-k must be a whole number from 1 to 20.");
      return;
    }
    setFormError(null);
    const request: ChatRequest = { question: text, k: topK };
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
    // An example question still as it was placed follows the version, so it never asks about another one.
    const placed = suggestions(filters.version?.[0]).findIndex((example) => example.question === question);
    if (placed >= 0) setQuestion(suggestions(next.version?.[0])[placed].question);
    setFilters(next);
  }

  function pickSuggestion(text: string) {
    setQuestion(text);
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
          placeholder={turns.length ? "Ask a follow-up question…" : "Ask about a version, its release notes or deprecated features…"}
        />
        <div className="composer-row">
          <FilterChips
            categories={tags.categories}
            selected={filters}
            onChange={changeFilters}
            alwaysShown={ALWAYS_SHOWN}
            includeRetired
            settings={
              <>
                <label className="settings-field">
                  <span>Passages</span>
                  <input
                    aria-label="Top-k"
                    type="number"
                    value={k}
                    onChange={(e) => setK(e.target.value)}
                    min={1}
                    max={20}
                    step={1}
                  />
                </label>
                <p className="hint">How many passages the answer is based on (1–20).</p>
              </>
            }
          />
          <button type="submit" className="send" aria-label="Ask" disabled={waiting || !question.trim()}>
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
      {/* Always shown, also on narrow screens where the keyboard tip below is hidden. */}
      <p className="ai-notice">
        Answers are written by AI from your indexed documents and can be wrong. Open the cited passage before you rely
        on one.
      </p>
      <p className="composer-note">
        <kbd>Enter</kbd> to send, <kbd>Shift</kbd>+<kbd>Enter</kbd> for a new line.
      </p>
    </div>
  );

  if (turns.length === 0) {
    return (
      <div className="chat-home">
        <div className="home-hero">
          <h2>What would you like to know?</h2>
          <p>
            Ask about versions, release notes and deprecated features. Every answer cites the passages it came from.
          </p>
        </div>
        {composer}
        <ul className="suggestions" aria-label="Example questions">
          {suggestions(filters.version?.[0]).map(({ icon: Icon, title, question: text }) => (
            <li key={title}>
              <button type="button" className="suggestion" onClick={() => pickSuggestion(text)}>
                <span className="suggestion-icon">
                  <Icon />
                </span>
                <span className="suggestion-title">{title}</span>
                <span className="suggestion-text">{text}</span>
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
            canRetry={!waiting}
          />
        ))}
      </div>
      <div className="dock">{composer}</div>
    </div>
  );
}
