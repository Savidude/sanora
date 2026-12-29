"""Measure how well the story designer covers the grammar curriculum.

Runs the full story designer graph on a fixed set of openings and reports, per story,
the number of turns, the turn wind-down started at, and which grammar concepts were
covered. Compare runs before and after a change to see its effect on coverage and length.

This calls Bedrock, Gemini and the Anthropic API for real, so each run costs money.

Usage (from the agents/ folder):
    GEMINI_API_KEY_SECRET_ARN=GeminiApiKey ANTHROPIC_API_KEY_SECRET_ARN=AnthropicApiKey \
    python -m story_designer.evals.grammar_coverage --label baseline --runs 2 \
        --out /path/to/results.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-central-1")
os.environ.setdefault("AWS_REGION", "eu-central-1")
os.environ.setdefault("WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD", "3")
os.environ.setdefault("WIND_DOWN_TURN_LIMIT", "3")
os.environ.setdefault("MAX_STORY_TURNS", "30")
os.environ.setdefault("MIN_STORY_TURNS", "15")

OPENINGS = [
    "Ana's bus stops in the middle of a bridge, and the driver gets out and walks away.",
    "At 4 a.m., the baker Tom opens his shop and finds a wedding cake order for today.",
    "The ferry horn blows twice, and everyone on deck turns to look at Lena.",
    "On his last day at work, Omar gets a phone call from a number he does not know.",
    "The talent show starts in ten minutes, and Mia's partner has not arrived.",
]
# The same openings written to the reader as "you", the way the daily story Lambda writes them.
SECOND_PERSON_OPENINGS = [
    "Your bus stops in the middle of a bridge, and the driver gets out and walks away.",
    "At 4 a.m., you open your bakery and find a wedding cake order for today.",
    "The ferry horn blows twice, and everyone on deck turns to look at you.",
    "On your last day at work, you get a phone call from a number you do not know.",
    "The talent show starts in ten minutes, and your partner has not arrived.",
]


def _load_api_key(env_name: str) -> None:
    """Put an API key in the environment from Secrets Manager, without printing it."""
    secret_id = os.getenv(f"{env_name}_SECRET_ARN")
    if os.getenv(env_name) or not secret_id:
        return
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=secret_id)
    value = secret["SecretString"]
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        os.environ[env_name] = value
    else:
        os.environ[env_name] = parsed.get(env_name) or parsed["api_key"]


def _run_story(opening: str) -> dict:
    from story_designer.graph import graph

    started = time.monotonic()
    try:
        result = graph.invoke({"story_opening": opening}, {"recursion_limit": 500})
    except Exception as error:  # noqa: BLE001 - one failed story should not stop the run
        return {"opening": opening, "error": repr(error)}

    progress = result["progress"]
    concepts = progress.grammar_concept_progress
    covered = [c.grammar_concept_code for c in concepts if c.identified]
    missed = [c.grammar_concept_code for c in concepts if not c.identified]
    consistency_log = result.get("consistency_log") or []
    reply_log = result.get("reply_log") or []
    return {
        "opening": opening,
        "turns": result.get("turn_count", 0),
        "wind_down_start_turn": result.get("wind_down_start_turn"),
        "concepts_total": len(concepts),
        "concepts_covered": len(covered),
        "missed": missed,
        "seconds": round(time.monotonic() - started),
        "title": result.get("title", ""),
        "story_lines": result.get("story_lines", []),
        "ending": result.get("ending", ""),
        "story_facts": (
            result["story_facts"].model_dump() if result.get("story_facts") else None
        ),
        # Drafts the consistency checker rejected, and turns where every draft failed so a
        # draft with problems went into the story.
        "drafts_failed": sum(t.drafts_failed for t in consistency_log),
        "drafts_checked": sum(t.drafts for t in consistency_log),
        "turns_with_problem_kept": sum(1 for t in consistency_log if t.chosen_failed),
        # Turns where every first draft failed, so the narrator wrote a second set.
        "turns_retried": sum(1 for t in consistency_log if t.retried),
        # Protagonist replies that stalled, repeated or reversed a decision, and those where
        # the second attempt did too.
        "replies_failed": sum(1 for r in reply_log if r.problems),
        "replies_with_problem_kept": sum(1 for r in reply_log if r.problems_kept),
        "reply_log": [r.model_dump() for r in reply_log],
        "ending_problems": result.get("ending_problems") or [],
        "consistency_log": [t.model_dump() for t in consistency_log],
    }


def _summary(results: list[dict]) -> dict:
    ok = [r for r in results if "error" not in r]
    if not ok:
        return {"stories": len(results), "errors": len(results)}

    def mean(key: str) -> float:
        values = [r[key] for r in ok if r.get(key) is not None]
        return round(statistics.mean(values), 1) if values else float("nan")

    missed_counts: dict[str, int] = {}
    for r in ok:
        for code in r["missed"]:
            missed_counts[code] = missed_counts.get(code, 0) + 1
    return {
        "stories": len(results),
        "errors": len(results) - len(ok),
        "mean_turns": mean("turns"),
        "mean_wind_down_start_turn": mean("wind_down_start_turn"),
        # Wind-down starts either because coverage was reached or because the turn cap forced it.
        "reached_coverage_target": sum(
            1 for r in ok
            if len(r["missed"]) < int(os.environ["WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD"])
        ),
        "mean_concepts_covered": mean("concepts_covered"),
        "mean_seconds": mean("seconds"),
        "max_seconds": max(r["seconds"] for r in ok),
        "draft_failure_rate": round(
            sum(r["drafts_failed"] for r in ok) / max(1, sum(r["drafts_checked"] for r in ok)), 2
        ),
        "turns_with_problem_kept": sum(r["turns_with_problem_kept"] for r in ok),
        "turns_retried": sum(r["turns_retried"] for r in ok),
        "replies_failed": sum(r["replies_failed"] for r in ok),
        "replies_with_problem_kept": sum(r["replies_with_problem_kept"] for r in ok),
        "endings_with_problem_kept": sum(1 for r in ok if r["ending_problems"]),
        "concepts_total": ok[0]["concepts_total"],
        "most_missed": sorted(missed_counts.items(), key=lambda kv: -kv[1]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True, help="Name of this variant, e.g. baseline")
    parser.add_argument("--runs", type=int, default=1, help="Stories per opening")
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--person",
        choices=["third", "second"],
        default="third",
        help="Use the third-person openings or the second-person ones",
    )
    args = parser.parse_args()

    _load_api_key("GEMINI_API_KEY")
    _load_api_key("ANTHROPIC_API_KEY")
    base = SECOND_PERSON_OPENINGS if args.person == "second" else OPENINGS
    openings = [o for o in base for _ in range(args.runs)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(_run_story, openings))

    from story_designer.characters import NARRATOR

    report = {
        "label": args.label,
        "narrator_model": NARRATOR.model,
        "summary": _summary(results),
        "stories": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"label": args.label, **report["summary"]}, indent=2))


if __name__ == "__main__":
    main()
