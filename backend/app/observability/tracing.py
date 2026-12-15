"""Langfuse tracing (plan T9.2)."""

import hashlib


def langfuse_trace_id(run_id: str) -> str:
    """One trace per run: 32 lowercase hex chars (W3C trace id), derived from the run id so the
    worker and the admin page agree on it without storing anything."""
    return hashlib.sha256(f"researchos-run:{run_id}".encode()).hexdigest()[:32]
