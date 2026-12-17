import pytest
from pydantic import ValidationError

from evidence import Evidence


def test_same_fields_for_rule_doc_and_history():
    rule = Evidence(
        id="rule:missing",
        source_type="error_rule",
        title="Pydantic Validation Errors",
        content="缺少必填字段。",
        source_url="https://docs.pydantic.dev/latest/errors/validation_errors/#missing",
    )
    doc = Evidence(
        id="doc:body#create-your-data-model",
        source_type="official_doc",
        title="FastAPI Request Body",
        content="模型属性没有默认值时，通常必须提供。",
        source_url="https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model",
    )
    history = Evidence(
        id="case:2",
        source_type="history",
        title="漏填报错内容",
        content="补上 error 字段，保留原有的 title。",
    )

    rows = [(item.content, item.source_url or item.id) for item in (rule, doc, history)]

    assert rows == [
        ("缺少必填字段。", "https://docs.pydantic.dev/latest/errors/validation_errors/#missing"),
        ("模型属性没有默认值时，通常必须提供。", "https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model"),
        ("补上 error 字段，保留原有的 title。", "case:2"),
    ]
    assert history.source_url is None


def test_missing_content_reports_the_field():
    with pytest.raises(ValidationError) as exc:
        Evidence(id="case:2", source_type="history", title="漏填报错内容")

    error = exc.value.errors()[0]
    assert error["loc"] == ("content",)
    assert error["type"] == "missing"


def test_optional_fields_and_independent_metadata():
    first = Evidence(id="case:1", source_type="history", title="案例一", content="缺字段")
    second = Evidence(id="case:2", source_type="history", title="案例二", content="类型错误", source_url=None)
    first.metadata["field"] = "error"

    assert second.metadata == {}
    assert second.source_url is None
    assert second.tokens is None
    assert second.score is None


@pytest.mark.parametrize("field, value", [
    ("content", "  "),
    ("source_type", "typo"),
    ("tokens", -1),
])
def test_invalid_fields_are_rejected(field, value):
    data = {"id": "case:2", "source_type": "history", "title": "案例", "content": "缺字段"}
    data[field] = value
    with pytest.raises(ValidationError) as exc:
        Evidence(**data)
    assert exc.value.errors()[0]["loc"] == (field,)
