import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The FastAPI server (uvicorn rag.api.app:app). Use 127.0.0.1, not localhost: on Windows localhost tries IPv6 first.
const API = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    // The app calls the API with relative URLs; in development Vite forwards these paths to uvicorn,
    // (src/api/proxy.test.ts checks that every path the app calls is listed)
    // so no CORS setup is needed and the same URLs work when the API serves the built files later.
    proxy: {
      "/health": API,
      "/chat": API,
      "/documents": API,
      "/tags": API,
      "/comparison": API,
      "/auth": API,
      "/users": API,
      "/architecture": API,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["src/test-setup.ts"],
    // The default 5 s is too tight for the UI tests that type whole questions key by key when every test file runs
    // at once on a 4-core laptop; a test that hangs still fails.
    testTimeout: 15_000,
  },
});
