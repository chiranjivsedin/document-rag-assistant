// Small fetch wrapper for the RAG API. URLs are relative: Vite's dev proxy (vite.config.ts) forwards them to uvicorn.

import type {
  Architecture,
  ChatRequest,
  CurrentUser,
  ChatResponse,
  ComparisonStatus,
  DocumentRecord,
  HealthResponse,
  IngestJob,
  Mismatch,
  NewTagCategory,
  NewTagValue,
  PrepareJob,
  TagCategory,
  TagValue,
  TagValueChange,
  UploadedDocument,
  UploadFields,
  TemporaryPassword,
  UserChange,
  UserRecord,
} from "./types";

/** The API answered with an error status; `detail` is its message (or a summary of FastAPI's 422 field errors). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
  ) {
    super(`HTTP ${status}: ${detail}`);
    this.name = "ApiError";
  }
}

/** The uploaded file looks different from the values chosen for it; nothing was stored. */
export class MismatchError extends Error {
  constructor(readonly mismatches: Mismatch[]) {
    super(mismatches.map((mismatch) => mismatch.message).join(" "));
    this.name = "MismatchError";
  }
}

/** The API could not be reached at all (server not running, proxy failure, network down). */
export class ApiUnreachableError extends Error {
  constructor(cause: unknown) {
    super("Can't reach the API. Is it running on 127.0.0.1:8000?", { cause });
    this.name = "ApiUnreachableError";
  }
}

/** The server's answer to a request made without a valid session (expired, signed out elsewhere, user disabled). */
export const SIGN_IN_REQUIRED = "Sign in required.";

let sessionEnded: (() => void) | null = null;

/**
 * Call `handler` whenever a request is refused because nobody is signed in (see useAuth). Other refusals, such as a
 * wrong password at sign-in (401) or an ordinary user's 403, are ordinary errors for their own screen.
 */
export function onSessionEnded(handler: (() => void) | null) {
  sessionEnded = handler;
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    // Same-origin requests carry the session cookie (HttpOnly: this code never sees it).
    response = await fetch(path, init);
  } catch (error) {
    if (init?.signal?.aborted) throw error; // the caller cancelled; not a connection problem
    throw new ApiUnreachableError(error);
  }
  if (response.status === 401 && sessionEnded && path !== "/auth/login") {
    const detail = errorDetail(await readJson(response.clone()), 401);
    if (detail === SIGN_IN_REQUIRED) sessionEnded();
  }
  return response;
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined; // e.g. the dev proxy's empty 502 when uvicorn is down
  }
}

/** Turn an error body into one line: FastAPI uses {"detail": "..."}, or a list of field errors for 422. */
export function errorDetail(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item: { loc?: unknown[]; msg?: string }) => {
        const field = item.loc?.filter((part) => part !== "body").join(".");
        return field ? `${field}: ${item.msg}` : (item.msg ?? "invalid input");
      })
      .join("; ");
  }
  return `Request failed with status ${status}`;
}

/** GET /health. A 503 is a normal answer here (it lists the problems), so only other statuses throw. */
export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await send("/health", { signal });
  const body = await readJson(response);
  if ((response.ok || response.status === 503) && isHealthResponse(body)) {
    return { ...body, problems: body.problems ?? [] }; // signed out, the server leaves the details out
  }
  throw failure(response, body);
}

/** GET /auth/me: the signed-in user, or null when nobody is (401). */
export async function getCurrentUser(signal?: AbortSignal): Promise<CurrentUser | null> {
  const response = await send("/auth/me", { signal });
  const body = await readJson(response);
  if (response.status === 401) return null;
  if (response.ok && isCurrentUser(body)) return body;
  if (response.ok) throw new ApiError(response.status, "The signed-in user came back in an unexpected form.");
  throw failure(response, body);
}

/** POST /auth/login. A wrong username or password is an ApiError with status 401 and the server's message. */
export async function signIn(username: string, password: string): Promise<CurrentUser> {
  const response = await send("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  const body = await readJson(response);
  if (response.ok && isCurrentUser(body)) return body;
  if (response.ok) throw new ApiError(response.status, "The sign-in answer came back in an unexpected form.");
  throw failure(response, body);
}

/** POST /auth/logout: ends this browser's session and removes its cookie (the server always answers 204). */
export async function signOut(): Promise<void> {
  const response = await send("/auth/logout", { method: "POST" });
  if (response.status === 204) return;
  throw failure(response, await readJson(response));
}

/** POST /chat. Can take a while (retrieval plus a model call); abort `signal` to stop waiting (the server still finishes). */
export async function postChat(request: ChatRequest, signal?: AbortSignal): Promise<ChatResponse> {
  const response = await send("/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    signal,
  });
  const body = await readJson(response);
  if (response.ok) return body as ChatResponse;
  throw failure(response, body);
}

export type IngestStart = { kind: "started"; job: IngestJob } | { kind: "already-running"; jobId: string };

/** POST /documents/ingest. A 409 is not an error here: it names the job that is already running, to follow instead. */
export async function startIngest(signal?: AbortSignal): Promise<IngestStart> {
  const response = await send("/documents/ingest", { method: "POST", signal });
  const body = await readJson(response);
  if (response.ok) return { kind: "started", job: body as IngestJob };
  const runningId = (body as { job_id?: unknown } | undefined)?.job_id;
  if (response.status === 409 && typeof runningId === "string") return { kind: "already-running", jobId: runningId };
  throw failure(response, body);
}

/** GET /documents/ingest/{job_id}. A 404 means the server no longer knows the job (e.g. it was restarted). */
export async function getIngestJob(jobId: string, signal?: AbortSignal): Promise<IngestJob> {
  const response = await send(`/documents/ingest/${encodeURIComponent(jobId)}`, { signal });
  const body = await readJson(response);
  if (response.ok) return body as IngestJob;
  throw failure(response, body);
}

/** GET /documents: every document in the library, most recently added first. */
export async function listDocuments(signal?: AbortSignal): Promise<DocumentRecord[]> {
  const response = await send("/documents", { signal });
  const body = await readJson(response);
  const documents = (body as { documents?: unknown } | undefined)?.documents;
  if (response.ok && Array.isArray(documents)) return documents as DocumentRecord[];
  if (response.ok) throw new ApiError(response.status, "The document list came back in an unexpected form.");
  throw failure(response, body);
}

/**
 * POST /documents (multipart). The server stores the file and starts indexing it when it can; `ingest_job_id` says
 * whether it did. With `check`, a file that looks different from its fields is a MismatchError and isn't stored.
 * The browser sets the multipart Content-Type (with its boundary) itself.
 */
export async function uploadDocument(
  file: File,
  fields: UploadFields,
  { check = false }: { check?: boolean } = {},
): Promise<UploadedDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("product", fields.product);
  form.append("version", fields.version);
  form.append("doc_type", fields.docType);
  for (const id of fields.tagIds ?? []) form.append("tag", String(id));
  if (check) form.append("check_classification", "true");
  const response = await send("/documents", { method: "POST", body: form });
  const body = await readJson(response);
  if (response.ok) return body as UploadedDocument;
  const mismatches = (body as { mismatches?: unknown } | undefined)?.mismatches;
  if (response.status === 409 && Array.isArray(mismatches)) throw new MismatchError(mismatches as Mismatch[]);
  throw failure(response, body);
}

/** DELETE /documents/{id}: 204 when the file, its passages and its record are all gone. */
export async function deleteDocument(id: string, signal?: AbortSignal): Promise<void> {
  const response = await send(`/documents/${encodeURIComponent(id)}`, { method: "DELETE", signal });
  if (response.status === 204) return;
  throw failure(response, await readJson(response));
}

/** PUT /documents/{id}/tags (admin): replace the document's extra tags. */
export async function setDocumentTags(id: string, valueIds: number[], signal?: AbortSignal): Promise<DocumentRecord> {
  const response = await send(`/documents/${encodeURIComponent(id)}/tags`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ value_ids: valueIds }),
    signal,
  });
  const body = await readJson(response);
  if (response.ok) return body as DocumentRecord;
  throw failure(response, body);
}

/** GET /tags: every category with all its values (active and retired), built-ins first. Any signed-in user. */
export async function getTags(signal?: AbortSignal): Promise<TagCategory[]> {
  const response = await send("/tags", { signal });
  const body = await readJson(response);
  const categories = (body as { categories?: unknown } | undefined)?.categories;
  if (response.ok && Array.isArray(categories)) return categories as TagCategory[];
  if (response.ok) throw new ApiError(response.status, "The tag lists came back in an unexpected form.");
  throw failure(response, body);
}

/**
 * A call that changes something: JSON body (if any), the session cookie as always. Administrator calls answer 403
 * "Only an administrator can do this." to anyone else.
 */
async function sendJson(path: string, method: string, payload?: unknown): Promise<unknown> {
  const headers: Record<string, string> = {};
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  const response = await send(path, {
    method,
    headers,
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  if (response.status === 204) return undefined;
  const body = await readJson(response);
  if (response.ok) return body;
  throw failure(response, body);
}

/** POST /tags/categories (admin): add an extra category. */
export async function addTagCategory(category: NewTagCategory): Promise<TagCategory> {
  return (await sendJson("/tags/categories", "POST", category)) as TagCategory;
}

/** POST /tags/categories/{key}/values (admin): add an active value. */
export async function addTagValue(categoryKey: string, value: NewTagValue): Promise<TagValue> {
  const path = `/tags/categories/${encodeURIComponent(categoryKey)}/values`;
  return (await sendJson(path, "POST", value)) as TagValue;
}

/** PATCH /tags/values/{id} (admin): rename, retire (active: false) or restore a value. */
export async function updateTagValue(id: number, change: TagValueChange): Promise<TagValue> {
  return (await sendJson(`/tags/values/${id}`, "PATCH", change)) as TagValue;
}

/** DELETE /tags/values/{id} (admin): delete a value nothing uses (409 if it is in use: retire it instead). */
export async function deleteTagValue(id: number): Promise<void> {
  await sendJson(`/tags/values/${id}`, "DELETE");
}

/** GET /comparison/status (admin): release notes not yet prepared for version comparison, with a cost estimate. */
export async function getComparisonStatus(signal?: AbortSignal): Promise<ComparisonStatus> {
  const response = await send("/comparison/status", { signal });
  const body = await readJson(response);
  if (response.ok && Array.isArray((body as { pending?: unknown } | undefined)?.pending)) return body as ComparisonStatus;
  if (response.ok) throw new ApiError(response.status, "The comparison status came back in an unexpected form.");
  throw failure(response, body);
}

/** POST /comparison/prepare (admin): start extracting the pending release notes (costs money). */
export async function startPrepare(): Promise<{ job_id: string }> {
  return (await sendJson("/comparison/prepare", "POST")) as { job_id: string };
}

/** GET /users (admin): every user, active ones first. */
export async function listUsers(signal?: AbortSignal): Promise<UserRecord[]> {
  const response = await send("/users", { signal });
  const body = await readJson(response);
  const users = (body as { users?: unknown } | undefined)?.users;
  if (response.ok && Array.isArray(users)) return users as UserRecord[];
  if (response.ok) throw new ApiError(response.status, "The user list came back in an unexpected form.");
  throw failure(response, body);
}

/** POST /users (admin): add a user; the answer has their temporary password. 409 = username taken, 422 = what to fix. */
export async function addUser(user: {
  username: string;
  display_name: string;
  role: "user" | "admin";
}): Promise<TemporaryPassword> {
  return (await sendJson("/users", "POST", user)) as TemporaryPassword;
}

/** PATCH /users/{id} (admin): rename, change the role, disable or enable. 409 = your own account / last admin. */
export async function changeUser(id: number, change: UserChange): Promise<UserRecord> {
  return (await sendJson(`/users/${id}`, "PATCH", change)) as UserRecord;
}

/** POST /users/{id}/temporary-password (admin): a new temporary password; the old one and the user's sessions end. */
export async function resetUserPassword(id: number): Promise<TemporaryPassword> {
  return (await sendJson(`/users/${id}/temporary-password`, "POST")) as TemporaryPassword;
}

/** GET /architecture (admin): how the app works, for the Architecture page. */
export async function getArchitecture(signal?: AbortSignal): Promise<Architecture> {
  const response = await send("/architecture", { signal });
  const body = await readJson(response);
  if (response.ok && Array.isArray((body as Partial<Architecture> | undefined)?.overview?.layers)) {
    return body as Architecture;
  }
  if (response.ok) throw new ApiError(response.status, "The architecture came back in an unexpected form.");
  throw failure(response, body);
}

/** PUT /auth/password: change your own password. 400 = the current one is wrong; other sessions end. */
export async function changeOwnPassword(currentPassword: string, newPassword: string): Promise<void> {
  await sendJson("/auth/password", "PUT", { current_password: currentPassword, new_password: newPassword });
}

/** GET /comparison/prepare/{job_id}. A 404 means the server no longer knows the job (e.g. it was restarted). */
export async function getPrepareJob(jobId: string, signal?: AbortSignal): Promise<PrepareJob> {
  const response = await send(`/comparison/prepare/${encodeURIComponent(jobId)}`, { signal });
  const body = await readJson(response);
  if (response.ok) return body as PrepareJob;
  throw failure(response, body);
}

/** Where the original file is served: shown in the browser, or saved with `download`. A plain link, no fetch. */
export function documentFileUrl(id: string, download = false): string {
  return `/documents/${encodeURIComponent(id)}/file${download ? "?download=true" : ""}`;
}

function failure(response: Response, body: unknown): Error {
  if (response.status >= 500 && body === undefined) {
    return new ApiUnreachableError(`proxy returned ${response.status} without a body`);
  }
  return new ApiError(response.status, errorDetail(body, response.status));
}

function isHealthResponse(body: unknown): body is HealthResponse {
  const value = body as Partial<HealthResponse> | undefined;
  const status = value?.status;
  return (status === "ok" || status === "unavailable") && (value?.problems === undefined || Array.isArray(value.problems));
}

function isCurrentUser(body: unknown): body is CurrentUser {
  const value = body as Partial<CurrentUser> | undefined;
  return typeof value?.username === "string" && typeof value.display_name === "string" && typeof value.role === "string";
}
