# PolyOffice Studio — Architecture & Security Specification (`v1.3.0`)

## 1. High-Level Overview

PolyOffice Studio is a **local-first, zero-dependency Python 3.11+ desktop workstation** for Windows that unifies multiple AI providers (subscription CLIs, local LLMs, and budget-guarded APIs) under a single secure loopback web server (`127.0.0.1`) and native Edge/Chrome app window.

```text
Browser / App Window (127.0.0.1:<ephemeral-port>)
  └── web_ui/ (Zero-build HTML + CSS + ES6 + Bilingual i18n.js [TR | EN])
        ↕ JSON REST + Server-Sent Events (/api/events)
  └── polyoffice/web_server.py (Loopback HTTP + Cookie/Token/CSRF/CSP Guard)
        ├── Direct Chat Engine        (Single-model streaming, lowest token cost)
        ├── Universal Agent Runtime   (polyoffice/agent_runtime.py)
        │     ├── In-Project Tools    (ws_list, ws_read, ws_write, ws_edit, ws_mkdir, ws_delete)
        │     ├── External PC Tools   (fs_list, fs_read, fs_search, fs_write, fs_edit, fs_mkdir)
        │     ├── Second Brain Tools  (brain_search, brain_note)
        │     └── Pause / Checkpoint / Resume / Close + 1-Click Undo Backups
        ├── Parallel Multi-Agent DAG  (polyoffice/auto_planner.py + polyoffice/orchestrator.py)
        │     ├── Complexity-Scaled Planning & ModelPolicy Enforcement
        │     ├── Wave-Parallel Multi-Model Execution & Cross-Model QA
        │     ├── Pause / Resume / Finish & Close Lifecycle
        │     └── Staged Multi-File Artifacts (Diff Review + 1-Click Publish)
        ├── Read-Only Project Observer (Danışman — full read-only snapshot, zero writes)
        ├── Shared Memory & Multi-Chat (polyoffice/memory_store.py — SQLite)
        ├── App-Wide Second Brain      (polyoffice/second_brain.py — Obsidian .md + SQLite FTS5)
        └── Provider Registry & Vault  (polyoffice/providers/* + Windows DPAPI vault_v2.py)
```

---

## 2. Core Capabilities

### 2.1 In-Project AI Workspace Development (`ws_*` Tools)
- Inside **Agent Mode**, any connected model (including local Ollama / LM Studio models) can directly inspect and develop files inside the **active PolyOffice Project workspace** using relative paths:
  - `ws_list(path?)` — list active project workspace tree
  - `ws_read(path, start_line?, end_line?)` — read numbered lines from a project file
  - `ws_write(path, content)` — create or overwrite a project file (auto-creating parent directories)
  - `ws_edit(path, old_text, new_text)` — exact targeted edit preserving CRLF / UTF-8 BOM
  - `ws_mkdir(path)` — create a directory inside the active project
  - `ws_delete(path)` — delete a file inside the active project
- Every mutating `ws_*` operation:
  1. Enforces strict workspace boundary checks (`Workspace.safe_path`, symlink/traversal blocking, binary & size limits).
  2. Screens content with `data_guard.reject_credentials`.
  3. Writes an automatic pre-edit backup via `PCFilesystemGuard` so **1-click Undo (`↶ Geri Al / Undo`)** works identically for both project files and external allowlisted PC folders.
  4. Publishes a live `files_updated` SSE event that refreshes the Explorer tree and hot-reloads non-dirty open files in the built-in Code Editor.

### 2.2 Pause / Resume / Finish & Close Lifecycle
Both long-running engines support cooperative **Pause**, durable **Resume**, and clean **Finish & Close**:

- **Universal Agent (`POST /api/chats/<id>/pause`, `/agent/resume`, `/agent/close`):**
  - `pause` sets a per-chat `pause_event`. The ReAct loop finishes its active tool step, persists the completed steps, scratchpad, backups, and touched workspace files inside the chat message checkpoint (`meta.agent_paused = true`), and waits cleanly.
  - `resume` restores the saved checkpoint and continues from `step N+1` without repeating completed steps.
  - `close` clears the paused flag cleanly and keeps all work produced up to that point in chat.
- **Parallel Multi-Agent Team (`POST /api/jobs/<id>/pause`, `/resume`, `/terminate`):**
  - `pause` sets a per-job `pause_event`. In-flight workers finish cleanly, unfinished downstream nodes remain `ready`, and the job transitions to `paused`.
  - `resume` continues only the remaining `ready` / `quota_paused` nodes without re-running `completed` nodes.
  - `terminate` stops any active workers, marks unfinished nodes `skipped`, closes the job cleanly as `cancelled`, and syncs the final summary to the linked chat.

### 2.3 Bilingual UI & Prompt Language (`TR | EN`)
- Zero-dependency `polyoffice/web_ui/i18n.js` (`window.PO_I18N`) translates all screens, navigation, tooltips, help guide, status badges, and composer controls live with `localStorage` persistence (`po_lang`).
- Active language (`"tr"` or `"en"`) is sent on Direct Chat, Universal Agent, Agent Resume, and Observer requests so AI assistants respond naturally in the selected language.

### 2.4 Persistent Cross-Model Knowledge
- **Per-Project Chats & Shared Memory (`memory_store.py`):** Multiple independent chat threads per project (each with its own work mode, model choice, attached skills, and optional Team DAG draft) backed by SQLite, plus provider-independent Shared Project Memory.
- **App-Wide Second Brain (`second_brain.py`):** Local Obsidian-compatible Markdown vault organized in PARA folders (`00_Inbox`, `10_Projects`, `20_Areas`, `30_Resources`, `40_Archives`) indexed with SQLite FTS5 (BM25) + 1-hop `[[wikilink]]` graph. Survives all model and account switches.

---

## 3. Security Architecture & Invariants

1. **Loopback-Only Transport:** Server binds strictly to `127.0.0.1` on an ephemeral port. No LAN or WAN exposure.
2. **Session Authentication & CSRF Protection:** Per-launch cryptographic token exchanged for an `HttpOnly; SameSite=Strict` cookie (and stripped from `window.location` immediately). Strict `Origin` header validation and Content Security Policy (`CSP`) headers block cross-site access.
3. **Windows DPAPI Secret Vault (`vault_v2.py`):** API keys are encrypted at rest via `CryptProtectData` (current Windows user scope) inside `providers.dpapi`. Secrets never touch SQLite, audit logs, prompts, or HTTP responses.
4. **Credential Leak Prevention (`data_guard.py`):** Regex & entropy guards block accidental credential writes into memory, Second Brain notes, skills, and Agent file operations.
5. **PC Agent Containment (`pc_fs_tool.py`):**
   - External PC access requires explicit user-allowlisted roots (with optional `read_only` flag).
   - Hardcoded permanent blocks forbid drive roots, system directories (`Windows`, `Program Files`, `AppData`), SSH/cloud keys (`.ssh`, `.aws`, `.env`, `*.key`, `*.pem`, `*.dpapi`), browser profiles, and PolyOffice's own vault directory.
   - Symlink / junction escape detection (`_check_no_symlink_escape`) allows benign Windows 11 OneDrive cloud placeholder tags while rejecting real symlinks and mount-point junctions.
6. **Process Tree Guard (`providers/process_guard.py`):** Windows Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) guarantee cancelled CLI provider runs leave zero orphan child processes.
7. **Static Skill Security Lab (`skill_lab.py`):** Skills (`SKILL.md`) undergo static safety validation, size capping (`5.5 KB` / skill), and SHA-256 integrity checks before entering the approved pool.
