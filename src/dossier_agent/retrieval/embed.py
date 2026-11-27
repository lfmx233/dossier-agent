"""Optional dense retrieval backend (A4).

The default install stays lexical. A4 requires the `fastembed` extra and a
local ONNX snapshot; nothing here downloads a model at query time. The model
is loaded once per process and shared by all runs.

Configuration:
  DOSSIER_EMBED_BACKEND=fastembed|none   (default fastembed when requested)
  DOSSIER_EMBED_MODEL=BAAI/bge-small-en-v1.5
  DOSSIER_EMBED_MODEL_PATH=<snapshot dir> (recommended; avoids HF cache)
  DOSSIER_EMBED_CACHE=<dir>               (fallback when no local snapshot)
  DOSSIER_EMBED_THREADS=<int>
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..config import PROJECT_ROOT

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_LOCAL_PATH = PROJECT_ROOT / "data" / "model-bge"


class EmbeddingError(RuntimeError):
    pass


class FastEmbedder:
    """Thin wrapper around fastembed TextEmbedding.

    Indexing uses passage_embed; queries use query_embed. For bge the two
    differ only by an instruction prefix, but keeping them separate leaves
    room for models where the distinction matters.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        *,
        model_path: Path | str | None = None,
        cache_dir: Path | str | None = None,
        threads: int | None = None,
    ) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise EmbeddingError(
                "fastembed is not installed; install the vector extra or unset DOSSIER_EMBED_BACKEND"
            ) from exc
        kwargs: dict[str, Any] = {}
        if model_path:
            path = Path(model_path)
            if not path.exists():
                raise EmbeddingError(f"embedding model path does not exist: {path}")
            kwargs["specific_model_path"] = str(path)
        elif cache_dir:
            kwargs["cache_dir"] = str(cache_dir)
        if threads:
            kwargs["threads"] = int(threads)
        self.model_name = model_name
        self.model_path = str(model_path) if model_path else ""
        self._model = TextEmbedding(model_name, **kwargs)
        self.dim = int(self._model.embedding_size)

    @property
    def name(self) -> str:
        return self.model_name

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.passage_embed(list(texts))
        return [[float(value) for value in vector] for vector in vectors]

    def embed_query(self, text: str) -> list[float]:
        vector = next(iter(self._model.query_embed([text])))
        return [float(value) for value in vector]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self.embed_passages(texts)


_CACHE: dict[tuple[str, str, str, int], FastEmbedder] = {}


def get_embedder(*, required: bool = False) -> FastEmbedder | None:
    """Return the configured embedder, or None when the backend is off.

    required=True turns a missing/disabled backend into an error instead of
    silently running lexical retrieval while the caller believes vectors are
    enabled.
    """
    backend = os.getenv("DOSSIER_EMBED_BACKEND", "fastembed").strip().lower()
    if backend in {"", "none", "off", "disabled"}:
        if required:
            raise EmbeddingError("DOSSIER_EMBED_BACKEND is disabled; A4 needs a vector backend")
        return None
    if backend != "fastembed":
        raise EmbeddingError(f"unknown DOSSIER_EMBED_BACKEND: {backend}")

    model = os.getenv("DOSSIER_EMBED_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    raw_path = os.getenv("DOSSIER_EMBED_MODEL_PATH", "").strip()
    if raw_path:
        model_path: Path | None = Path(raw_path).expanduser().resolve()
    elif DEFAULT_LOCAL_PATH.exists():
        model_path = DEFAULT_LOCAL_PATH
    else:
        model_path = None
    raw_cache = os.getenv("DOSSIER_EMBED_CACHE", "").strip()
    cache_dir: Path | None = Path(raw_cache).expanduser().resolve() if raw_cache else None
    try:
        threads = int(os.getenv("DOSSIER_EMBED_THREADS", "0") or 0)
    except ValueError:
        threads = 0
    key = (model, str(model_path or ""), str(cache_dir or ""), threads)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    embedder = FastEmbedder(
        model, model_path=model_path, cache_dir=cache_dir, threads=threads or None
    )
    _CACHE[key] = embedder
    return embedder


def embedding_input(chunk: dict[str, Any]) -> str:
    """Text sent to the passage encoder for one chunk."""
    parts = [
        str(chunk.get("title") or "").strip(),
        str(chunk.get("heading") or "").strip(),
        str(chunk.get("text") or "").strip(),
    ]
    return "\n".join(part for part in parts if part)


def batched(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    if size <= 0:
        raise ValueError("batch size must be positive")
    for start in range(0, len(items), size):
        yield items[start : start + size]
