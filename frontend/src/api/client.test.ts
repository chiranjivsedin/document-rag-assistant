import { describe, expect, it, vi } from "vitest";

import {
  addTagCategory,
  addTagValue,
  ApiError,
  ApiUnreachableError,
  deleteDocument,
  deleteTagValue,
  getTags,
  setDocumentTags,
  updateTagValue,
  documentFileUrl,
  errorDetail,
  addUser,
  changeOwnPassword,
  changeUser,
  getCurrentUser,
  getHealth,
  listUsers,
  setUserPassword,
  startPrepare,
  getIngestJob,
  onSessionEnded,
  signIn,
  signOut,
  listDocuments,
  postChat,
  startIngest,
  uploadDocument,
} from "./client";

const OK = { status: "ok", llm_model: "gemma3:4b", embedding_model: "nomic-embed-text", problems: [] };
const DOWN = {
  status: "unavailable",
  llm_model: "gemma3:4b",
  embedding_model: "nomic-embed-text",
  problems: ["Can't reach Ollama at http://127.0.0.1:11434. Is it running? Start Ollama, or check OLLAMA_BASE_URL."],
};

function respond(status: number, body?: unknown) {
  const fetch = vi.fn(async () =>
    body === undefined ? new Response(null, { status }) : Response.json(body, { status }),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("getHealth", () => {
  it("returns the body on 200 and calls the relative /health URL", async () => {
    const fetch = respond(200, OK);
    expect(await getHealth()).toEqual(OK);
    expect(fetch).toHaveBeenCalledWith("/health", expect.anything());
  });

  it("treats 503 as an answer listing the problems, not as an error", async () => {
    respond(503, DOWN);
    expect(await getHealth()).toEqual(DOWN);
  });

  it("throws ApiError with the server's detail for other statuses", async () => {
    respond(404, { detail: "Not Found" });
    const error = await getHealth().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, detail: "Not Found" });
  });

  it("reports the API as unreachable when fetch fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    await expect(getHealth()).rejects.toBeInstanceOf(ApiUnreachableError);
  });

  it("reports the API as unreachable when the dev proxy answers 502 with no body (uvicorn not running)", async () => {
    respond(502); // what Vite's proxy actually returns on ECONNREFUSED
    await expect(getHealth()).rejects.toBeInstanceOf(ApiUnreachableError);
  });

  it("keeps a real 502 from the API (it has a JSON detail) as an ApiError", async () => {
    respond(502, { detail: "The model service failed: out of memory" });
    await expect(getHealth()).rejects.toMatchObject({ status: 502, detail: "The model service failed: out of memory" });
  });
});

describe("postChat", () => {
  const ANSWER = { answer: "A [1].", no_answer: false, sources: [], model: "gemma3:4b", elapsed_ms: 1200 };

  it("POSTs the request as JSON to /chat and returns the answer", async () => {
    const fetch = respond(200, ANSWER);
    expect(await postChat({ question: "Q?", version: "16.2", k: 3 })).toEqual(ANSWER);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/chat");
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(init.body as string)).toEqual({ question: "Q?", version: "16.2", k: 3 });
  });

  it("throws ApiError with the detail for error statuses", async () => {
    respond(503, { detail: "A model service or the database stopped responding. Check GET /health." });
    await expect(postChat({ question: "Q?" })).rejects.toMatchObject({
      status: 503,
      detail: "A model service or the database stopped responding. Check GET /health.",
    });
  });

  it("passes a cancellation through as an abort, not as 'unreachable'", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Promise.reject(new DOMException("Aborted", "AbortError"))),
    );
    const controller = new AbortController();
    controller.abort();
    const error = await postChat({ question: "Q?" }, controller.signal).catch((e: unknown) => e);
    expect(error).not.toBeInstanceOf(ApiUnreachableError);
    expect((error as DOMException).name).toBe("AbortError");
  });
});

describe("ingestion", () => {
  const JOB = {
    job_id: "abc",
    status: "running",
    started_at: "2026-10-29T10:15:00Z",
    finished_at: null,
    report: null,
    error: null,
  };

  it("startIngest POSTs with no body and returns the new job on 202", async () => {
    const fetch = respond(202, JOB);
    expect(await startIngest()).toEqual({ kind: "started", job: JOB });
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/documents/ingest");
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
  });

  it("startIngest turns a 409 into the running job to follow", async () => {
    respond(409, { detail: "An ingestion job is already running.", job_id: "running-job" });
    expect(await startIngest()).toEqual({ kind: "already-running", jobId: "running-job" });
  });

  it("startIngest throws for a 409 without a job id, and for other errors", async () => {
    respond(409, { detail: "Conflict" });
    await expect(startIngest()).rejects.toMatchObject({ status: 409, detail: "Conflict" });
    respond(503, { detail: "Can't connect to the database." });
    await expect(startIngest()).rejects.toMatchObject({ status: 503 });
  });

  it("getIngestJob reads the job and escapes the id in the URL", async () => {
    const fetch = respond(200, JOB);
    expect(await getIngestJob("a/b")).toEqual(JOB);
    expect((fetch.mock.calls[0] as unknown as [string])[0]).toBe("/documents/ingest/a%2Fb");
  });

  it("getIngestJob throws ApiError 404 for an unknown job", async () => {
    respond(404, { detail: "Unknown ingestion job." });
    const error = await getIngestJob("gone").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404 });
  });
});

describe("errorDetail", () => {
  it("passes a plain detail through", () => {
    expect(errorDetail({ detail: "Internal server error." }, 500)).toBe("Internal server error.");
  });

  it("summarises FastAPI's 422 field errors", () => {
    const body = {
      detail: [
        { type: "less_than_equal", loc: ["body", "k"], msg: "Input should be less than or equal to 20" },
        { type: "missing", loc: ["body", "question"], msg: "Field required" },
      ],
    };
    expect(errorDetail(body, 422)).toBe("k: Input should be less than or equal to 20; question: Field required");
  });

  it("falls back to the status when there is no detail", () => {
    expect(errorDetail(undefined, 502)).toBe("Request failed with status 502");
  });
});

describe("document library", () => {
  const DOC = { id: "id 1", filename: "a.md", status: "pending" };

  it("listDocuments returns the documents array", async () => {
    const fetch = respond(200, { documents: [DOC] });
    expect(await listDocuments()).toEqual([DOC]);
    expect(fetch).toHaveBeenCalledWith("/documents", expect.anything());
  });

  it("listDocuments refuses a body without a documents list", async () => {
    respond(200, { answer: "not a list" });
    await expect(listDocuments()).rejects.toMatchObject({ detail: "The document list came back in an unexpected form." });
  });

  it("uploadDocument posts multipart form data and lets the browser set its Content-Type", async () => {
    const fetch = respond(201, { ...DOC, ingest_job_id: "job-1" });
    const file = new File(["# hi"], "a.md");
    expect(await uploadDocument(file, { product: "acme", version: "1.0", docType: "notes" })).toMatchObject({ ingest_job_id: "job-1" });
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, init.headers]).toEqual(["/documents", "POST", undefined]);
    const form = init.body as FormData;
    expect([form.get("file"), form.get("product"), form.get("version"), form.get("doc_type")]).toEqual([file, "acme", "1.0", "notes"]);
  });

  it("uploadDocument turns a refusal into ApiError with the server's reason", async () => {
    respond(413, { detail: "The file is larger than the 50 MB limit." });
    await expect(uploadDocument(new File(["x"], "a.md"), { product: "a", version: "1", docType: "n" })).rejects.toMatchObject({
      status: 413,
      detail: "The file is larger than the 50 MB limit.",
    });
  });

  it("deleteDocument succeeds on 204 and escapes the id", async () => {
    const fetch = respond(204);
    await deleteDocument("id 1");
    expect(fetch).toHaveBeenCalledWith("/documents/id%201", expect.objectContaining({ method: "DELETE" }));
  });

  it("deleteDocument reports a part-way failure with the server's explanation", async () => {
    respond(503, { detail: "The original file was deleted, but …", file_deleted: true, chunks_deleted: false, record_deleted: false });
    await expect(deleteDocument("x")).rejects.toMatchObject({ status: 503, detail: "The original file was deleted, but …" });
  });

  it("documentFileUrl builds the open and download links", () => {
    expect(documentFileUrl("id 1")).toBe("/documents/id%201/file");
    expect(documentFileUrl("id 1", true)).toBe("/documents/id%201/file?download=true");
  });
});

describe("tags", () => {
  const CATEGORIES = [
    { key: "product", label: "Product", builtin: true, multiple: false,
      values: [{ id: 1, code: "content-management", label: "Content Management", active: true }] },
  ];

  function headersOf(fetch: ReturnType<typeof respond>, call = 0): Headers {
    const init = fetch.mock.calls[call] as unknown as [string, RequestInit];
    return new Headers(init[1].headers);
  }

  it("getTags returns the categories and sends no admin key", async () => {
    const fetch = respond(200, { categories: CATEGORIES });
    expect(await getTags()).toEqual(CATEGORIES);
    expect(fetch).toHaveBeenCalledWith("/tags", expect.anything());
    expect(headersOf(fetch).has("X-Admin-Key")).toBe(false);
  });

  it("getTags refuses a body without a categories list", async () => {
    respond(200, { answer: "not tags" });
    await expect(getTags()).rejects.toMatchObject({ detail: "The tag lists came back in an unexpected form." });
  });

  it("uploadDocument sends each extra tag as a repeated tag field, and no admin key", async () => {
    const fetch = respond(201, { id: "x", ingest_job_id: null });
    await uploadDocument(new File(["x"], "a.md"), { product: "p", version: "1", docType: "t", tagIds: [4, 9] });
    const [, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.body as FormData).getAll("tag")).toEqual(["4", "9"]);
    expect(init.headers).toBeUndefined();
  });

  it("setDocumentTags PUTs the value ids as JSON", async () => {
    const fetch = respond(200, { id: "id 1", tags: [] });
    expect(await setDocumentTags("id 1", [3, 5])).toEqual({ id: "id 1", tags: [] });
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, init.body]).toEqual(["/documents/id%201/tags", "PUT", JSON.stringify({ value_ids: [3, 5] })]);
    expect(headersOf(fetch).has("X-Admin-Key")).toBe(false);
  });

  it("tag list changes send JSON and no admin key (the session's role decides)", async () => {
    const fetch = respond(201, { key: "module" });
    await addTagCategory({ key: "module", label: "Module", multiple: true });
    await addTagValue("module", { code: "workflow", label: "Workflow" });
    await updateTagValue(7, { active: false });
    const calls = fetch.mock.calls as unknown as Array<[string, RequestInit]>;
    expect(calls.map(([url, init]) => [url, init.method, init.body])).toEqual([
      ["/tags/categories", "POST", JSON.stringify({ key: "module", label: "Module", multiple: true })],
      ["/tags/categories/module/values", "POST", JSON.stringify({ code: "workflow", label: "Workflow" })],
      ["/tags/values/7", "PATCH", JSON.stringify({ active: false })],
    ]);
    for (let call = 0; call < 3; call++) expect(headersOf(fetch, call).has("X-Admin-Key")).toBe(false);
  });

  it("deleteTagValue succeeds on 204 and reports a value in use", async () => {
    const fetch = respond(204);
    await deleteTagValue(7);
    expect(fetch).toHaveBeenCalledWith("/tags/values/7", expect.objectContaining({ method: "DELETE" }));
    respond(409, { detail: "'24.4' is in use, so it can only be retired." });
    await expect(deleteTagValue(7)).rejects.toMatchObject({ status: 409 });
  });
});

describe("signing in", () => {
  const ME = { username: "asha", display_name: "Asha Rao", role: "user" };

  it("getHealth accepts the signed-out answer, which has only a status", async () => {
    respond(200, { status: "ok" });
    expect(await getHealth()).toEqual({ status: "ok", problems: [] });
    respond(503, { status: "unavailable" });
    expect(await getHealth()).toEqual({ status: "unavailable", problems: [] });
  });

  it("getCurrentUser returns the user, or null when nobody is signed in", async () => {
    const fetch = respond(200, ME);
    expect(await getCurrentUser()).toEqual(ME);
    expect(fetch).toHaveBeenCalledWith("/auth/me", expect.anything());
    respond(401, { detail: "Sign in required." });
    expect(await getCurrentUser()).toBeNull();
    respond(503, { detail: "Sign-in is unavailable right now. Try again shortly." });
    await expect(getCurrentUser()).rejects.toMatchObject({ status: 503 });
    respond(200, { something: "else" });
    await expect(getCurrentUser()).rejects.toBeInstanceOf(ApiError);
  });

  it("signIn posts the username and password as JSON and returns the user", async () => {
    const fetch = respond(200, ME);
    expect(await signIn("asha", "correct horse battery")).toEqual(ME);
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/auth/login");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ username: "asha", password: "correct horse battery" });
    expect(url).not.toContain("correct"); // never in the URL
  });

  it("signIn turns a refusal into an ApiError with the server's message", async () => {
    respond(401, { detail: "Wrong username or password." });
    await expect(signIn("asha", "nope")).rejects.toMatchObject({ status: 401, detail: "Wrong username or password." });
  });

  it("signOut accepts 204 and reports anything else", async () => {
    const fetch = respond(204);
    await signOut();
    expect(fetch).toHaveBeenCalledWith("/auth/logout", expect.objectContaining({ method: "POST" }));
    respond(500, { detail: "Something went wrong." });
    await expect(signOut()).rejects.toBeInstanceOf(ApiError);
  });

  it("reports a session ending only for 'Sign in required.', never for a refused sign-in", async () => {
    const ended = vi.fn();
    onSessionEnded(ended);
    try {
      respond(401, { detail: "Missing or wrong admin key." });
      await expect(getTags()).rejects.toBeInstanceOf(ApiError);
      respond(401, { detail: "Wrong username or password." });
      await expect(signIn("asha", "nope")).rejects.toBeInstanceOf(ApiError);
      expect(ended).not.toHaveBeenCalled();

      respond(401, { detail: "Sign in required." });
      await expect(listDocuments()).rejects.toMatchObject({ status: 401, detail: "Sign in required." });
      expect(ended).toHaveBeenCalledTimes(1);
    } finally {
      onSessionEnded(null);
    }
  });
});

describe("users", () => {
  const USER = { id: 2, username: "asha", display_name: "Asha Rao", role: "user", active: true,
                 created_at: null, last_login_at: null };

  function sent(fetch: ReturnType<typeof respond>, call = 0) {
    const [url, init] = fetch.mock.calls[call] as unknown as [string, RequestInit];
    return [url, init.method, init.body === undefined ? undefined : JSON.parse(String(init.body))];
  }

  it("listUsers reads the list and refuses an unexpected answer", async () => {
    respond(200, { users: [USER] });
    expect(await listUsers()).toEqual([USER]);
    respond(200, { something: "else" });
    await expect(listUsers()).rejects.toBeInstanceOf(ApiError);
    respond(403, { detail: "Only an administrator can do this." });
    await expect(listUsers()).rejects.toMatchObject({ status: 403, detail: "Only an administrator can do this." });
  });

  it("sends each change to its endpoint as JSON", async () => {
    let fetch = respond(201, USER);
    await addUser({ username: "asha", display_name: "Asha Rao", role: "user", password: "first password!" });
    expect(sent(fetch)).toEqual(["/users", "POST",
      { username: "asha", display_name: "Asha Rao", role: "user", password: "first password!" }]);
    fetch = respond(200, USER);
    await changeUser(2, { active: false });
    expect(sent(fetch)).toEqual(["/users/2", "PATCH", { active: false }]);
    fetch = respond(204);
    await setUserPassword(2, "new password here");
    expect(sent(fetch)).toEqual(["/users/2/password", "PUT", { password: "new password here" }]);
    fetch = respond(204);
    await changeOwnPassword("old password", "new password here");
    expect(sent(fetch)).toEqual(["/auth/password", "PUT",
      { current_password: "old password", new_password: "new password here" }]);
    fetch = respond(202, { job_id: "j1" });
    expect(await startPrepare()).toEqual({ job_id: "j1" });
    expect(sent(fetch)).toEqual(["/comparison/prepare", "POST", undefined]);
  });

  it("passwords never go in the URL", async () => {
    const fetch = respond(204);
    await setUserPassword(2, "secret password 1");
    await changeOwnPassword("secret password 0", "secret password 1");
    for (const [url] of fetch.mock.calls as unknown as Array<[string]>) expect(url).not.toContain("secret");
  });

  it("reports the server's reason for a refused change", async () => {
    respond(409, { detail: "You can't remove your own administrator role or disable your own account." });
    await expect(changeUser(1, { role: "user" })).rejects.toMatchObject({ status: 409 });
    respond(400, { detail: "Your current password is wrong." });
    await expect(changeOwnPassword("x", "new password here")).rejects.toMatchObject({
      status: 400, detail: "Your current password is wrong." });
  });
});
