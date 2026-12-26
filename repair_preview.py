"""Local preview only. Inject a selector in tests; HTTP cannot enable one."""
from collections import Counter
from threading import BoundedSemaphore
from time import monotonic

from contracts import IssueLimit
from context_budget import estimate
from multi_tools import _bounded
from preview_evidence import Halt, canonical, inspect_sample, projection
from preview_protocol import Option, PreviewInput, PreviewResult, Review, Round, Step, Usage, parse_decisions
from repair import suggest_repairs
from repair_copy import ScalarEdit, apply_edits, check_scalar, request_sample, require_demo
from retrieval import RULE_TEXT
from tool_protocol import encode

_LOCAL_SLOTS = BoundedSemaphore(8)
TOTAL_SECONDS = 20
CHECK_SECONDS = 2
SELECT_SECONDS = 8
STOP_OPS = ("ask_user", "check_request")


class InvalidPreview(ValueError):
    """Reject a malformed sample or draft without exposing its contents."""


def _options(items):
    targets = Counter(tuple(item["target"]) for item in items)
    options = {}
    for index, item in enumerate(items, 1):
        target = tuple(item["target"])
        editable = (targets[target] == 1 and len(target) > 1 and item["state"] in ("found", "absent")
                    and item["action"] != "check_request")
        ops = list(STOP_OPS) if editable else ["check_request"]
        if editable and item["action"] == "confirm_candidate":
            ops.insert(0, "use_same_name_query" if target[0] == "path" else "stringify_number")
        options[index] = Option(error_index=index, editable=editable, allowed_ops=ops)
    return options


def _edit(item, value):
    return ScalarEdit(target=item["target"], state=item["state"], old=item.get("old"), value=value)


def _prepare(data, original):
    try:
        if data.demo:
            require_demo(original.method, original.path, original.document)
        plan = suggest_repairs(original, None)
        items = plan["suggestions"]
        options = _options(items)
        for draft in data.drafts:
            item = items[draft.error_index - 1]
            if not options[draft.error_index].editable:
                raise InvalidPreview
            check_scalar(item, draft.value)
            if item["target"][0] in ("query", "path") and any(c in draft.value for c in "\r\n\0"):
                raise InvalidPreview
        if not original.method or not original.path or "query" not in original.model_fields_set:
            raise Halt("incomplete_sample")
        if "body" not in original.model_fields_set and any(i["target"][0] == "body" for i in items):
            raise Halt("incomplete_sample")
        if not original.document:
            raise Halt("no_contract")
        if any(item["state"] == "hidden" for item in items):
            raise Halt("hidden")
        if not all(option.editable for option in options.values()):
            raise Halt("check_request")
        targets = [tuple(row["target"]) for row in items]
        if any(x != y and x == y[:len(x)] for x in targets for y in targets):
            raise Halt("check_request")
    except (ValueError, TypeError, ArithmeticError, RecursionError):
        raise InvalidPreview from None
    return plan, options


def _check_edits(sample, plan, actions, drafts, document, demo):
    edits = []
    for index, op in actions.items():
        item = plan["suggestions"][index - 1]
        value = drafts[index] if op == "user_draft" else item["candidate"]
        edits.append(_edit(item, value))
    try:
        trial = apply_edits(sample, plan, edits)
    except ValueError:
        raise InvalidPreview from None
    return inspect_sample(trial, document, plan["endpoint"], demo)


def _choose(selector, turn, indices, items, options, additions, deadline, usage):
    """Send detached, bounded data only. Neither drafts nor model prose become edits."""
    if not indices:
        return {}
    allowed = {i: tuple(options[i].allowed_ops) for i in sorted(indices)}
    if any(ops[0] in STOP_OPS for ops in allowed.values()):
        raise Halt("needs_input")
    if selector is None:
        return {i: ops[0] for i, ops in allowed.items()}

    rows = []
    for i, ops in allowed.items():
        item = items[i - 1]
        row = {"error_index": i, "location": item["target"][0],
               "error_type": item["type"] if item["type"] in RULE_TEXT else "unknown",
               "allowed_ops": list(ops)}
        if turn == 2:
            row["new_codes"] = sorted(additions[tuple(item["target"])])
        rows.append(row)
    payload = {"round": turn, "errors": rows}
    if estimate(encode(payload)) + 256 > 3000:
        raise Halt("budget")

    def select(remaining):
        usage.selector_calls += 1
        return selector(payload, timeout=remaining())

    try:
        reply = _bounded(select, deadline, SELECT_SECONDS, slots=_LOCAL_SLOTS)
        decisions = parse_decisions(reply, allowed)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise Halt("protocol") from None
    if "check_request" in decisions.values():
        raise Halt("check_request")
    if "ask_user" in decisions.values():
        raise Halt("needs_input")
    return decisions


def _replacements(additions, items, actions, drafts):
    """Only an explicitly edited draft can have an untried machine alternative."""
    if not additions:
        raise Halt("no_new_evidence")
    by_location = {tuple(item["target"]): i for i, item in enumerate(items, 1)}
    replace = set()
    for loc in additions:
        index = by_location.get(loc)
        if index is None or actions.get(index) != "user_draft":
            raise Halt("no_alternative")
        item = items[index - 1]
        if item["action"] != "confirm_candidate" or item["candidate"] == drafts[index]:
            raise Halt("no_alternative")
        replace.add(index)
    return replace


def preview_repairs(data: PreviewInput, *, selector=None, started=None, check_current=None):
    """Select only among local operations. No copy/export, persistence or network client."""
    deadline = (monotonic() if started is None else started) + TOTAL_SECONDS
    usage, review, rounds = Usage(), Review(), []

    def finish(status, reason):
        if check_current is not None:
            check_current()
        return PreviewResult(status=status, stop_reason=reason, rounds=rounds,
                             review=review, usage=usage)

    def stage(operation):
        if check_current is not None:
            check_current()
        return _bounded(lambda _: operation(), deadline, CHECK_SECONDS, slots=_LOCAL_SLOTS)

    def check_time(reserve=0):
        remaining = deadline - monotonic()
        if remaining <= 0 or remaining < reserve:
            raise TimeoutError

    try:
        original = data.original.model_copy(update={"use_model": False}, deep=True)
        plan, options = stage(lambda: _prepare(data, original))
        items = plan["suggestions"]
        review.items = list(options.values())
        sample = request_sample(original)
        drafts = {d.error_index: d.value for d in data.drafts}
        baseline = stage(lambda: inspect_sample(sample, original.document, plan["endpoint"], data.demo))
        usage.baseline_checks = 1
        review.baseline = baseline.check
        if baseline.stop:
            raise Halt(baseline.stop)
        observed = projection(baseline.static)
        for item in items:
            if (tuple(item["target"]), canonical(item["type"], demo=True)) not in observed:
                raise Halt("baseline_mismatch")

        # A 422 can report only part of the missing data. Never infer the rest.
        supplied = {tuple(items[i - 1]["target"]) for i in drafts}
        if any(code == "required" and loc not in supplied for loc, code in observed):
            raise Halt("needs_input")
        actions = {i: "user_draft" for i in drafts}
        pending = set(options) - set(drafts)
        additions, first = {}, None
        for turn in (1, 2):
            reserve = CHECK_SECONDS if turn == 2 else 0
            check_time(reserve)
            actions.update(_choose(selector, turn, pending, items, options, additions, deadline - reserve, usage))
            check_time(reserve)
            current = stage(lambda: _check_edits(sample, plan, actions, drafts, original.document, data.demo))
            usage.preview_checks += 1
            check_time()
            additions = current.additions(baseline)
            steps = [Step(error_index=i, op=op, new_codes=sorted(
                additions.get(tuple(items[i-1]["target"]), ()))) for i, op in sorted(actions.items())]
            rounds.append(Round(n=turn, check=current.check, steps=steps))
            if current.stop:
                raise Halt(current.stop)
            if turn == 2 and not current.improves(first, baseline):
                raise Halt("no_improvement")
            if not current.static or turn == 2:
                review.recommended_round = turn
                for option in review.items:
                    option.recommended = actions[option.error_index]
                return finish("review", "improved" if current.static else "passed")
            first = current
            pending = _replacements(additions, items, actions, drafts)
    except InvalidPreview:
        raise
    except IssueLimit:
        return finish("local", "issue_limit")
    except TimeoutError:
        return finish("fallback", "timeout")
    except Halt as stop:
        reason = stop.args[0]
        if reason in ("protocol", "budget", "invalid_demo"):
            return finish("fallback", reason)
        return finish("clarify" if reason in ("needs_input", "incomplete_sample") else "local", reason)
    except Exception:
        return finish("fallback", "unavailable")
