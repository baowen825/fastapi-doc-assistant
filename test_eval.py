from eval_fixtures import extra_cases, required_sections
from eval_rag import original_cases, rule_anchors


def test_offline_set_has_distinct_names_and_labels():
    cases = original_cases() + extra_cases()
    assert len(cases) == len({name for name, _ in cases}) == 30
    assert sum(bool(required_sections(name)) for name, _ in cases) == 26


def test_first_and_multi_rule_controls_are_different():
    question = dict(original_cases())["path-and-body"]
    assert rule_anchors(question, first_only=True) == ["int_parsing"]
    assert set(rule_anchors(question, first_only=False)) == {"int_parsing", "missing"}
    assert rule_anchors("422", first_only=False) == []
