import json
import chromadb
from pathlib import Path

from sentence_transformers import SentenceTransformer


chunks_path = Path(__file__).parent / "data" / "chunks.json"
chunks = json.loads(chunks_path.read_text(encoding="utf-8"))

question = "VS Code 里怎么获得自动补全提示？"
headings = ("## Create your data model", "## Editor support")
passages = [
    next(chunk["text"] for chunk in chunks if chunk["text"].startswith(heading))
    for heading in headings
]

print("Loading the local embedding model...", flush=True)
local_model = Path(__file__).parent / ".venv" / "models" / "multilingual-e5-small"
if (local_model / "revision.txt").is_file():
    model = SentenceTransformer(str(local_model), device="cpu", local_files_only=True)
else:
    model = SentenceTransformer("intfloat/multilingual-e5-small", device="cpu")
query_vector = model.encode("query: " + question, normalize_embeddings=True)
passage_vectors = model.encode(
    ["passage: " + passage for passage in passages],
    normalize_embeddings=True,
)
scores = model.similarity(query_vector, passage_vectors)[0]

print("Question:", question)
print("Vector dimensions:", len(query_vector))
for heading, score in zip(headings, scores, strict=True):
    print(f"{float(score):.4f}  {heading.removeprefix('## ')}")
best_index = int(scores.argmax())
print("Best match:", headings[best_index].removeprefix("## "))

client = chromadb.EphemeralClient()
collection = client.create_collection(
    name="fastapi_demo",
    embedding_function=None,
)

collection.add(
    ids=["data-model", "editor-support"],
    embeddings=passage_vectors.tolist(),
    documents=passages,
)

result = collection.query(
    query_embeddings=[query_vector.tolist()],
    n_results=1,
)

best_passage = result["documents"][0][0]
print("Chroma best match:", best_passage.splitlines()[0])