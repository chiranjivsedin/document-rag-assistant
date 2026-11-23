// The admin key lives in this tab's session storage only: never in the URL, never in local storage, gone when the
// tab closes. Storage can be unavailable (private windows, blocked site data); the key is then kept in memory.
export const KEY_STORAGE = "rag.adminKey";
export const ADMIN_DISABLED = "Admin is disabled on this server";

export function storedKey(): string | null {
  try {
    return sessionStorage.getItem(KEY_STORAGE);
  } catch {
    return null;
  }
}

export function storeKey(key: string | null) {
  try {
    if (key === null) sessionStorage.removeItem(KEY_STORAGE);
    else sessionStorage.setItem(KEY_STORAGE, key);
  } catch {
    // kept in memory only
  }
}
