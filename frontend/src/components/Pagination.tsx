export const PAGE_SIZES = [25, 50, 100] as const;

/** The items on one page (pages count from 1; a page past the end shows the last page). */
export function pageOf<T>(items: T[], page: number, pageSize: number): { items: T[]; page: number; pageCount: number } {
  const pageCount = Math.max(1, Math.ceil(items.length / pageSize));
  const current = Math.min(Math.max(page, 1), pageCount);
  return { items: items.slice((current - 1) * pageSize, current * pageSize), page: current, pageCount };
}

/** Previous / next buttons, "Page 2 of 11" and a page-size choice, for a list split into pages. */
export function Pagination({
  label,
  page,
  pageCount,
  pageSize,
  onPage,
  onPageSize,
}: {
  label: string;
  page: number;
  pageCount: number;
  pageSize: number;
  onPage: (page: number) => void;
  onPageSize: (size: number) => void;
}) {
  return (
    <nav className="pagination" aria-label={label}>
      <button
        type="button"
        className="button button-ghost button-small"
        onClick={() => onPage(page - 1)}
        disabled={page <= 1}
      >
        ‹ Previous
      </button>
      <span className="pagination-status" aria-live="polite">
        Page {page} of {pageCount}
      </span>
      <button
        type="button"
        className="button button-ghost button-small"
        onClick={() => onPage(page + 1)}
        disabled={page >= pageCount}
      >
        Next ›
      </button>
      <select
        className="select-field"
        aria-label="Documents per page"
        value={pageSize}
        onChange={(event) => onPageSize(Number(event.target.value))}
      >
        {PAGE_SIZES.map((size) => (
          <option key={size} value={size}>
            {size} per page
          </option>
        ))}
      </select>
    </nav>
  );
}
