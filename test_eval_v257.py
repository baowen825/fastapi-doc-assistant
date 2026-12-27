"""V2.5.7: no live CLI dispatch, API credentials or production databases."""
import json
import os
import socket
from unittest.mock import patch

import httpx2
import pytest
from openai import OpenAI

import eval_v257 as evaluation


@pytest.fixture(scope="module")
def run():
    return evaluation.evaluate()


@pytest.fixture(scope="module")
def cases(run):
    return {row["id"]: row for row in run["cases"]}


def test_frozen_inputs_have_independent_hashes_and_no_grading_fields():
    samples, rubric = evaluation.frozen("cases"), evaluation.frozen("rubric")
    assert len(samples) == 12 and rubric["baseline"] == "ecf4f9e"
    assert set(rubric["overlap"]) == {"05", "10", "11"}
    assert [s["id"] for s in samples] == list(rubric["cases"])
    assert len(set(evaluation.HASHES.values())) == 2
    for word in ("allowed", "fixed", "facts", "expected", "score", "forbid", "preview", "answer"):
        assert f'"{word}"' not in evaluation.encode(samples)
    with patch.dict(evaluation.HASHES, cases="0" * 64), pytest.raises(RuntimeError):
        evaluation.frozen("cases")


def test_offline_clears_secrets_and_denies_resolution_and_connections(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "replaced")
    monkeypatch.setenv("CASES_BACKEND", "mysql")
    with evaluation.offline(tmp_path, evaluation.Audit()):
        assert os.environ["CASES_BACKEND"] == "sqlite"
        assert "DEEPSEEK_API_KEY" not in os.environ
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        with pytest.raises(RuntimeError, match="禁止联网"):
            socket.getaddrinfo("offline.invalid", 443)
        with socket.socket() as s, pytest.raises(RuntimeError, match="禁止联网"):
            s.connect(("192.0.2.1", 443))
    assert os.environ["DEEPSEEK_API_KEY"] == "replaced"
    assert os.environ["CASES_BACKEND"] == "mysql"


def test_plan_only_does_not_call_model_or_evaluation(capsys):
    with patch.object(evaluation, "evaluate", side_effect=AssertionError), \
         patch.object(evaluation, "probe", side_effect=AssertionError):
        evaluation.main(["--check-live-plan"])
    plan = json.loads(capsys.readouterr().out)
    assert plan["smoke"] == ["01", "05", "11"]
    assert plan["smoke_including_probe"] == 1 + len(plan["smoke"]) * 6 == 19
    assert plan["max_requests_including_smoke"] == 1 + len(plan["full"]) * 6 == 49


def test_legacy_is_replayed_without_inventing_a_hot_index(run):
    old = run["legacy"]
    assert old["count"] == 30 and not old["misses"]
    assert (old["top3"], old["covered"], old["clarify"]) == (25, 26, 4)
    if not all(old["index"].values()):
        assert old["hot"]["status"] == "skipped"
        assert "summary" not in old["hot"] and old["degraded"] >= 1


def test_closed_outputs_and_all_scan_channels(run, tmp_path):
    assert run["canary_hits"] == run["live_requests"] == 0
    for name in ("events", "outbound", "direct", "logs", "db", "wal", "cards"):
        assert run["scans"][name] > 0
    assert run["cards"]["plugin"] == run["cards"]["import"] == 11
    assert run["cards"]["paste"] == sum(r["paste_http"] == 200 for r in run["cases"])
    files = evaluation.artifacts(run)
    evaluation.save_new(tmp_path, files)
    with pytest.raises(FileExistsError):
        evaluation.save_new(tmp_path, files)
    for name, content in files.items():
        assert "V257_" not in content.upper()
        assert (tmp_path / name).read_text(encoding="utf-8") == content
    with pytest.raises(RuntimeError, match="金丝雀"):
        evaluation.artifacts({**run, "tainted": "V257_PRIVATE"})


def test_bookings_and_tenants(cases):
    one, two = cases["01"], cases["02"]
    assert one["tools"]["allowed"] == ["C1", "C2", "S1"]
    assert one["tools"]["F"] == "C1" and one["tools"]["A"] == ["S1", "C2"]
    assert one["pipeline"]["stop"] == "needs_input"
    assert two["tools"]["mock_requests"] == [0, 0] and two["tools"]["route"] == "clarify"
    assert two["pipeline"]["stop"] == "partial"
    assert two["variants"] == {"format_only": "check_request", "standalone_mapping": "unsupported_rule",
                               "no_contract": "no_contract"}


def test_invoices_and_refunds(cases):
    three, four = cases["03"], cases["04"]["variants"]
    assert three["tools"]["allowed"] == ["C4"] and three["plugin_allowed"] == ["C3"]
    assert four["verified_matches"] == 1 and four["allow_history"] == 422 and four["same_wire_bytes"]
    assert four["fallback"] == {"batch": "protocol", "out_of_range": "protocol", "repeat": "protocol",
                                "timeout": "timeout", "fixed_batch": "fallback"}


def test_schedules_and_webhooks(cases):
    five, six = cases["05"], cases["06"]
    assert five["variants"]["history_multiset"] and five["variants"]["duplicate"] == "check_request"
    assert five["bare"]["sources"] == five["default"]["sources"] == ["none", "none"]
    assert five["explicit"]["sources"] == ["converted", "converted"]
    assert six["tools"]["allowed"] == ["C1", "S1"]
    assert six["variants"] == {"no_contract": ["S1"], "double_missing": "degraded",
                                "no_chroma": "degraded", "double_facts": ["missing"]}


def test_identical_shipping_errors_and_injection_filter(cases):
    assert cases["07"]["variants"] == {"distinct_422": 1, "confirmed_fixture": 200,
                                       "sources": ["none", "none", "same_name_query", "none"]}
    eight = cases["08"]
    assert eight["bare"]["items"] == 3 and eight["explicit"]["items"] == 1
    assert eight["variants"]["injection_fields_filtered"] and eight["pipeline"]["stop"] == "hidden"
    assert eight["tools"]["allowed"] == ["C1", "S1"]


def test_mismatched_ticket_and_two_step_limit(cases):
    nine, ten = cases["09"], cases["10"]
    assert nine["tools"]["F"] == "C1" and nine["tools"]["allowed"] == ["C2", "S2"]
    assert nine["pipeline"]["stop"] == "check_request" and nine["variants"]["actual_422_items"] == 1
    assert ten["variants"]["unqueried"] == [1]
    assert ten["tools"]["mock_requests"] == [2, 3] and len(ten["tools"]["A"]) == 2


@pytest.mark.parametrize("code", ["05", "11"])
def test_real_graph_subset_replay_and_concurrency(cases, code):
    wf = cases[code]["pipeline"]["workflow"]
    assert wf["paused"] and wf["restart_rebind"] and wf["changed"] == 409
    assert wf["concurrent_same"] == 202 and wf["other_key"] == wf["cancel_resume"] == 409
    assert wf["copies"] == 1 and not wf["resent"]
    assert wf["subset"] == {"static": "invalid", "fixture": 422}
    assert wf["full"] == {"static": "passed", "fixture": 200}


def test_frozen_tag_and_twenty_before_filtering(cases):
    first, second = cases["11"]["pipeline"]["rounds"]
    assert first["steps"][0]["new_codes"] == ["minimum"]
    assert second["steps"][0]["op"] == "use_same_name_query"
    assert first["steps"][1] == second["steps"][1]
    assert first["check"]["demo"] == second["check"]["demo"] == "not_run"
    twelve = cases["12"]
    assert twelve["pipeline"]["fixture_errors"] == 21
    assert twelve["variants"] == {"tail_alone_visible": True, "http": 422}
    assert twelve["default"]["items"] == twelve["explicit"]["items"] == 0


@pytest.mark.parametrize("missing", [True, False])
def test_sdk_usage_interception_and_sticky_breaker(missing):
    calls = []

    def dispatch(request):
        calls.append(request.content)
        response = {"id": "test", "object": "chat.completion", "created": 1, "model": "offline",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "{}"},
                                 "finish_reason": "stop"}]}
        if not missing:
            response["usage"] = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}
        return httpx2.Response(200, json=response)

    def factory(**kwargs):
        return OpenAI(**kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(dispatch)))

    import multi_tools
    import tool_calling
    meter = evaluation.Meter(3 if missing else 1, factory)
    with meter.installed(), multi_tools.OpenAI(api_key="offline", max_retries=0) as client:
        assert tool_calling.OpenAI == meter.client
        send = client.chat.completions.create
        if missing:
            with pytest.raises(RuntimeError, match="usage"):
                send(model="offline", messages=[])
        else:
            send(model="offline", messages=[])
            assert (meter.prompt, meter.completion) == (9, 2)
        with pytest.raises(RuntimeError, match="熔断"):
            send(model="offline", messages=[])
    assert meter.stopped and meter.requests == len(calls) == 1


def test_invalid_limits_and_zero_retry_policy():
    for value in (None, True, 0, 50):
        with pytest.raises(ValueError):
            evaluation.Meter(value, None)
    with pytest.raises(RuntimeError, match="关闭重试"):
        with evaluation.Meter(1, None).client(max_retries=1):
            pytest.fail("unexpected client")


@pytest.mark.parametrize("valid", [True, False])
def test_probe_uses_single_mocked_auto_request_and_rejects_non_json(valid):
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        content = '{"route":"clarify","error_index":1,"need":"detail"}' if valid else "not-json"
        return httpx2.Response(200, json={
            "id": "mock", "created": 1, "object": "chat.completion", "model": "offline",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11}})

    def factory(**kwargs):
        kwargs.pop("http_client").close()
        return OpenAI(**kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(respond)))

    meter = evaluation.Meter(3, factory)
    if valid:
        evaluation.probe(meter, "mock-only")
    else:
        with pytest.raises(RuntimeError, match="协议"):
            evaluation.probe(meter, "mock-only")
    assert meter.requests == len(requests) == 1 and meter.stopped == (not valid)
    assert requests[0]["tool_choice"] == "auto" and len(requests[0]["tools"]) == 1
    assert (meter.prompt, meter.completion) == (8, 3)
