import { useMemo, useState } from "react";

import { startIngest } from "../../api/client";
import { BUILTIN_KEYS, type DocumentRecord, type DocumentStatus, type TagCategory } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { FilterChips, type FilterSelection } from "../../components/FilterChips";
import { AlertIcon, CheckIcon, IndexIcon, RetryIcon } from "../../components/Icons";
import { PAGE_SIZES, pageOf, Pagination } from "../../components/Pagination";
import { type DeleteOutcome, DocumentTable } from "./DocumentTable";
import { useTags } from "../tags/useTags";
import { isWaiting, matchesSearch, STATUS_LABELS } from "./format";
import { PrepareBanner } from "./PrepareBanner";
import { UploadCard } from "./UploadCard";
import { useDocuments } from "./useDocuments";

type Notice = { kind: "ok"; text: string } | { kind: "error"; error: ErrorText } | null;

const ALWAYS_SHOWN = [...BUILTIN_KEYS]; // the filter chips always shown; extra categories come via More filters

/** Whether a document has this tag: its folder value for a built-in category, one of its tags for an extra one. */
function hasTag(document: DocumentRecord, category: TagCategory, code: string): boolean {
  if (category.builtin) return document[category.key as "product" | "version" | "doc_type"] === code;
  return (document.tags ?? []).some((tag) => tag.category === category.key && tag.code === code);
}

/**
 * The document library: upload files, see whether each one is indexed, open or download the original, and delete
 * it. `active` is true while this tab is shown: the list loads (again) when the tab is opened, and keeps checking
 * only while it is shown and a document is still waiting to be indexed. Ordinary users get a reading view: search,
 * filter, open and download, without the indexing details.
 */
export function DocumentsPage({
  active,
  canManage = false,
  pollIntervalMs = 3000,
}: {
  active: boolean;
  canManage?: boolean; // administrators: upload, delete, edit tags, run indexing, prepare release notes
  pollIntervalMs?: number;
}) {
  const { state, reload, add, remove, replace } = useDocuments(active, pollIntervalMs);
  const tags = useTags();
  const [tagFilter, setTagFilter] = useState<FilterSelection>({}); // category key -> chosen codes (none = all)
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<DocumentStatus | "all">("all");
  const [notice, setNotice] = useState<Notice>(null);
  const [starting, setStarting] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(PAGE_SIZES[0]);

  const documents = useMemo(() => (state.kind === "loaded" ? state.documents : []), [state]);
  const shown = documents.filter(
    (d) =>
      (statusFilter === "all" || d.status === statusFilter) &&
      matchesSearch(d, search) &&
      // Every filtered category must match, with any of its chosen values.
      tags.categories.every((category) => {
        const codes = tagFilter[category.key] ?? [];
        return codes.length === 0 || codes.some((code) => hasTag(d, category, code));
      }),
  );
  // A page past the end (e.g. after a deletion) shows the last page.
  const current = pageOf(shown, page, pageSize);
  const first = (current.page - 1) * pageSize + 1;
  const counts = {
    total: documents.length,
    indexed: documents.filter((d) => d.status === "indexed").length,
    waiting: documents.filter(isWaiting).length,
    failed: documents.filter((d) => d.status === "failed").length,
  };
  const canIndex = canManage && documents.some((d) => d.status === "pending" || d.status === "failed");

  function deleted({ document, error }: DeleteOutcome) {
    if (error) {
      setNotice({ kind: "error", error: { title: `Couldn't delete ${document.filename}: ${error.title}`, detail: error.detail } });
      reload(); // a deletion that stopped part-way may have changed what is left
    } else {
      remove(document.id);
      setNotice({ kind: "ok", text: `Deleted ${document.filename}.` });
    }
  }

  async function indexWaiting() {
    setStarting(true);
    setNotice(null);
    try {
      const result = await startIngest();
      setNotice({
        kind: "ok",
        text: result.kind === "started" ? "Indexing started." : "Indexing is already running; it picks these up.",
      });
      reload();
    } catch (error) {
      setNotice({ kind: "error", error: describeError(error) });
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="page library-page">
      <section className="hero-card hero-compact">
        <div>
          <h2>Document library</h2>
          <p>
            {canManage
              ? "The documents the assistant answers from. Upload a file to add it, or put files in the server's " +
                "documents folder: they appear here after the next indexing run."
              : "The documents the assistant answers from. Open one to read the passage an answer cites."}
          </p>
        </div>
        {canManage && state.kind === "loaded" && (
          <dl className="library-counts" aria-label="Library summary">
            <div>
              <dt>Documents</dt>
              <dd>{counts.total}</dd>
            </div>
            <div>
              <dt>Indexed</dt>
              <dd>{counts.indexed}</dd>
            </div>
            <div>
              <dt>Waiting</dt>
              <dd>{counts.waiting}</dd>
            </div>
            <div>
              <dt>Failed</dt>
              <dd>{counts.failed}</dd>
            </div>
          </dl>
        )}
      </section>

      {canManage && <PrepareBanner active={active} />}

      {canManage && (
        <UploadCard
          tags={tags}
          onUploaded={(document) => {
            setNotice(null);
            add(document);
            reload();
          }}
        />
      )}

      <section className="panel-card library-card" aria-labelledby="library-heading">
        <div className="library-toolbar">
          <h3 id="library-heading">Documents</h3>
          <div className="library-filters">
            <input
              type="search"
              className="search-field"
              placeholder={
                canManage ? "Search name, path, product, version or type" : "Search name, product, version or type"
              }
              aria-label="Search documents"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(1);
              }}
            />
            {canManage && (
              <select
                className="select-field"
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(event) => {
                  setStatusFilter(event.target.value as DocumentStatus | "all");
                  setPage(1);
                }}
              >
                <option value="all">All statuses</option>
                {(Object.keys(STATUS_LABELS) as DocumentStatus[]).map((status) => (
                  <option key={status} value={status}>
                    {STATUS_LABELS[status]}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className="button button-ghost button-small"
              onClick={reload}
              disabled={state.kind === "loading" || (state.kind === "loaded" && state.refreshing)}
            >
              <RetryIcon />
              Refresh
            </button>
            {canIndex && (
              <button type="button" className="button button-primary button-small" onClick={indexWaiting} disabled={starting}>
                <IndexIcon />
                {starting ? "Starting…" : "Index pending documents"}
              </button>
            )}
          </div>
        </div>
        <FilterChips
          label="Filter documents"
          categories={tags.categories}
          selected={tagFilter}
          onChange={(selection) => {
            setTagFilter(selection);
            setPage(1);
          }}
          alwaysShown={ALWAYS_SHOWN}
          includeRetired
        />

        <div aria-live="polite">
          {notice?.kind === "ok" && (
            <p className="banner banner-ok" role="status">
              <CheckIcon />
              <span className="banner-body">{notice.text}</span>
            </p>
          )}
        </div>
        {notice?.kind === "error" && <ErrorMessage error={notice.error} />}
        {state.kind === "loaded" && state.refreshError && (
          <p className="banner banner-warn">
            <AlertIcon />
            <span className="banner-body">
              Couldn't refresh the list ({state.refreshError.title}: {state.refreshError.detail}). Showing the last one.
            </span>
          </p>
        )}

        {(state.kind === "idle" || state.kind === "loading") && (
          <p className="empty-note" role="status">
            Loading documents…
          </p>
        )}
        {state.kind === "error" && <ErrorMessage error={state.error} />}
        {state.kind === "loaded" && documents.length === 0 && (
          <p className="empty-note">
            {canManage
              ? "No documents yet. Upload one above, or put files in the server's documents folder and run indexing."
              : "No documents yet. An administrator adds them."}
          </p>
        )}
        {state.kind === "loaded" && documents.length > 0 && shown.length === 0 && (
          <p className="empty-note">No documents match this search.</p>
        )}
        {shown.length > 0 && (
          <>
            <p className="hint library-shown">
              {shown.length > pageSize
                ? `Showing ${first}–${first + current.items.length - 1} of ${shown.length}` +
                  (shown.length < documents.length ? ` matching documents (${documents.length} in total)` : " documents")
                : `Showing ${shown.length} of ${documents.length} ${documents.length === 1 ? "document" : "documents"}`}
              {canManage && counts.waiting > 0 && active ? " · checking indexing progress every few seconds" : ""}
            </p>
            <DocumentTable
              documents={current.items}
              categories={tags.categories}
              canManage={canManage}
              onDeleted={deleted}
              onTagsSaved={(document) => {
                replace(document);
                setNotice({ kind: "ok", text: `Saved the tags of ${document.filename}.` });
              }}
            />
            {shown.length > PAGE_SIZES[0] && (
              <Pagination
                label="Document pages"
                page={current.page}
                pageCount={current.pageCount}
                pageSize={pageSize}
                onPage={setPage}
                onPageSize={(size) => {
                  setPageSize(size);
                  setPage(1);
                }}
              />
            )}
          </>
        )}
      </section>
    </div>
  );
}
