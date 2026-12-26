import json
from functools import lru_cache
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
INDEX_DIR = PROJECT_DIR / "data" / "chroma"
COLLECTION_NAME = "fastapi_docs"
MODEL_NAME = "intfloat/multilingual-e5-small"


@lru_cache(maxsize=1)
def load_embedding_model():
    from sentence_transformers import SentenceTransformer

    local_model = PROJECT_DIR / ".venv" / "models" / "multilingual-e5-small"
    if (local_model / "revision.txt").is_file():
        return SentenceTransformer(str(local_model), device="cpu", local_files_only=True)
    return SentenceTransformer(MODEL_NAME, device="cpu", local_files_only=True)


def build_index(index_dir=INDEX_DIR):
    import chromadb

    chunks_file = PROJECT_DIR / "data" / "chunks.json"
    chunks = json.loads(chunks_file.read_text(encoding="utf-8"))
    if not chunks:
        raise ValueError("chunks.json 为空，请先运行 split_document.py")

    documents = [chunk["text"] for chunk in chunks]
    ids = [f"chunk-{number}" for number in range(1, len(chunks) + 1)]
    metadatas = [
        {"title": chunk["title"], "source_url": chunk["source_url"]}
        for chunk in chunks
    ]

    print(f"正在为 {len(documents)} 段正文计算向量…", flush=True)
    model = load_embedding_model()
    vectors = model.encode(
        ["passage: " + document for document in documents],
        normalize_embeddings=True,
    )

    client = chromadb.PersistentClient(path=str(index_dir))
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=None,
        configuration={"hnsw": {"space": "cosine"}},
    )
    collection.upsert(
        ids=ids,
        documents=documents,
        embeddings=vectors.tolist(),
        metadatas=metadatas,
    )

    # Rebuilding from a smaller file also removes old entries from this index.
    stale_ids = sorted(set(collection.get(include=[])["ids"]) - set(ids))
    if stale_ids:
        collection.delete(ids=stale_ids)

    print(f"已写入 {collection.count()} 个片段，向量维度 {vectors.shape[1]}")
    print(f"索引目录：{index_dir}")


if __name__ == "__main__":
    build_index()
