from error_hints import build_search_query


def test_body_missing_uses_required_body_model_guidance():
    raw = '{"detail":[{"loc":["body","error"],"type":"missing"}]}'
    query = build_search_query(raw)
    assert "request body" in query
    assert "required fields" in query
    assert "default value" in query


def test_query_integer_error_uses_query_parameter_guidance():
    raw = '{"loc":["query","limit"],"type":"int_parsing"}'
    query = build_search_query(raw)
    assert "query parameter" in query
    assert "integer" in query
    assert "request body" not in query


def test_unrecognized_inputs_keep_the_original_text():
    for raw in ("422", '普通问题：什么是 JSON？', '{"detail":', '{"loc":[{}],"type":"missing"}'):
        assert build_search_query(raw) == raw
