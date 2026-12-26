// Response bodies of the HTTP API, mirroring src/rag/api/schemas.py. Keep the two in step.

export interface HealthResponse {
  status: "ok" | "unavailable";
  // Given only to a signed-in user; signed out, /health says only ok or unavailable.
  llm_model?: string;
  embedding_model?: string;
  passages_per_question?: number; // how many a question gets when it doesn't say (depends on the answering model)
  problems: string[]; // one plain-English line per problem; empty when status is "ok" (getHealth fills it in)
}

/** POST /auth/login and GET /auth/me: who is signed in. */
export interface CurrentUser {
  username: string;
  display_name: string;
  role: "user" | "admin";
  must_change_password?: boolean; // signed in with a temporary password: the server allows nothing else until it is changed
}

/** GET /users (admin): one account. Never includes anything about its password. */
export interface UserRecord {
  id: number;
  username: string;
  display_name: string;
  role: "user" | "admin";
  active: boolean;
  created_at: string | null;
  last_login_at: string | null;
  temporary_password_expires_at?: string | null; // set until the user has chosen their own password
}

/** POST /users and POST /users/{id}/temporary-password: the only time the server gives this password. */
export interface TemporaryPassword {
  user: UserRecord;
  temporary_password: string;
}

/** PATCH /users/{id}: what to change (at least one). */
export interface UserChange {
  display_name?: string;
  role?: "user" | "admin";
  active?: boolean;
}

/** What one ingestion run did; each list holds paths relative to the documents folder. */
export interface IngestReport {
  added: string[];
  updated: string[];
  unchanged: string[];
  removed: string[];
  no_text: string[]; // files with no extractable text (e.g. scanned PDFs), skipped
  failed: Array<{ source: string; reason: string }>; // files that couldn't be indexed; the others were
  kept: string[]; // files not found whose passages were kept: their folder is missing, empty or unreadable
  chunks_stored: number;
}

export interface IngestJob {
  job_id: string;
  status: "running" | "succeeded" | "failed";
  started_at: string; // ISO 8601, UTC
  finished_at: string | null;
  report: IngestReport | null; // set when status is "succeeded"
  error: string | null; // set when status is "failed"
}

export interface ChatRequest {
  question: string; // 1–2000 characters after trimming
  product?: string; // optional filters (codes from the master lists); leave out for "no filter"
  version?: string;
  doc_type?: string;
  tags?: Record<string, string[]>; // extra category key -> codes: every category must match, any of its codes
  k?: number; // passages to retrieve, 1–20; left out, the server's passages_per_question
  history?: HistoryTurn[]; // the open chat's last answered turns, oldest first (MAX_HISTORY_TURNS at most)
}

/** An earlier question of the same chat and the answer it got: how the server understands a follow-up. */
export interface HistoryTurn {
  question: string;
  answer: string; // cut to MAX_HISTORY_ANSWER characters
  products?: string[]; // the products its answer was searched in, so follow-ups stay there; not the filter's
}

// The same limits as ChatRequest.history in src/rag/api/schemas.py (4 turns; answers up to 4,000 characters there,
// so 2,000 here leaves room and is plenty to tell what "it" or "that version" refers to).
export const MAX_HISTORY_TURNS = 4;
export const MAX_HISTORY_ANSWER = 2000;

export interface ChatSource {
  number: number; // matches the [n] citations in the answer
  source: string | null;
  product: string | null;
  version: string | null;
  doc_type: string | null;
  page: number | null;
  distance: number | null; // cosine distance: 0 = same meaning, larger = less related; null for a comparison's sources
  excerpt: string; // the whole passage the model was given
}

/** The releases a version comparison covered (set only for comparison answers). */
export interface ComparisonScope {
  from: string;
  to: string;
  versions_covered: string[]; // releases in the range that had release notes
  versions_missing: string[]; // releases in the range not covered: no release note, or not prepared yet
}

/** The products an ordinary answer was searched in; nothing from another product was looked at. */
export interface ProductScope {
  products: { code: string; label: string }[];
  chosen_by: "filter" | "question" | "conversation"; // conversation: the earlier question a follow-up refers to
  overruled: string[]; // products the question names that the Product filter overruled
  unrecognised: string[]; // products the question also names that aren't in the master list
}

export interface ChatResponse {
  answer: string;
  no_answer: boolean; // true when the documents don't contain the answer; sources is then empty
  sources: ChatSource[];
  model: string;
  model_used?: boolean; // false when no model wrote the answer (a comparison listed from its prepared changes)
  elapsed_ms: number;
  comparison?: ComparisonScope | null; // set when the question was answered as a version comparison
  product_scope?: ProductScope | null; // null: the whole library, a comparison, or a question back
  question_version?: string | null; // the version named in the question and searched, without a Version filter
  version_overruled?: string | null; // another version the question names, which the Version filter overruled
  // Set when a follow-up (sent with history) was rewritten into a complete question: what was searched and answered.
  standalone_question?: string | null;
}

// The document library (src/rag/api/documents.py, src/rag/dms/).

export type DocumentStatus = "pending" | "processing" | "indexed" | "failed";

export interface DocumentRecord {
  id: string;
  source: string; // path in the documents folder, as in a chat source
  filename: string; // the name to show: the uploaded file's own name
  product: string | null; // null only for files found higher up the folder tree
  version: string | null;
  doc_type: string | null;
  content_type: string;
  size_bytes: number;
  file_hash: string;
  origin: "upload" | "folder"; // folder: found in the documents folder, not uploaded here
  status: DocumentStatus;
  error: string | null; // set when status is "failed"
  chunk_count: number | null; // passages in the index, once indexed
  added_at: string; // ISO 8601, UTC
  indexed_at: string | null;
  tags: DocumentTag[]; // its extra tags (product, version and doc_type are the fields above)
  unlisted: string[]; // "product", "version" or "doc_type" when its value isn't in the master list
}

export interface UploadedDocument extends DocumentRecord {
  ingest_job_id: string | null; // the indexing job this upload started; null when it couldn't start one
}

/** Where an upload looks different from the values chosen for it (a warning: the administrator decides). */
export interface Mismatch {
  field: "product" | "version" | "doc_type";
  message: string;
  suggested: string | null; // the code the file points at, when there is exactly one
}

export interface UploadFields {
  product: string; // codes from the master lists
  version: string;
  docType: string;
  tagIds?: number[]; // extra tags: tag value ids
}

// Master data for tags (src/rag/api/tags.py, src/rag/dms/tags.py).

/** The keys of the three built-in categories: the document's folders and fields. */
export const BUILTIN_KEYS = ["product", "version", "doc_type"] as const;
export type BuiltinKey = (typeof BUILTIN_KEYS)[number];

export interface TagValue {
  id: number;
  code: string; // stable: what documents store (for a built-in category, the folder name)
  label: string; // the name to show
  active: boolean; // false = retired: no new use, still shown and still filtering
}

export interface TagCategory {
  key: string; // product, version, doc_type, or an extra category's key
  label: string;
  builtin: boolean;
  multiple: boolean; // whether a document may have several values
  values: TagValue[]; // active and retired, in sort order
}

/** One of a document's extra tags. */
export interface DocumentTag {
  id: number; // the tag value's id
  category: string; // the extra category's key
  code: string;
  label: string;
  active: boolean;
}

export interface NewTagCategory {
  key: string;
  label: string;
  multiple: boolean;
}

export interface NewTagValue {
  code: string;
  label: string;
}

/** Only the fields given change; a code never changes. */
export interface TagValueChange {
  label?: string;
  active?: boolean;
  sort_order?: number;
}

/** A release note whose changes are not extracted yet (GET /comparison/status). */
export interface PendingNote {
  source: string;
  version: string;
  reason: string;
  estimated_cost: number; // US dollars
}

export interface PrepareFileResult {
  source: string;
  changes: number;
  platforms: number;
  dropped: number;
  error: string | null; // a fixed sentence from the server, never an exception's text
  input_tokens: number; // Claude usage for this file, retries included
  output_tokens: number;
}

export interface PrepareJob {
  job_id: string;
  status: "running" | "succeeded" | "failed";
  done: number;
  total: number;
  results: PrepareFileResult[];
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface ComparisonStatus {
  pending: PendingNote[];
  total_estimated_cost: number;
  last_job: PrepareJob | null;
}

/** GET /architecture (administrators): fixed text about how the app works, written in src/rag/api/architecture.py. */
export type BuildStatus = "built" | "partial" | "planned" | "not_built";

/** What the page tells about anything that can be selected. */
export interface Explained {
  id: string;
  name: string;
  tagline: string;
  status: BuildStatus;
  what: string;
  why: string;
  how: string[];
  receives: string;
  produces: string;
  files: string[];
}

export interface ArchitectureComponent extends Explained {
  connections: { to: string; how: string }[]; // `to` is another component's id
}

export interface ArchitectureFeature {
  name: string;
  status: BuildStatus;
  note: string;
}

/** A small table; the first cell of a row names it. */
export interface ArchitectureGrid {
  title: string;
  columns: string[];
  rows: string[][];
}

/** An example folder tree, listed top to bottom, with what each level means. */
export interface ArchitectureFolders {
  title: string;
  intro: string;
  tree: { depth: number; name: string; note: string }[];
  lines: string[];
}

/** A section that explains a process step by step. */
export interface ArchitectureFlow {
  id: string;
  name: string;
  intro: string;
  steps: (Explained & { example: string })[];
  safeguards: { problem: string; handling: string }[];
  folders: ArchitectureFolders | null;
  grids: ArchitectureGrid[];
  features: ArchitectureFeature[]; // what is missing or limited
}

export interface ArchitectureTable {
  name: string;
  tagline: string;
  what: string;
  why: string;
  columns: { name: string; note: string }[];
  links: { to: string; kind: "foreign_key" | "same_value"; how: string }[]; // `to` is another table's name
  written_by: string;
  read_by: string;
  files: string[];
}

export interface ArchitectureDatabase {
  intro: string;
  groups: { name: string; tables: ArchitectureTable[] }[]; // in a group, each table is linked to the next
  notes: { title: string; lines: string[] }[];
}

export interface ArchitectureLayer {
  name: string;
  components: ArchitectureComponent[];
}

export interface Architecture {
  sections: { id: string; name: string }[]; // the menu: overview, a flow's id or database
  overview: {
    summary: string[];
    layers: ArchitectureLayer[]; // the diagram's rows, top to bottom
    outside: string[]; // what is sent to services outside our server
    features: ArchitectureFeature[];
  };
  flows: ArchitectureFlow[];
  database: ArchitectureDatabase;
}
