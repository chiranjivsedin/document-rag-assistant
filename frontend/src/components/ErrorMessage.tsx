import { ApiError, ApiUnreachableError } from "../api/client";
import { AlertIcon } from "./Icons";

const GENERIC_503 = "Check GET /health."; // how UNAVAILABLE in src/rag/api/errors.py ends
const GENERIC_500 = "Internal server error."; // what src/rag/api/app.py sends for unexpected errors

export interface ErrorText {
  title: string;
  detail: string;
}

/** Plain-English title and detail for anything the API client can throw. */
export function describeError(error: unknown): ErrorText {
  if (error instanceof ApiUnreachableError) {
    return { title: "Can't reach Docs Assistant", detail: "Check your connection, then try again." };
  }
  if (error instanceof ApiError) {
    switch (error.status) {
      case 422:
        return { title: "Please check the request", detail: error.detail };
      case 409:
        return { title: "Not possible", detail: error.detail }; // e.g. the path is taken, or indexing is running
      case 413:
        return { title: "File too large", detail: error.detail };
      case 429:
        return { title: "Question not sent", detail: error.detail }; // a chat limit; the detail says when to try again
      case 503:
        return {
          title: "A required service is unavailable",
          detail: error.detail.endsWith(GENERIC_503) ? "Try again in a few minutes." : error.detail,
        };
      case 502:
        return { title: "The model couldn't answer", detail: error.detail };
      case 500:
        // For unexpected errors the server sends only "Internal server error." and keeps the details in its log;
        // deliberate 500s (e.g. a missing DOCUMENTS_DIR) carry a message meant for the user.
        return {
          title: "Something went wrong on the server",
          detail: error.detail === GENERIC_500 ? "The details are in the API server's log." : error.detail,
        };
      default:
        return { title: `The API answered with status ${error.status}`, detail: error.detail };
    }
  }
  return { title: "Unexpected error", detail: error instanceof Error ? error.message : String(error) };
}

/** Whether a request failed because the server, or a service it needs, isn't available right now. */
export function isUnavailable(error: unknown): boolean {
  return error instanceof ApiUnreachableError || (error instanceof ApiError && error.status === 503);
}

export function ErrorMessage({ error }: { error: ErrorText }) {
  return (
    <div className="banner banner-error" role="alert">
      <AlertIcon />
      <p className="banner-body">
        <strong>{error.title}.</strong> {error.detail}
      </p>
    </div>
  );
}
