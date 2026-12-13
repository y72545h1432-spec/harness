"""Harness v2 — 7-layer ETCLOVG + ModularRSI agent harness."""

__version__ = "0.1.0"

LAYERS: tuple[str, ...] = (
    "execution",
    "tools",
    "context",
    "lifecycle",
    "governance",
    "verification",
    "observability",
)
