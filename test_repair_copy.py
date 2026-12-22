"""Changes require a field-level confirmation. All replays stay in-process."""
from copy import deepcopy
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from main import app
from order_example import api, GOOD

client = TestClient(app)
T = ["path", "order_id"]


def issue(target, kind):
    return {"loc": target, "type": kind}


def edit(target, old, value, state="found"):
    return {"target": target, "state": state, "old": old, "value": value, "confirmed": True}


def order():
    return {"method": "POST", "path": "/orders/abc", "body": GOOD,
            "query": {"order_id":"123","page":"1","price":"12.5","size":"1"},
            "document": deepcopy(api.openapi()), "detail":[issue(T,"int_parsing")]}


def run(data, changes, demo=False):
    return client.post("/ask/repair/copy", json={"original":data, "changes":changes,"demo":demo})


def test_confirmed_copy_keeps_unrelated_fields_and_replays_only_example():
    original = order()
    with patch("main.complete_answer") as model:
        res = run(original,[edit(T,"abc","123")],True)
    assert res.status_code == 200, res.text[:150]
    out = res.json()
    assert out["copy"] == {"method":"POST","path":"/orders/123",
                           "body":original["body"],"query":original["query"]}
    assert out["static"]["before"]["status"] == "invalid"
    assert out["static"]["after"]["status"] == "passed"
    assert [out["replay"][k]["status"] for k in ("before","after")] == [422,200]
    assert out["replay"]["before"]["errors"] == [issue(T,"int_parsing")]
    assert out["replay"]["after"]["errors"] == []
    assert out["changes"] == [{"target":T,"state":"found","old":"abc","value":"123"}]
    model.assert_not_called()


def test_user_endpoint_never_sends_even_if_schema_matches_demo():
    data=order()
    with patch("repair_copy.TestClient") as replay:
        result=run(data,[edit(T,"abc","123")]).json()
    assert result["replay"] is None
    replay.assert_not_called()


def test_incomplete_fix_does_not_claim_pass():
    data=order()
    data["query"]["size"]="101"
    result=run(data,[edit(T,"abc","123")],True).json()
    assert result["static"]["after"]["status"] == "invalid"
    assert result["replay"]["after"]["status"] == 422
    assert result["replay"]["after"]["errors"][0]["loc"] == ["query","size"]


def test_fill_missing_and_correct_nested_type_without_spec():
    first, second = ["body","error"], ["body","items",0,"qty"]
    src={"method":"POST","path":"/cases","body":{"title":"T","items":[{"qty":2}]},
         "detail":[issue(first,"missing"),issue(second,"string_type")]}
    out=run(src,[edit(first,None,"实际报错","absent"),edit(second,2,"2")]).json()
    assert out["copy"]["body"] == {"title":"T","items":[{"qty":"2"}],"error":"实际报错"}
    assert out["static"] is None and out["replay"] is None


@pytest.mark.parametrize("change", [
    {**edit(T,"abc","123"),"confirmed":False},
    {**edit(T,"abc","123"),"confirmed":"true"},
    edit(T,"wrong","123"), edit(["query","order_id"],"123","999"),
    edit(["header","Authorization"],None,"evil","absent"),edit(T,"abc","../else"),
    edit(T,"abc","12?x=y"),edit(T,"abc","still-bad"),edit(T,"abc","abc"),
    edit(T,"abc","[已隐藏]"),edit(T,"abc",""),
])
def test_stale_wrong_or_unconfirmed_edits_are_rejected(change):
    assert run(order(),[change]).status_code == 422


def test_rejects_double_edits_and_incorrect_mode():
    change=edit(T,"abc","123")
    assert run(order(),[change,change]).status_code == 422
    assert run({**order(),"use_model":True},[change]).status_code == 422
    assert run({**order(),"document":None},[change]).status_code == 422
    assert run({**order(),"path":"/else/abc"},[change],True).status_code == 422
    assert run({**order(),"origin":"https://somewhere.invalid"},[change]).status_code == 422


def test_query_copy_and_private_field_guard():
    pos=["query","size"]
    data=order()
    data["detail"]=[issue(pos,"less_than_equal")]
    data["query"]["size"]="101"
    assert run(data,[edit(pos,"101","100")]).json()["copy"]["query"]["size"] == "100"
    secret=["body","password"]
    data["body"]={"password":"[已隐藏]"}
    data["detail"]=[issue(secret,"string_type")]
    assert run(data,[edit(secret,"[已隐藏]","abc")]).status_code == 422


def test_header_checks_are_skipped_when_headers_are_not_collected():
    source = order()
    source["document"]["paths"]["/orders/{order_id}"]["post"]["parameters"].append({
        "in":"header", "name":"X-Client", "schema":{"type":"string"}, "required":True})
    reports = run(source,[edit(T,"abc","123")]).json()["static"]
    assert reports["after"]["issues"] == []
    assert reports["after"]["status"] == "partial"
    assert "请求头" in reports["after"]["skipped"]


@pytest.mark.parametrize("key", ["auth","X-Access-Key","pwd","jwt","signature","full_name"])
def test_cannot_add_a_missing_secret_or_personal_value(key):
    field = ["body",key]
    src = {"method":"POST", "path":"/cases", "body":{}, "detail":[issue(field,"missing")]}
    assert run(src,[edit(field,None,"secret-to-block","absent")]).status_code == 422


def test_reject_a_nested_change_when_the_original_parent_does_not_exist():
    field = ["body","missing_parent","name"]
    src = {"method":"POST","path":"/cases","body":{},"detail":[issue(field,"missing")]}
    assert run(src,[edit(field,None,"example","absent")]).status_code == 422
