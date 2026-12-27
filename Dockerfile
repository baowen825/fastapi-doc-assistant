FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/vite.config.js ./
COPY frontend/src/ ./src/
RUN npm run build

FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    FRONTEND_DIR=/app/site \
    WORKFLOW_CONTAINER=1 \
    WORKFLOW_DIR=/app/data/workflows \
    HF_HOME=/app/data/huggingface

WORKDIR /app
ARG WITH_MYSQL=0
ARG WITH_RAG=0
COPY requirements.txt requirements-mysql.txt ./
RUN case "$WITH_MYSQL" in 0) : ;; 1) : ;; *) echo "WITH_MYSQL must be 0 or 1" >&2; exit 1 ;; esac \
    && case "$WITH_RAG" in 0) : ;; 1) : ;; *) echo "WITH_RAG must be 0 or 1" >&2; exit 1 ;; esac \
    && if [ "$WITH_RAG" = 1 ]; then \
         apt-get update \
         && apt-get install -y --no-install-recommends libgomp1 \
         && rm -rf /var/lib/apt/lists/*; \
       fi \
    && pip install --no-cache-dir -r requirements.txt \
    && if [ "$WITH_MYSQL" = 1 ]; then pip install --no-cache-dir -r requirements-mysql.txt; fi \
    && if [ "$WITH_RAG" = 1 ]; then \
         pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.15.0+cpu" \
         && pip install --no-cache-dir -c requirements.txt "sentence-transformers==6.3.0" "chromadb==1.5.9"; \
       fi \
    && pip check

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app/data --no-create-home app \
    && mkdir -p /app/data/workflows \
    && chown app:app /app/data /app/data/workflows \
    && chmod 700 /app/data/workflows
COPY main.py case_history.py repair.py repair_copy.py tool_calling.py context_budget.py contracts.py order_example.py order_demo.py init_db.py error_hints.py evidence.py ranking.py retrieval.py read_sources.py split_document.py build_index.py search_docs.py ./
COPY multi_tools.py tool_protocol.py ./
COPY case_store.py migrate_cases_to_mysql.py ./
COPY repair_preview.py preview_protocol.py preview_evidence.py ./
COPY workflow_api.py workflow_store.py workflow_engine.py workflow_protocol.py ./
COPY fastapi_assistant/__init__.py fastapi_assistant/capture.py fastapi_assistant/events.py fastapi_assistant/pairing.py fastapi_assistant/safety.py ./fastapi_assistant/
COPY --chown=app:app data/sources.json ./data/
COPY --from=frontend /build/dist ./site/

USER app
WORKDIR /app/data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=3).close()"]
# WITH_RAG=0 runs Lite (no PyTorch/Chroma); WITH_RAG=1 requires an existing offline E5 cache for indexing and vector search.
CMD ["sh", "-c", "python /app/init_db.py --auto && exec env HF_HUB_OFFLINE=1 uvicorn main:app --host 0.0.0.0 --port 8000"]
