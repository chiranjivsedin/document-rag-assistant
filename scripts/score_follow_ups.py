"""Score how follow-up questions are rewritten (rag.generation.rewrite) against a multi-turn test set.

Only the rewrite step runs: no search, no answer. Each scored turn is rewritten with the conversation before it, as
the API would do, and the question finally searched (rewritten, or what replaces a rewrite the checks refused) is
checked against the turn's expectations.

    .venv/Scripts/python.exe scripts/score_follow_ups.py tests/data/follow_ups.json [--only ID] [--max-calls N]
        [--max-dollars D] [--out results.json]

Uses REWRITE_MODEL with the LLM_PROVIDER from .env (override with e.g. LLM_PROVIDER=anthropic in the environment).
With Claude every rewrite is a paid call: the run stops before going over --max-calls or the estimated --max-dollars,
and prints the tokens and estimated cost it used.
"""

import argparse
import json
import sys
from pathlib import Path

from rag.comparison.question import parse_comparison
from rag.config import get_settings
from rag.generation.conversation import MAX_TURNS, ConversationTurn
from rag.generation.rewrite import condense
from rag.providers import get_rewrite_model

# List prices in dollars per million tokens (input, output); output includes thinking. Unknown models: cost unknown,
# so only --max-calls limits the run.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-6": (2.00, 10.00), "claude-opus-5-5": (4.00, 20.00),
          "claude-opus-5-6": (4.00, 20.00)}


class Metered:
    """Passes calls to the model, counting calls and tokens and keeping the last error's type (condense() itself
    swallows errors, falling back to the question as asked)."""

    def __init__(self, model, price):
        self.model, self.price = model, price
        self.calls = self.input_tokens = self.output_tokens = 0
        self.last_error = None

    def invoke(self, messages):
        self.calls += 1
        try:
            reply = self.model.invoke(messages)
        except Exception as error:
            status = getattr(error, "status_code", None)
            self.last_error = type(error).__name__ + (f" (HTTP {status})" if status else "")
            raise
        usage = getattr(reply, "usage_metadata", None) or {}
        self.input_tokens += usage.get("input_tokens", 0)
        self.output_tokens += usage.get("output_tokens", 0)
        return reply

    def dollars(self) -> float | None:
        if self.price is None:
            return None
        return (self.input_tokens * self.price[0] + self.output_tokens * self.price[1]) / 1_000_000


def check(final: str, rewritten: bool, expect: dict, versions: list[str] = ()) -> list[str]:
    """What is wrong with the question finally searched (empty = passed). `versions`: the master Version list, for
    an expected (or unwanted) version comparison."""
    text = final.casefold()
    problems = [f"missing one of {group}" for group in expect.get("contains", [])
                if not any(option.casefold() in text for option in group)]
    problems += [f"should not contain {word!r}" for word in expect.get("excludes", []) if word.casefold() in text]
    if "rewritten" in expect and expect["rewritten"] != rewritten:
        problems.append("should have been rewritten" if expect["rewritten"] else "should have been left as asked")
    if "comparison" in expect and expect["comparison"] != (parse_comparison(final, list(versions)) is not None):
        problems.append("should be recognised as a version comparison" if expect["comparison"]
                        else "should not become a version comparison")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("test_set", type=Path)
    parser.add_argument("--only", action="append", default=[], help="conversation id (repeatable)")
    parser.add_argument("--max-calls", type=int, default=40)
    parser.add_argument("--max-dollars", type=float, default=0.25)
    parser.add_argument("--out", type=Path, help="write every result as JSON here")
    args = parser.parse_args(argv)

    data = json.loads(args.test_set.read_text(encoding="utf-8"))
    conversations = [c for c in data["conversations"] if not args.only or c["id"] in args.only]
    settings = get_settings()
    if settings.llm_provider == "anthropic" and not settings.anthropic_api_key:
        print("ANTHROPIC_API_KEY is not set.", file=sys.stderr)
        return 2
    model = Metered(get_rewrite_model(settings), PRICES.get(settings.rewrite_model)
                    if settings.llm_provider == "anthropic" else (0.0, 0.0))
    print(f"Rewrite model: {settings.rewrite_model} ({settings.llm_provider}); limits: {args.max_calls} calls, "
          f"${args.max_dollars:.2f}\n")

    results, stopped = [], None
    for conversation in conversations:
        history: list[ConversationTurn] = []
        for turn in conversation["turns"]:
            expect = turn.get("expect")
            if expect is not None:
                spent = model.dollars()
                if model.calls >= args.max_calls or (spent is not None and spent >= args.max_dollars):
                    stopped = f"limit reached after {model.calls} calls"
                    break
                model.last_error = None
                outcome = condense(turn["question"], history[-MAX_TURNS:], model, data.get("products", []))
                problems = check(outcome.question, outcome.rewritten, expect, data.get("versions", []))
                results.append({"id": conversation["id"], "question": turn["question"], "searched": outcome.question,
                                "rewritten": outcome.rewritten, "reason": outcome.reason,
                                "error": model.last_error, "problems": problems})
                mark = "PASS" if not problems else "FAIL"
                note = f"  [{'refused' if outcome.rewritten else 'kept'}: {outcome.reason}" \
                       f"{', ' + model.last_error if model.last_error else ''}]" if outcome.reason else ""
                print(f"{mark}  {conversation['id']}: {turn['question']!r}\n      -> {outcome.question!r}{note}")
                for problem in problems:
                    print(f"      ! {problem}")
            if "answer" in turn:
                history.append(ConversationTurn(question=turn["question"], answer=turn["answer"]))
        if stopped:
            break

    passed = sum(1 for r in results if not r["problems"])
    spent = model.dollars()
    print(f"\n{passed}/{len(results)} passed" + (f" ({stopped})" if stopped else ""))
    print(f"Calls: {model.calls}, tokens: {model.input_tokens} in / {model.output_tokens} out, estimated cost: "
          + ("unknown (no price for this model)" if spent is None else f"${spent:.4f}"))
    if args.out:
        args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
