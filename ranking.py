"""Turn documents into Evidence, then rank the small local corpus without a server."""
import math
import re
from collections import Counter
from hashlib import sha256

from evidence import Evidence


def document(chunk: dict) -> Evidence:
    """BM25 and Chroma must give the same section the same ID."""
    text = chunk["text"].strip()
    url = chunk["source_url"]
    first_line, _, body = text.partition("\n")
    heading = re.fullmatch(r"#+ (.+) \{ #([\w-]+) \}", first_line)
    metadata = {}
    if heading:
        section, anchor = heading.groups()
        metadata["section"] = section
        url = url.partition("#")[0] + "#" + anchor
        identity = url
        text = body.strip() or section
    else:
        identity = url + ":" + sha256(text.encode()).hexdigest()
    return Evidence(id="doc:" + identity, source_type="official_doc",
                    title=chunk["title"], content=text, source_url=url, metadata=metadata)


# The local FastAPI corpus is English. Expand common Chinese concepts for BM25 only.
TERMS = {
    "请求体": "request body", "必填": "required", "可选": "optional",
    "查询参数": "query parameters", "路径参数": "path parameters",
    "字段": "field attribute", "默认值": "default value", "模型": "model",
    "布尔": "bool", "类型转换": "type conversion", "编辑器": "editor",
    "自动补全": "completion", "类型提示": "type hints", "响应头": "headers",
    "自定义": "custom", "异常": "exception", "处理函数": "handler",
    "校验": "validation", "自动文档": "automatic docs", "错误": "error",
}


def terms(text):
    parts = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text.lower())
    for part in parts:
        if part.isascii():
            yield part
        elif len(part) == 1:
            yield part
        else:
            for i in range(len(part) - 1):
                yield part[i:i + 2]


def bm25(query: str, documents: list[Evidence], limit=5) -> list[Evidence]:
    """BM25 with positive IDF. Non-matches never get a vote in RRF."""
    if not documents:
        return []
    expanded = " ".join(words for key, words in TERMS.items() if key in query)
    keywords = sorted(set(terms(query + " " + expanded)))
    counts = []
    for item in documents:
        section = item.metadata.get("section", "")
        counts.append(Counter(terms(f"{item.title} {section} {item.content}")))
    n = len(counts)
    mean_len = sum(c.total() for c in counts) / n or 1
    frequencies = Counter(term for c in counts for term in c)
    k1, b = 1.2, 0.75
    scored = []
    for item, count in zip(documents, counts, strict=True):
        norm = k1 * (1 - b + b * count.total() / mean_len)
        score = 0.0
        for word in keywords:
            tf = count[word]
            if tf:
                df = frequencies[word]
                idf = math.log1p((n - df + 0.5) / (df + 0.5))
                score += idf * tf * (k1 + 1) / (tf + norm)
        if score > 0:
            scored.append(item.model_copy(update={"score": score}))
    return sorted(scored, key=lambda d: (-d.score, d.id))[:limit]


def reciprocal_rank_fusion(keyword, vector, limit=3, *, keep_leaders=False) -> list[Evidence]:
    """Each retrieval method votes once per section, using 1-based ranks."""
    items, ranks = {}, {}
    for channel, results in (("bm25", keyword), ("vector", vector)):
        seen = set()
        for item in results:
            if item.id in seen:
                continue
            seen.add(item.id)
            items[item.id] = item
            ranks.setdefault(item.id, {})[channel] = len(seen)
    merged = []
    for key, item in items.items():
        score = sum(1 / (60 + rank) for rank in ranks[key].values())
        merged.append(item.model_copy(update={
            "score": score, "metadata": {**item.metadata, "ranks": ranks[key]},
        }))
    # Equal totals favor the multilingual vector result, then stable section ID.
    ordered = sorted(merged, key=lambda d: (
        -d.score, d.metadata["ranks"].get("vector", math.inf), d.id
    ))
    if not keep_leaders or len(ordered) <= limit or limit < 3:
        return ordered[:limit]

    # Experimental ablation, disabled in production. Two lists can agree on weak hits and push one strong hit out of the top 3.
    # Keep the RRF winner and both lists' leaders, then fill in RRF order.
    keep = {ordered[0].id}
    keep.update(key for key, by_method in ranks.items() if 1 in by_method.values())
    for item in ordered:
        if len(keep) == limit:
            break
        keep.add(item.id)
    return [item for item in ordered if item.id in keep]
