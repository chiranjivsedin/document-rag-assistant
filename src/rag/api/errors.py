"""How backend failures (a model service or the database unreachable, a failed model call) become HTTP errors."""

from rag.providers import model_errors, timeout_errors, unavailable_errors

UNAVAILABLE = "A model service or the database stopped responding. Check GET /health."
CLAUDE_TOO_SLOW = ("Claude took too long to answer. Try again, or ask a narrower question (a smaller version range "
                   "or one topic).")


def backend_failure(error: BaseException) -> tuple[int, str] | None:
    """HTTP status and client-safe message for a backend failure, or None if it isn't one."""
    # First: to the SDK Claude's timeout is a connection error, but Claude was reached and was too slow.
    if isinstance(error, timeout_errors()):
        return 502, CLAUDE_TOO_SLOW
    if isinstance(error, unavailable_errors()):
        return 503, UNAVAILABLE
    if isinstance(error, model_errors()):
        reason = getattr(error, "error", None) or type(error).__name__  # Ollama's own reason when it gives one
        return 502, f"The model service failed: {str(reason)[:300]}"
    return None
