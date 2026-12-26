"""Compare typed issue multisets locally. No schema values or fingerprints leave this layer."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json

from contracts import IssueLimit
from fastapi_assistant.safety import is_private_key
from preview_protocol import CODES, Check
from repair_copy import replay_order, static_check

PYDANTIC_CODES = {
    "missing": "required", "greater_than_equal": "minimum", "less_than_equal": "maximum",
    "greater_than": "exclusiveMinimum", "less_than": "exclusiveMaximum",
    "string_too_short": "minLength", "string_too_long": "maxLength",
    "too_short": "minItems", "too_long": "maxItems", "multiple_of": "multipleOf",
    "literal_error": "enum", "enum": "enum", "extra_forbidden": "additionalProperties",
    **dict.fromkeys(("int_type", "int_parsing", "int_from_float", "float_type", "float_parsing",
                     "bool_type", "bool_parsing", "string_type", "list_type", "dict_type",
                     "model_type", "model_attributes_type", "none_required"), "type"),
}


class Halt(Exception):
    """An internal stop code only. Never use an upstream exception as the reason."""


def canonical(code, *, demo=False):
    if demo:
        code = PYDANTIC_CODES.get(code)
    if code not in CODES:
        raise Halt("unsupported_rule")
    return "enum" if code == "const" else code


def fingerprint(rows, *, demo=False):
    if len(rows) > 100:
        raise IssueLimit("too many issues")
    counts = Counter()
    for row in rows:
        loc = tuple(row["loc"])
        if not loc or any(type(key) not in (str, int) for key in loc):
            raise Halt("unsupported_rule")
        if any(is_private_key(key) for key in loc[1:]):
            raise Halt("hidden")
        code = canonical(row["type"] if demo else row["rule"], demo=demo)
        # Within a channel, different constraints at the same location stay distinct.
        raw = json.dumps(row.get("expected"), sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False)
        counts[loc, code, sha256(raw.encode("utf-8")).digest()] += 1
    return counts


def projection(counts):
    """FastAPI has no JSON Schema expected value. Compare channels by loc + code only."""
    result = Counter()
    for (loc, code, _), count in counts.items():
        result[loc, code] += count
    return result


@dataclass
class Evidence:
    check: Check
    static: Counter
    demo: Counter
    stop: str | None = None

    def additions(self, baseline):
        codes = {}
        for current, initial in ((self.static, baseline.static), (self.demo, baseline.demo)):
            for loc, code, _ in current - initial:
                codes.setdefault(loc, set()).add(code)
        return codes

    def improves(self, first, baseline):
        return (not self.additions(baseline) and self.static <= first.static and self.demo <= first.demo
                and (self.static < first.static or self.demo < first.demo))


def inspect_sample(sample, document, endpoint, demo):
    try:
        report = static_check(sample, document, include_locations=True)
    except IssueLimit:
        raise
    except ValueError:
        raise Halt("route_changed") from None
    if report["endpoint"] != endpoint:
        raise Halt("route_changed")
    static = fingerprint(report["issues"])
    skipped = report["skipped"] or report["status"] == "partial"
    status, actual = "not_run", Counter()
    stop = "partial" if skipped else None
    if demo and not skipped:
        try:
            replay = replay_order(sample)
        except ValueError:
            raise Halt("invalid_demo") from None
        status = str(replay["status"])
        actual = fingerprint(replay["errors"], demo=True)
        if projection(static) != projection(actual):
            stop = "source_conflict"
    check = Check(static=report["status"], demo=status, issues=len(report["issues"]))
    return Evidence(check, static, actual, stop)
