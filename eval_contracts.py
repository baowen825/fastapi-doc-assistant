"""Compare static constraints to FastAPI, offline. No model-generated repairs."""
import argparse
import json
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi.testclient import TestClient

from contracts import ContractInput, RequestSample, validate_sample
from eval_fixtures import CASES
from order_example import api, GOOD

# Additional probes fixed before the first run. These target coercion, bounds and mixed fields.
PROBES = [
    ("valid-upper", "51?page=1&price=18.66&size=100", {**GOOD, "category":"toy"}),
    ("valid-lower", "23?page=2&size=1&active=false", {**GOOD, "code":"一二三"}),
    ("ignored-query-id", "abc?page=3&order_id=51", GOOD),
    ("two-invalid-items", "76?page=4", {**GOOD, "tags":["ok", 11, None]}),
    ("invalid-email-and-page", "7?page=ABC", {**GOOD, "buyer":{"email":None}}),
    ("valid-false-number", "88?page=1&active=0", GOOD),
    ("query-boolean-alias", "90?page=1&active=yes", GOOD),
    ("query-decimal-integer", "83?page=1&size=2.0", GOOD),
    ("json-integer-text", "9?page=1", {**GOOD, "units":"5"}),
    ("json-boolean-integer", "9?page=1", {**GOOD, "units":True}),
    ("empty-model", "77?page=5", {}),
    ("price-and-extra", "41?page=2&price=free", {**GOOD,"gift":"yes"}),
]


def field_path(loc):
    return loc[0] + "".join(f"[{k}]" if isinstance(k,int) else "." + k for k in loc[1:])


def evaluate():
    existing = [(name, target, body) for name, target, body, _ in CASES if target is not None]
    rows, groups = [], {}
    with TestClient(api) as client:
        for group, examples in (("existing", existing), ("new", PROBES)):
            checks = []
            for name, target, body in examples:
                path, _, query = target.partition("?")
                spec = ContractInput(document=api.openapi(), method="POST", path="/orders/"+path)
                sample = RequestSample(query=dict(parse_qsl(query, keep_blank_values=True)), body=body)
                static = validate_sample(spec, sample)
                actual = client.post("/orders/" + target, json=body)
                if actual.status_code not in {200, 422}:
                    raise ValueError(f"{name} failed to run")
                locations = [field_path(d["loc"]) for d in actual.json().get("detail", [])]
                predicted = [issue["field"] for issue in static["issues"]]
                same = (static["status"], actual.status_code) in {("passed",200), ("invalid",422)}
                checks.append({"case":name, "group":group, "static":static["status"],
                    "fastapi":actual.status_code, "static_fields":sorted(set(predicted)),
                    "fastapi_fields":sorted(set(locations)), "same_decision":same,
                    "same_fields":set(predicted)==set(locations)})
            groups[group] = {"count":len(checks), "same_decision":sum(r["same_decision"] for r in checks),
                             "same_fields":sum(r["same_fields"] for r in checks)}
            rows.extend(checks)
    return {"groups":groups, "cases":rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = evaluate()
    print(result["groups"])
    for r in result["cases"]:
        if not r["same_decision"] or not r["same_fields"]:
            print(r["case"], r["static_fields"], r["fastapi_fields"])
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
            out.write("\n")
