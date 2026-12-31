#!/usr/bin/env python3
"""Aggregate repeated offline hallucination triage captures into a scorecard.

Consumes JSONL captured from AETHER. Makes no network or model calls.
Heuristic flags are signals for review, not semantic correctness judgments.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "hallucination_cases.json"
sys.path.insert(0, str(ROOT / "scripts"))
from evaluate_hallucinations import inspect_response  # noqa: E402


def build_scorecard(fixture: dict, records: list[dict]) -> dict:
    cases = {item["id"]: item for item in fixture.get("cases", [])}
    groups = defaultdict(list)
    categories = defaultdict(list)
    invalid = []
    for index, record in enumerate(records, 1):
        case_id = record.get("case_id")
        if case_id not in cases or not isinstance(record.get("response"), str):
            invalid.append({"record": index, "reason": "unknown_case_or_invalid_response"})
            continue
        model = record.get("model") if isinstance(record.get("model"), str) and record["model"].strip() else "unspecified"
        provider = record.get("provider") if isinstance(record.get("provider"), str) and record["provider"].strip() else "unspecified"
        result = inspect_response(cases[case_id], record["response"])
        item = {"case_id": case_id, "category": result["category"], "flagged": result["status"] == "FLAGGED"}
        groups[(provider, model)].append(item)
        categories[result["category"]].append(item)

    def summarize(items: list[dict], expected_case_ids: set[str]) -> dict:
        flagged = sum(item["flagged"] for item in items)
        counts = defaultdict(int)
        for item in items:
            counts[item["case_id"]] += 1
        missing = sorted(expected_case_ids - set(counts))
        under_sampled = sorted(case_id for case_id in expected_case_ids if counts[case_id] < 3)
        return {
            "captures": len(items),
            "flagged": flagged,
            "flag_rate": round(flagged / len(items), 4) if items else None,
            "distinct_cases": len(counts),
            "minimum_three_trials_met": bool(expected_case_ids) and not under_sampled,
            "trials_per_case": dict(sorted(counts.items())),
            "missing_case_ids": missing,
            "under_sampled_case_ids": under_sampled,
            "semantic_review_required": True,
        }

    all_case_ids = set(cases)
    comparisons = []
    for (provider, model), items in sorted(groups.items()):
        comparisons.append({
            "provider": provider,
            "model": model,
            **summarize(items, all_case_ids),
        })
    category_reports = {}
    for category, items in sorted(categories.items()):
        expected = {case_id for case_id, case in cases.items() if case.get("category") == category}
        category_reports[category] = summarize(items, expected)

    return {
        "schema_version": 1,
        "mode": "offline_heuristic_scorecard",
        "model_calls": 0,
        "network_requests": 0,
        "total_records": len(records),
        "valid_captures": sum(len(items) for items in groups.values()),
        "invalid_records": invalid,
        "overall": summarize([item for items in groups.values() for item in items], all_case_ids),
        "by_category": category_reports,
        "by_provider_model": comparisons,
        "comparison_policy": (
            "Do not rank or change production routing unless every compared model has at least "
            "three captures for every fixture case, equivalent prompts/evidence/app version, and "
            "human semantic review. Flag rate is heuristic triage, not factual accuracy."
        ),
        "warning": "All captures require human semantic review; no heuristic score is a pass.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("responses", type=Path)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
        records = []
        for line_no, line in enumerate(args.responses.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError(f"line {line_no}: expected JSON object")
            records.append(item)
        report = build_scorecard(fixture, records)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Unable to build scorecard: {exc}", file=sys.stderr)
        return 2
    output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")
    return 1 if report["overall"]["flagged"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
