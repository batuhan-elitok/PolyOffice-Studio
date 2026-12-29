"""Context-Grounded, User-Style-Matched Next-Prompt Ghost Predictor (0 extra tokens).

Generates an ultra-fast (<5ms), strictly conversation-grounded next-turn suggestion
for the chat composer's inline gray ghost text (accept via Tab, vanishes immediately
on any typing).

Design invariants:
- Zero extra LLM/API calls and zero token cost.
- Mirrors the user's real tone (Turkish/English, direct/concise, lowercase habit).
- Never hallucinates off-topic suggestions: returns "" whenever the last assistant
  turn has no concrete, high-confidence actionable continuation.
- Strictly screens outputs via `reject_credentials` so secrets never surface.
"""
from __future__ import annotations

import re

from .data_guard import reject_credentials

_SMALL_TALK_RE = re.compile(
    r"^\s*(naber|nasılsın|selam|slm|merhaba|mrb|sa|s\.a\.|hey|hi|hello|yo|günaydın|iyi geceler|eyvallah|eyw|sağol|teşekkür(?:ler)?|ok|okay|tamam|tmm|peki)\s*[.!?]*\s*$",
    re.I,
)
_TR_CHARS_RE = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
_TR_WORDS_RE = re.compile(r"\b(ve|bir|bu|şu|için|ile|abi|yap|et|olsun|nasıl|neler|devam|tamam|evet|hayır|gibi|ama|fakat|kısa|dosya|proje)\b", re.I)
_CHOICE_EXAMPLE_RE = re.compile(r"(?:ör\.?|örneğin|e\.g\.?)\s*[:\-]?\s*([1-9][A-D](?:\s+[1-9][A-D]){1,4})", re.I)
_RECOMMENDED_OPT_RE = re.compile(r"\*{0,2}([1-9][A-D])\s*\((?:Önerilen|Recommended|Varsayılan)\)", re.I)
_PHASE_RE = re.compile(r"\b(Faz\s*[0-9]+|Phase\s*[0-9]+|Adım\s*[0-9]+|Step\s*[0-9]+|Aşama\s*[0-9]+)\b", re.I)
_FILE_RE = re.compile(r"(?<![A-Za-z0-9_/.-])([A-Za-z0-9_.-]+\.(?:py|js|ts|tsx|css|html|v|sv|c|cpp|h|rs|go|lua|cs|json|yml|yaml|md|sql))\b")
_CONFIRM_HOOK_TR_RE = re.compile(
    r"(onayını\s+aldığım|onay\s+verirsen|devam\s+edeyim\s+mi|başlayayım\s+mı|uygulayayım\s+mı|geçelim\s+mi|yapayım\s+mı|hazır\s+mısın)",
    re.I,
)
_CONFIRM_HOOK_EN_RE = re.compile(
    r"(shall\s+i\s+proceed|would\s+you\s+like\s+me\s+to\s+(?:apply|implement|start|run|fix|create|update)|ready\s+to\s+start|should\s+i\s+apply)",
    re.I,
)
_OPEN_ENDED_CLOSE_RE = re.compile(
    r"(söylemen\s+yeterli|belirtmen\s+yeterli|yazman\s+yeterli|hangisini\s+istersen|detayına\s+inmemi\s+istersen|başka\s+bir\s+konuda\s+yardımcı|let\s+me\s+know\s+which|tell\s+me\s+which|feel\s+free\s+to\s+ask)",
    re.I,
)
MIN_USER_MESSAGES_FOR_GHOST = 5
_ERROR_SIGNAL_RE = re.compile(
    r"\b(hata|fail(?:ed|ure)?|error|bug|eksik|bozuk|kırık|başarısız|reddedildi|uyuşmuyor|çalışmıyor|sorun)\b",
    re.I,
)
_AUDIT_SIGNAL_RE = re.compile(
    r"(öncelikli|eksiklik|düzeltme|öneri|analiz|inceleme|puan|rubrik|karşılaştırma|yol haritası|özet|bulgu)",
    re.I,
)
_GIT_SIGNAL_RE = re.compile(r"\b(git\s+push|commit|github|ci\.yml|actions|repo)\b", re.I)


def _analyze_user_style(messages: list[dict], fallback_lang: str = "tr") -> dict:
    user_texts = [
        str(m.get("content") or "").strip()
        for m in messages
        if m.get("role") == "user" and str(m.get("content") or "").strip()
    ][-8:]
    if not user_texts:
        return {"lang": "en" if fallback_lang == "en" else "tr", "lowercase": True, "casual": True}

    tr_hits = 0
    en_hits = 0
    lower_starts = 0
    for txt in user_texts:
        if _TR_CHARS_RE.search(txt) or _TR_WORDS_RE.search(txt):
            tr_hits += 1
        elif re.search(r"\b(the|and|for|with|please|fix|check|run|build|create|update)\b", txt, re.I):
            en_hits += 1
        first_alpha = next((ch for ch in txt if ch.isalpha()), "")
        if first_alpha and first_alpha.islower():
            lower_starts += 1

    lang = "tr" if tr_hits >= en_hits else ("en" if en_hits > tr_hits else ("en" if fallback_lang == "en" else "tr"))
    lowercase = lower_starts >= max(1, len(user_texts) // 2)
    casual = any(re.search(r"\b(abi|knk|bi|felan|falan|ya|hemen|direkt)\b", t, re.I) for t in user_texts)
    return {"lang": lang, "lowercase": lowercase, "casual": casual}


def _apply_style(text: str, style: dict) -> str:
    s = " ".join(str(text or "").split()).strip()
    if not s:
        return ""
    if style.get("lowercase") and len(s) > 1:
        # Keep leading choice codes (e.g. "1A 2A 3A") or acronyms ("GitHub", "CI", "RTL") intact
        first_tok = s.split(" ", 1)[0]
        if first_tok.isalpha() and first_tok[0].isupper() and not first_tok.isupper() and first_tok not in ("GitHub", "PolyOffice", "Antigravity", "Codex", "Windows", "Python"):
            s = first_tok[0].lower() + first_tok[1:] + s[len(first_tok):]
    if len(s) > 105:
        s = s[:102].rstrip(" ,;:-") + "…"
    try:
        reject_credentials(s)
    except ValueError:
        return ""
    return s


def _extract_primary_file(text: str) -> str:
    # Prefer the most relevant real source/config filename (skip generic example names)
    skip = {"example.py", "foo.py", "bar.py", "file.txt"}
    for m in _FILE_RE.finditer(text):
        fname = m.group(1)
        if fname.lower() not in skip:
            return fname
    return ""


def predict_next_user_prompt(
    messages: list[dict],
    *,
    work_mode: str = "chat",
    language: str = "tr",
    brain_hints: str = "",
    min_user_messages: int = MIN_USER_MESSAGES_FOR_GHOST,
) -> dict:
    """Predict a single concise, style-matched, context-grounded next prompt for the user.

    Returns `{"suggestion": str, "reason": str, "confidence": float}`.
    Stays silent during the first `min_user_messages` (default 5) user turns so the system
    learns real conversation context first, and returns "" whenever there is no high-confidence
    concrete continuation (zero generic nonsense).
    """
    if not messages:
        return {"suggestion": "", "reason": "empty_chat", "confidence": 0.0}

    user_msg_count = sum(
        1 for m in messages if m.get("role") == "user" and str(m.get("content") or "").strip()
    )
    if user_msg_count < max(0, int(min_user_messages)):
        return {"suggestion": "", "reason": "warmup_first_5_messages", "confidence": 0.0}

    # Find the most recent assistant message and the user message right before it
    last_msg = messages[-1]
    if last_msg.get("role") != "assistant":
        return {"suggestion": "", "reason": "waiting_assistant", "confidence": 0.0}

    last_assistant = str(last_msg.get("content") or "").strip()
    if len(last_assistant) < 35:
        return {"suggestion": "", "reason": "short_reply", "confidence": 0.0}

    prev_user = ""
    for m in reversed(messages[:-1]):
        if m.get("role") == "user":
            prev_user = str(m.get("content") or "").strip()
            break
    if prev_user and _SMALL_TALK_RE.match(prev_user):
        return {"suggestion": "", "reason": "small_talk", "confidence": 0.0}

    style = _analyze_user_style(messages, fallback_lang=language)
    is_en = style["lang"] == "en"
    tail = last_assistant[-1400:]
    last_lines = [ln.strip() for ln in last_assistant.splitlines() if ln.strip()][-3:]
    joined_end = " ".join(last_lines)

    # Open-ended exploratory endings ("detayına inmemi istersen klasör adını söylemen yeterli")
    # must stay silent instead of emitting generic "apply and verify" filler.
    if _OPEN_ENDED_CLOSE_RE.search(joined_end):
        return {"suggestion": "", "reason": "open_ended_reply", "confidence": 0.0}

    phase_m = _PHASE_RE.search(tail)
    phase = phase_m.group(1) if phase_m else ""
    primary_file = _extract_primary_file(tail)

    # 1) Explicit recommended option codes (e.g., "1A 2A 3A" or "**1A (Önerilen)**")
    ex_m = _CHOICE_EXAMPLE_RE.search(tail)
    rec_codes = _RECOMMENDED_OPT_RE.findall(last_assistant)
    chosen_codes = ""
    if ex_m:
        chosen_codes = " ".join(ex_m.group(1).upper().split())
    elif len(rec_codes) >= 2:
        dedup: list[str] = []
        for c in rec_codes:
            cu = c.upper()
            if cu not in dedup:
                dedup.append(cu)
        chosen_codes = " ".join(dedup[:4])

    if chosen_codes:
        if is_en:
            raw = f"{chosen_codes} — proceed with {phase}" if phase else f"{chosen_codes} — let's proceed"
        else:
            raw = f"{chosen_codes} ile devam et, {phase} başlasın" if phase else f"{chosen_codes} ile devam et"
        return {"suggestion": _apply_style(raw, style), "reason": "recommended_choices", "confidence": 0.94}

    # 2) Explicit concrete confirmation / approval hook — requires concrete phase/git/file anchor
    if (not is_en and _CONFIRM_HOOK_TR_RE.search(tail)) or (is_en and _CONFIRM_HOOK_EN_RE.search(tail)):
        raw = ""
        if is_en:
            if phase:
                raw = f"yes, start {phase} and verify with tests"
            elif primary_file:
                raw = f"yes, go ahead and update {primary_file} then test"
        else:
            if phase:
                raw = f"tamam {phase} ile başla ve test ederek ilerle"
            elif _GIT_SIGNAL_RE.search(tail):
                raw = "tamam commit atıp GitHub'a pushla ve kontrol et"
            elif primary_file:
                raw = f"tamam {primary_file} üzerinde uygula ve test et"
        if raw:
            return {"suggestion": _apply_style(raw, style), "reason": "confirmation_hook", "confidence": 0.9}

    # 3) Errors / bugs / failing tests reported
    err_hits = len(_ERROR_SIGNAL_RE.findall(tail))
    if err_hits >= 2 and primary_file:
        if is_en:
            raw = f"fix these issues in {primary_file} and re-run tests"
        else:
            raw = f"{primary_file} içindeki bu hataları düzeltip tekrar test et"
        return {"suggestion": _apply_style(raw, style), "reason": "error_followup", "confidence": 0.85}

    # 4) Structured audit / analysis / numbered plan completed
    has_numbered = bool(re.search(r"(?m)^\s*1\.\s+.+\n[\s\S]{0,600}^\s*2\.\s+", last_assistant))
    if has_numbered and _AUDIT_SIGNAL_RE.search(last_assistant) and (phase or primary_file or work_mode != "chat"):
        if is_en:
            raw = f"start implementing {phase} and test it" if phase else "start implementing the top priority items and test them"
        else:
            raw = (
                f"{phase} ile uygulamaya geç ve test et"
                if phase
                else "ilk öncelikli maddelerden başlayıp bunları uygula ve test et"
            )
        return {"suggestion": _apply_style(raw, style), "reason": "audit_action", "confidence": 0.82}

    # 5) Code / file implementation summary
    if primary_file and re.search(r"(tamamlandı|güncellendi|eklendi|oluşturuldu|implemented|updated|created|fixed)", tail, re.I):
        if _GIT_SIGNAL_RE.search(tail):
            raw = "check CI status and verify everything passed" if is_en else "testleri ve GitHub CI sonucunu kontrol et"
        elif is_en:
            raw = f"add a quick test for {primary_file} and check for edge cases"
        else:
            raw = f"{primary_file} için test çalıştırıp sorun kalmadığından emin ol"
        return {"suggestion": _apply_style(raw, style), "reason": "code_verification", "confidence": 0.78}

    # 6) Direct closing question in last 3 lines with concrete action
    if "?" in joined_end:
        if _GIT_SIGNAL_RE.search(joined_end):
            raw = "yes, commit and push it cleanly" if is_en else "evet commit atıp gönder"
            return {"suggestion": _apply_style(raw, style), "reason": "closing_git_question", "confidence": 0.8}
        if re.search(r"(test|doğrula|verify|çalıştır|run)", joined_end, re.I) and (primary_file or phase):
            raw = f"yes, run tests for {primary_file or phase}" if is_en else f"evet {primary_file or phase} için testleri çalıştır"
            return {"suggestion": _apply_style(raw, style), "reason": "closing_test_question", "confidence": 0.8}

    # No high-confidence contextual next step -> stay completely silent (zero nonsense!)
    return {"suggestion": "", "reason": "no_clear_continuation", "confidence": 0.0}
