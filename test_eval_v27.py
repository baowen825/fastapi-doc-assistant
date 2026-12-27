"""Offline contract tests for the V2.7 independent evaluation suite."""
import json
import os
from pathlib import Path

import eval_v27

ROOT = Path(__file__).resolve().parent


def test_offline_guard_strips_and_restores_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "temporary-canary")
    with eval_v27.offline_guard():
        assert "DEEPSEEK_API_KEY" not in os.environ
        assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"
        assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["DEEPSEEK_API_KEY"] == "temporary-canary"


def test_independent_cases_do_not_overlap_previous_routes():
    old_v257 = json.loads((ROOT / "docs" / "v257-cases.json").read_text(encoding="utf-8"))
    old_routes = {c["route"] for c in old_v257} | {"/orders/{order_id}"}
    new_cases = json.loads(eval_v27.CASES_PATH.read_text(encoding="utf-8"))
    new_routes = {c["route"] for c in new_cases if c.get("route")}
    assert len(new_cases) == 8
    assert new_routes.isdisjoint(old_routes)


def test_v27_independent_cold_eval_passes():
    result = eval_v27.evaluate(warm=False)
    assert result["paid_deepseek_calls"] == 0
    assert result["canary_hits_total"] == 0
    assert result["passed_cases"] == result["total_cases"] == 8
    assert not result["failures"]
