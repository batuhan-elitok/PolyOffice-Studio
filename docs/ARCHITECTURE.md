# PolyOffice Studio — Architecture & Security Specification (`v2.49.0`, evolved from `v2.45.0`)

## 1. High-Level Overview

PolyOffice Studio is a **local-first, zero-dependency Python 3.11+ desktop workstation** for Windows that unifies subscription AI CLIs (Antigravity `agy`, OpenAI Codex, Gemini CLI, Claude Code), local LLMs (Ollama / LM Studio), and budget-guarded APIs under a single secure loopback server (`127.0.0.1`), a native Windows desktop window (`Chromium --app` / optional Edge WebView2), and a native Win32 System Tray host.

```text
Desktop App Window (Chromium --app / WebView2, Win32 Aero Snap + WM_SETICON)
  └── web_ui/ (Zero-build Vanilla HTML + 3 Modular CSS + 29 Modular JS Files + TR/EN i18n)
        ↕ JSON REST + Server-Sent Events (/api/events)
  ├── polyoffice/http_handler.py          (HTTP/1.1, Cookie/Token/Origin CSRF/CSP, /api/files/raw sandbox, LAN & Tunnel Gates)
  ├── polyoffice/web_server.py            (Quiet ThreadingHTTPServer, StudioBackend: Projects, Accounts, Planning, DAG, Agent)
  │     ├── polyoffice/studio_brain_ops.py     (StudioBrainAndSkillsMixin: 2nd Brain vault/harvest/graph & Skills)
  │     ├── polyoffice/studio_git_ops.py       (Safe Git status, colorized diff, stage/commit, branch & worktree ops)
  │     ├── polyoffice/studio_observer_ops.py  (StudioObserverMixin: Multi-Advisor read-only snapshot & delta sync)
  │     ├── polyoffice/studio_realtime.py      (SSEHub, ToolApprovalBroker, Token Profiles, Deduplicated Live Quotas)
  │     ├── polyoffice/brain_embeddings.py     (Optional Local Ollama Embeddings + RRF Hybrid Semantic 2nd Brain Search)
  │     ├── polyoffice/browser_tool.py         (Pure-stdlib RFC 6455 CDP Headless Edge/Chrome Verifier + SSRF Guards)
  │     ├── polyoffice/media_tool.py           (Local FFmpeg/FFprobe Media Studio + UI Mini-Panel: probe, trim, -14 LUFS, 9:16 Reels)
  │     ├── polyoffice/voice_transcriber.py    (Offline MediaRecorder + Local whisper-cli/whisper Transcription Fallback)
  │     ├── polyoffice/updater.py              (Cached Opt-in GitHub Releases Update Checker)
  │     ├── polyoffice/connectors.py           (Official Webhooks & Messaging Bots: Telegram, WhatsApp Cloud, Instagram Graph, GitHub HMAC + Draft-First)
  │     ├── polyoffice/scheduler.py            (Persistent Background Scheduler + Event-Driven on_webhook/on_file_change Triggers)
  │     ├── polyoffice/image_gen_tool.py       (Optional Authorized Image API + XML/XSS-safe Local SVG Diagram Generator)
  │     ├── polyoffice/desktop_launcher.py     (Chromium --app / WebView2 bridge, DPI-aware WM_SETICON, Aero Snap)
  │     ├── polyoffice/windows_tray.py         (Native Win32 System Tray, Custom Dark Popup Menu, HKCU Startup, Idle Trim)
  │     ├── polyoffice/remote_access.py        (Opt-in LAN TLS 1.2+ & Isolated Cloudflare Quick Tunnel + 6-Digit PIN)
  │     ├── polyoffice/agent_runtime.py        (Universal ReAct Agent: ws_*, browser_verify + multimodal PNG loop, ask_question, git_worktree, generate_image, native JSON tool schemas)
  │     ├── polyoffice/auto_planner.py + orchestrator.py  (Multi-Agent DAG, Wave-Parallel Execution, Cross-Model QA)
  │     ├── polyoffice/second_brain.py + brain_mcp_server.py (Obsidian PARA Vault + SQLite FTS5 + Shared MCP for Anti/Codex)
  │     ├── polyoffice/memory_store.py + analytics_engine.py (SQLite Chats, Nested Folders, Cost/Token/Time Analytics)
  │     └── polyoffice/providers/* + vault_v2.py           (Warm agy & Codex App-Server Pools, Native Tool-Calling API Adapters, Windows DPAPI)
```

---

## 2. Core Engines & Performance Architecture

### 2.1 Warm Persistent CLI Pools (Zero Cold-Start Overhead & Zero CMD Flash)
- **Antigravity CLI (`providers/antigravity_cli.py`):** `AntigravityStreamSession` holds a single console-free `agy --input-format stream-json --output-format stream-json` worker inside `ProcessTreeGuard` across multi-step Agent runs, while `WarmAntigravitySessionPool` (bounded LRU, idle-reaped) accelerates Direct Chat and Advisor turns (`~2.3×` faster).
- **Codex CLI (`providers/codex_cli.py`, `codex_probe.py`):** `CodexAppServerSession` reuses a persistent `codex app-server --listen stdio://` JSON-RPC process (`~1.08s` Turn 2, `~85%` prompt cache). All Codex probe/session launches pass `-c mcp_servers={} -c features.plugins=false -c features.apps=false -c notify=[]` alongside `CREATE_NO_WINDOW + SW_HIDE` so external user MCP servers never flash console windows.
- **Deduplicated Live Quota Engine (`studio_realtime.py`):** `run_live_quota_refresh()` deduplicates CLI profiles sharing `(kind, profile_dir)` and runs lightweight quota-only probes (`agy usage`, `codex account/rateLimits/read`), avoiding redundant spawns for providers without quota APIs.

### 2.2 Universal Agent & Token-Saving Tooling (`agent_runtime.py`, `safe_cmd_tool.py`)
- **Workspace & Code Intelligence:** `ws_list`, `ws_read`, `ws_outline` (AST/regex skeleton reader for Python/JS/TS/Verilog/C#/C/C++), `ws_search`, `ws_write`, `ws_edit`, `ws_mkdir`, `ws_delete`, read-only `git_status`/`git_log`, isolated `git_worktree` (`.polyoffice_worktrees/`), `web_fetch`, `cmd_run` (direct Windows `python`/`node`/`git` fast execution + smart test-output compactor), `browser_verify` (headless CDP verification with automatic multimodal PNG feedback into the next ReAct turn), `ask_question` (checkpoint pause + clickable choice cards), and `generate_image` (authorized image API or XML-safe local SVG).
- **Native API Tool-Calling & Inline Previews:** API adapters (`OpenAICompatApiAdapter`, `OpenAIApiAdapter`, `GeminiApiAdapter`) support native JSON `tools`/`functionDeclarations` and map returned `tool_calls`/`functionCall` directly into the unified Agent runtime; generated PNG/SVG assets and browser screenshots preview inline via workspace-jailed `/api/files/raw` (`nosniff` + SVG sandbox CSP).
- **Built-in Scheduled Automations & Onboarding (`scheduler.py`, `automations_view.js`, `onboarding_wizard.js`):** Persistent JSON-backed scheduler (`interval_min` 5–10080m, `daily_hhmm`, `weekly`, disabled by default, desktop-only/LAN-blocked) with 1-click presets (e.g. 5-minute GitHub notification check) plus a skippable 3-step first-run onboarding wizard.
- **Cooperative Lifecycle & 1-Click Undo:** Policy-aware read deduplication cache, mixed-batch parallel read-only tool execution, `synthesize_on_max_steps`, durable Pause/Checkpoint/Resume/Close, and automatic pre-edit backups (`pc_fs_tool.py`) for 1-click Undo across both workspace and allowlisted PC folders.
- **Small-Talk Fast Path:** Exact tag-matched 2nd Brain small-talk rules (e.g. `naber`) bypass heavy tool catalogs while honoring user-configured short reply rules.

### 2.3 Multi-Advisor (Danışman) & Delta Snapshots (`studio_observer_ops.py`)
- Supports multiple independent read-only Advisor tabs across different models, zone-aware drag-and-drop / paste attachments, and live visibility into active Agent/Team steps.
- Section-level SHA-256 delta snapshots avoid resending unchanged project context on follow-up turns, reducing input token usage substantially.

### 2.4 Native Windows Desktop & System Tray (`windows_tray.py`, `desktop_launcher.py`)
- **Zero-Dependency Win32 Tray:** Blocking `GetMessageW` loop (`0.00%` idle CPU), transparent multi-size ICO (`16–256px`), DPI-aware `WM_SETICON`, custom dark-glass Win32 right-click popup menu (Windows 11 `DWMWCP_ROUND` + custom toggle switches + live active-job status), `HKCU\...\Run` user-level Windows startup (`--tray` idle `~1.7 MB` Working Set), and single-instance loopback wake (`/api/desktop/show`).
- **Background-Safe Window Close (`[X]`):** Closing the UI window releases browser/GPU RAM while **never** interrupting running Chat, Agent, Team, Plan, or Advisor jobs (`close_warm_sessions(only_idle=True)`); idle working-set trim defers automatically until active work reaches `0`.

### 2.5 Shared Live Second Brain (`second_brain.py`, `brain_mcp_server.py`)
- Local Obsidian-compatible PARA Markdown vault (`%LOCALAPPDATA%\PolyOfficeDemo\second_brain`) indexed with SQLite FTS5 (BM25) + 1-hop `[[wikilink]]` graph, strict UTF-8 context budgets, Turkish intent parsing (`should_bypass_brain`, `should_skip_brain_save`), and unified model-visibility policy (`BrainPolicy`) across Chat, Agent, Team, Manager AI, Advisor, and Compare.
- Shared live via `polyoffice.brain_mcp_server` MCP tools (`brain_roadmap`, `brain_search`, `brain_read`, `brain_capture`, `brain_save`) across PolyOffice Studio, Antigravity, and Codex.

---

## 3. Security Architecture & Invariants

1. **Loopback-Only Primary Binding:** Main desktop listener binds strictly to `127.0.0.1` (`18765` or ephemeral port).
2. **Session Auth, CSRF & CSP:** Single-use launch code exchanged for `HttpOnly; SameSite=Strict` cookie; strict `Host`, `Origin`, `Sec-Fetch-Site`, and Content-Security-Policy (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`) enforcement on every route.
3. **Isolated Remote Access (`remote_access.py`):**
   - Optional Wi-Fi LAN defaults to HTTPS TLS 1.2+ (never silent HTTP downgrade) with revocable per-device sessions and route allowlists.
   - Optional "Ev Dışı" Cloudflare Quick Tunnel binds to a **separate loopback port** with mandatory 6-digit PIN (constant-time compare, 5-attempt lockout), dynamic tunnel Origin allowlisting, and hard blocks on `full_access`, `cmd_run`, desktop/tray mutations, and DPAPI vault endpoints.
4. **Windows DPAPI Secret Vault (`vault_v2.py`):** API keys encrypted at rest via `CryptProtectData` (current user scope) inside `providers.dpapi`; never exposed to SQLite, logs, prompts, or HTTP responses.
5. **Credential Leak Prevention (`data_guard.py`):** Regex & entropy guards block accidental credential writes into memory, Second Brain notes, skills, and file edits.
6. **PC Agent Containment (`pc_fs_tool.py`, `safe_cmd_tool.py`):** Explicit user-allowlisted roots, hardcoded system/secret blocks (`.ssh`, `.aws`, `.env`, `*.key`, `*.pem`, `*.dpapi`, browser profiles, PolyOffice vault), symlink/junction escape rejection, and Windows Job Objects (`ProcessTreeGuard`) guaranteeing zero orphan subprocesses.
7. **Self-Dev Trust Boundary (`selfdev.py`):** `TRUST_ROOT` inventories all execution/auth/integrity modules; legacy Tkinter compatibility modules (`desktop.py`, `*_panel.py`, `maintenance_ui.py`, `tabs.py`, `ui_widgets.py`, `appearance.py`) remain retained solely for backwards test compatibility and are not loaded by the web studio entrypoint (`polyoffice/__main__.py` → `web_server.main`).
