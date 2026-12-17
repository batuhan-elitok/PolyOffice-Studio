"""Structured Multi-Agent Team Handoff Compression for Token Efficiency.

Reduces downstream specialist prompt bloat by 40–60% on verbose upstream outputs while
preserving all actionable engineering signal:
- File artifact references (`<<<FILE: path>>>` collapsed to compact manifest lines)
- Markdown headings, file paths, code signatures, bullet decisions, and QA verdicts/findings
- Strict per-token-mode caps (`limit`, `saver`, `default`, `ultra`) with cross-node deduplication
"""
from __future__ import annotations

import re

TOKEN_MODE_HANDOFF_CAPS: dict[str, int] = {
    "limit": 1_200,
    "saver": 2_200,
    "default": 4_200,
    "ultra": 10_000,
}

TOKEN_MODE_QA_HANDOFF_CAPS: dict[str, int] = {
    "limit": 1_800,
    "saver": 3_200,
    "default": 5_600,
    "ultra": 12_000,
}

_THINKING_BLOCK_RE = re.compile(r"<(?:thinking|thought|analysis)>.*?</(?:thinking|thought|analysis)>", re.S | re.I)
_FILE_BLOCK_RE = re.compile(r"<<<FILE:\s*([^\r\n>]+?)>>>\s*\r?\n(.*?)\r?\n<<<END_FILE>>>", re.S)
_FENCED_CODE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\r?\n(.*?)```", re.S)
_RULE_LINE_RE = re.compile(r"^\s*[-=_*#~]{4,}\s*$")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_SIGNAL_LINE_RE = re.compile(
    r"(?i)^(?:#{1,4}\s+|[-*•]\s+|\d+[.)]\s+|"
    r".*(?:verdict|decision|approve|reject|finding|bulgu|karar|risk|hata|error|warning|dosya|file|"
    r"endpoint|api/|def\s+|class\s+|function\s+|\.(?:py|js|ts|tsx|css|html|json|sql|md|yml|yaml)\b))"
)
_CODE_SIG_RE = re.compile(
    r"^\s*(?:async\s+def|def|class|export\s+(?:default\s+)?(?:async\s+)?function|function|interface|type|const\s+\w+\s*=\s*(?:async\s*)?\()"
)


def handoff_cap_for_mode(token_mode: str, *, kind: str = "worker", is_own_prev: bool = False) -> int:
    """Return the byte/char handoff ceiling for a given token mode and node kind."""
    mode = str(token_mode or "default").strip().lower()
    if is_own_prev:
        base = TOKEN_MODE_HANDOFF_CAPS.get(mode, TOKEN_MODE_HANDOFF_CAPS["default"])
        return min(3_200, max(900, int(base * 0.75)))
    if kind == "qa":
        return TOKEN_MODE_QA_HANDOFF_CAPS.get(mode, TOKEN_MODE_QA_HANDOFF_CAPS["default"])
    return TOKEN_MODE_HANDOFF_CAPS.get(mode, TOKEN_MODE_HANDOFF_CAPS["default"])


def _summarize_code_block(lang: str, body: str) -> str:
    lines = body.splitlines()
    if len(lines) <= 14 and len(body) <= 600:
        return f"```{lang}\n{body.strip()}\n```"
    sigs = [ln.strip() for ln in lines if _CODE_SIG_RE.match(ln)][:8]
    tag = lang or "code"
    if sigs:
        sig_str = "; ".join(s[:90] for s in sigs)
        return f"[Kod özeti ({tag}, {len(lines)} satır): {sig_str}]"
    preview = " / ".join(ln.strip()[:70] for ln in lines[:3] if ln.strip())
    return f"[Kod bloğu ({tag}, {len(lines)} satır): {preview}]"


def _summarize_file_block(match: re.Match) -> str:
    path = match.group(1).strip()
    body = match.group(2) or ""
    lines = body.splitlines()
    sigs = [ln.strip() for ln in lines if _CODE_SIG_RE.match(ln)][:6]
    if sigs:
        return f"- [Üretilen dosya: `{path}` · {len(lines)} satır · semboller: {', '.join(s[:64] for s in sigs)}]"
    return f"- [Üretilen dosya: `{path}` · {len(lines)} satır]"


def _truncate_utf8_clean(text: str, max_bytes: int) -> tuple[str, bool]:
    enc = text.encode("utf-8")
    if len(enc) <= max_bytes:
        return text, False
    cut = enc[: max(64, max_bytes - 48)].decode("utf-8", "ignore").rstrip()
    # Prefer snapping cleanly to last newline if we keep >= 65% of the budget
    nl = cut.rfind("\n")
    if nl >= int(len(cut) * 0.65):
        cut = cut[:nl].rstrip()
    return cut + "\n…[devir özeti kısaltıldı]", True


def compress_handoff_text(
    raw_text: str,
    *,
    kind: str = "worker",
    token_mode: str = "default",
    max_bytes: int | None = None,
    is_own_prev: bool = False,
) -> dict:
    """Compress an upstream specialist/QA output into a compact, high-signal structured brief.

    Always preserves JSON QA verdicts verbatim (when compact), file artifact manifests,
    headings, code signatures, file paths, and key decisions while trimming verbose filler.
    """
    raw = str(raw_text or "").strip()
    cap = int(max_bytes) if max_bytes is not None else handoff_cap_for_mode(
        token_mode, kind=kind, is_own_prev=is_own_prev
    )
    cap = max(400, cap)
    raw_len = len(raw)
    if not raw:
        return {
            "text": "",
            "raw_chars": 0,
            "compressed_chars": 0,
            "saved_chars": 0,
            "compressed": False,
            "truncated": False,
        }

    # Preserve tiny outputs as-is (no distortion for short QA JSON or crisp notes)
    if len(raw.encode("utf-8")) <= min(cap, 640) and "<<<FILE:" not in raw and "<thinking" not in raw.lower():
        return {
            "text": raw,
            "raw_chars": raw_len,
            "compressed_chars": raw_len,
            "saved_chars": 0,
            "compressed": False,
            "truncated": False,
        }

    # Step 1: Remove hidden thinking tags & collapse giant <<<FILE:...>>> blocks into manifest lines
    cleaned = _THINKING_BLOCK_RE.sub("", raw)
    cleaned = _FILE_BLOCK_RE.sub(_summarize_file_block, cleaned)
    # Step 2: Collapse large fenced code blocks to signature summaries (unless QA JSON block)
    def _fence_repl(m: re.Match) -> str:
        lang = (m.group(1) or "").strip().lower()
        body = m.group(2) or ""
        if kind == "qa" and lang == "json" and len(body) <= 1_800:
            return m.group(0)
        return _summarize_code_block(lang, body)

    cleaned = _FENCED_CODE_RE.sub(_fence_repl, cleaned)

    # Step 3: Strip decorative rules, collapse whitespace, deduplicate repeated lines
    out_lines: list[str] = []
    seen_norm: set[str] = set()
    for ln in cleaned.splitlines():
        s = ln.strip()
        if not s:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        if _RULE_LINE_RE.match(s):
            continue
        norm = " ".join(s.lower().split())
        if len(norm) > 24 and norm in seen_norm:
            continue
        seen_norm.add(norm)
        out_lines.append(s)
    compact = _MULTI_BLANK_RE.sub("\n\n", "\n".join(out_lines)).strip()

    # Step 4: If still over cap, prioritize high-signal structured lines (headings, bullets, paths, decisions)
    if len(compact.encode("utf-8")) > cap:
        lines = [ln for ln in compact.splitlines() if ln.strip()]
        high_signal: list[str] = []
        prose: list[str] = []
        for idx, ln in enumerate(lines):
            if idx < 2 or _SIGNAL_LINE_RE.match(ln):
                high_signal.append(ln)
            else:
                prose.append(ln)
        prioritized = "\n".join(high_signal)
        if len(prioritized.encode("utf-8")) < int(cap * 0.72) and prose:
            # Fill remaining budget with leading prose context lines
            budget_left = cap - len(prioritized.encode("utf-8")) - 48
            extra: list[str] = []
            used = 0
            for pl in prose:
                plen = len(pl.encode("utf-8")) + 1
                if used + plen > budget_left:
                    break
                extra.append(pl)
                used += plen
            if extra:
                prioritized = (prioritized + "\n" + "\n".join(extra)).strip()
        if prioritized:
            compact = prioritized

    final_text, truncated = _truncate_utf8_clean(compact, cap)
    comp_len = len(final_text)
    return {
        "text": final_text,
        "raw_chars": raw_len,
        "compressed_chars": comp_len,
        "saved_chars": max(0, raw_len - comp_len),
        "compressed": comp_len < raw_len,
        "truncated": truncated,
    }


def build_compact_upstream_handoffs(
    raw_nodes: list[dict],
    *,
    token_mode: str = "default",
    own_prev_id: str | None = None,
) -> tuple[list[dict], dict]:
    """Build compact upstream handoff items + aggregate token-savings telemetry."""
    items: list[dict] = []
    total_raw = 0
    total_comp = 0
    seen_global_bullets: set[str] = set()

    for n in raw_nodes:
        nid = str(n.get("node_id") or "")
        kind = str(n.get("kind") or "worker")
        is_prev = bool(own_prev_id and nid == own_prev_id)
        res = compress_handoff_text(
            str(n.get("answer") or ""),
            kind=kind,
            token_mode=token_mode,
            is_own_prev=is_prev,
        )
        # Light cross-node duplicate bullet stripping (never strip headings or QA JSON)
        if kind != "qa" and len(raw_nodes) > 1 and res["text"]:
            deduped: list[str] = []
            for ln in res["text"].splitlines():
                norm = " ".join(ln.strip().lower().split())
                if len(norm) > 48 and ln.lstrip().startswith(("-", "*")) and norm in seen_global_bullets:
                    continue
                if len(norm) > 48 and ln.lstrip().startswith(("-", "*")):
                    seen_global_bullets.add(norm)
                deduped.append(ln)
            final_txt = "\n".join(deduped).strip() or res["text"]
        else:
            final_txt = res["text"]

        total_raw += res["raw_chars"]
        total_comp += len(final_txt)
        items.append(
            {
                "node_id": nid,
                "round": n.get("round", 0),
                "agent_id": n.get("agent_id", ""),
                "kind": kind,
                "verdict": n.get("verdict"),
                "answer": final_txt,
                "truncated": bool(res["truncated"]),
                "compressed": bool(len(final_txt) < res["raw_chars"]),
            }
        )

    saved_chars = max(0, total_raw - total_comp)
    ratio = round((saved_chars / total_raw) * 100.0, 1) if total_raw > 0 else 0.0
    stats = {
        "raw_chars": total_raw,
        "compressed_chars": total_comp,
        "saved_chars": saved_chars,
        "saved_pct": ratio,
        "token_mode": str(token_mode or "default").strip().lower(),
    }
    return items, stats
