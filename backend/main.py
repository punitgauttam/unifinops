"""Minimal API scaffold; finance routes will be added in later milestones."""

from fastapi import FastAPI

app = FastAPI(
    title="UniFinOps API",
    version="0.1.0",
    description="Academic prototype for auditable university finance workflows.",
)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Return a lightweight process health response."""
    return {"status": "ok", "service": "unifinops-api"}
