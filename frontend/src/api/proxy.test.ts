import { describe, expect, it } from "vitest";

import config from "../../vite.config.ts?raw";
import client from "./client.ts?raw";

describe("development server", () => {
  // A path missing from the proxy is answered with the web page itself (status 200), not by the API.
  it("forwards every API path the client calls", () => {
    const called = new Set([...client.matchAll(/["`]\/([a-z]+)(?=["`/?$])/g)].map((match) => `/${match[1]}`));
    const forwarded = new Set([...config.matchAll(/"(\/[a-z]+)": API/g)].map((match) => match[1]));
    expect(called.has("/users")).toBe(true); // the pattern really finds the calls
    expect([...called].filter((path) => !forwarded.has(path))).toEqual([]);
  });
});
