"""UniFinOps API (academic prototype, SYNTHETIC data only)."""

from fastapi import FastAPI

from backend.api.routes import router

app = FastAPI(
    title="UniFinOps API",
    version="0.1.0",
    description="Academic prototype for auditable university finance workflows. SYNTHETIC data "
    "only. No endpoint can pay, transfer money, or change vendor bank details.",
)
app.include_router(router)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Return a lightweight process health response."""
    return {"status": "ok", "service": "unifinops-api"}
