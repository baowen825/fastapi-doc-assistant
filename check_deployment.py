"""Read-only checks against the published FastAPI workbench, using only Python's stdlib."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import re


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check(port, with_index):
    def request(path, payload=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            if payload is None:
                connection.request("GET", path)
            else:
                connection.request("POST", path, json.dumps(payload),
                                   {"Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read()
            require(response.status == 200, f"{path} returned HTTP {response.status}")
            return data
        finally:
            connection.close()

    require(json.loads(request("/health")).get("status") == "ok", "Unexpected health response")
    home = request("/").decode()
    assets = re.findall(r'["\'](/assets/[^"\']+\.(?:js|css))["\']', home)
    require(any(url.endswith(".js") for url in assets), "Vue entry script missing")
    for url in assets:
        data = request(url)
        require(data and not data.lstrip().startswith(b"<"), f"Invalid asset: {url}")
    print(f"OK  health, homepage and {len(assets)} Vue assets")

    demo = json.loads(request("/ask/demo"))
    stages = demo["stages"]
    require([s["status"] for s in stages] == [422, 422, 200], "Unexpected order statuses")
    require([len(s["errors"]) for s in stages] == [4, 1, 0], "Unexpected error count")
    require(stages[1]["errors"][0]["field"] == "path.order_id", "Misplaced order ID not found")
    print("OK  orders: 422 -> 422 -> 200, errors: 4 -> 1 -> 0")

    for size, status in (("101", 422), ("100", 200)):
        fields = {**stages[2]["fields"], "size": size}
        result = json.loads(request("/ask/demo", fields))
        require(result["status"] == status, f"Wrong order status for size={size}")
        sample = {
            "contract": {"document": demo["document"], "method": "POST",
                         "path": result["url"].split("?")[0]},
            "request": {"query": result["query"], "body": result["body"]},
        }
        report = json.loads(request("/ask/check", sample))
        expected = ["query.size"] if status == 422 else []
        require([e["field"] for e in result["errors"]] == expected, "Wrong replay field")
        require([i["field"] for i in report["issues"]] == expected, "Wrong OpenAPI field")
        require(report["status"] == ("invalid" if expected else "passed"), "Wrong static status")
    print("OK  OpenAPI and local replay: size=101 rejected, size=100 accepted")

    sample = stages[1]
    original = {
        "method": "POST", "path": sample["url"].split("?")[0],
        "query": sample["query"], "body": sample["body"], "document": demo["document"],
        "detail": [{"loc": ["path", "order_id"], "type": "int_parsing"}],
    }
    proposal = json.loads(request("/ask/repair", original))
    item, = proposal["suggestions"]
    require(proposal["mode"] == "local" and item.get("candidate") == "123", "Missing local candidate")
    change = {key: item[key] for key in ("target", "state", "old")}
    change.update(confirmed=True, value=item["candidate"])
    repaired = json.loads(request("/ask/repair/copy", {
        "original": original, "changes": [change], "demo": True,
    }))
    require(repaired["copy"]["path"] == "/orders/123" and
            repaired["copy"]["query"] == original["query"], "Wrong order copy")
    require(repaired["static"]["after"]["status"] == "passed" and
            [repaired["replay"][k]["status"] for k in ("before", "after")] == [422, 200],
            "Unexpected repair verification")
    print("OK  local repair: confirmed path only, copy passed static check and replay 422 -> 200")

    if not with_index:
        print("SKIP  hybrid retrieval (--skip-index)")
        return
    answer = json.loads(request("/ask/rag", {
        "question": "FastAPI editor support code completion", "local_only": True,
    }))
    require(answer["local_only"] and answer["route"] == "hybrid", "Wrong retrieval route")
    channels = {key for item in answer["sources"] for key in item.get("ranks", {})}
    require({"bm25", "vector"} <= channels, "Missing BM25 or vector results; check the index")
    print(f"OK  hybrid retrieval: BM25 + vector, {len(answer['sources'])} sources")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--skip-index", action="store_true", help="Check the demo before indexing")
    args = parser.parse_args()
    try:
        check(args.port, not args.skip_index)
    except (OSError, HTTPException, RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise SystemExit(f"FAIL  {exc}") from exc
