"""Plane 3: Evaluation harness and CI regression gate.

Boundary rule: evaluation tooling may consume contracts and call serving APIs,
but neither `rag_api` nor `rag_ingest` may ever import `rag_evals`.
"""

__all__: list[str] = []
