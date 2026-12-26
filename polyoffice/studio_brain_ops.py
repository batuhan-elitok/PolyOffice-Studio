"""PolyOffice Studio — App-Wide Second Brain (2. Beyin) & Skills Operations Mixin.

Extracted cleanly from `polyoffice.web_server` to keep `web_server.py` modular while preserving
100% identical method signatures and symbol re-exports on `StudioBackend`.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import json
import re
import threading
import time
from uuid import uuid4

from .auto_planner import (
    ensure_sample_skills_approved,
    infer_model_family,
    materialize_plan,
    parse_skill_frontmatter_description,
)
from .budget_guard import ExecutionConsent, ProviderKind
from .demo import DemoOffice
from .dispatch_context import MAX_SKILL_BYTES
from .draft_codec import compute_dag_waves, deserialize_draft
from .orchestrator import AgentBinding
from .providers import TurnEvent, TurnResult
from .providers.base import ProviderCancelledError
from .second_brain import (
    build_brain_learn_instruction,
    extract_brain_learn_blocks,
    should_bypass_brain,
    should_skip_brain_save,
)
from .shared_commands import command_context, validate_shortcuts
from .studio_realtime import resolve_token_profile

_SKILL_SLUG_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")

SKILL_CATEGORIES = (
    {"id": "coding", "icon": "💻", "tr": "Kodlama & Mühendislik", "en": "Coding & Engineering"},
    {"id": "research", "icon": "🔬", "tr": "Araştırma & Analiz", "en": "Research & Analysis"},
    {"id": "management", "icon": "🧭", "tr": "Yönetim & Koordinasyon", "en": "Management & Coordination"},
    {"id": "qa_security", "icon": "🛡", "tr": "QA, Test & Güvenlik", "en": "QA, Testing & Security"},
    {"id": "design_ux", "icon": "🎨", "tr": "Tasarım, UX & İletişim", "en": "Design, UX & Comms"},
    {"id": "custom", "icon": "✦", "tr": "Özel / Diğer", "en": "Custom & Other"},
)
_SKILL_CAT_IDS = frozenset(c["id"] for c in SKILL_CATEGORIES)
_SKILL_CAT_FRONTMATTER_RE = re.compile(r"(?im)^category\s*:\s*([a-z0-9_-]+)\s*$")


def infer_skill_category(name: str, description: str = "", content: str = "") -> str:
    """Determine skill category from YAML frontmatter `category:` or deterministic keyword matching."""
    head = (content or "")[:600]
    if head.startswith("---"):
        m = _SKILL_CAT_FRONTMATTER_RE.search(head)
        if m:
            val = m.group(1).strip().lower()
            if val in _SKILL_CAT_IDS:
                return val
    blob = f"{name or ''} {description or ''}".lower()
    if any(k in blob for k in ("qa", "bug", "testbench", "test-runner", "critic", "security", "audit", "evaluator", "guard", "review")):
        if "user-experience" not in blob and "ux" not in blob:
            return "qa_security"
    if any(k in blob for k in ("user-experience", "ux", "ui-", "design", "comms", "persona", "tone", "sohbet", "audio", "vfx")):
        if "rtl-designer" not in blob:
            return "design_ux"
    if any(k in blob for k in ("research", "partnership", "analysis", "analyst", "benchmark", "literature")):
        return "research"
    if any(k in blob for k in ("manager", "architect", "operations", "event", "education", "community", "coord", "planner", "product")):
        return "management"
    if any(k in blob for k in ("implementation", "engineer", "rtl", "verilog", "python", "csharp", "unity", "shader", "code", "dev", "api", "sql", "perf", "tooling", "save", "input", "data-so", "scene", "prefab")):
        return "coding"
    return "custom"


def _normalize_skill_slug(raw: str) -> str:
    s = (raw or "").replace("İ", "i").replace("I\u0307", "i").lower().translate(_SKILL_SLUG_FOLD)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:64].strip("-")
    return s


def _sanitize_yaml_scalar(raw: str, fallback: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    if not clean:
        clean = fallback
    clean = clean[:1000]
    if any(ch in clean for ch in (":", "#", '"', "'", "[", "]", "{", "}", "&", "*", "!", "|", ">", "%", "@", "`")):
        return json.dumps(clean, ensure_ascii=False)
    return clean


class StudioBrainAndSkillsMixin:
    """Mixin supplying Second Brain (2. Beyin) vault/harvest/graph and Skill CRUD methods to `StudioBackend`."""

    # ---- App-Wide Second Brain (2. Beyin) ----

    def _maybe_sync_brain_vault(self, *, min_interval_sec: float = 3.0) -> None:
        """Lightweight throttled vault sync so live Codex / Antigravity / Obsidian writes show up immediately."""
        now = time.monotonic()
        last = float(getattr(self, "_last_brain_vault_sync", 0.0) or 0.0)
        if (now - last) < min_interval_sec:
            return
        self._last_brain_vault_sync = now
        try:
            self.brain.sync_from_vault()
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def brain_list(
        self,
        *,
        project: str = "",
        para: str = "",
        scope: str = "",
        tag: str = "",
        query: str = "",
        include_archives: bool = False,
        all_projects: bool = False,
    ) -> dict:
        self._maybe_sync_brain_vault()
        proj = self._ensure_project_exists(project) if project else None
        notes = self.brain.list_notes(
            project=proj,
            para=para,
            scope=scope,
            tag=tag,
            query=query,
            include_archives=include_archives,
            all_projects=all_projects,
        )
        return {"notes": notes, "stats": self.brain.stats(project=None if all_projects else proj)}

    def brain_graph(self, *, project: str = "", all_projects: bool = False) -> dict:
        self._maybe_sync_brain_vault()
        proj = self._ensure_project_exists(project) if project else None
        g = self.brain.graph_data(project=proj, all_projects=all_projects)
        g["stats"] = self.brain.stats(project=None if all_projects else proj)
        return g

    def brain_create(self, body: dict) -> dict:
        scope = str(body.get("scope") or "global").strip().lower()
        proj = self._ensure_project_exists(body.get("project") or "") if scope == "project" else ""
        note = self.brain.create_note(
            title=str(body.get("title") or "").strip(),
            content=str(body.get("content") or ""),
            para=str(body.get("para") or "inbox"),
            scope=scope,
            project=proj,
            tags=body.get("tags"),
            pinned=bool(body.get("pinned", False)),
            slug=body.get("slug"),
            status=str(body.get("status") or "active"),
            visibility=str(body.get("visibility") or "internal"),
            use_when=str(body.get("use_when") or ""),
            supersedes=body.get("supersedes") or "",
            source_model=str(body.get("source_model") or ""),
            source_chat_id=str(body.get("source_chat_id") or ""),
        )
        self.sse.publish("brain_updated", {"note_id": note["id"], "scope": note["scope"], "project": note["project"]})
        return {"note": note, "stats": self.brain.stats(project=proj or None)}

    def brain_update(self, note_id: str, body: dict) -> dict:
        kwargs: dict = {}
        for k in ("title", "content", "para", "tags", "status", "visibility", "use_when", "supersedes"):
            if k in body:
                kwargs[k] = body[k]
        if "pinned" in body:
            kwargs["pinned"] = bool(body["pinned"])
        if "scope" in body:
            sc = str(body.get("scope") or "global").strip().lower()
            kwargs["scope"] = sc
            if sc == "project":
                req_proj = str(body.get("project") or "").strip()
                try:
                    existing_proj = str(self.brain.get_note(note_id, project=req_proj or None).get("project") or "").strip()
                except LookupError:
                    existing_proj = ""
                # Preserve external Codex/Antigravity project names (e.g. DST, PolyRadar) without requiring a Studio project
                kwargs["project"] = existing_proj if (req_proj and req_proj == existing_proj) else self._ensure_project_exists(req_proj)
            else:
                kwargs["project"] = ""
        elif "project" in body:
            req_proj = str(body.get("project") or "").strip()
            existing = self.brain.get_note(note_id, project=req_proj or None)
            sc = existing.get("scope", "global")
            if sc == "project":
                existing_proj = str(existing.get("project") or "").strip()
                kwargs["project"] = existing_proj if (req_proj and req_proj == existing_proj) else self._ensure_project_exists(req_proj)
        note = self.brain.update_note(note_id, **kwargs)
        self.sse.publish("brain_updated", {"note_id": note["id"], "scope": note["scope"], "project": note["project"]})
        return {"note": note, "stats": self.brain.stats(project=note["project"] or None)}

    def brain_feedback(self, note_id: str, body: dict) -> dict:
        verdict = str(body.get("verdict") or "").strip().lower()
        note = self.brain.record_feedback(note_id, verdict)
        self.sse.publish("brain_updated", {"note_id": note["id"], "verdict": verdict, "status": note["status"]})
        return {"note": note, "stats": self.brain.stats(project=note["project"] or None)}

    def brain_hygiene(self, *, project: str = "", stale_days: int = 45) -> dict:
        proj = self._ensure_project_exists(project) if project else None
        rep = self.brain.hygiene_report(project=proj, stale_days=stale_days)
        rep["stats"] = self.brain.stats(project=proj)
        return rep

    def brain_harvest_chats(
        self,
        *,
        project: str = "",
        all_projects: bool = False,
        limit: int = 600,
        reset_cursor: bool = False,
    ) -> dict:
        """Zero-token local harvester with persistent keyset pagination `(created_at, rowid)` and idempotency."""
        proj = None if (all_projects or not project) else self._ensure_project_exists(project)
        scope_key = f"proj:{proj}" if proj else "all"
        page_limit = max(1, min(2000, int(limit or 600)))
        if reset_cursor:
            self.brain.reset_harvest_cursor(scope_key)
            cur_ts, cur_rid = 0, 0
        else:
            cur_ts, cur_rid = self.brain.get_harvest_cursor(scope_key)

        raw_msgs = self.memory.list_user_messages_for_harvest(
            project=proj,
            limit=page_limit + 1,
            after_created_at=cur_ts,
            after_rowid=cur_rid,
        )
        has_more = len(raw_msgs) > page_limit
        msgs = raw_msgs[:page_limit]

        captured = 0
        updated = 0
        superseded = 0
        attempted_messages = 0
        succeeded_messages = 0
        skipped_disallowed = 0
        failed_messages = 0
        harvest_errors: list[str] = []
        chats_seen: set[str] = set()
        last_ts, last_rid = cur_ts, cur_rid
        advanced = False
        stopped_on_error = False
        for m in msgs:
            attempted_messages += 1
            chats_seen.add(m["chat_id"])
            m_meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            # Respect user's original privacy / brain-off / skip-save preference on stored messages!
            if m_meta.get("brain_harvest_allowed") is False or m_meta.get("brain_write_allowed") is False:
                skipped_disallowed += 1
                succeeded_messages += 1
                last_ts = int(m.get("created_at") or 0)
                last_rid = int(m.get("_rowid") or 0)
                advanced = True
                continue
            try:
                res = self.brain.auto_capture_from_turn(
                    m["content"],
                    project=m["project"],
                    model="chat-harvest",
                    chat_id=m["chat_id"],
                    timestamp=int(m["created_at"] or 0) or None,
                    harvest_mode=True,
                    message_id=str(m.get("id") or ""),
                )
            except Exception as exc:
                failed_messages += 1
                harvest_errors.append(str(exc)[:200])
                stopped_on_error = True
                break
            captured += int(res.get("captured") or 0)
            updated += int(res.get("updated") or 0)
            superseded += int(res.get("superseded") or 0)
            if int(res.get("failed") or 0) > 0:
                failed_messages += 1
                for e in (res.get("errors") or [])[:3]:
                    harvest_errors.append(str(e)[:200])
                # Never advance cursor past a failed/partially-failed message so the next retry recovers it cleanly!
                stopped_on_error = True
                break
            succeeded_messages += 1
            last_ts = int(m.get("created_at") or 0)
            last_rid = int(m.get("_rowid") or 0)
            advanced = True
        if advanced:
            self.brain.set_harvest_cursor(scope_key, last_ts, last_rid)
        pending_messages = max(0, len(msgs) - succeeded_messages)
        if stopped_on_error:
            has_more = True
        self.sse.publish("brain_updated", {"harvested": captured + updated, "project": proj or ""})
        return {
            "scanned_messages": succeeded_messages,
            "attempted_messages": attempted_messages,
            "succeeded_messages": succeeded_messages,
            "skipped_disallowed": skipped_disallowed,
            "pending_messages": pending_messages,
            "stopped_on_error": stopped_on_error,
            "scanned_chats": len(chats_seen),
            "captured": captured,
            "updated": updated,
            "superseded": superseded,
            "failed_messages": failed_messages,
            "errors": harvest_errors,
            "has_more": has_more,
            "cursor": {"created_at": last_ts, "rowid": last_rid},
            "stats": self.brain.stats(project=proj),
        }

    def brain_delete(self, note_id: str) -> dict:
        ok = self.brain.delete_note(note_id)
        if not ok:
            raise LookupError("2. Beyin notu bulunamadı.")
        self.sse.publish("brain_updated", {"deleted": note_id})
        return {"deleted": note_id, "stats": self.brain.stats()}

    def brain_sync(self, project: str = "") -> dict:
        proj = self._ensure_project_exists(project) if project else None
        res = self.brain.sync_from_vault()
        self.sse.publish("brain_updated", {"synced": True, **res})
        return {**res, "stats": self.brain.stats(project=proj)}

    def brain_import_from_memory(self, project: str) -> dict:
        proj = self._ensure_project_exists(project)
        mems = self.memory.list_memories(proj)
        existing_titles = {n["title"].lower() for n in self.brain.list_notes(project=proj, include_archives=True)}
        cat_to_para = {
            "architecture": "projects",
            "decision": "projects",
            "constraint": "areas",
            "preference": "areas",
            "context": "resources",
            "summary": "inbox",
        }
        added = 0
        for m in mems:
            if m["title"].lower() in existing_titles:
                continue
            try:
                self.brain.create_note(
                    title=m["title"],
                    content=m["content"],
                    para=cat_to_para.get(m["category"], "projects"),
                    scope="project",
                    project=proj,
                    tags=[m["category"]],
                    pinned=bool(m["pinned"]),
                    source_model=m.get("source_model") or "",
                    source_chat_id=m.get("source_chat_id") or "",
                )
                existing_titles.add(m["title"].lower())
                added += 1
            except Exception:
                continue
        self.sse.publish("brain_updated", {"imported_memory": added, "project": proj})
        return {"added": added, "stats": self.brain.stats(project=proj)}

    def list_memories(self, project: str, category: str = "", query: str = "") -> list[dict]:
        proj = self._ensure_project_exists(project)
        return self.memory.list_memories(proj, category=category, query=query)

    def add_memory(self, body: dict) -> dict:
        proj = self._ensure_project_exists(body.get("project") or "")
        item = self.memory.add_memory(
            proj,
            title=str(body.get("title") or "Proje Notu"),
            content=str(body.get("content") or ""),
            category=str(body.get("category") or "context"),
            pinned=bool(body.get("pinned", True)),
            source_chat_id=str(body.get("source_chat_id") or ""),
            source_model=str(body.get("source_model") or ""),
        )
        self.sse.publish("memory_updated", {"project": proj, "memory_id": item["id"]})
        return item

    def update_memory(self, mem_id: str, body: dict) -> dict:
        proj = self._ensure_project_exists(body.get("project")) if body.get("project") else None
        kwargs: dict = {"project": proj}
        for key in ("title", "content", "category"):
            if key in body:
                kwargs[key] = body[key]
        if "pinned" in body:
            kwargs["pinned"] = bool(body["pinned"])
        item = self.memory.update_memory(mem_id, **kwargs)
        self.sse.publish("memory_updated", {"project": item["project"], "memory_id": item["id"]})
        return item

    def delete_memory(self, mem_id: str, project: str | None = None) -> dict:
        proj = self._ensure_project_exists(project) if project else None
        ok = self.memory.delete_memory(mem_id, project=proj)
        if not ok:
            raise LookupError("Hafıza kaydı bulunamadı.")
        self.sse.publish("memory_updated", {"project": proj or "", "deleted": mem_id})
        return {"deleted": mem_id}

    def start_job(self, body: dict) -> dict:
        project = self._ensure_project_exists(body.get("project") or "")
        draft_raw = body.get("draft")
        if not isinstance(draft_raw, dict):
            raise ValueError("Geçerli proje ve plan verisi gerekli.")
        draft = deserialize_draft(draft_raw, fallback_project=project)
        validate_shortcuts(draft.goal)
        autonomy = max(0, min(5, int(body.get("autonomy", 2))))
        allow_paid = bool(body.get("allow_paid_api", False))
        confirmed = bool(body.get("confirmed", False))
        chat_id = str(body.get("chat_id") or "").strip()

        # Reserve active job slot atomically before mutating chat/orchestrator state (prevents TOCTOU double-start)
        reserve_key = "__starting_" + str(uuid4())[:8]
        with self._lock:
            if self.job_cancels:
                raise ValueError("Başka bir ekip görevi şu an çalışıyor; tamamlanmasını bekleyin veya durdurun.")
            self.job_cancels[reserve_key] = threading.Event()

        try:
            # Validate team bindings and execution consent BEFORE writing user message to chat history
            bindings, prebuilt_tasks = self.office_actor.call(lambda office: materialize_plan(office, project, draft))
            all_accs_map = {a.id: a for a in self.all_accounts()}
            for b in bindings:
                ba = all_accs_map.get(b.account_id)
                if ba is not None:
                    self._enforce_network_mode(ba)

            policy = self.policy_store.load()
            access_mode = policy.access_mode
            linked_dir = self.workspace.linked_path(project)
            use_brain = bool(body.get("use_brain", True)) and not should_bypass_brain(draft.goal)
            include_files = bool(body.get("include_files", False))
            team_tok = resolve_token_profile(str(body.get("token_mode") or "default"), prompt=draft.goal)
            if policy.network_mode == "limit":
                team_tok = resolve_token_profile("limit", prompt=draft.goal)
            elif policy.network_mode == "saver" and team_tok["mode"] in ("default", "ultra"):
                team_tok = resolve_token_profile("saver", prompt=draft.goal)
            if chat_id:
                with self._lock:
                    self.chat_provider_sessions.pop(chat_id, None)
            raw_team_mentions = body.get("mentioned_files") if isinstance(body.get("mentioned_files"), list) else None
            mention_block, team_mentioned_files, team_missing_mentions = self._resolve_explicit_file_mentions(
                project, draft.goal, explicit_paths=raw_team_mentions
            )
            effective_draft_ref = (draft.reference or "").strip()
            if (include_files or linked_dir is not None or access_mode in ("project", "full")) and not effective_draft_ref:
                if include_files or linked_dir is not None:
                    effective_draft_ref = self.collect_reference_context(
                        project,
                        True,
                        include_pc_roots=include_files,
                        max_bytes=max(12_000, team_tok.get("ref_files_cap") or 26_000),
                    ).strip()

            # 0-Token Preflight Guard: prevent burning cloud tokens or polluting chat when user asks Team to scan
            # an entire codebase/app in Safe mode with zero attached workspace files, no @file mention, no linked PC folder, and no roots!
            if (
                access_mode != "full"
                and linked_dir is None
                and self._goal_requires_codebase_access(draft.goal)
                and not effective_draft_ref
                and not mention_block
                and not bool(body.get("allow_without_files", False))
            ):
                ws_has_files = any(not is_dir for _, is_dir in self.workspace.entries(project))
                roots_cnt = len(self.pc_fs.list_roots())
                if not include_files and (ws_has_files or roots_cnt > 0):
                    raise ValueError(
                        "Kod/uygulama taraması istiyorsun ama '📄 Dosyalar' seçeneği kapalı. "
                        "Ekip ajanlarının proje ve izinli PC klasörlerini salt-okunur okuyabilmesi için "
                        "sohbet ayarlarından '📄 Dosyalar' kutusunu açıp tekrar başlat (0 token harcandı)."
                    )
                raise ValueError(
                    "Kod/uygulama taraması için henüz bağlı bir proje klasörü veya İzinli PC Klasörü yok! "
                    "Boşuna token harcamamak için görev başlatılmadı. Çözüm: Üst çubuktaki '📁 Klasör Bağla' butonuyla "
                    "projeni gerçek PC klasörüne (örn. PolyOffice_v1.0_dev) bağla, ya da '⚡ Tam Yetki' moduna geçip tekrar başlat."
                )

            enable_team_tools = bool(
                body.get(
                    "enable_team_tools",
                    access_mode in ("project", "full") or linked_dir is not None or include_files,
                )
            )
            consent = self._build_consent(
                bindings,
                allow_paid_api=allow_paid,
                confirmed=confirmed,
                max_calls=100 if enable_team_tools else 40,
            )
            team_allow_brain_write = bool(use_brain and not should_skip_brain_save(draft.goal))
            team_tool_cfg = {
                "enabled": enable_team_tools,
                "access_mode": access_mode,
                "network_mode": policy.network_mode,
                "offline_mode": (policy.network_mode in ("limit", "offline")),
                "use_brain": use_brain,
                "allow_brain_write": team_allow_brain_write,
                "allow_web": bool(body.get("allow_web", access_mode == "full")) and (policy.network_mode not in ("limit", "offline")),
                "allow_cmd": bool(body.get("allow_cmd", access_mode in ("project", "full"))),
                "language": str(body.get("language") or "tr").strip().lower(),
                "token_mode": "limit" if policy.network_mode == "limit" else team_tok["mode"],
                "allowed_root_ids": self._normalize_allowed_root_ids(body.get("allowed_root_ids"), default_snapshot=True),
                "force_mock_tools": bool(body.get("force_mock_tools", False)),
            }

            user_msg_id = ""
            if chat_id:
                try:
                    self.memory.get_chat(chat_id, project=project)
                except LookupError:
                    chat_id = ""
            if chat_id:
                self.memory.update_chat(
                    chat_id,
                    project=project,
                    mode="team",
                    model_choice={
                        "account_id": draft.manager.account_id,
                        "model": draft.manager.model,
                        "effort": draft.manager.effort,
                    },
                    draft=draft_raw,
                )
                um = self.memory.add_message(
                    chat_id,
                    project=project,
                    role="user",
                    content=draft.goal,
                    mode="team",
                    account_id=draft.manager.account_id,
                    account_label=draft.manager.account_label,
                    model=draft.manager.model,
                    effort=draft.manager.effort,
                    meta={
                        "brain_read_allowed": use_brain,
                        "brain_write_allowed": team_allow_brain_write,
                        "brain_harvest_allowed": team_allow_brain_write,
                    },
                )
                user_msg_id = um["id"]

            if use_brain and (team_tok["hist_turns"] > 0 or team_tok["mem_bytes"] > 0):
                mem_block, _ = self.memory.build_context_block(
                    project,
                    chat_id or None,
                    exclude_message_id=user_msg_id,
                    max_memory_bytes=team_tok["mem_bytes"],
                    max_history_turns=team_tok["hist_turns"],
                    max_history_bytes=team_tok["hist_bytes"],
                )
            else:
                mem_block = ""
            if use_brain and team_tok["brain_notes"] > 0:
                brain_block, _ = self.brain.retrieve_context(
                    draft.goal,
                    project=project,
                    max_notes=team_tok["brain_notes"],
                    max_bytes=team_tok["brain_bytes"],
                )
            else:
                brain_block = ""
            # Team tasks should NOT dump raw task prompts verbatim into 2nd Brain;
            # specialist Agents use `brain_capture`/`brain_save` for verified distilled findings.
            if use_brain and team_allow_brain_write and all(all_accs_map[b.account_id].kind is ProviderKind.MOCK for b in bindings):
                self._maybe_auto_capture_brain(
                    draft.goal,
                    "",
                    project=project,
                    model=draft.manager.model,
                    chat_id=chat_id,
                    use_brain=True,
                )
            shortcut = command_context(draft.goal, self.brain if use_brain else None)
            team_brain_learn_hint = (
                build_brain_learn_instruction("tr")
                if (team_allow_brain_write and team_tok["mode"] != "limit")
                else ""
            )
            ref_pieces = [p for p in (shortcut, brain_block, mem_block, mention_block, effective_draft_ref, team_brain_learn_hint) if p]
            combined_ref = "\n\n".join(ref_pieces)

            ref_cap = (
                4_000 if team_tok["mode"] == "limit"
                else 8_000 if team_tok["mode"] == "saver"
                else 36_000 if team_tok["mode"] == "ultra"
                else (26_000 if (effective_draft_ref or mention_block) else 12_000)
            )
            eff_max_rev = (
                min(draft.max_revisions, team_tok["team_max_revisions"])
                if team_tok["team_max_revisions"] is not None
                else draft.max_revisions
            )
            team_tool_cfg["token_mode"] = str(team_tok["mode"] or "default")
            job_id = self.orchestrator.create_job(
                project,
                draft.goal,
                bindings,
                reference=combined_ref[:ref_cap],
                autonomy=autonomy,
                max_revisions=eff_max_rev,
                prebuilt_tasks=prebuilt_tasks,
                tool_config=team_tool_cfg,
            )
            if chat_id:
                self.memory.add_message(
                    chat_id,
                    project=project,
                    role="assistant",
                    content="Ekip paralel DAG görevine başladı…",
                    mode="team",
                    account_id=draft.manager.account_id,
                    account_label=draft.manager.account_label,
                    model=draft.manager.model,
                    effort=draft.manager.effort,
                    job_id=job_id,
                    meta={"state": "running", "brain_bypassed": not use_brain},
                    auto_title=False,
                )
                self.sse.publish("chats_updated", {"project": project, "chat_id": chat_id, "job_id": job_id})
            with self._lock:
                self.job_cancels.pop(reserve_key, None)
            self._spawn_job_thread(job_id, consent, team_tool_cfg=team_tool_cfg)
            return {
                "job_id": job_id,
                "chat_id": chat_id,
                "job": self.serialize_job_detail(job_id),
                "mentioned_files": team_mentioned_files,
                "missing_mentions": team_missing_mentions,
            }
        except BaseException:
            with self._lock:
                self.job_cancels.pop(reserve_key, None)
            raise

    def _resolve_resumed_team_tool_cfg(self, job: dict, body: dict) -> dict | None:
        """Reload persisted Team tool_config and strictly intersect it with current live policy & folder permissions."""
        raw = job.get("tool_config")
        saved: dict = {}
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    saved = parsed
            except ValueError:
                saved = {}
        elif isinstance(raw, dict):
            saved = dict(raw)
        if not saved or not saved.get("enabled"):
            return None

        policy = self.policy_store.load()
        rank = {"safe": 0, "project": 1, "full": 2}
        saved_mode = str(saved.get("access_mode") or "safe")
        cur_mode = str(policy.access_mode or "safe")
        eff_mode = saved_mode if rank.get(saved_mode, 0) <= rank.get(cur_mode, 0) else cur_mode

        saved_roots = (
            self._normalize_allowed_root_ids(saved.get("allowed_root_ids"), default_snapshot=False)
            if "allowed_root_ids" in saved
            else []
        )
        if "allowed_root_ids" in body and body.get("allowed_root_ids") is not None:
            req_set = set(self._normalize_allowed_root_ids(body.get("allowed_root_ids"), default_snapshot=False))
            eff_roots = [r for r in saved_roots if r in req_set]
        else:
            eff_roots = saved_roots

        net_rank = {"default": 0, "saver": 1, "limit": 2, "offline": 3}
        saved_net = str(saved.get("network_mode") or ("limit" if saved.get("offline_mode") else "default"))
        cur_net = str(policy.network_mode or "default")
        eff_net = saved_net if net_rank.get(saved_net, 0) >= net_rank.get(cur_net, 0) else cur_net

        allow_web = bool(saved.get("allow_web", False)) and (eff_net not in ("limit", "offline"))
        if "allow_web" in body:
            allow_web = bool(allow_web and bool(body["allow_web"]))
        allow_cmd = bool(saved.get("allow_cmd", False)) and (eff_mode in ("project", "full"))
        if "allow_cmd" in body:
            allow_cmd = bool(allow_cmd and bool(body["allow_cmd"]))
        use_brain = bool(saved.get("use_brain", True))
        if "use_brain" in body:
            use_brain = bool(use_brain and bool(body["use_brain"]))
        allow_brain_write = bool(saved.get("allow_brain_write", use_brain)) and use_brain
        if "allow_brain_write" in body:
            allow_brain_write = bool(allow_brain_write and bool(body["allow_brain_write"]))

        return {
            "enabled": True,
            "access_mode": eff_mode,
            "network_mode": eff_net,
            "offline_mode": eff_net in ("limit", "offline"),
            "use_brain": use_brain,
            "allow_brain_write": allow_brain_write,
            "allow_web": allow_web,
            "allow_cmd": allow_cmd,
            "language": str(saved.get("language") or "tr"),
            "token_mode": str(saved.get("token_mode") or "default"),
            "allowed_root_ids": eff_roots,
            "force_mock_tools": bool(saved.get("force_mock_tools", False)),
        }

    def resume_job(self, job_id: str, body: dict) -> dict:
        with self._lock:
            if self.job_cancels:
                raise ValueError("Başka bir ekip görevi şu an çalışıyor; tamamlanmasını bekleyin veya durdurun.")
        job = self.orchestrator.get_job(job_id)
        bindings = [AgentBinding.from_dict(a) for a in json.loads(job["agents"])]
        resumed_tool_cfg = self._resolve_resumed_team_tool_cfg(job, body)
        consent = self._build_consent(
            bindings,
            allow_paid_api=bool(body.get("allow_paid_api", False)),
            confirmed=bool(body.get("confirmed", False)),
            max_calls=100 if (resumed_tool_cfg and resumed_tool_cfg.get("enabled")) else 40,
        )
        self.orchestrator.resume_paused(job_id)
        self._spawn_job_thread(job_id, consent, team_tool_cfg=resumed_tool_cfg)
        return {"job_id": job_id, "job": self.serialize_job_detail(job_id)}

    def pause_job(self, job_id: str) -> dict:
        with self._lock:
            ev = self.job_cancels.get(job_id)
            pev = self.job_pause_flags.get(job_id)
        if pev:
            pev.set()
        if ev:
            ev.set()
            jrow = self.orchestrator.get_job(job_id) or {}
            self.sse.publish("job_pausing", {"job_id": job_id, "project": str(jrow.get("project") or "")})
            return {"paused": True, "job_id": job_id}
        return {"paused": False, "job_id": job_id}

    def terminate_job(self, job_id: str) -> dict:
        with self._lock:
            ev = self.job_cancels.get(job_id)
            pev = self.job_pause_flags.get(job_id)
        if ev:
            if pev:
                pev.clear()
            ev.set()
            jrow = self.orchestrator.get_job(job_id) or {}
            self.sse.publish("job_stopping", {"job_id": job_id, "project": str(jrow.get("project") or "")})
            return {"terminated": True, "was_active": True, "job_id": job_id}
        state = self.orchestrator.terminate_job(job_id)
        detail = self.serialize_job_detail(job_id, include_buffers=False)
        linked_chat_id = self.memory.find_chat_by_job(job_id)
        if linked_chat_id:
            try:
                reply_text, mod, eff, acc_id, acc_label, usage = self._extract_job_primary_reply(detail)
                self.memory.update_message_by_job(
                    job_id,
                    content=reply_text,
                    account_id=acc_id,
                    account_label=acc_label,
                    model=mod,
                    effort=eff,
                    usage=usage,
                    meta=self._extract_job_message_meta(detail, state),
                )
                self.sse.publish("chats_updated", {"project": detail.get("project", ""), "chat_id": linked_chat_id, "job_id": job_id})
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        self.sse.publish("job_done", {"job_id": job_id, "project": str(detail.get("project") or ""), "state": state, "job": detail})
        return {"terminated": True, "was_active": False, "job_id": job_id, "job": detail}

    def stop_job(self, job_id: str) -> dict:
        res = self.terminate_job(job_id)
        return {"stopped": bool(res.get("was_active") or res.get("terminated")), "job_id": job_id}

    def _make_team_node_runner(self, job_id: str, cfg: dict | None):
        """Build a tool-enabled runner callback for DAG specialists when project/full/files access is active."""
        if not cfg or not cfg.get("enabled"):
            return None

        def run_node(
            cur_job: dict,
            node: dict,
            agent: AgentBinding,
            instruction: str,
            prompt: str,
            consent: ExecutionConsent,
            cb,
            cancel_event: threading.Event,
        ) -> TurnResult | None:
            node_kind = str(node.get("kind") or "work").lower()
            if node_kind == "final":
                return None
            acc_map = {a.id: a for a in self.all_accounts()}
            acc = acc_map.get(node["account_id"])
            if acc is None:
                return None
            if acc.kind is ProviderKind.MOCK and not cfg.get("force_mock_tools", False):
                return None

            proj = str(cur_job.get("project") or "")
            role_low = str(agent.role or "").lower()
            is_qa = (node_kind == "qa") or any(k in role_low for k in ("qa", "review", "audit", "critic", "security"))
            access_mode = str(cfg.get("access_mode") or "safe")
            full_access = access_mode == "full"
            is_safe = access_mode == "safe"
            read_only_tools = bool(is_qa or is_safe)
            tok_mode = str(cfg.get("token_mode") or "default")
            max_steps = 4 if (is_qa and tok_mode in ("limit", "saver")) else (5 if is_qa else (5 if tok_mode == "limit" else (8 if is_safe else (14 if full_access else 10))))

            def on_tool_ev(ev: dict):
                if cb is None:
                    return
                kind = str(ev.get("kind") or "")
                if kind == "thinking_delta" and ev.get("text"):
                    cb(TurnEvent(kind="thinking_delta", text=str(ev["text"])))
                elif kind == "text_delta" and ev.get("text"):
                    cb(TurnEvent(kind="text_delta", text=str(ev["text"])))
                elif kind in ("focus", "step_start"):
                    cb(
                        TurnEvent(
                            kind="focus",
                            detail=json.dumps(
                                {
                                    "step": ev.get("step"),
                                    "max_steps": ev.get("max_steps"),
                                    "focus": str(ev.get("focus") or ""),
                                },
                                ensure_ascii=False,
                            ),
                        )
                    )
                elif kind == "step_reset":
                    cb(
                        TurnEvent(
                            kind="step_reset",
                            detail=json.dumps(
                                {"step": ev.get("step"), "max_steps": ev.get("max_steps")},
                                ensure_ascii=False,
                            ),
                        )
                    )
                elif kind == "tool_start":
                    cb(
                        TurnEvent(
                            kind="tool_start",
                            detail=json.dumps(
                                {
                                    "step": ev.get("step"),
                                    "turn": ev.get("turn"),
                                    "max_steps": ev.get("max_steps"),
                                    "batch_size": ev.get("batch_size"),
                                    "tool": str(ev.get("tool") or ""),
                                    "focus": str(ev.get("focus") or ""),
                                    "args_summary": str(ev.get("args_summary") or ""),
                                },
                                ensure_ascii=False,
                            ),
                        )
                    )
                elif kind == "tool_done":
                    step_rec = {
                        "step": ev.get("step"),
                        "tool": str(ev.get("tool") or ""),
                        "focus": str(ev.get("focus") or ""),
                        "args_summary": str(ev.get("args_summary") or ""),
                        "ok": bool(ev.get("ok")),
                        "summary": str(ev.get("summary") or ""),
                        "duration_ms": ev.get("duration_ms"),
                        "isolation_backend": str(ev.get("isolation_backend") or ""),
                        "isolated": ev.get("isolated"),
                        "path": str(ev.get("path") or ""),
                        "workspace_path": str(ev.get("workspace_path") or ""),
                        "backup_id": str(ev.get("backup_id") or ""),
                    }
                    with self._lock:
                        nsteps = self.job_node_steps.setdefault(job_id, {}).setdefault(str(node["node_id"]), [])
                        nsteps.append(step_rec)
                    cb(TurnEvent(kind="tool_done", detail=json.dumps(step_rec, ensure_ascii=False)))
                    if ev.get("ok") and ev.get("workspace_path") and str(ev.get("tool") or "").lower() in ("ws_write", "ws_edit", "ws_mkdir", "ws_delete", "web_download"):
                        self.sse.publish("files_updated", {"project": proj, "paths": [ev["workspace_path"]]})

            cur_live_net = self.policy_store.load().network_mode
            net_rank = {"default": 0, "saver": 1, "limit": 2, "offline": 3}
            cfg_net = str(cfg.get("network_mode") or ("limit" if cfg.get("offline_mode") else "default"))
            node_net = cfg_net if net_rank.get(cfg_net, 0) >= net_rank.get(cur_live_net, 0) else cur_live_net
            res = self.agent_runner.run(
                account=acc,
                model=node["model"],
                effort=node["effort"],
                project=proj,
                user_prompt=prompt,
                consent=consent,
                role_instruction=instruction,
                max_steps=max_steps,
                run_id=f"team-{job_id[:8]}-{node['node_id']}",
                budget_job_id=job_id,
                step_prefix=str(node["node_id"]),
                on_event=on_tool_ev,
                cancel_event=cancel_event,
                language=str(cfg.get("language") or "tr"),
                use_brain=bool(cfg.get("use_brain", True)),
                allow_brain_write=bool(cfg.get("allow_brain_write", cfg.get("use_brain", True))),
                allow_web=bool(cfg.get("allow_web", False)) and (node_net not in ("limit", "offline")),
                allow_cmd=bool(cfg.get("allow_cmd", False)),
                allowed_root_ids=cfg.get("allowed_root_ids"),
                full_access=full_access,
                read_only_tools=read_only_tools,
                offline_mode=(node_net in ("limit", "offline")),
                network_mode=node_net,
                policy_resolver=self._live_policy_snapshot,
                max_output_tokens=4096 if is_qa else 8192,
                start_step=1,
            )
            if cancel_event.is_set() or res.stopped_reason == "cancelled":
                raise ProviderCancelledError("Görev kullanıcı tarafından durduruldu.")
            if res.backups:
                self.sse.publish("agent_fs_updated", {"run_id": res.run_id, "backups": len(res.backups)})
            if res.workspace_files:
                self.sse.publish("files_updated", {"project": proj, "paths": res.workspace_files})

            out_text = (res.text or "").strip()
            if res.stopped_reason == "completed" and node_kind != "qa" and not out_text.rstrip().endswith("}"):
                if res.backups:
                    edits_list = ", ".join(b.get("path", "") for b in res.backups[:8] if b.get("path"))
                    out_text += f"\n\n> **Canlı Araç Kanıtı ({len(res.steps)} adım · {len(res.backups)} yedekli değişiklik):** {edits_list}"
                elif res.steps:
                    tools_used = ", ".join(sorted({s.get("tool", "") for s in res.steps if s.get("tool")}))
                    out_text += f"\n\n> **Canlı Araç Kanıtı ({len(res.steps)} adım):** {tools_used}"
            diag_out: dict = {
                "agent_stopped_reason": res.stopped_reason,
                "reported_model": res.reported_model,
                "planned_model": node["model"],
            }
            if res.failover_account_id or res.failover_to:
                diag_out["failover_account_id"] = res.failover_account_id
                diag_out["failover_from"] = res.failover_from
                diag_out["failover_to"] = res.failover_to
                diag_out["failover_requested_model"] = res.failover_requested_model
            return TurnResult(
                text=out_text,
                usage=res.usage or {},
                session_id=res.run_id,
                model=res.reported_model,
                provider_kind=acc.kind,
                thinking=res.thinking or "",
                stop_reason=res.stopped_reason,
                diagnostics=diag_out,
            )

        return run_node

    def _spawn_job_thread(self, job_id: str, consent: ExecutionConsent, *, team_tool_cfg: dict | None = None) -> None:
        cancel_ev = threading.Event()
        pause_ev = threading.Event()
        with self._lock:
            self.job_cancels[job_id] = cancel_ev
            self.job_pause_flags[job_id] = pause_ev
            self.stream_buffers[job_id] = []
            self.job_node_steps.setdefault(job_id, {})

        last_snapshot_push = {"t": 0.0}

        def on_stream(jid: str, nid: str, aname: str, ev: TurnEvent):
            item = {
                "job_id": jid,
                "node_id": nid,
                "agent_name": aname,
                "kind": ev.kind,
                "text": ev.text or "",
                "detail": ev.detail or "",
                "usage": ev.usage or {},
                "model": ev.model or "",
            }
            if ev.kind in ("text_delta", "thinking_delta", "tool_start", "tool_done", "focus", "step_reset"):
                with self._lock:
                    buf = self.stream_buffers.setdefault(jid, [])
                    buf.append(item)
                    if len(buf) > 1500:
                        del buf[:300]
            self.sse.publish("stream", item)
            now = time.monotonic()
            if ev.kind in ("completed", "usage", "session") or (now - last_snapshot_push["t"] > 1.2):
                last_snapshot_push["t"] = now
                try:
                    jdet = self.serialize_job_detail(jid, include_buffers=False)
                    self.sse.publish("job_update", {"job_id": jid, "project": str(jdet.get("project") or ""), "job": jdet})
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        def worker():
            job_proj_hint = ""
            try:
                j0 = self.serialize_job_detail(job_id, include_buffers=False)
                job_proj_hint = str(j0.get("project") or "")
                self.sse.publish("job_update", {"job_id": job_id, "project": job_proj_hint, "job": j0})
                state = self.orchestrator.run(
                    job_id,
                    consent,
                    cancel_event=cancel_ev,
                    pause_event=pause_ev,
                    on_stream=on_stream,
                    node_runner=self._make_team_node_runner(job_id, team_tool_cfg),
                )
                detail = self.serialize_job_detail(job_id, include_buffers=False)
                linked_chat_id = self.memory.find_chat_by_job(job_id)
                if linked_chat_id:
                    try:
                        reply_text, mod, eff, acc_id, acc_label, usage = self._extract_job_primary_reply(detail)
                        clean_team_reply, team_learned_items = extract_brain_learn_blocks(reply_text)
                        if team_learned_items:
                            team_goal = str(detail.get("goal") or "")
                            team_proj = str(detail.get("project") or "")
                            cfg_use_brain = True if not isinstance(team_tool_cfg, dict) else bool(team_tool_cfg.get("use_brain", True))
                            cfg_allow_write = cfg_use_brain and (True if not isinstance(team_tool_cfg, dict) else bool(team_tool_cfg.get("allow_brain_write", True)))
                            if cfg_allow_write and not should_bypass_brain(team_goal) and not should_skip_brain_save(team_goal):
                                self._apply_distilled_brain_learnings(
                                    team_learned_items,
                                    user_prompt=team_goal,
                                    project=team_proj,
                                    model=mod,
                                    chat_id=linked_chat_id,
                                    allow_write=True,
                                )
                        reply_text = clean_team_reply
                        self.memory.update_message_by_job(
                            job_id,
                            content=reply_text,
                            account_id=acc_id,
                            account_label=acc_label,
                            model=mod,
                            effort=eff,
                            usage=usage,
                            meta=self._extract_job_message_meta(detail, state),
                        )
                        self.sse.publish("chats_updated", {"project": detail.get("project", ""), "chat_id": linked_chat_id, "job_id": job_id})
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                self.sse.publish("job_done", {"job_id": job_id, "project": str(detail.get("project") or job_proj_hint), "state": state, "job": detail})
                self._schedule_quota_refresh()
            except Exception as exc:
                self.sse.publish("job_error", {"job_id": job_id, "project": job_proj_hint, "error": str(exc)})
            finally:
                with self._lock:
                    self.job_cancels.pop(job_id, None)
                    self.job_pause_flags.pop(job_id, None)

        threading.Thread(target=worker, daemon=True, name=f"polyoffice-job-{job_id[:8]}").start()

    def list_jobs(self, project: str) -> list[dict]:
        jobs = self.orchestrator.list_jobs(project)
        out = []
        with self._lock:
            running_ids = set(self.job_cancels.keys())
        for j in jobs:
            nodes = self.orchestrator.nodes(j["id"])
            arts = self.orchestrator.artifacts(j["id"])
            total_tok = 0
            completed_n = 0
            for n in nodes:
                if n["state"] == "completed":
                    completed_n += 1
                u = json.loads(n["usage"] or "{}")
                if isinstance(u.get("total_tokens"), int):
                    total_tok += u["total_tokens"]
            is_active = j["id"] in running_ids
            has_incomplete = any(n["state"] != "completed" for n in nodes) if nodes else False
            can_resume = (not is_active) and (j["state"] in ("paused", "quota_paused", "uncertain", "cancelled", "failed")) and has_incomplete
            out.append(
                {
                    "id": j["id"],
                    "project": j["project"],
                    "goal": j["goal"],
                    "state": j["state"],
                    "detail": j["detail"] or "",
                    "round": j["round"],
                    "max_revisions": j["max_revisions"],
                    "created_at": j["created_at"],
                    "updated_at": j["updated_at"],
                    "node_count": len(nodes),
                    "completed_nodes": completed_n,
                    "artifact_count": len(arts),
                    "total_tokens": total_tok,
                    "is_active": is_active,
                    "can_resume": can_resume,
                }
            )
        return out

    def serialize_job_detail(self, job_id: str, *, include_buffers: bool = True) -> dict:
        job = self.orchestrator.get_job(job_id)
        agents_list = json.loads(job["agents"])
        agents_by_id = {a["id"]: a for a in agents_list}
        acc_by_id = {a.id: a for a in self.all_accounts()}
        raw_nodes = self.orchestrator.nodes(job_id)
        waves = compute_dag_waves([{"id": n["node_id"], "depends_on": json.loads(n["depends_on"] or "[]")} for n in raw_nodes])

        nodes_out = []
        with self._lock:
            node_steps_by_id = {
                nid: list(lst) for nid, lst in (self.job_node_steps.get(job_id) or {}).items()
            }
        total_tokens = 0
        total_usd = 0.0
        for n in raw_nodes:
            ag = agents_by_id.get(n["agent_id"], {})
            planned_acc = acc_by_id.get(n["account_id"])
            exec_acc_id = str(n.get("executed_account_id") or "").strip()
            exec_acc = acc_by_id.get(exec_acc_id) if exec_acc_id else planned_acc
            usage = json.loads(n["usage"] or "{}")
            findings = json.loads(n["findings"] or "[]")
            if isinstance(usage.get("total_tokens"), int):
                total_tokens += usage["total_tokens"]
            total_usd += float(n["estimated_usd"] or 0.0)
            planned_model = str(n["model"] or "")
            reported_model = str(n.get("reported_model") or "").strip()
            model_confirmed = bool(reported_model)
            model_changed = bool(reported_model and reported_model.lower() != planned_model.strip().lower())
            display_model = reported_model or planned_model
            fo_obj = None
            raw_fo = str(n.get("failover_detail") or "").strip()
            if raw_fo:
                try:
                    parsed_fo = json.loads(raw_fo)
                    if isinstance(parsed_fo, dict) and parsed_fo:
                        fo_obj = parsed_fo
                except ValueError:
                    fo_obj = None
            nodes_out.append(
                {
                    "node_id": n["node_id"],
                    "round": n["round"],
                    "kind": n["kind"],
                    "agent_id": n["agent_id"],
                    "agent_name": ag.get("name", n["agent_id"]),
                    "role": ag.get("role", ""),
                    "department": ag.get("department", ""),
                    "account_id": n["account_id"],
                    "executed_account_id": exec_acc_id or n["account_id"],
                    "account_label": (exec_acc.label if exec_acc else (exec_acc_id or n["account_id"])),
                    "family": infer_model_family(display_model, exec_acc.kind) if exec_acc else "unknown",
                    "model": display_model,
                    "planned_model": planned_model,
                    "reported_model": reported_model,
                    "model_confirmed": model_confirmed,
                    "model_changed": model_changed,
                    "failover": fo_obj,
                    "effort": n["effort"],
                    "task": n["task"],
                    "depends_on": json.loads(n["depends_on"] or "[]"),
                    "wave": waves.get(n["node_id"], 0),
                    "state": n["state"],
                    "answer": n["answer"] or "",
                    "thinking": n["thinking"] or "",
                    "tool_steps": node_steps_by_id.get(n["node_id"], []),
                    "usage": usage,
                    "verdict": n["verdict"] or "",
                    "findings": findings,
                    "estimated_usd": float(n["estimated_usd"] or 0.0),
                    "started_at": n["started_at"],
                    "finished_at": n["finished_at"],
                }
            )

        arts_out = [
            {
                "path": a["path"],
                "node_id": a["node_id"],
                "agent_id": a["agent_id"],
                "agent_name": agents_by_id.get(a["agent_id"], {}).get("name", a["agent_id"]),
                "bytes": len((a["content"] or "").encode("utf-8")),
                "sha256": a["sha256"],
                "published": bool(a["published"]),
                "updated_at": a["updated_at"],
            }
            for a in self.orchestrator.artifacts(job_id)
        ]

        with self._lock:
            is_active = job_id in self.job_cancels
            buf = list(self.stream_buffers.get(job_id, [])) if include_buffers else []

        has_incomplete_d = any(n["state"] != "completed" for n in nodes_out) if nodes_out else False
        detail_out = {
            "id": job["id"],
            "project": job["project"],
            "goal": job["goal"],
            "state": job["state"],
            "detail": job["detail"] or "",
            "round": job["round"],
            "max_revisions": job["max_revisions"],
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
            "is_active": is_active,
            "can_resume": (not is_active) and (job["state"] in ("paused", "quota_paused", "uncertain", "cancelled", "failed")) and has_incomplete_d,
            "agents": agents_list,
            "nodes": nodes_out,
            "artifacts": arts_out,
            "total_tokens": total_tokens,
            "total_usd": round(total_usd, 6),
            "events": self.orchestrator.events(job_id)[-80:],
            "stream_buffer": buf[-400:],
        }
        detail_out["team_summary"] = self._summarize_team_execution(detail_out)
        return detail_out

    # ---- Skills ----

    def list_skills(self) -> list[dict]:
        def _load(office: DemoOffice):
            rows = office.skills()
            out = []
            for r in rows:
                content = r.get("content") or ""
                desc = parse_skill_frontmatter_description(content)
                utf8_bytes = len(content.encode("utf-8"))
                report = None
                if r.get("report"):
                    try:
                        report = json.loads(r["report"])
                    except ValueError:
                        report = None
                out.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "source": r["source"],
                        "state": r["state"],
                        "archived": bool(r.get("archived")),
                        "description": desc,
                        "category": infer_skill_category(r["name"], desc, content),
                        "content": content,
                        "digest": (r.get("digest") or "")[:12],
                        "utf8_bytes": utf8_bytes,
                        "max_skill_bytes": MAX_SKILL_BYTES,
                        "oversized": utf8_bytes > MAX_SKILL_BYTES,
                        "report": report,
                    }
                )
            return out

        return self.office_actor.call(_load)

    def load_sample_skills(self, project: str) -> dict:
        added = self.office_actor.call(lambda office: ensure_sample_skills_approved(office, project))
        skills = self.list_skills()
        approved = [s for s in skills if s["state"] == "approved" and not s["archived"]]
        self.sse.publish("skills_updated", {"added": added})
        return {"added": added, "approved_count": len(approved), "skills": skills}

    def create_skill(self, body: dict) -> dict:
        raw_md = str(body.get("raw_markdown") or "").strip()
        if raw_md:
            md = raw_md
        else:
            raw_name = str(body.get("name") or "").strip()
            name = _normalize_skill_slug(raw_name)
            description = str(body.get("description") or "").strip()
            content_body = str(body.get("body") or "").strip()
            if not name or not content_body:
                raise ValueError("Geçerli bir Skill adı (harf/rakam, örn: unity-csharp-gameplay) ve içerik gerekli.")
            safe_desc = _sanitize_yaml_scalar(description, name)
            raw_cat = str(body.get("category") or "").strip().lower()
            cat_line = f"category: {raw_cat}\n" if raw_cat in _SKILL_CAT_IDS else ""
            md = f"---\nname: {name}\ndescription: {safe_desc}\n{cat_line}---\n\n{content_body}\n"

        auto_approve = bool(body.get("auto_approve", False))
        confirmed = bool(body.get("confirmed", False))

        def _create(office: DemoOffice):
            sid = office.import_text(md, "studio-ui")
            row = office.db.execute("SELECT * FROM demo_skill WHERE id=?", (sid,)).fetchone()
            if row["state"] == "lab":
                report = office.inspect_skill(sid)
                if auto_approve and confirmed and report.get("passed"):
                    office.decide_skill(sid, True, confirmed=True)
                    row = office.db.execute("SELECT * FROM demo_skill WHERE id=?", (sid,)).fetchone()
            else:
                report = json.loads(row["report"]) if row["report"] else {"passed": row["state"] == "approved", "checks": {}, "flags": [], "warnings": []}
            return sid, row["name"], row["state"], report

        sid, sk_name, sk_state, report = self.office_actor.call(_create)
        failed_checks = [k for k, ok in (report.get("checks") or {}).items() if not ok]
        flags = list(report.get("flags") or [])
        warnings = list(report.get("warnings") or [])
        self.sse.publish("skills_updated", {"skill_id": sid, "name": sk_name, "state": sk_state})
        return {
            "id": sid,
            "name": sk_name,
            "state": sk_state,
            "approved": sk_state == "approved",
            "report": report,
            "failed_checks": failed_checks,
            "flags": flags,
            "warnings": warnings,
            "skills": self.list_skills(),
        }

    def revise_skill(self, sid: str, body: dict) -> dict:
        raw_md = str(body.get("raw_markdown") or "").strip()
        description = str(body.get("description") or "").strip()
        content_body = str(body.get("body") or "").strip()
        auto_approve = bool(body.get("auto_approve", True))
        confirmed = bool(body.get("confirmed", False))
        project = str(body.get("project") or "").strip()

        def _revise(office: DemoOffice):
            old = office.lab.get(sid)
            if raw_md:
                md = raw_md
            else:
                if not content_body:
                    raise ValueError("Yeni Skill içeriği boş olamaz.")
                safe_desc = _sanitize_yaml_scalar(description, old["name"])
                md = f"---\nname: {old['name']}\ndescription: {safe_desc}\n---\n\n{content_body}\n"
            new_sid = office.lab.revise(sid, md)
            row = office.db.execute("SELECT * FROM demo_skill WHERE id=?", (new_sid,)).fetchone()
            if row["state"] == "lab":
                report = office.inspect_skill(new_sid)
                if auto_approve and confirmed and report.get("passed"):
                    office.decide_skill(new_sid, True, confirmed=True)
                    row = office.db.execute("SELECT * FROM demo_skill WHERE id=?", (new_sid,)).fetchone()
            else:
                report = json.loads(row["report"]) if row["report"] else {"passed": True, "checks": {}, "flags": [], "warnings": []}
            switched = False
            if row["state"] == "approved" and confirmed and project:
                try:
                    office.lab.switch(project, new_sid, confirmed=True)
                    switched = True
                except Exception:
                    switched = False
            return new_sid, row["name"], row["state"], report, switched

        new_sid, sk_name, sk_state, report, switched = self.office_actor.call(_revise)
        failed_checks = [k for k, ok in (report.get("checks") or {}).items() if not ok]
        self.sse.publish("skills_updated", {"skill_id": new_sid, "name": sk_name, "state": sk_state})
        return {
            "id": new_sid,
            "name": sk_name,
            "state": sk_state,
            "approved": sk_state == "approved",
            "switched": switched,
            "report": report,
            "failed_checks": failed_checks,
            "flags": list(report.get("flags") or []),
            "warnings": list(report.get("warnings") or []),
            "skills": self.list_skills(),
        }

    def archive_skill(self, sid: str, body: dict) -> dict:
        restore = bool(body.get("restore", False))
        confirmed = bool(body.get("confirmed", False))

        def _arch(office: DemoOffice):
            if not restore and confirmed:
                active_projects = [
                    r[0]
                    for r in office.db.execute(
                        "SELECT project FROM demo_project_skill WHERE skill=?", (sid,)
                    ).fetchall()
                ]
                for p in active_projects:
                    assigned_any = office.db.execute(
                        """SELECT 1 FROM demo_assignment a JOIN agent_profile ap ON ap.id=a.agent
                           WHERE ap.project=? AND a.skill=? LIMIT 1""",
                        (p, sid),
                    ).fetchone()
                    if not assigned_any:
                        office.lab.deactivate(p, sid, confirmed=True)
            office.lab.archive(sid, restore=restore, confirmed=confirmed)

        self.office_actor.call(_arch)
        self.sse.publish("skills_updated", {"skill_id": sid, "archived": not restore})
        return {"id": sid, "archived": not restore, "skills": self.list_skills()}

    def decide_skill(self, sid: str, body: dict) -> dict:
        approve = bool(body.get("approve", True))
        confirmed = bool(body.get("confirmed", False))

        def _decide(office: DemoOffice):
            row = office.db.execute("SELECT state, report FROM demo_skill WHERE id=?", (sid,)).fetchone()
            if not row:
                raise LookupError("Skill bulunamadı.")
            if row["state"] == "lab" and not row["report"]:
                office.inspect_skill(sid)
            office.decide_skill(sid, approve, confirmed=confirmed)

        self.office_actor.call(_decide)
        self.sse.publish("skills_updated", {"skill_id": sid, "approve": approve})
        return {"id": sid, "skills": self.list_skills()}

