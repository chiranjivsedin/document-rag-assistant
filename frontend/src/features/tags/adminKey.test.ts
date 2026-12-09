import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KEY_STORAGE, storedKey, storeKey } from "./adminKey";

const blocked = () => {
  throw new DOMException("blocked", "SecurityError");
};

beforeEach(() => {
  storeKey(null);
  sessionStorage.clear();
});
afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

describe("admin key storage", () => {
  it("keeps the key in session storage", () => {
    storeKey("secret");
    expect(sessionStorage.getItem(KEY_STORAGE)).toBe("secret");
    expect(storedKey()).toBe("secret");
    storeKey(null);
    expect(storedKey()).toBeNull();
  });

  it("keeps the key in memory when storage can't be read or written", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    storeKey("secret");
    expect(storedKey()).toBe("secret");
  });

  it("reuses the key when storage can be read but not written", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    storeKey("secret");
    expect(storedKey()).toBe("secret");
  });
});
