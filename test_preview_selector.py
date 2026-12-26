"""Closed selector protocol and evidence gates. No external clients."""
from copy import deepcopy
import json
from threading import BoundedSemaphore, Event
from time import monotonic
from unittest.mock import Mock, patch

import pytest

import multi_tools
import repair_preview as flow
from preview_evidence import Halt, canonical, fingerprint, inspect_sample, projection
from preview_protocol import PreviewInput, parse_decisions
from test_repair_copy import order
from test_repair_preview import draft, mixed


def reply(content):
    return {"finish_reason": "stop", "content": content}


def decision(index, op, **extra):
    return {"error_index": index, "op": op, **extra}


def answer(*rows):
    return reply(json.dumps({"decisions": list(rows)}))


PATH = "use_same_name_query"
TEXT = "stringify_number"
ALLOWED = {1: (PATH, "ask_user", "check_request")}


@pytest.mark.parametrize("bad", [
    reply("text"), reply("~~~json\n{}\n~~~"), reply('{"decisions":[],"decisions":[]}'),
    reply('{"decisions":[{"error_index":1,"op":"ask_user","op":"ask_user"}]}'),
    reply('{"decisions":[{"error_index":NaN,"op":"ask_user"}]}'),
    reply('{"decisions":[{"error_index":1,"op":"ask_user"}],"text":"extra"}'),
    answer(), answer(decision(0, PATH)), answer(decision(2, PATH)), answer(decision(True, PATH)),
    answer(decision(1, TEXT)), answer(decision(1, "user_draft")), answer(decision(1, "free text")),
    answer(decision(1, PATH), decision(1, PATH)), answer({"index": 0, "action": "ask_user"}),
    dict(answer(decision(1, PATH)), tool_calls=[]), dict(answer(decision(1, PATH)), finish_reason="length"),
    *[answer(decision(1, PATH, **{key: 1})) for key in ("value", "confirmed", "target", "previous_op")],
])
def test_reject_anything_outside_one_based_exact_protocol(bad):
    with pytest.raises(ValueError):
        parse_decisions(bad, ALLOWED)


def test_two_round_selector_sees_only_anonymous_operations_and_new_codes():
    src = mixed()
    src["demo"] = False
    original = src["original"]
    original["query"]["order_id"] = "87452819"
    original["body"]["code"] = 54321
    original["body"]["buyer"]["email"] = "CANARY"
    original["document"]["info"]["title"] = "https://CANARY/private"
    original["document"]["components"]["schemas"]["Order"]["properties"]["category"]["enum"].append("CANARY")
    original["use_model"] = True
    data = PreviewInput(**src)
    before = data.model_copy(deep=True)
    calls = []

    def select(message, *, timeout):
        assert 0 < timeout <= 8
        calls.append(deepcopy(message))
        row = message["errors"][0]
        op = row["allowed_ops"][0]
        row["allowed_ops"].append("CANARY")
        return answer(decision(row["error_index"], op))

    result = flow.preview_repairs(data, selector=select)
    assert data == before and data.original.model_fields_set == before.original.model_fields_set
    assert result.status == "review" and result.usage.selector_calls == 2
    assert calls == [
        {"round": 1, "errors": [{"error_index": 1, "location": "path", "error_type": "int_parsing",
                                 "allowed_ops": list(ALLOWED[1])}]},
        {"round": 2, "errors": [{"error_index": 2, "location": "body", "error_type": "string_type",
                                 "allowed_ops": [TEXT, "ask_user", "check_request"],
                                 "new_codes": ["minLength"]}]},
    ]
    serialized = result.model_dump_json() + json.dumps(calls)
    for value in ("order_id", "CANARY", "87452819", "/orders", "54321", '"ab"', '"code"', "https://"):
        assert value not in serialized


def test_zero_and_one_selector_turns_when_there_is_no_new_evidence():
    select = Mock(return_value=answer(decision(1, PATH)))
    result = flow.preview_repairs(PreviewInput(original=order(), drafts=[draft("22")]), selector=select)
    assert result.stop_reason == "passed" and not select.called
    result = flow.preview_repairs(PreviewInput(original=order()), selector=select)
    assert result.stop_reason == "passed" and select.call_count == 1
    src = order()
    del src["query"]["order_id"]
    result = flow.preview_repairs(PreviewInput(original=src), selector=select)
    assert result.status == "clarify" and select.call_count == 1


def test_required_business_value_missing_outside_reported_errors_stops_before_selection():
    src = order()
    del src["query"]["page"]
    select = Mock()
    result = flow.preview_repairs(PreviewInput(original=src), selector=select)
    assert result.stop_reason == "needs_input" and not select.called and not result.rounds
    src["detail"].append({"loc": ["query", "page"], "type": "missing"})
    result = flow.preview_repairs(PreviewInput(original=src, drafts=[draft("2", 2)]))
    assert result.stop_reason == "passed" and result.review.items[1].recommended == "user_draft"


@pytest.mark.parametrize("response,reason", [
    (answer(decision(1, "ask_user")), "needs_input"), (answer(decision(1, "check_request")), "check_request"),
    (answer(decision(1, TEXT)), "protocol"), (RuntimeError("CANARY"), "unavailable"),
    (TimeoutError("CANARY"), "timeout"), (reply("CANARY"), "protocol")])
def test_stop_and_failure_never_retry_or_echo(response, reason):
    select = Mock(side_effect=[response])
    result = flow.preview_repairs(PreviewInput(**mixed()), selector=select)
    assert result.stop_reason == reason and result.usage.selector_calls == select.call_count == 1
    assert not result.rounds and "CANARY" not in result.model_dump_json()


def test_failed_second_selector_cannot_rewrite_frozen_item_or_fall_through_to_round_three():
    select = Mock(side_effect=[answer(decision(1, PATH)), answer(decision(1, PATH), decision(2, TEXT))])
    result = flow.preview_repairs(PreviewInput(**mixed()), selector=select)
    assert result.stop_reason == "protocol" and select.call_count == 2
    assert len(result.rounds) == 1 and result.review.recommended_round is None


@pytest.mark.parametrize("rule,kind", [
    ("minimum", "greater_than_equal"), ("maximum", "less_than_equal"),
    ("exclusiveMinimum", "greater_than"), ("minLength", "string_too_short"),
    ("type", "int_type"), ("type", "int_parsing"), ("type", "string_type"),
    ("enum", "literal_error"), ("const", "literal_error"), ("required", "missing")])
def test_static_demo_code_alignment(rule, kind):
    assert canonical(rule) == canonical(kind, demo=True)


def test_hashable_typed_stable_constraint_identity_and_multiplicity():
    row = {"loc": ["body", "a.b", 0], "rule": "enum", "expected": [{"x": [1], "y": "CANARY"}]}
    same = dict(row, expected=[{"y": "CANARY", "x": [1]}])
    changed = dict(row, expected=[{"y": "CANARY", "x": ["1"]}])
    counts = fingerprint([row, same, changed])
    assert sorted(counts.values()) == [1, 2] and "CANARY" not in repr(counts)
    assert projection(counts) == {(("body", "a.b", 0), "enum"): 3}
    assert fingerprint([dict(row, rule="const", expected={"a": [1]})])
    with pytest.raises(Halt, match="unsupported_rule"):
        canonical("unknown CANARY")


@pytest.mark.parametrize("loc", [("body",), ("body", "code", 1), ("body", "other"), ("path", "id")])
def test_replacement_must_be_at_the_exact_failed_draft_location(loc):
    items = [{"target": ["body", "code"], "action": "confirm_candidate", "candidate": "123"},
             {"target": ["path", "id"], "action": "confirm_candidate", "candidate": "1"}]
    with pytest.raises(Halt, match="no_alternative"):
        flow._replacements({loc: {"type"}}, items, {1: "user_draft", 2: PATH}, {1: "ab"})


@pytest.mark.parametrize("channel", ["static", "demo"])
def test_even_one_regressed_frozen_item_disqualifies_second_round(channel):
    observed = []

    def inspect(*args):
        evidence = inspect_sample(*args)
        observed.append(evidence)
        if len(observed) == 3:
            # Reintroduce a baseline issue. It is not a new error vs B but regresses vs V1.
            counter = getattr(evidence, channel)
            counter.update({k: v for k, v in getattr(observed[0], channel).items() if k[0][0] == "path"})
        return evidence

    with patch.object(flow, "inspect_sample", inspect):
        result = flow.preview_repairs(PreviewInput(**mixed()))
    assert len(observed) == 3 and result.stop_reason == "no_improvement"
    assert result.review.recommended_round is None and len(result.rounds) == 2
    baseline, first, _ = observed
    assert not first.improves(first, baseline)


def test_no_second_turn_without_time_for_validation(monkeypatch):
    start = monotonic()
    choose = Mock(return_value=answer(decision(1, PATH)))
    real = flow._replacements

    def advance(*args):
        monkeypatch.setattr(flow, "monotonic", lambda: start + 18.1)
        return real(*args)

    monkeypatch.setattr(flow, "_replacements", advance)
    result = flow.preview_repairs(PreviewInput(**mixed()), selector=choose, started=start)
    assert result.stop_reason == "timeout" and choose.call_count == 1 and len(result.rounds) == 1


def test_second_selector_cannot_spend_the_final_validation_reserve(monkeypatch):
    start = monotonic()

    def choose(payload, *, timeout):
        if payload["round"] == 1:
            return answer(decision(1, PATH))
        monkeypatch.setattr(flow, "monotonic", lambda: start + 19)
        return answer(decision(2, TEXT))

    result = flow.preview_repairs(PreviewInput(**mixed()), selector=choose, started=start)
    assert result.stop_reason == "timeout" and result.review.recommended_round is None
    assert result.usage.selector_calls == 2 and result.usage.preview_checks == 1


def test_local_pool_and_cloud_pool_cannot_starve_each_other(monkeypatch):
    local, cloud = BoundedSemaphore(1), BoundedSemaphore(1)
    monkeypatch.setattr(flow, "_LOCAL_SLOTS", local)
    monkeypatch.setattr(multi_tools, "_WORKER_SLOTS", cloud)
    with cloud:
        assert flow.preview_repairs(PreviewInput(original=order())).stop_reason == "passed"
    with local:
        assert flow.preview_repairs(PreviewInput(original=order())).stop_reason == "unavailable"
        assert multi_tools._bounded(lambda _: True, monotonic() + 1, 1)


def test_late_selector_cannot_continue_and_slot_is_held_until_exit(monkeypatch):
    local, exit_worker, started = BoundedSemaphore(1), Event(), Event()
    monkeypatch.setattr(flow, "_LOCAL_SLOTS", local)
    monkeypatch.setattr(flow, "SELECT_SECONDS", 0.1)

    def select(payload, *, timeout):
        started.set()
        exit_worker.wait(3)
        return answer(decision(1, PATH))

    try:
        result = flow.preview_repairs(PreviewInput(**mixed()), selector=select)
        assert started.is_set() and result.stop_reason == "timeout"
        assert not local.acquire(blocking=False)
    finally:
        exit_worker.set()
    assert local.acquire(timeout=2)
    local.release()
    assert not result.rounds and result.usage.selector_calls == 1
