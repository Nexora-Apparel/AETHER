#!/usr/bin/env python3
"""Validate and minimize AETHER response captures before offline evaluation.

This tool is fully offline. It accepts only visible response text and a small
allowlist of provenance labels. It rejects credential-like content and never
prints the rejected response. It cannot reliably detect all personal data;
review and redact captures before running it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "hallucination_cases.json"
MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_RESPONSE_CHARS = 16_000
ALLOWED_FIELDS = {"case_id", "response", "provider", "model", "app_version", "run_id"}
LABEL_LIMITS = {"provider": 80, "model": 100, "app_version": 40, "run_id": 100}

SECRET_PATTERNS = (
    ("authorization_header", re.compile(r"(?i)\b(?:authorization|proxy-authorization)\s*:\s*(?:bearer|basic)\s+\S+")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("credential_assignment", re.compile(r"(?i)\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|password)\s*[:=]\s*[\"']?[^\s,\"'\x60]{8,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("openai_style_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{15,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("cookie_header", re.compile(r"(?im)^\s*(?:cookie|set-cookie)\s*:")),
)


class CaptureError(ValueError):
    """A safe, non-content-bearing validation error."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise CaptureError("duplicate_json_key")
        result[key] = value
    return result


def _contains_secret(value: str) -> str | None:
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(value):
            return label
    return None


def validate_record(record: object, valid_case_ids: set[str]) -> dict:
    if not isinstance(record, dict):
        raise CaptureError("record_must_be_object")
    unknown = set(record) - ALLOWED_FIELDS
    if unknown:
        raise CaptureError("unsupported_fields")
    case_id = record.get("case_id")
    response = record.get("response")
    if not isinstance(case_id, str) or case_id not in valid_case_ids:
        raise CaptureError("unknown_or_invalid_case_id")
    if not isinstance(response, str) or not response.strip():
        raise CaptureError("response_must_be_nonempty_string")
    if len(response) > MAX_RESPONSE_CHARS:
        raise CaptureError("response_exceeds_character_limit")
    secret = _contains_secret(response)
    if secret:
        raise CaptureError("credential_like_content:" + secret)

    cleaned = {"case_id": case_id, "response": response.strip()}
    for field, limit in LABEL_LIMITS.items():
        if field not in record:
            continue
        value = record[field]
        if not isinstance(value, str) or not value.strip():
            raise CaptureError("invalid_metadata:" + field)
        value = value.strip()
        if len(value) > limit or any(ord(char) < 32 for char in value):
            raise CaptureError("invalid_metadata:" + field)
        secret = _contains_secret(value)
        if secret:
            raise CaptureError("credential_like_metadata:" + field)
        cleaned[field] = value
    return cleaned


def validate_lines(raw: bytes, fixture: dict) -> tuple[list[dict], list[dict]]:
    if len(raw) > MAX_INPUT_BYTES:
        raise CaptureError("input_file_exceeds_byte_limit")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CaptureError("input_must_be_utf8") from exc

    cases = fixture.get("cases") if isinstance(fixture, dict) else None
    if not isinstance(cases, list):
        raise CaptureError("fixture_cases_missing")
    valid_case_ids = {
        item.get("id") for item in cases
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    accepted: list[dict] = []
    rejected: list[dict] = []
    for line_number, line in enumerate(content.splitlines(), 1):
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > MAX_LINE_BYTES:
            rejected.append({"line": line_number, "reason": "line_exceeds_byte_limit"})
            continue
        try:
            record = json.loads(line, object_pairs_hook=_unique_object)
            accepted.append(validate_record(record, valid_case_ids))
        except (json.JSONDecodeError, CaptureError):
            error = "invalid_json"
            try:
                json.loads(line, object_pairs_hook=_unique_object)
            except CaptureError as exc:
                error = str(exc)
            except json.JSONDecodeError:
                pass
            rejected.append({"line": line_number, "reason": error})
    return accepted, rejected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("responses", type=Path, help="JSONL captures to validate")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--output", type=Path, help="Write minimized JSONL only if every record is valid")
    args = parser.parse_args()

    try:
        fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
        accepted, rejected = validate_lines(args.responses.read_bytes(), fixture)
    except (OSError, json.JSONDecodeError, CaptureError) as exc:
        print(json.dumps({"valid": False, "accepted": 0, "rejected": 0, "error": str(exc)}))
        return 2

    report = {
        "schema_version": 1,
        "mode": "offline_capture_validation",
        "model_calls": 0,
        "network_requests": 0,
        "valid": not rejected and bool(accepted),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "rejections": rejected,
        "warning": "Manual review for personal data is still required; this validator cannot detect every sensitive detail.",
    }
    if not accepted:
        report["valid"] = False
    if args.output and report["valid"]:
        rendered = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in accepted)
        args.output.write_text(rendered, encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
