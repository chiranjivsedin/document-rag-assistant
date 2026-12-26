import type { FilterSelection } from "../../components/FilterChips";
import type { Turn } from "./ChatTurn";

/**
 * The open chat, kept in this browser tab (sessionStorage), so a page reload or an expired sign-in doesn't lose it.
 * It is gone when the tab is closed, on New chat and on Sign out, and only the user who asked gets it back.
 */
export interface SavedChat {
  turns: Turn[]; // whole requests and responses: citations, scope notes and follow-ups need more than the text
  filters: FilterSelection;
  k: string | null; // passages typed in the settings
}

const KEY = "rag-assistant-chat";
const FORMAT = 1; // raise it when Turn or SavedChat changes shape: a chat saved in another format is dropped

/** The chat this user has open in this tab, or null. Another user's chat, or one that can't be read, is removed. */
export function loadChat(username: string): SavedChat | null {
  try {
    const text = sessionStorage.getItem(KEY);
    if (text === null) return null;
    const saved = JSON.parse(text);
    if (saved?.format === FORMAT && saved.username === username && isChat(saved)) {
      return { turns: saved.turns.map(restored), filters: saved.filters, k: saved.k };
    }
  } catch {
    // storage blocked, or not JSON: start with an empty chat
  }
  clearChat();
  return null;
}

/** Save the chat. When it is too big for the browser's storage (about 5 MB), its oldest questions are left out. */
export function saveChat(username: string, { turns, filters, k }: SavedChat): void {
  for (let first = 0; first < turns.length; first++) {
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ format: FORMAT, username, turns: turns.slice(first), filters, k }));
      return;
    } catch {
      // full (try with one question less) or blocked (every try fails)
    }
  }
  clearChat(); // nothing to save, or nothing fits: an older copy must not come back
}

export function clearChat(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // storage blocked: nothing was saved
  }
}

/** A question still waiting when the page went away: its answer can't reach this page any more. */
function restored(turn: Turn): Turn {
  return turn.status === "waiting" ? { ...turn, status: "interrupted" } : turn;
}

// Checked before use: a damaged chat would otherwise break the page again on every reload.
function isChat(saved: { turns?: unknown; filters?: unknown; k?: unknown }): boolean {
  return (
    Array.isArray(saved.turns) &&
    saved.turns.every(isTurn) &&
    isObject(saved.filters) &&
    Object.values(saved.filters).every(Array.isArray) &&
    (saved.k === null || typeof saved.k === "string")
  );
}

function isTurn(turn: unknown): boolean {
  if (!isObject(turn) || typeof turn.id !== "number") return false;
  if (!isObject(turn.request) || typeof turn.request.question !== "string") return false;
  if (turn.status === "answered") {
    return isObject(turn.response) && typeof turn.response.answer === "string" && Array.isArray(turn.response.sources);
  }
  if (turn.status === "failed") return isObject(turn.error);
  return turn.status === "waiting" || turn.status === "cancelled" || turn.status === "interrupted";
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
