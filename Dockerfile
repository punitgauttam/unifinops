FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

RUN pip install --no-cache-dir uv==0.13.12

COPY pyproject.toml uv.lock README.md ./
COPY backend ./backend
COPY agents ./agents
COPY workflows ./workflows
COPY rag ./rag
COPY ml ./ml

RUN uv sync --frozen --no-dev --group ai --group ml

EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
