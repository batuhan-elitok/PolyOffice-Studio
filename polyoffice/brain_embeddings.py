"""Optional local Ollama semantic embeddings + RRF hybrid search for 2nd Brain (zero pip deps).

Gracefully degrades to pure SQLite FTS5 with near-zero overhead when Ollama is not
running or no embedding model is installed locally.
"""

from __future__ import annotations

import hashlib
import json
import logging as _po_logging
import math
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any

_po_log = _po_logging.getLogger(__name__)

PREFERRED_EMBED_MODELS = (
    "nomic-embed-text",
    "mxbai-embed-large",
    "all-minilm",
    "bge-m3",
    "snowflake-arctic-embed",
)
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
_PROBE_CACHE: dict[str, Any] = {"ts": 0.0, "model": "", "base_url": ""}
_PROBE_TTL_SEC = 120.0


def ensure_embedding_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS brain_embeddings (
            slug TEXT PRIMARY KEY,
            content_hash TEXT NOT NULL,
            model TEXT NOT NULL,
            vector_json TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )


def content_sha256(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", errors="ignore")).hexdigest()[:24]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        na += fx * fx
        nb += fy * fy
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def detect_ollama_embed_model(base_url: str = DEFAULT_OLLAMA_URL, *, timeout_sec: float = 0.6) -> str:
    """Quickly detect an installed Ollama embedding model, cached for 120s."""
    now = time.monotonic()
    clean_url = str(base_url or DEFAULT_OLLAMA_URL).rstrip("/")
    if _PROBE_CACHE["base_url"] == clean_url and (now - _PROBE_CACHE["ts"]) < _PROBE_TTL_SEC:
        return str(_PROBE_CACHE["model"])
    found = ""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{clean_url}/api/tags", timeout=timeout_sec) as resp:
            data = json.loads(resp.read(131072).decode("utf-8", errors="replace"))
        models = [str(m.get("name") or "").strip() for m in (data.get("models") or []) if isinstance(m, dict)]
        low_map = {m.lower(): m for m in models}
        for pref in PREFERRED_EMBED_MODELS:
            for lm, orig in low_map.items():
                if lm == pref or lm.startswith(pref + ":"):
                    found = orig
                    break
            if found:
                break
        if not found:
            for lm, orig in low_map.items():
                if "embed" in lm:
                    found = orig
                    break
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        _po_log.debug("ollama embed probe unavailable: %s", exc)
    _PROBE_CACHE.update({"ts": now, "model": found, "base_url": clean_url})
    return found


def fetch_ollama_embedding(
    text: str,
    model: str,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    timeout_sec: float = 2.5,
) -> list[float] | None:
    clean_text = str(text or "").strip()[:3000]
    if not clean_text or not model:
        return None
    clean_url = str(base_url or DEFAULT_OLLAMA_URL).rstrip("/")
    payload = json.dumps({"model": model, "prompt": clean_text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{clean_url}/api/embeddings",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read(262144).decode("utf-8", errors="replace"))
        emb = data.get("embedding")
        if isinstance(emb, list) and len(emb) >= 8:
            return [float(v) for v in emb]
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        _po_log.debug("ollama embedding call skipped: %s", exc)
    return None


def upsert_note_embedding(
    conn: sqlite3.Connection,
    slug: str,
    text: str,
    vector: list[float],
    model: str,
) -> None:
    ensure_embedding_table(conn)
    conn.execute(
        """
        INSERT INTO brain_embeddings (slug, content_hash, model, vector_json, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(slug) DO UPDATE SET
            content_hash=excluded.content_hash,
            model=excluded.model,
            vector_json=excluded.vector_json,
            updated_at=excluded.updated_at
        """,
        (slug, content_sha256(text), model, json.dumps(vector), time.time()),
    )


def semantic_rank_slugs(
    conn: sqlite3.Connection,
    query_vec: list[float],
    *,
    allowed_slugs: set[str] | None = None,
    min_score: float = 0.32,
    top_k: int = 20,
) -> list[tuple[str, float]]:
    """Rank stored embeddings by cosine similarity."""
    ensure_embedding_table(conn)
    rows = conn.execute("SELECT slug, vector_json FROM brain_embeddings").fetchall()
    scored: list[tuple[str, float]] = []
    for row in rows:
        slug = str(row[0])
        if allowed_slugs is not None and slug not in allowed_slugs:
            continue
        try:
            vec = json.loads(row[1])
            sim = cosine_similarity(query_vec, vec)
            if sim >= min_score:
                scored.append((slug, sim))
        except Exception as exc:
            _po_log.debug("invalid stored embedding for %s: %s", slug, exc)
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[: max(1, int(top_k))]


def rrf_blend(
    fts_slugs: list[str],
    sem_ranked: list[tuple[str, float]],
    *,
    k: int = 60,
) -> list[str]:
    """Reciprocal Rank Fusion combining FTS5 hits and semantic cosine hits."""
    scores: dict[str, float] = {}
    for rank, slug in enumerate(fts_slugs, start=1):
        scores[slug] = scores.get(slug, 0.0) + 1.0 / (k + rank)
    for rank, (slug, _sim) in enumerate(sem_ranked, start=1):
        scores[slug] = scores.get(slug, 0.0) + 0.85 / (k + rank)
    return [s for s, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]
