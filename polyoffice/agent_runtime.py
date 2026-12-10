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
from pathlib import Path
import re
import threading
import time
from typing import Callable
from uuid import uuid4

from .budget_guard import AccountProfile, ExecutionConsent
from .data_guard import reject_credentials
from .mcp_client import MCPRegistry
from .memory_store import MEMORY_FENCE_NOTICE
from .pc_fs_tool import PCFilesystemGuard
from .providers.base import ProviderCancelledError, TurnEvent, TurnRequest
from .providers.registry import ProviderRegistry
from .safe_cmd_tool import run_bounded_argv, run_git_readonly, validate_safe_command
from .second_brain import BRAIN_FENCE_NOTICE, SecondBrain
from .web_fetch_tool import fetch_web_page

DEFAULT_MAX_STEPS = 16
HARD_MAX_STEPS = 60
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
    workspace_files: list[str] = field(default_factory=list)
    scratchpad: list[str] = field(default_factory=list)
    stopped_reason: str = "completed"
    next_step: int = 1
    steps_executed: int = 0


class AgentToolRegistry:
    """Extensible tool catalog shared across all AI models (Project Workspace, PC FS, Second Brain)."""

    def __init__(
        self,
        pc_fs: PCFilesystemGuard,
        brain: SecondBrain,
        workspace=None,
        mcp: MCPRegistry | None = None,
    ):
        self.pc_fs = pc_fs
        self.brain = brain
        self.workspace = workspace
        self.mcp = mcp

    def _ws_prepare_target(self, project: str, rel: str, *, create_parents: bool = False) -> tuple[str, Path]:
        if self.workspace is None:
            raise ValueError("Proje çalışma alanı (workspace) bağlı değil.")
        clean = str(rel or "").strip().replace("\\", "/").lstrip("/")
        if not clean:
            raise ValueError("Göreli dosya yolu boş olamaz (ör: src/main.py).")
        from .workspace import components, _check
        parts = components(clean)
        root = self.workspace.root(project)
        cur = root
        for part in parts[:-1]:
            cur = cur / part
            info = _check(cur)
            if info is None:
                if not create_parents:
                    raise ValueError(f"Üst klasör bulunamadı: {'/'.join(parts[:-1])}")
                cur.mkdir(exist_ok=False)
        target = self.workspace.path(project, clean)
        return clean, target

    def catalog_prompt(
        self,
        *,
        project: str,
        language: str = "tr",
        use_brain: bool = True,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
    ) -> str:
        roots = self.pc_fs.list_roots(allowed_root_ids=allowed_root_ids)
        is_en = (language or "tr").lower().startswith("en")
        if roots:
            roots_lines = "\n".join(
                f"  - {r['label']}: {r['path']} ({'READ-ONLY' if r['read_only'] else 'READ+WRITE · Auto-Backup'})"
                if is_en
                else f"  - {r['label']}: {r['path']} ({'SALT-OKUNUR' if r['read_only'] else 'OKU+YAZ · Otomatik Yedekli'})"
                for r in roots
            )
        else:
            roots_lines = (
                "  - (No external PC folders added yet; for project development use `ws_*` tools directly!)"
                if is_en
                else "  - (Henüz harici PC klasörü eklenmedi; aktif proje içinde geliştirme yapmak için doğrudan `ws_*` araçlarını kullan!)"
            )

        ws_block = ""
        if self.workspace is not None:
            try:
                ws_entries = self.workspace.entries(project)
                ws_preview = ", ".join(p + ("/" if d else "") for p, d in ws_entries[:25]) or ("(empty)" if is_en else "(boş)")
            except Exception:
                ws_preview = ""
            if is_en:
                ws_block = (
                    "\nProject Workspace Tools (develop directly inside the active project — 1-click Undo enabled):\n"
                    '1. `ws_list` — args: `{}` — List all files & folders inside the active project workspace.\n'
                    '2. `ws_read` — args: `{"path":"src/main.py","start_line":1,"end_line":220}` — Read a project file.\n'
                    '3. `ws_write` — args: `{"path":"src/main.py","content":"<full content>"}` — Create or update a project file (auto-creates parent dirs & Undo backup).\n'
                    '4. `ws_edit` — args: `{"path":"src/main.py","target":"<old text>","replacement":"<new text>","replace_all":false}` — Targeted edit inside a project file (Undo backup).\n'
                    '5. `ws_mkdir` — args: `{"path":"src/utils"}` — Create a folder inside the project workspace.\n'
                    '6. `ws_delete` — args: `{"path":"old.py"}` — Delete a project file (creates Undo backup first).\n'
                    f"Active Project Workspace Files: {ws_preview}\n"
                )
            else:
                ws_block = (
                    "\nProje İçi Geliştirme Araçları (aktif proje içinde doğrudan dosya oluştur/düzenle — 1-tık Geri Al destekli):\n"
                    '1. `ws_list` — args: `{}` — Aktif projedeki tüm dosya ve klasörleri listele.\n'
                    '2. `ws_read` — args: `{"path":"src/main.py","start_line":1,"end_line":220}` — Proje dosyasından satır oku.\n'
                    '3. `ws_write` — args: `{"path":"src/main.py","content":"<tam içerik>"}` — Proje içinde yeni dosya oluştur veya üzerine yaz (üst klasörleri otomatik açar ve Geri Al yedeği alır).\n'
                    '4. `ws_edit` — args: `{"path":"src/main.py","target":"<eski metin>","replacement":"<yeni metin>","replace_all":false}` — Proje dosyasında hedefli düzenleme yap (Geri Al yedeği alır).\n'
                    '5. `ws_mkdir` — args: `{"path":"src/utils"}` — Proje içinde klasör oluştur.\n'
                    '6. `ws_delete` — args: `{"path":"old.py"}` — Proje dosyasını yedekleyip sil.\n'
                    f"Aktif Proje Çalışma Alanı Dosyaları: {ws_preview}\n"
                )

        enabled_mcp = [s for s in (self.mcp.list_servers() if self.mcp else []) if s.get("enabled", True)]
        if is_en:
            web_line_en = (
                '18. `web_fetch` — args: `{"url":"https://..."}` — Read-only SSRF-protected web page text reader (public HTTP/HTTPS only).\n'
                if allow_web
                else ""
            )
            mcp_lines_en = ""
            if enabled_mcp:
                srv_summ = "; ".join(
                    f"{s['name']} ({'RO' if s.get('read_only', True) else 'RW'}"
                    + (f": {', '.join(t['name'] for t in (s.get('tools') or [])[:8])}" if s.get("tools") else "")
                    + ")"
                    for s in enabled_mcp[:8]
                )
                mcp_lines_en = (
                    '19. `mcp_list_tools` — args: `{}` — List enabled MCP plugin servers & their tools.\n'
                    '20. `mcp_call` — args: `{"server":"<server_name_or_id>","tool":"<tool_name>","arguments":{...}}` — Call a tool on a configured MCP server.\n'
                    f"Enabled MCP Servers: {srv_summ}\n"
                )
            brain_lines = (
                '21. `brain_search` — args: `{"query":"<query>"}` — Search Second Brain (Global + project) notes.\n'
                '22. `brain_read` — args: `{"slug":"<note-slug>"}` — Read full Second Brain note.\n'
                '23. `brain_save` — args: `{"title":"<title>","content":"<markdown>","scope":"global|project","para":"inbox|projects|areas|resources","tags":["tag"]}` — Save note to Second Brain.\n\n'
                if use_brain
                else "(Second Brain is DISABLED for this task — do not attempt to read or write Second Brain memory notes.)\n\n"
            )
            return (
                "## AVAILABLE TOOLS (PolyOffice Universal Agent Protocol)\n"
                "To invoke a tool, output ONLY the following block (one tool per step):\n"
                "<<<TOOL_CALL>>>\n"
                '{"tool":"tool_name","args":{...}}\n'
                "<<<END_TOOL_CALL>>>\n"
                + ws_block
                + ("\nExternal PC & Second Brain Tools:\n" if use_brain else "\nExternal PC Tools:\n")
                + '7. `fs_roots` — args: `{}` — List allowlisted external PC folders.\n'
                '8. `fs_list` — args: `{"path":"<folder>","max_entries":80}` — List external folder contents.\n'
                '9. `fs_search` — args: `{"path":"<folder>","query":"<text>","glob":"*"}` — Search files & text.\n'
                '10. `fs_read` — args: `{"path":"<file>","start_line":1,"end_line":220}` — Read external file lines.\n'
                '11. `fs_edit` — args: `{"path":"<file>","target":"<old>","replacement":"<new>","replace_all":false}` — Edit external file (auto Undo backup).\n'
                '12. `fs_write` — args: `{"path":"<file>","content":"<full content>"}` — Write external file (auto Undo backup).\n'
                '13. `fs_mkdir` — args: `{"path":"<folder>"}` — Create external subfolder.\n'
                + (
                    '14. `cmd_run` — args: `{"command":"python -m unittest ...","cwd":"workspace|<allowed_dir>","timeout":25}` — Run allowlisted test/lint/build/syntax checks (`python -m unittest/pytest/py_compile`, `pytest`, `node --check/--test`, `npm test`, `dotnet/cargo/go test|build`). Never runs destructive shell commands.\n'
                    if allow_cmd
                    else '(Command execution `cmd_run` is DISABLED for this task.)\n'
                )
                + '15. `git_status` — args: `{"path":"workspace|<allowed_dir>"}` — Read-only git branch & changed files status.\n'
                '16. `git_diff` — args: `{"path":"workspace|<allowed_dir>","file":"","staged":false}` — Read-only git diff (bounded).\n'
                '17. `git_log` — args: `{"path":"workspace|<allowed_dir>","limit":8}` — Read-only recent git commits.\n'
                + web_line_en
                + mcp_lines_en
                + brain_lines
                + f"Allowlisted External PC Folders:\n{roots_lines}\n"
                + f"Active Project: {project}\n\n"
                + "Rules:\n"
                "- When asked to create/edit/build files in the project, use `ws_write`/`ws_edit`/`ws_read` directly!\n"
                "- After editing code, run `cmd_run` (e.g. `python -m unittest` or `node --check`) to verify your changes actually work!\n"
                "- Always read an existing file (`ws_read`/`fs_read`) before editing it.\n"
                "- Never touch credentials or system files.\n"
                "- When finished, reply WITHOUT `<<<TOOL_CALL>>>` in crisp, clear English Markdown summarizing what you built or changed."
            )

        web_line_tr = (
            '18. `web_fetch` — args: `{"url":"https://..."}` — Salt-okunur, SSRF korumalı web sayfası metin okuyucu (yalnızca genel HTTP/HTTPS).\n'
            if allow_web
            else ""
        )
        mcp_lines_tr = ""
        if enabled_mcp:
            srv_summ_tr = "; ".join(
                f"{s['name']} ({'Salt-Okunur' if s.get('read_only', True) else 'Yazma Açık'}"
                + (f": {', '.join(t['name'] for t in (s.get('tools') or [])[:8])}" if s.get("tools") else "")
                + ")"
                for s in enabled_mcp[:8]
            )
            mcp_lines_tr = (
                '19. `mcp_list_tools` — args: `{}` — Etkin MCP eklenti sunucularını ve araçlarını listele.\n'
                '20. `mcp_call` — args: `{"server":"<sunucu_adi_veya_id>","tool":"<arac_adi>","arguments":{...}}` — Kayıtlı MCP sunucusundaki aracı çalıştır.\n'
                f"Aktif MCP Sunucuları: {srv_summ_tr}\n"
            )
        brain_lines_tr = (
            '21. `brain_search` — args: `{"query":"<sorgu>"}` — 2. Beyin (Global + proje) notlarında ara.\n'
            '22. `brain_read` — args: `{"slug":"<not-slug>"}` — 2. Beyin notunun tam içeriğini oku.\n'
            '23. `brain_save` — args: `{"title":"<başlık>","content":"<markdown>","scope":"global|project","para":"inbox|projects|areas|resources","tags":["etiket"]}` — 2. Beyin\'e kalıcı not ekle.\n\n'
            if use_brain
            else "(Bu görev için 2. Beyin KAPALI — hafıza notlarını okuma veya kaydetme araçları devre dışıdır.)\n\n"
        )
        return (
            "## KULLANABİLECEĞİN ARAÇLAR (PolyOffice Evrensel Agent Protokolü)\n"
            "Bir araç çalıştırmak istediğinde YALNIZCA aşağıdaki bloğu döndür (tek adımda tek araç):\n"
            "<<<TOOL_CALL>>>\n"
            '{"tool":"arac_adi","args":{...}}\n'
            "<<<END_TOOL_CALL>>>\n"
            + ws_block
            + ("\nHarici PC & 2. Beyin Araçları:\n" if use_brain else "\nHarici PC Araçları:\n")
            + '7. `fs_roots` — args: `{}` — İzinli harici PC klasörlerini listele.\n'
            '8. `fs_list` — args: `{"path":"<klasör>","max_entries":80}` — Harici klasör içeriğini listele.\n'
            '9. `fs_search` — args: `{"path":"<klasör>","query":"<metin>","glob":"*"}` — Dosya adı ve içerik ara.\n'
            '10. `fs_read` — args: `{"path":"<dosya>","start_line":1,"end_line":220}` — Harici dosyadan satır oku.\n'
            '11. `fs_edit` — args: `{"path":"<dosya>","target":"<eski metin>","replacement":"<yeni metin>","replace_all":false}` — Harici dosyada hedefli düzenleme yap (otomatik Geri Al yedeği).\n'
            '12. `fs_write` — args: `{"path":"<dosya>","content":"<tam içerik>"}` — Harici dosya oluştur/yaz (otomatik Geri Al yedeği).\n'
            '13. `fs_mkdir` — args: `{"path":"<klasör>"}` — Harici alt klasör oluştur.\n'
            + (
                '14. `cmd_run` — args: `{"command":"python -m unittest ...","cwd":"workspace|<izinli_klasör>","timeout":25}` — İzinli test/derleme/sözdizimi komutlarını çalıştır (`python -m unittest/pytest/py_compile`, `pytest`, `node --check/--test`, `npm test`, `dotnet/cargo/go test|build`). Yıkıcı kabuk komutları engellidir.\n'
                if allow_cmd
                else '(Bu görev için komut çalıştırma `cmd_run` KAPALIDIR.)\n'
            )
            + '15. `git_status` — args: `{"path":"workspace|<izinli_klasör>"}` — Salt-okunur Git dal ve değişen dosya durumu.\n'
            '16. `git_diff` — args: `{"path":"workspace|<izinli_klasör>","file":"","staged":false}` — Salt-okunur Git fark (diff) çıktısı.\n'
            '17. `git_log` — args: `{"path":"workspace|<izinli_klasör>","limit":8}` — Salt-okunur son Git commit geçmişi.\n'
            + web_line_tr
            + mcp_lines_tr
            + brain_lines_tr
            + f"İzinli Harici PC Klasörleri:\n{roots_lines}\n"
            + f"Aktif Proje: {project}\n\n"
            + "Kurallar:\n"
            "- Kullanıcı aktif projede dosya oluşturmanı veya geliştirme yapmanı istediğinde doğrudan `ws_write`, `ws_edit`, `ws_read`, `ws_list` araçlarını kullan.\n"
            "- Kod yazdıktan veya düzenledikten sonra mümkünse `cmd_run` ile test/sözdizimi doğrulaması yapıp sonucunu gerçek kanıtla raporla.\n"
            "- Mevcut bir dosyayı düzenlemeden önce mutlaka `ws_read` veya `fs_read` ile güncel içeriğini oku.\n"
            "- Yalnızca proje çalışma alanı ve izinli klasörler içinde çalış; sistem/şifre dosyalarına dokunma.\n"
            "- Görev tamamlandığında `<<<TOOL_CALL>>>` bloğu OLMADAN, yaptığın değişiklikleri ve sonucu net Türkçe Markdown ile raporla."
        )

    def _resolve_exec_dir(self, raw_dir: str, project: str, *, allowed_root_ids: list[str] | None = None) -> Path:
        raw = str(raw_dir or "").strip()
        if not raw or raw.lower() in ("workspace", "project", "."):
            if self.workspace is None:
                raise ValueError("Proje çalışma alanı bağlı değil; izinli bir PC klasörü yolu verin.")
            ws_dir = self.workspace.root(project).resolve()
            ws_dir.mkdir(parents=True, exist_ok=True)
            return ws_dir
        target, _ = self.pc_fs.resolve_allowed_path(raw, write=False, allowed_root_ids=allowed_root_ids)
        if not target.is_dir():
            raise ValueError(f"Çalışma dizini bulunamadı veya klasör değil: {target}")
        return target

    def execute(
        self,
        tool: str,
        args: dict,
        *,
        project: str,
        run_id: str,
        model: str,
        account_label: str,
        use_brain: bool = True,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, dict, str]:
        """Run one validated tool call. Returns `(ok, result_dict, short_human_summary)`."""
        t = (tool or "").strip().lower()
        a = args if isinstance(args, dict) else {}
        try:
            # --- Active Project Workspace Tools (in-project AI development) ---
            if t == "ws_list":
                if self.workspace is None:
                    raise ValueError("Proje çalışma alanı kullanılamıyor.")
                entries = [
                    {"path": rel, "is_dir": is_dir}
                    for rel, is_dir in self.workspace.entries(project)[:200]
                ]
                return True, {"project": project, "entries": entries}, f"Proje dosyaları listelendi ({len(entries)} öğe)"

            if t == "ws_read":
                clean, _ = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                text, digest_sha = self.workspace.read(project, clean)
                lines = text.splitlines()
                total = len(lines)
                s_ln = max(1, int(a.get("start_line") or 1))
                e_ln = min(total, max(s_ln, int(a.get("end_line") or (s_ln + 219))))
                if e_ln - s_ln > 300:
                    e_ln = s_ln + 300
                excerpt = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s_ln, e_ln + 1)) if total else ""
                if excerpt:
                    reject_credentials(excerpt)
                return (
                    True,
                    {
                        "workspace_path": clean,
                        "total_lines": total,
                        "start_line": s_ln,
                        "end_line": e_ln,
                        "sha256": digest_sha[:12],
                        "content": excerpt,
                    },
                    f"Proje dosyası okundu: {clean} ({s_ln}-{e_ln}/{total})",
                )

            if t == "ws_write":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=True)
                content = str(a.get("content") or "")
                res = self.pc_fs._record_backup_and_write(
                    target, content, op="ws_write", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                verb = "Güncellendi" if res["existed_before"] else "Oluşturuldu"
                return True, res, f"Proje dosyası {verb.lower()}: {clean} ({res['bytes']} B · yedek {res['backup_id']})"

            if t == "ws_edit":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                if not target.exists() or not target.is_file():
                    raise FileNotFoundError(f"Proje dosyası bulunamadı: {clean}")
                target_text = str(a.get("target") or "")
                replacement = str(a.get("replacement") or "")
                replace_all = bool(a.get("replace_all", False))
                if not target_text:
                    raise ValueError("Değiştirilecek hedef metin (target) boş olamaz.")
                raw = target.read_bytes()
                if b"\x00" in raw[:4096]:
                    raise ValueError("İkili dosya düzenlenemez.")
                has_bom = raw.startswith(b"\xef\xbb\xbf")
                orig_raw = (raw[3:] if has_bom else raw).decode("utf-8", errors="replace")
                uses_crlf = "\r\n" in orig_raw
                norm_orig = orig_raw.replace("\r\n", "\n")
                norm_target = target_text.replace("\r\n", "\n")
                norm_repl = replacement.replace("\r\n", "\n")
                count = norm_orig.count(norm_target)
                if count == 0:
                    raise ValueError("Hedef metin proje dosyasında bulunamadı; önce ws_read ile güncel içeriği okuyun.")
                if count > 1 and not replace_all:
                    raise ValueError(f"Hedef metin {count} kez geçiyor; daha geniş bağlam verin veya replace_all=true kullanın.")
                updated_norm = norm_orig.replace(norm_target, norm_repl) if replace_all else norm_orig.replace(norm_target, norm_repl, 1)
                updated = updated_norm.replace("\n", "\r\n") if uses_crlf else updated_norm
                if has_bom:
                    updated = "\ufeff" + updated
                res = self.pc_fs._record_backup_and_write(
                    target, updated, op="ws_edit", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                res["replacements"] = count if replace_all else 1
                return True, res, f"Proje dosyası düzenlendi: {clean} ({res['replacements']} değişiklik · yedek {res['backup_id']})"

            if t == "ws_mkdir":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=True)
                target.mkdir(exist_ok=True)
                return True, {"workspace_path": clean, "created": True}, f"Proje klasörü oluşturuldu: {clean}"

            if t == "ws_delete":
                clean, target = self._ws_prepare_target(project, str(a.get("path") or ""), create_parents=False)
                res = self.pc_fs._record_backup_and_delete(
                    target, op="ws_delete", run_id=run_id, model=model, account_label=account_label, project=project
                )
                res["workspace_path"] = clean
                return True, res, f"Proje dosyası silindi (yedekli): {clean} ({res['backup_id']})"

            if t == "fs_roots":
                roots = self.pc_fs.list_roots(allowed_root_ids=allowed_root_ids)
                return True, {"roots": roots}, f"{len(roots)} izinli klasör listelendi"

            if t == "fs_list":
                res = self.pc_fs.list_dir(
                    str(a.get("path") or ""),
                    max_entries=int(a.get("max_entries") or 80),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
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
                    allowed_root_ids=allowed_root_ids,
                )
                return True, res, f"'{res['query']}' için {len(res['hits'])} eşleşme ({res['scanned_files']} dosya)"

            if t == "fs_read":
                res = self.pc_fs.read_file(
                    str(a.get("path") or ""),
                    start_line=int(a.get("start_line") or 1),
                    end_line=int(a.get("end_line") or 220),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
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
                    project=project,
                    allowed_root_ids=allowed_root_ids,
                )
                return True, res, f"Düzenlendi: {res['path']} ({res['replacements']} değişiklik · yedek {res['backup_id']})"

            if t == "fs_write":
                res = self.pc_fs.write_file(
                    str(a.get("path") or ""),
                    str(a.get("content") or ""),
                    run_id=run_id,
                    model=model,
                    account_label=account_label,
                    project=project,
                    allowed_root_ids=allowed_root_ids,
                )
                verb = "Güncellendi" if res["existed_before"] else "Oluşturuldu"
                return True, res, f"{verb}: {res['path']} ({res['bytes']} B · yedek {res['backup_id']})"

            if t == "fs_mkdir":
                res = self.pc_fs.make_dir(
                    str(a.get("path") or ""),
                    run_id=run_id,
                    model=model,
                    allowed_root_ids=allowed_root_ids,
                )
                return True, res, f"Klasör oluşturuldu: {res['path']}"

            if t == "cmd_run":
                cmd_raw = a.get("command") or ""
                if not allow_cmd:
                    self.pc_fs._log_audit("cmd_run", str(cmd_raw)[:140], "denied", "allow_cmd=False", run_id=run_id, model=model)
                    return (
                        False,
                        {"error": "Komut çalıştırma (cmd_run) bu görev için kapalı; yalnızca dosya araçları etkin."},
                        "Engellendi: Bu görevde komut çalıştırma yetkisi kapalı.",
                    )
                cwd_dir = self._resolve_exec_dir(str(a.get("cwd") or "workspace"), project, allowed_root_ids=allowed_root_ids)
                argv = validate_safe_command(cmd_raw)
                res = run_bounded_argv(
                    argv,
                    cwd=cwd_dir,
                    timeout=int(a.get("timeout") or 25),
                    cancel_event=cancel_event,
                    require_isolation=True,
                    allow_network=False,
                )
                if res.get("error") and not res.get("isolated"):
                    status_tag = "isolation_unavailable"
                    self.pc_fs._log_audit(
                        "cmd_run",
                        str(cwd_dir),
                        status_tag,
                        f"backend={res.get('isolation_backend')} cmd={str(cmd_raw)[:140]}",
                        run_id=run_id,
                        model=model,
                    )
                    return False, res, f"Yalıtım başlatılamadı: {res['error']}"
                status_tag = "ok" if res["ok"] else ("cancelled" if res["cancelled"] else ("timeout" if res["timed_out"] else "fail"))
                self.pc_fs._log_audit(
                    "cmd_run",
                    str(cwd_dir),
                    status_tag,
                    f"rc={res['returncode']} iso={res.get('isolation_backend')} cmd={str(cmd_raw)[:140]}",
                    run_id=run_id,
                    model=model,
                )
                summary = (
                    f"Yalıtılmış komut geçti (rc=0, {res['duration_ms']} ms): {str(cmd_raw)[:70]}"
                    if res["ok"]
                    else f"Komut hata/süre aşımı (rc={res['returncode']}, {res['duration_ms']} ms): {str(cmd_raw)[:70]}"
                )
                return res["ok"], res, summary

            if t == "git_status":
                cwd_dir = self._resolve_exec_dir(str(a.get("path") or a.get("cwd") or "workspace"), project, allowed_root_ids=allowed_root_ids)
                res = run_git_readonly(cwd_dir, "status", ["--short", "--branch"])
                self.pc_fs._log_audit("git_status", str(cwd_dir), "ok" if res["ok"] else "fail", "", run_id=run_id, model=model)
                first_line = (res["stdout"].splitlines() or ["(temiz)"])[0][:80]
                return res["ok"], res, f"Git durumu ({cwd_dir.name}): {first_line}"

            if t == "git_diff":
                cwd_dir = self._resolve_exec_dir(str(a.get("path") or a.get("cwd") or "workspace"), project, allowed_root_ids=allowed_root_ids)
                extra = ["--no-color"]
                if bool(a.get("staged", False)):
                    extra.append("--cached")
                rel_file = str(a.get("file") or "").strip()
                if rel_file:
                    if rel_file.startswith("-") or ".." in Path(rel_file).parts:
                        raise ValueError("Geçersiz göreli dosya yolu.")
                    extra += ["--", rel_file]
                res = run_git_readonly(cwd_dir, "diff", extra)
                self.pc_fs._log_audit("git_diff", str(cwd_dir), "ok" if res["ok"] else "fail", rel_file[:80], run_id=run_id, model=model)
                lines_n = len(res["stdout"].splitlines()) if res["stdout"] else 0
                return res["ok"], res, f"Git diff ({cwd_dir.name}): {lines_n} satır"

            if t == "git_log":
                cwd_dir = self._resolve_exec_dir(str(a.get("path") or a.get("cwd") or "workspace"), project, allowed_root_ids=allowed_root_ids)
                lim = max(1, min(25, int(a.get("limit") or 8)))
                res = run_git_readonly(cwd_dir, "log", [f"-n{lim}", "--oneline", "--date=short", "--format=%h %ad %s"])
                self.pc_fs._log_audit("git_log", str(cwd_dir), "ok" if res["ok"] else "fail", f"n={lim}", run_id=run_id, model=model)
                cnt = len(res["stdout"].splitlines()) if res["stdout"] else 0
                return res["ok"], res, f"Git geçmişi ({cwd_dir.name}): {cnt} commit"

            if t == "web_fetch":
                url = str(a.get("url") or "").strip()
                if not allow_web:
                    self.pc_fs._log_audit("web_fetch", url[:200], "denied", "allow_web=False", run_id=run_id, model=model)
                    return (
                        False,
                        {"error": "Web erişimi bu görevde kapalı. Composer Ayarları'ndan '🌐 Web' iznini açın."},
                        "Engellendi: Web okuma bu görevde kapalı.",
                    )
                res = fetch_web_page(url, timeout=int(a.get("timeout") or 12))
                self.pc_fs._log_audit("web_fetch", res["url"][:200], "ok", f"{res['bytes']} B", run_id=run_id, model=model)
                return True, res, f"Web okundu: {res['title'] or res['url'][:60]} ({res['bytes']} B)"

            if t == "mcp_list_tools":
                if self.mcp is None:
                    return True, {"servers": []}, "Kayıtlı MCP eklentisi yok."
                srvs = [
                    {
                        "id": s["id"],
                        "name": s["name"],
                        "read_only": bool(s.get("read_only", True)),
                        "tools": [{"name": x["name"], "description": x.get("description", ""), "mutating": bool(x.get("mutating", False))} for x in (s.get("tools") or [])],
                    }
                    for s in self.mcp.list_servers()
                    if s.get("enabled", True)
                ]
                return True, {"servers": srvs}, f"MCP sunucuları listelendi ({len(srvs)} aktif sunucu)"

            if t == "mcp_call":
                if self.mcp is None:
                    raise ValueError("MCP eklenti köprüsü etkin değil.")
                srv_key = str(a.get("server") or "").strip()
                mcp_tool = str(a.get("tool") or "").strip()
                mcp_args = a.get("arguments") if isinstance(a.get("arguments"), dict) else {}
                cwd_dir = self.workspace.root(project).resolve() if self.workspace is not None else None
                res = self.mcp.call_tool(
                    srv_key,
                    mcp_tool,
                    mcp_args,
                    cwd=cwd_dir,
                    cancel_event=cancel_event,
                )
                self.pc_fs._log_audit(
                    "mcp_call",
                    f"{res['server_name']}:{mcp_tool}",
                    "ok" if res["ok"] else "fail",
                    str(res.get("output") or "")[:140],
                    run_id=run_id,
                    model=model,
                )
                return res["ok"], res, f"MCP ({res['server_name']}/{mcp_tool}): {'tamamlandı' if res['ok'] else 'hata'}"

            if t in ("brain_search", "brain_read", "brain_save") and not use_brain:
                return (
                    False,
                    {"error": "2. Beyin bu görev için kapalı; hafıza araçları kullanılamaz."},
                    "Engellendi: 2. Beyin bu görevde kapalı.",
                )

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
        pause_event: threading.Event | None = None,
        initial_steps: list[dict] | None = None,
        initial_scratchpad: list[str] | None = None,
        initial_backups: list[dict] | None = None,
        initial_workspace_files: list[str] | None = None,
        language: str = "tr",
        use_brain: bool = True,
        allow_web: bool = False,
        allow_cmd: bool = False,
        allowed_root_ids: list[str] | None = None,
        max_output_tokens: int = 4096,
        start_step: int | None = None,
        attachments: tuple[dict, ...] = (),
    ) -> AgentRunResult:
        rid = run_id or ("agent-" + str(uuid4())[:8])
        limit = max(1, min(HARD_MAX_STEPS, int(max_steps or DEFAULT_MAX_STEPS)))
        cancel_ev = cancel_event or threading.Event()
        pause_ev = pause_event or threading.Event()
        is_en = (language or "tr").lower().startswith("en")

        def emit(payload: dict) -> None:
            if on_event is not None:
                try:
                    on_event({"run_id": rid, **payload})
                except Exception:
                    pass

        if is_en:
            lead_inst = (
                "You are PolyOffice Studio's autonomous Universal Agent. "
                "Analyze the task step-by-step, develop files directly inside the active project workspace (`ws_*`) "
                + ("or allowlisted PC folders (`fs_*`) and use Second Brain (`brain_*`) as needed. " if use_brain else "or allowlisted PC folders (`fs_*`). ")
                + "Verify every step and reply with clear English Markdown.\n\n"
            )
        else:
            lead_inst = (
                "Sen PolyOffice Studio'nun otonom Evrensel Agent'ısın. "
                "Verilen görevi adım adım analiz et, gerektiğinde aktif proje çalışma alanında (`ws_*`) doğrudan dosya "
                + ("oluşturup düzenle, izinli harici PC klasörlerini (`fs_*`) veya 2. Beyin'i (`brain_*`) kullan ve " if use_brain else "oluşturup düzenle, izinli harici PC klasörlerini (`fs_*`) kullan ve ")
                + "her işlemin sonucunu doğrulayarak net Türkçe Markdown yanıt ver.\n\n"
            )
        instruction = (
            lead_inst
            + self.tools.catalog_prompt(
                project=project,
                language=language,
                use_brain=use_brain,
                allow_web=allow_web,
                allow_cmd=allow_cmd,
                allowed_root_ids=allowed_root_ids,
            )
            + (f"\n\n{skills_notice}" if skills_notice else "")
            + "\n\n"
            + MEMORY_FENCE_NOTICE
            + (f"\n{BRAIN_FENCE_NOTICE}" if use_brain else "")
        )

        scratchpad: list[str] = list(initial_scratchpad or [])
        steps_trace: list[dict] = list(initial_steps or [])
        backups_created: list[dict] = list(initial_backups or [])
        workspace_files: list[str] = list(initial_workspace_files or [])
        brain_saved: list[dict] = []
        thinking_chunks: list[str] = []
        total_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0}
        actual_model = model
        final_text = ""
        stopped_reason = "completed"
        last_failed_sig: tuple[str, str] | None = None
        repeat_fail_count = 0
        eff_start_step = max(1, int(start_step)) if start_step is not None else (len(steps_trace) + 1)
        end_step = eff_start_step + limit - 1
        last_completed_step = eff_start_step - 1
        steps_executed = 0

        for step_idx in range(eff_start_step, end_step + 1):
            if pause_ev.is_set() or cancel_ev.is_set():
                stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                if steps_trace:
                    hdr = (
                        ("Agent paused. You can resume right from here or close the task." if stopped_reason == "paused" else "Agent stopped and closed by user.")
                        if is_en
                        else ("Agent duraklatıldı. Kaldığı yerden devam edebilir veya görevi kapatabilirsin." if stopped_reason == "paused" else "Agent kullanıcı tarafından bitirilip kapatıldı.")
                    )
                    final_text = hdr + "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                else:
                    final_text = (
                        ("Agent paused." if stopped_reason == "paused" else "Agent stopped.")
                        if is_en
                        else ("Agent duraklatıldı." if stopped_reason == "paused" else "Agent kullanıcı tarafından durduruldu.")
                    )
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
                max_output_tokens=max(512, min(8192, int(max_output_tokens or 4096))),
                allow_native_tools=False,
                metadata={"kind": "universal_agent", "project": project, "run_id": rid, "step": step_idx},
                attachments=attachments if step_idx == eff_start_step else (),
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
                stopped_reason = "paused" if pause_ev.is_set() else "cancelled"
                if steps_trace:
                    hdr = (
                        ("Agent paused. Click **Resume** to continue right from this step or **Close** to finish." if stopped_reason == "paused" else "Agent stopped and closed by user. Completed steps:")
                        if is_en
                        else ("Agent duraklatıldı. Kaldığı yerden **Devam Et** veya görevi **Kapat** butonlarını kullanabilirsin. Tamamlanan adımlar:" if stopped_reason == "paused" else "Agent kullanıcı tarafından bitirilip kapatıldı. Tamamlanan adımlar:")
                    )
                    final_text = hdr + "\n\n" + "\n".join(f"- **#{s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                else:
                    final_text = (
                        ("Agent paused before completing a step." if stopped_reason == "paused" else "Agent stopped by user.")
                        if is_en
                        else ("Agent henüz adım tamamlanmadan duraklatıldı." if stopped_reason == "paused" else "Agent çalışması kullanıcı tarafından durduruldu.")
                    )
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
                use_brain=use_brain,
                allow_web=allow_web,
                allow_cmd=allow_cmd,
                allowed_root_ids=allowed_root_ids,
                cancel_event=cancel_ev,
            )

            step_record = {
                "step": step_idx,
                "tool": tool_name,
                "args_summary": args_preview,
                "ok": ok,
                "summary": human_summary,
                "backup_id": tool_res.get("backup_id", ""),
                "path": tool_res.get("path", ""),
                "workspace_path": tool_res.get("workspace_path", ""),
                "diff": (tool_res.get("diff") or "")[:3000],
            }
            steps_trace.append(step_record)
            last_completed_step = step_idx
            steps_executed += 1

            if ok and tool_res.get("workspace_path"):
                wp = str(tool_res["workspace_path"])
                if wp not in workspace_files:
                    workspace_files.append(wp)

            if ok and tool_res.get("backup_id"):
                backups_created.append(
                    {
                        "backup_id": tool_res["backup_id"],
                        "path": tool_res.get("workspace_path") or tool_res.get("path", ""),
                        "workspace_path": tool_res.get("workspace_path", ""),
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
            if step_idx == end_step:
                stopped_reason = "max_steps"
                final_text = (
                    f"Agent maksimum adım sınırına ({limit}) ulaştı. Yapılan işlemler:\n\n"
                    + "\n".join(f"- **Adım {s['step']} (`{s['tool']}`):** {s['summary']}" for s in steps_trace)
                )

        if not total_usage["total_tokens"]:
            total_usage["total_tokens"] = total_usage["input_tokens"] + total_usage["output_tokens"]

        return AgentRunResult(
            run_id=rid,
            text=final_text or ("Agent completed the task." if is_en else "Agent görevi tamamladı."),
            thinking="\n\n".join(thinking_chunks),
            model=actual_model,
            usage=total_usage,
            steps=steps_trace,
            backups=backups_created,
            brain_notes_saved=brain_saved,
            workspace_files=workspace_files,
            scratchpad=scratchpad[-12:],
            stopped_reason=stopped_reason,
            next_step=last_completed_step + 1,
            steps_executed=steps_executed,
        )
