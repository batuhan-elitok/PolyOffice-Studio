"""Universal, Model-Agnostic ReAct Agent Runtime for PolyOffice Studio.

Why model-agnostic:
- Local models (Ollama, LM Studio, vLLM), subscription CLIs (Codex, Antigravity,
  Gemini CLI, Claude CLI), and cloud APIs (OpenAI, Gemini, Anthropic, DeepSeek,
  OpenRouter, Groq) have incompatible or absent native tool-calling wire formats.
- This engine executes a clean, bounded ReAct tool loop (`<<<TOOL_CALL>>>` JSON
  protocol) on top of `ProviderRegistry.execute_turn`, keeping `allow_native_cli_tools=False`
  so EVERY PC file edit, Second Brain operation, and future Mail/MCP tool passes
  strictly through PolyOffice's allowlist, atomic Undo backup, DLP, and Audit Log.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import threading
import time
from typing import Callable
from uuid import uuid4

from .budget_guard import AccountProfile, ExecutionConsent
from .data_guard import reject_credentials
from .memory_store import MEMORY_FENCE_NOTICE
from .pc_fs_tool import PCFilesystemGuard
from .providers.base import ProviderCancelledError, TurnEvent, TurnRequest
from .providers.registry import ProviderRegistry
from .second_brain import BRAIN_FENCE_NOTICE, SecondBrain

DEFAULT_MAX_STEPS = 10
HARD_MAX_STEPS = 16
MAX_TOOL_RESULT_BYTES = 8_000
MAX_SCRATCHPAD_BYTES = 26_000

_TOOL_BLOCK_RE = re.compile(r"<<<TOOL_CALL>>>\s*(\{.*?\})\s*<<<END_TOOL_CALL>>>", re.S)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = (text or "").encode("utf-8")
    if len(raw) <= max_bytes:
        return text or ""
    return raw[:max_bytes].decode("utf-8", "ignore").rstrip() + "\n…[kırpıldı]"


_WIN_PATH_STRING_RE = re.compile(r'"([A-Za-z]:\\[^"\r\n]*)"')


def _escape_windows_drive_paths(cand: str) -> str:
    """Safely double single backslashes inside JSON string values starting with a Windows drive letter."""

    def _fix_match(m: re.Match) -> str:
        inner = m.group(1)
        # Preserve already-escaped backslashes while escaping raw single ones (even before n/t/r/u/b/f!)
        fixed_inner = re.sub(r'(?<!\\)\\(?!\\|")', r"\\\\", inner)
        return f'"{fixed_inner}"'

    return _WIN_PATH_STRING_RE.sub(_fix_match, cand)


def parse_tool_call(text: str) -> dict | None:
    """Extract a single structured tool call `{"tool": str, "args": dict}` if present."""
    raw = (text or "").strip()
    if not raw:
        return None
    candidates: list[str] = []
    m = _TOOL_BLOCK_RE.search(raw)
    if m:
        candidates.append(m.group(1).strip())
    else:
        # Fallback for smaller local models that wrap the JSON object in ```json ... ``` or emit bare JSON
        fm = _JSON_FENCE_RE.search(raw)
        if fm and len(raw) < 4000:
            candidates.append(fm.group(1).strip())
        elif raw.startswith("{") and raw.endswith("}") and len(raw) < 4000:
            candidates.append(raw)

    for cand in candidates:
        obj = None
        # First normalize unescaped Windows drive paths (e.g. C:\new_proj, D:\test, C:\users)
        pre_fixed = _escape_windows_drive_paths(cand)
        for attempt_str in (pre_fixed, cand):
            try:
                obj = json.loads(attempt_str)
                break
            except ValueError:
                try:
                    fixed = re.sub(r'\\(?![\\"/bfnrtu])', r"\\\\", attempt_str)
                    obj = json.loads(fixed)
                    break
                except ValueError:
                    continue
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str) and obj["tool"].strip():
            args = obj.get("args")
            if args is None:
                args = {}
            if isinstance(args, dict):
                return {"tool": obj["tool"].strip(), "args": args}
    return None


@dataclass
class AgentRunResult:
    run_id: str
    text: str
    thinking: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    backups: list[dict] = field(default_factory=list)
    brain_notes_saved: list[dict] = field(default_factory=list)
    stopped_reason: str = "completed"


class AgentToolRegistry:
    """Extensible tool catalog shared across all AI models (PC FS, Second Brain, future Mail & MCP)."""

    def __init__(self, pc_fs: PCFilesystemGuard, brain: SecondBrain):
        self.pc_fs = pc_fs
        self.brain = brain

    def catalog_prompt(self, *, project: str) -> str:
        roots = self.pc_fs.list_roots()
        if roots:
            roots_lines = "\n".join(
                f"  - {r['label']}: {r['path']} ({'SALT-OKUNUR' if r['read_only'] else 'OKU+YAZ · Otomatik Yedekli'})"
                for r in roots
            )
        else:
            roots_lines = "  - (Henüz izinli PC klasörü eklenmedi; dosya işlemi gerekiyorsa kullanıcıya 'Agent & PC' ekranından klasör eklemesini söyle.)"

        return (
            "## KULLANABİLECEĞİN ARAÇLAR (PolyOffice Evrensel Agent Protokolü)\n"
            "Bir araç çalıştırmak istediğinde YALNIZCA aşağıdaki bloğu döndür (tek adımda tek araç):\n"
            "<<<TOOL_CALL>>>\n"
            '{"tool":"arac_adi","args":{...}}\n'
            "<<<END_TOOL_CALL>>>\n\n"
            "Araç listesi:\n"
            '1. `fs_roots` — args: `{}` — İzinli PC klasörlerini listele.\n'
            '2. `fs_list` — args: `{"path":"<klasör>","max_entries":80}` — Klasör içeriğini listele.\n'
            '3. `fs_search` — args: `{"path":"<klasör>","query":"<metin>","glob":"*"}` — Dosya adı ve içerik ara.\n'
            '4. `fs_read` — args: `{"path":"<dosya>","start_line":1,"end_line":220}` — Dosyadan satır oku.\n'
            '5. `fs_edit` — args: `{"path":"<dosya>","target":"<eski metin>","replacement":"<yeni metin>","replace_all":false}` — Hedefli düzenleme yap (otomatik Geri Al yedeği alır).\n'
            '6. `fs_write` — args: `{"path":"<dosya>","content":"<tam içerik>"}` — Yeni dosya oluştur veya üzerine yaz (otomatik Geri Al yedeği alır).\n'
            '7. `fs_mkdir` — args: `{"path":"<klasör>"}` — Alt klasör oluştur.\n'
            '8. `brain_search` — args: `{"query":"<sorgu>"}` — 2. Beyin (Global + proje) notlarında ara.\n'
            '9. `brain_read` — args: `{"slug":"<not-slug>"}` — 2. Beyin notunun tam içeriğini oku.\n'
            '10. `brain_save` — args: `{"title":"<başlık>","content":"<markdown>","scope":"global|project","para":"inbox|projects|areas|resources","tags":["etiket"]}` — 2. Beyin\'e kalıcı not ekle.\n\n'
            f"İzinli PC Klasörleri:\n{roots_lines}\n"
            f"Aktif Proje: {project}\n\n"
            "Kurallar:\n"
            "- Bir dosyayı düzenlemeden önce mutlaka `fs_read` ile güncel içeriğini oku.\n"
            "- Yalnızca izinli klasörler içinde çalış; sistem/şifre dosyalarına dokunma.\n"
            "- Görev tamamlandığında `<<<TOOL_CALL>>>` bloğu OLMADAN, yaptığın değişiklikleri ve sonucu net Türkçe Markdown ile raporla."
        )

    def execute(
        self,
        tool: str,
        args: dict,
        *,
        project: str,
        run_id: str,
        model: str,
        account_label: str,
    ) -> tuple[bool, dict, str]:
        """Run one validated tool call. Returns `(ok, result_dict, short_human_summary)`."""
        t = (tool or "").strip().lower()
        a = args if isinstance(args, dict) else {}
        try:
            if t == "fs_roots":
                roots = self.pc_fs.list_roots()
                return True, {"roots": roots}, f"{len(roots)} izinli klasör listelendi"

            if t == "fs_list":
                res = self.pc_fs.list_dir(
                    str(a.get("path") or ""),
                    max_entries=int(a.get("max_entries") or 80),
                    run_id=run_id,
                    model=model,
                )
                return True, res, f"{res['path']} ({len(res['entries'])} öğe)"

            if t == "fs_search":
                res = self.pc_fs.search_files(
                    str(a.get("path") or ""),
                    str(a.get("query") or ""),
                    glob_pattern=str(a.get("glob") or a.get("glob_pattern") or "*"),
                    max_hits=int(a.get("max_hits") or 35),
                    run_id=run_id,
                    model=model,
                )
                return True, res, f"'{res['query']}' için {len(res['hits'])} eşleşme ({res['scanned_files']} dosya)"

            if t == "fs_read":
                res = self.pc_fs.read_file(
                    str(a.get("path") or ""),
                    start_line=int(a.get("start_line") or 1),
                    end_line=int(a.get("end_line") or 220),
                    run_id=run_id,
                    model=model,
                )
                return True, res, f"{res['path']} (satır {res['start_line']}-{res['end_line']}/{res['total_lines']})"

            if t == "fs_edit":
                res = self.pc_fs.edit_file(
                    str(a.get("path") or ""),
                    str(a.get("target") or ""),
                    str(a.get("replacement") or ""),
                    replace_all=bool(a.get("replace_all", False)),
                    run_id=run_id,
                    model=model,
                    account_label=account_label,
                )
                return True, res, f"Düzenlendi: {res['path']} ({res['replacements']} değişiklik · yedek {res['backup_id']})"

            if t == "fs_write":
                res = self.pc_fs.write_file(
                    str(a.get("path") or ""),
                    str(a.get("content") or ""),
                    run_id=run_id,
                    model=model,
                    account_label=account_label,
                )
                verb = "Güncellendi" if res["existed_before"] else "Oluşturuldu"
                return True, res, f"{verb}: {res['path']} ({res['bytes']} B · yedek {res['backup_id']})"

            if t == "fs_mkdir":
                res = self.pc_fs.make_dir(str(a.get("path") or ""), run_id=run_id, model=model)
                return True, res, f"Klasör oluşturuldu: {res['path']}"

            if t == "brain_search":
                q = str(a.get("query") or "").strip()
                notes = self.brain.list_notes(project=project, query=q, limit=8)
                compact = [
                    {
                        "slug": n["slug"],
                        "title": n["title"],
                        "scope": n["scope"],
                        "para": n["para"],
                        "tags": n["tags"],
                        "excerpt": n["content"][:320],
                    }
                    for n in notes
                ]
                return True, {"notes": compact}, f"2. Beyin araması '{q}': {len(compact)} not"

            if t == "brain_read":
                key = str(a.get("slug") or a.get("id") or "").strip()
                note = self.brain.get_note(key, project=project)
                return True, {"note": note}, f"2. Beyin notu okundu: {note['title']}"

            if t == "brain_save":
                sc = str(a.get("scope") or "global").strip().lower()
                note = self.brain.create_note(
                    title=str(a.get("title") or "").strip(),
                    content=str(a.get("content") or ""),
                    para=str(a.get("para") or "inbox"),
                    scope=sc,
                    project=project if sc == "project" else "",
                    tags=a.get("tags"),
                    pinned=bool(a.get("pinned", False)),
                    source_model=model,
                )
                return True, {"id": note["id"], "slug": note["slug"], "title": note["title"], "scope": note["scope"]}, f"2. Beyin'e kaydedildi: {note['title']}"

            return False, {"error": f"Bilinmeyen araç: {t}"}, f"Bilinmeyen araç: {t}"
        except Exception as exc:
            return False, {"error": str(exc)}, f"Engellendi / Hata: {exc}"


class UniversalAgentRunner:
    """Bounded ReAct Agent loop executing tools across ANY configured AI provider."""

    def __init__(self, registry: ProviderRegistry, tools: AgentToolRegistry):
        self.registry = registry
        self.tools = tools

    def run(
        self,
        *,
        account: AccountProfile,
        model: str,
        effort: str,
        project: str,
        user_prompt: str,
        consent: ExecutionConsent,
        base_context: str = "",
        skills_notice: str = "",
        max_steps: int = DEFAULT_MAX_STEPS,
        run_id: str | None = None,
        on_event: Callable[[dict], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> AgentRunResult:
        rid = run_id or ("agent-" + str(uuid4())[:8])
        limit = max(1, min(HARD_MAX_STEPS, int(max_steps or DEFAULT_MAX_STEPS)))
        cancel_ev = cancel_event or threading.Event()

        def emit(payload: dict) -> None:
            if on_event is not None:
                try:
                    on_event({"run_id": rid, **payload})
                except Exception:
                    pass

        instruction = (
            "Sen PolyOffice Studio'nun otonom Evrensel Agent'ısın. "
            "Verilen görevi adım adım analiz et, gerektiğinde izinli PC klasörlerindeki dosyaları okuyup düzenle "
            "veya 2. Beyin'i kullan, her işlemin sonucunu doğrulayarak kullanıcıya net Türkçe Markdown yanıt ver.\n\n"
            + self.tools.catalog_prompt(project=project)
            + (f"\n\n{skills_notice}" if skills_notice else "")
            + "\n\n"
            + MEMORY_FENCE_NOTICE
            + "\n"
            + BRAIN_FENCE_NOTICE
        )

        scratchpad: list[str] = []
        steps_trace: list[dict] = []
        backups_created: list[dict] = []
        brain_saved: list[dict] = []
        thinking_chunks: list[str] = []
        total_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0}
        actual_model = model
        final_text = ""
        stopped_reason = "completed"
        last_failed_sig: tuple[str, str] | None = None
        repeat_fail_count = 0

        for step_idx in range(1, limit + 1):
            if cancel_ev.is_set():
                stopped_reason = "cancelled"
                final_text = final_text or "Agent çalışması kullanıcı tarafından durduruldu."
                break

            prompt_parts = [f"Proje: {project}"]
            if base_context:
                prompt_parts.append(base_context)
            prompt_parts.append(f"### KULLANICI GÖREVİ\n{user_prompt}")
            if scratchpad:
                history_txt = "\n\n".join(scratchpad)
                if len(history_txt.encode("utf-8")) > MAX_SCRATCHPAD_BYTES:
                    # Keep the newest tool observations within budget
                    kept = []
                    used = 0
                    for entry in reversed(scratchpad):
                        eb = len(entry.encode("utf-8")) + 2
                        if used + eb > MAX_SCRATCHPAD_BYTES and kept:
                            break
                        kept.append(entry)
                        used += eb
                    history_txt = "\n\n".join(reversed(kept))
                prompt_parts.append(
                    f"### ÖNCEKİ AGENT ADIMLARI VE ARAÇ ÇIKTILARI (Adım {step_idx}/{limit})\n{history_txt}\n\n"
                    "Yukarıdaki araç sonuçlarına göre sıradaki tek araç çağrısını yap veya görev tamamlandıysa "
                    "araç bloğu OLMADAN nihai Türkçe yanıtını ver."
                )

            step_prompt = "\n\n".join(prompt_parts)
            reject_credentials(step_prompt)

            def on_turn_ev(ev: TurnEvent):
                if ev.kind == "thinking_delta" and ev.text:
                    emit({"kind": "thinking_delta", "step": step_idx, "text": ev.text})
                elif ev.kind == "text_delta" and ev.text:
                    emit({"kind": "text_delta", "step": step_idx, "text": ev.text})

            req = TurnRequest(
                account_id=account.id,
                model=model,
                effort=effort,
                instruction=instruction,
                prompt=step_prompt,
                allow_native_tools=False,
                metadata={"kind": "universal_agent", "project": project, "run_id": rid, "step": step_idx},
            )
            try:
                res = self.registry.execute_turn(
                    req,
                    consent,
                    job_id=rid,
                    step_id=f"s{step_idx}",
                    on_event=on_turn_ev,
                    cancel_event=cancel_ev,
                )
            except ProviderCancelledError:
                stopped_reason = "cancelled"
                if steps_trace:
                    final_text = (
                        "Agent çalışması kullanıcı tarafından durduruldu. Durdurulana kadar tamamlanan adımlar:\n\n"
                        + "\n".join(f"- **Adım {s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                    )
                else:
                    final_text = "Agent çalışması kullanıcı tarafından durduruldu."
                break
            actual_model = res.model or actual_model
            if res.thinking:
                thinking_chunks.append(f"[Adım {step_idx}]\n{res.thinking}")
            for k in total_usage:
                v = (res.usage or {}).get(k)
                if isinstance(v, int):
                    total_usage[k] += v

            call = parse_tool_call(res.text)
            if call is None:
                final_text = res.text.strip()
                stopped_reason = "completed"
                break

            tool_name = call["tool"]
            tool_args = call["args"]
            if tool_name.lower() == "final":
                final_text = str(tool_args.get("answer") or tool_args.get("text") or res.text).strip()
                stopped_reason = "completed"
                break

            args_preview = _truncate_utf8(json.dumps(tool_args, ensure_ascii=False), 220)
            emit({"kind": "tool_start", "step": step_idx, "tool": tool_name, "args_summary": args_preview})

            ok, tool_res, human_summary = self.tools.execute(
                tool_name,
                tool_args,
                project=project,
                run_id=rid,
                model=actual_model,
                account_label=account.label,
            )

            step_record = {
                "step": step_idx,
                "tool": tool_name,
                "args_summary": args_preview,
                "ok": ok,
                "summary": human_summary,
                "backup_id": tool_res.get("backup_id", ""),
                "path": tool_res.get("path", ""),
                "diff": (tool_res.get("diff") or "")[:3000],
            }
            steps_trace.append(step_record)

            if ok and tool_res.get("backup_id"):
                backups_created.append(
                    {
                        "backup_id": tool_res["backup_id"],
                        "path": tool_res.get("path", ""),
                        "op": tool_res.get("op", tool_name),
                        "diff": (tool_res.get("diff") or "")[:4000],
                    }
                )
            if ok and tool_name.lower() == "brain_save" and tool_res.get("id"):
                brain_saved.append(tool_res)

            emit({"kind": "tool_done", **step_record})

            serialized_res = _truncate_utf8(json.dumps(tool_res, ensure_ascii=False), MAX_TOOL_RESULT_BYTES)
            nudge = ""
            if not ok:
                fail_sig = (tool_name.lower(), args_preview)
                if fail_sig == last_failed_sig:
                    repeat_fail_count += 1
                    nudge = (
                        "\n⚠ UYARI: Aynı başarısız araç çağrısını tekrarladın. "
                        "Aynı girdiyi tekrar deneme — farklı bir yol/araç dene veya durumu kullanıcıya açıkça raporlayıp bitir."
                    )
                else:
                    last_failed_sig = fail_sig
                    repeat_fail_count = 1
            else:
                last_failed_sig = None
                repeat_fail_count = 0

            scratchpad.append(
                f"#### Adım {step_idx} — `{tool_name}` ({'BAŞARILI' if ok else 'HATA'})\n"
                f"Girdi: `{args_preview}`\n"
                f"Çıktı:\n```json\n{serialized_res}\n```{nudge}"
            )
            if repeat_fail_count >= 3:
                stopped_reason = "repeated_failure"
                final_text = (
                    f"Agent aynı araç hatasını 3 kez tekrarladığı için döngü güvenle durduruldu ({tool_name}: {human_summary}).\n\n"
                    "Tamamlanan adımlar:\n"
                    + "\n".join(f"- **Adım {s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                )
                break
            if step_idx == limit:
                stopped_reason = "max_steps"
                final_text = (
                    f"Agent maksimum adım sınırına ({limit}) ulaştı. Yapılan işlemler:\n\n"
                    + "\n".join(f"- **Adım {s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                )

        if not total_usage["total_tokens"]:
            total_usage["total_tokens"] = total_usage["input_tokens"] + total_usage["output_tokens"]

        return AgentRunResult(
            run_id=rid,
            text=final_text or "Agent görevi tamamladı.",
            thinking="\n\n".join(thinking_chunks),
            model=actual_model,
            usage=total_usage,
            steps=steps_trace,
            backups=backups_created,
            brain_notes_saved=brain_saved,
            stopped_reason=stopped_reason,
        )
