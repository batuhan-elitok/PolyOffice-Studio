"""Multi-provider (Codex/Gemini/Claude CLI, Ollama, Official APIs) & Parallel DAG UI panel."""
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .appearance import ComposerSurface, SendButton
from .budget_guard import (
    AccountProfile,
    BillingMode,
    BudgetGuard,
    EFFORT_LEVELS,
    ExecutionConsent,
    ProviderKind,
    default_billing_mode,
)
from .dispatch_context import digest
from .orchestrator import AgentBinding, MultiAgentOrchestrator
from .providers.base import ModelSpec, TurnEvent
from .providers.registry import ProviderRegistry
from .vault_v2 import ProviderVault

KIND_LABELS = {
    ProviderKind.CODEX_CLI: "Codex CLI (ChatGPT Abonelik)",
    ProviderKind.GEMINI_CLI: "Gemini CLI (Google Abonelik)",
    ProviderKind.CLAUDE_CLI: "Claude Code CLI (Abonelik)",
    ProviderKind.OLLAMA_LOCAL: "Ollama (Yerel Loopback)",
    ProviderKind.GEMINI_API: "Gemini API (AI Studio)",
    ProviderKind.ANTHROPIC_API: "Anthropic Claude API",
    ProviderKind.OPENAI_API: "OpenAI GPT API",
    ProviderKind.MOCK: "Yerel Simülasyon (Mock)",
}

BILLING_LABELS = {
    BillingMode.SUBSCRIPTION_CLI: "Abonelik / CLI",
    BillingMode.LOCAL_ZERO_COST: "Yerel (Ücretsiz)",
    BillingMode.FREE_TIER: "Ücretsiz Katman",
    BillingMode.API_BUDGETED: "API (Bütçeli)",
    BillingMode.MOCK: "Simülasyon",
}


class _TestVaultCipher:
    """In-memory XOR test cipher used ONLY when isolated test mode runs without Windows DPAPI."""

    def seal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in raw)

    def unseal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in raw)


class MultiModelPanel:
    """Workbench tab managing multi-provider accounts and parallel mixed-model DAG jobs."""

    def __init__(self, app, page, *, enabled: bool = False):
        self.app = app
        self.page = page
        self.enabled = enabled
        self.project: str | None = None
        self.closed = False
        self.thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self.model_cache: dict[str, list[ModelSpec]] = {}
        self.detected_cache: dict[ProviderKind, dict] = {}
        self.agent_map: dict[str, dict] = {}
        self.job_map: dict[str, str] = {}
        self._stream_buffers: dict[str, list[str]] = {}
        self._last_agent_sig = None

        db_dir = Path(app.office.db.execute("PRAGMA database_list").fetchone()[2]).parent
        cipher = None if (enabled and os.name == "nt") else _TestVaultCipher()
        vault_dir = (Path(os.environ["LOCALAPPDATA"]) / "PolyOffice") if (enabled and os.name == "nt") else (db_dir / "vault_test")
        self.vault = ProviderVault(vault_dir, cipher=cipher)
        self.budget = BudgetGuard(db_dir / "multimodel-budget.sqlite")
        self.registry = ProviderRegistry(self.vault, self.budget)
        self.orchestrator = MultiAgentOrchestrator(db_dir / "multimodel-office.sqlite", self.registry)
        self.orchestrator.recover()

        app.office.db.execute(
            """CREATE TABLE IF NOT EXISTS ui_multimodel_binding(
                agent TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                model TEXT NOT NULL,
                effort TEXT NOT NULL
            )"""
        )

        self.status_var = tk.StringVar(
            value="Çoklu AI Ofis hazır · Öncelik: Codex / Gemini / Claude CLI + Ollama + API"
            if enabled
            else "İzole test modu · Mock ile paralel DAG denenebilir, canlı CLI/API kapalı"
        )
        header = ttk.Frame(page)
        header.pack(fill="x", pady=(0, 4))
        ttk.Label(header, text="Çoklu AI Ofis (Gemini · Claude · GPT · Yerel)", style="Heading.TLabel").pack(side="left")
        ttk.Label(header, text="DAG · PARALEL", style="Muted.TLabel").pack(side="right")
        ttk.Label(page, textvariable=self.status_var, wraplength=640).pack(anchor="w", pady=(0, 4))

        self.notebook = ttk.Notebook(page)
        self.notebook.pack(fill="both", expand=True)
        self.office_tab = ttk.Frame(self.notebook, padding=6)
        self.providers_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.office_tab, text="Paralel Ofis (DAG)")
        self.notebook.add(self.providers_tab, text="Sağlayıcılar & Hesaplar")

        self._build_providers_tab()
        self._build_office_tab()
        self.refresh_accounts()
        self.timer = app.root.after(250, self.poll)

    # ---- Tab 1: Providers & Accounts ----
    def _build_providers_tab(self):
        p = self.providers_tab
        bar = ttk.Frame(p)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="Yerel CLI & Ollama Tara", command=lambda: self._guard(self.scan_local)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Bulunanları Ekle", command=lambda: self._guard(self.add_detected)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="+ Hesap Ekle (CLI / API)", style="Accent.TButton", command=lambda: self._guard(self.open_add_account)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Sağlık & Model Tara", command=lambda: self._guard(self.check_selected_account)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Sil", command=lambda: self._guard(self.delete_selected_account)).pack(side="right")

        box = ttk.Frame(p)
        box.pack(fill="x", pady=(0, 6))
        self.acc_tree = ttk.Treeview(
            box,
            columns=("label", "kind", "billing", "concurrency", "limits"),
            show="headings",
            height=6,
            selectmode="browse",
        )
        for col, title, width in (
            ("label", "Hesap Etiketi", 180),
            ("kind", "Sağlayıcı", 170),
            ("billing", "Mod", 105),
            ("concurrency", "Paralel", 55),
            ("limits", "Günlük Limit", 120),
        ):
            self.acc_tree.heading(col, text=title)
            self.acc_tree.column(col, width=width, minwidth=50)
        self.acc_tree.pack(side="left", fill="x", expand=True)
        sb = ttk.Scrollbar(box, command=self.acc_tree.yview)
        sb.pack(side="right", fill="y")
        self.acc_tree.configure(yscrollcommand=sb.set)

        ttk.Label(p, text="Tanılama & Model Kataloğu", style="Muted.TLabel").pack(anchor="w")
        self.provider_log = self.app.text(p, 8, read=True, bg="#1b1c1f", mono=True)
        self.app.set_text(
            self.provider_log,
            "1. 'Yerel CLI & Ollama Tara' ile kurulu Codex, Gemini, Claude CLI ve Ollama'yı algılayın.\n"
            "2. 'Bulunanları Ekle' veya '+ Hesap Ekle' ile hesap tanımlayın (API anahtarları Windows DPAPI ile şifrelenir).\n"
            "3. 'Paralel Ofis (DAG)' sekmesinde her çalışana farklı sağlayıcı ve model atayabilirsiniz.",
        )

    # ---- Tab 2: Mixed-Model Parallel DAG Office ----
    def _build_office_tab(self):
        p = self.office_tab
        top = ttk.Frame(p)
        top.pack(fill="x", pady=(0, 4))
        self.emp_tree = ttk.Treeview(
            top,
            columns=("name", "role", "account", "model"),
            show="headings",
            height=4,
            selectmode="extended",
        )
        for col, title, width in (
            ("name", "Çalışan", 110),
            ("role", "Rol", 90),
            ("account", "Sağlayıcı Hesabı", 175),
            ("model", "Model / Efor", 160),
        ):
            self.emp_tree.heading(col, text=title)
            self.emp_tree.column(col, width=width, minwidth=55)
        self.emp_tree.pack(side="left", fill="x", expand=True)
        sb = ttk.Scrollbar(top, command=self.emp_tree.yview)
        sb.pack(side="right", fill="y")
        self.emp_tree.configure(yscrollcommand=sb.set)
        self.emp_tree.bind("<Double-1>", lambda e: self._guard(self.configure_binding))

        ctrl = ttk.Frame(p)
        ctrl.pack(fill="x", pady=3)
        ttk.Button(ctrl, text="Sağlayıcı / Model Ata", command=lambda: self._guard(self.configure_binding)).pack(side="left")
        self.mode_var = tk.StringVar(value="Paralel DAG Ekip")
        ttk.Combobox(
            ctrl,
            textvariable=self.mode_var,
            values=("Paralel DAG Ekip", "Tek Çalışan"),
            state="readonly",
            width=18,
        ).pack(side="left", padx=6)
        ttk.Label(ctrl, text="QA Revizyon:", style="Muted.TLabel").pack(side="left")
        self.rev_var = tk.StringVar(value="2")
        ttk.Combobox(ctrl, textvariable=self.rev_var, values=("0", "1", "2", "3", "4", "5"), state="readonly", width=3).pack(side="left", padx=4)
        ttk.Label(ctrl, text="Ctrl: ekip seç", style="Muted.TLabel").pack(side="right")

        jobbar = ttk.Frame(p)
        jobbar.pack(fill="x", pady=2)
        self.job_var = tk.StringVar()
        self.job_box = ttk.Combobox(jobbar, textvariable=self.job_var, state="readonly", width=28)
        self.job_box.pack(side="left", fill="x", expand=True)
        self.job_box.bind("<<ComboboxSelected>>", lambda e: self.render_selected_job())
        ttk.Button(jobbar, text="Kotayı Devam Ettir", command=lambda: self._guard(self.resume_job)).pack(side="left", padx=4)
        ttk.Button(jobbar, text="Durdur", command=self.cancel_event.set).pack(side="left")

        # DAG node status table
        dagbox = ttk.Frame(p)
        dagbox.pack(fill="x", pady=(3, 4))
        self.node_tree = ttk.Treeview(
            dagbox,
            columns=("node", "round", "agent", "model", "state", "verdict", "tokens"),
            show="headings",
            height=4,
            selectmode="browse",
        )
        for col, title, width in (
            ("node", "Düğüm", 85),
            ("round", "Tur", 38),
            ("agent", "Çalışan", 105),
            ("model", "Model", 125),
            ("state", "Durum", 85),
            ("verdict", "QA", 65),
            ("tokens", "Token", 65),
        ):
            self.node_tree.heading(col, text=title)
            self.node_tree.column(col, width=width, minwidth=36)
        self.node_tree.pack(side="left", fill="x", expand=True)
        nsb = ttk.Scrollbar(dagbox, command=self.node_tree.yview)
        nsb.pack(side="right", fill="y")
        self.node_tree.configure(yscrollcommand=nsb.set)

        bottom = ComposerSurface(p, outer="#222326", inner="#2e3034", border="#37393e", px=self.app.px)
        bottom.pack(side="bottom", fill="x", pady=(4, 0))
        inner = bottom.content
        self.goal_text = self.app.text(inner, 2, expand=False)
        self.goal_text.bind("<Control-Return>", lambda e: (self._guard(self.submit_job), "break")[1])
        send_row = tk.Frame(inner, bg="#2e3034")
        send_row.pack(fill="x")
        self.send_btn = SendButton(send_row, lambda: self._guard(self.submit_job), px=self.app.px)
        self.send_btn.pack(side="right")
        self.app.bind_send_state(self.goal_text, self.send_btn)

        self.stream_log = self.app.text(p, 6, read=True, bg="#191a1c")

    # ---- Helpers ----
    def _guard(self, fn):
        try:
            fn()
        except Exception as exc:
            messagebox.showwarning("Çoklu AI Ofis", str(exc), parent=self.app.root)

    def _all_accounts(self) -> list[AccountProfile]:
        mock_acc = AccountProfile(
            id="mock-local",
            label="Yerel Simülasyon (Mock)",
            kind=ProviderKind.MOCK,
            billing_mode=BillingMode.MOCK,
            default_model="mock-coder",
        )
        return [mock_acc, *self.vault.list_accounts()]

    def refresh_accounts(self):
        selected = self.acc_tree.selection()
        self.acc_tree.delete(*self.acc_tree.get_children())
        for acc in self._all_accounts():
            lim = f"{acc.max_daily_calls} çağrı" + (f" / ${acc.max_daily_usd:.2f}" if acc.is_paid_api else "")
            self.acc_tree.insert(
                "",
                "end",
                iid=acc.id,
                values=(
                    acc.label,
                    KIND_LABELS.get(acc.kind, acc.kind.value),
                    BILLING_LABELS.get(acc.billing_mode, acc.billing_mode.value),
                    str(acc.max_concurrency),
                    lim,
                ),
            )
        if selected and self.acc_tree.exists(selected[0]):
            self.acc_tree.selection_set(selected[0])

    def refresh(self, project: str):
        changed = self.project != project
        self.project = project
        rows = self.app.office.agents(project)
        self.agent_map = {a["id"]: a for a in rows}
        accounts = {a.id: a for a in self._all_accounts()}
        bindings = {
            r[0]: (r[1], r[2], r[3])
            for r in self.app.office.db.execute("SELECT agent, account_id, model, effort FROM ui_multimodel_binding")
        }
        sig = (project, tuple((a["id"], a["name"], a["role"], bindings.get(a["id"])) for a in rows), tuple(accounts))
        if sig != self._last_agent_sig:
            sel = self.emp_tree.selection() if not changed else ()
            self.emp_tree.delete(*self.emp_tree.get_children())
            for a in rows:
                acc_id, model, effort = bindings.get(a["id"], ("mock-local", "mock-coder", "default"))
                acc = accounts.get(acc_id)
                acc_label = acc.label if acc else "(eksik hesap)"
                self.emp_tree.insert(
                    "",
                    "end",
                    iid=a["id"],
                    values=(a["name"], a["role"], acc_label, f"{model} / {effort}"),
                )
            keep = [x for x in sel if x in self.agent_map]
            if keep:
                self.emp_tree.selection_set(keep)
            self._last_agent_sig = sig
        if changed:
            self.refresh_jobs()

    # ---- Provider Actions ----
    def scan_local(self):
        self.status_var.set("Yerel CLI'lar (Codex, Gemini, Claude) ve Ollama taranıyor…")

        def worker():
            found = self.registry.detect_local()
            self.events.put(("scan_done", found))

        threading.Thread(target=worker, daemon=True).start()

    def add_detected(self):
        if not self.detected_cache:
            self.detected_cache = self.registry.detect_local()
        to_add = {}
        for kind, info in self.detected_cache.items():
            if info.get("installed"):
                to_add[kind] = info.get("display_path", "")
        added = self.vault.ensure_detected_accounts(to_add)
        self.refresh_accounts()
        if self.project:
            self._last_agent_sig = None
            self.refresh(self.project)
        self.status_var.set(f"{len(added)} yeni yerel sağlayıcı hesabı eklendi." if added else "Yeni eklenecek kurulu CLI bulunamadı.")

    def open_add_account(self):
        dialog, card = self.app.dialog_shell("Yeni Sağlayıcı Hesabı Ekle")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        kind_choices = [k for k in ProviderKind if k is not ProviderKind.MOCK]
        kind_names = [KIND_LABELS[k] for k in kind_choices]
        kind_var = tk.StringVar(value=kind_names[0])
        label_var = tk.StringVar(value="")
        secret_var = tk.StringVar(value="")
        path_var = tk.StringVar(value="")
        model_var = tk.StringVar(value="")
        conc_var = tk.StringVar(value="2")
        calls_var = tk.StringVar(value="200")
        usd_var = tk.StringVar(value="0.0")
        billing_var = tk.StringVar(value=BillingMode.SUBSCRIPTION_CLI.value)

        def row(title, widget):
            f = ttk.Frame(body)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=title, width=22).pack(side="left")
            widget.pack(side="left", fill="x", expand=True)

        kind_box = ttk.Combobox(body, textvariable=kind_var, values=kind_names, state="readonly")
        row("Sağlayıcı türü", kind_box)
        row("Hesap etiketi", ttk.Entry(body, textvariable=label_var))
        billing_box = ttk.Combobox(body, textvariable=billing_var, values=[b.value for b in BillingMode if b is not BillingMode.MOCK], state="readonly")
        row("Faturalama modu", billing_box)
        secret_entry = ttk.Entry(body, textvariable=secret_var, show="*")
        row("API anahtarı (yalnız API)", secret_entry)
        row("CLI yolu / Ollama URL", ttk.Entry(body, textvariable=path_var))
        row("Varsayılan model", ttk.Entry(body, textvariable=model_var))
        row("Eşzamanlılık (1–8)", ttk.Entry(body, textvariable=conc_var))
        row("Günlük çağrı tavanı", ttk.Entry(body, textvariable=calls_var))
        row("Günlük USD tavanı", ttk.Entry(body, textvariable=usd_var))

        def on_kind_change(_=None):
            k = kind_choices[kind_names.index(kind_var.get())]
            bm = default_billing_mode(k)
            billing_var.set(bm.value)
            if not label_var.get().strip():
                label_var.set(KIND_LABELS[k])
            if bm is BillingMode.API_BUDGETED and float(usd_var.get() or 0) == 0:
                usd_var.set("5.0")
            elif bm is not BillingMode.API_BUDGETED:
                usd_var.set("0.0")

        kind_box.bind("<<ComboboxSelected>>", on_kind_change)
        on_kind_change()

        def save():
            try:
                k = kind_choices[kind_names.index(kind_var.get())]
                is_api = k in (ProviderKind.OPENAI_API, ProviderKind.GEMINI_API, ProviderKind.ANTHROPIC_API)
                self.vault.add_account(
                    label=label_var.get().strip(),
                    kind=k,
                    billing_mode=BillingMode(billing_var.get()),
                    secret=secret_var.get().strip() if is_api else None,
                    cli_path=path_var.get().strip() if k in (ProviderKind.CODEX_CLI, ProviderKind.GEMINI_CLI, ProviderKind.CLAUDE_CLI) else "",
                    base_url=path_var.get().strip() if k is ProviderKind.OLLAMA_LOCAL else "",
                    default_model=model_var.get().strip(),
                    max_concurrency=int(conc_var.get()),
                    max_daily_calls=int(calls_var.get()),
                    max_daily_usd=float(usd_var.get()),
                )
                self.refresh_accounts()
                if self.project:
                    self._last_agent_sig = None
                    self.refresh(self.project)
                dialog.destroy()
            except Exception as exc:
                messagebox.showwarning("Hesap Ekle", str(exc), parent=dialog)

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(footer, text="Vazgeç", command=dialog.destroy).pack(side="left")
        ttk.Button(footer, text="Kaydet", style="Accent.TButton", command=save).pack(side="right")
        self.app.show_dialog(dialog, kind_box)

    def check_selected_account(self):
        sel = self.acc_tree.selection()
        if not sel:
            raise ValueError("Önce bir hesap seçin.")
        acc_id = sel[0]
        if not self.enabled and acc_id != "mock-local":
            raise ValueError("İzole test modunda dış sağlayıcı taraması kapalı.")
        self.status_var.set("Sağlayıcı sağlık ve model kataloğu sorgulanıyor…")

        def worker():
            try:
                health = self.registry.health_check(acc_id)
                models = self.registry.list_models(acc_id) if health.ok else []
                self.events.put(("health_done", (acc_id, health, models)))
            except Exception as exc:
                self.events.put(("health_err", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def delete_selected_account(self):
        sel = self.acc_tree.selection()
        if not sel or sel[0] == "mock-local":
            raise ValueError("Silmek için kullanıcı tarafından eklenmiş bir hesap seçin.")
        if messagebox.askyesno("Hesabı Sil", "Seçili sağlayıcı hesabı kasadan silinsin mi?", parent=self.app.root):
            self.vault.delete_account(sel[0])
            self.refresh_accounts()
            if self.project:
                self._last_agent_sig = None
                self.refresh(self.project)

    # ---- Office Binding & DAG Execution ----
    def configure_binding(self):
        ids = self.emp_tree.selection()
        if len(ids) != 1:
            raise ValueError("Model atamak için bir çalışan seçin.")
        agent = self.app.office.agent(self.project, ids[0])
        if agent["locked"]:
            raise ValueError("Çalışan kilitli; önce Ofis ekranından kilidi kaldırın.")

        accounts = self._all_accounts()
        acc_labels = [f"{a.label} [{a.kind.value}]" for a in accounts]
        cur = self.app.office.db.execute(
            "SELECT account_id, model, effort FROM ui_multimodel_binding WHERE agent=?", (agent["id"],)
        ).fetchone()
        cur_acc = cur[0] if cur else "mock-local"
        cur_model = cur[1] if cur else "mock-coder"
        cur_effort = cur[2] if cur else "default"

        dialog, card = self.app.dialog_shell(f"{agent['name']} · Sağlayıcı ve Model")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        idx = next((i for i, a in enumerate(accounts) if a.id == cur_acc), 0)
        acc_var = tk.StringVar(value=acc_labels[idx])
        model_var = tk.StringVar(value=cur_model)
        effort_var = tk.StringVar(value=cur_effort)

        ttk.Label(body, text="Sağlayıcı Hesabı").pack(anchor="w")
        acc_box = ttk.Combobox(body, textvariable=acc_var, values=acc_labels, state="readonly", width=44)
        acc_box.pack(fill="x", pady=(2, 8))
        ttk.Label(body, text="Model").pack(anchor="w")
        model_box = ttk.Combobox(body, textvariable=model_var, values=(), width=44)
        model_box.pack(fill="x", pady=(2, 8))
        ttk.Label(body, text="Düşünme / Efor").pack(anchor="w")
        effort_box = ttk.Combobox(body, textvariable=effort_var, values=EFFORT_LEVELS, state="readonly", width=44)
        effort_box.pack(fill="x", pady=(2, 8))

        def populate_models(_=None):
            a = accounts[acc_labels.index(acc_var.get())]
            specs = self.model_cache.get(a.id)
            if specs is None and a.kind in (ProviderKind.MOCK, ProviderKind.GEMINI_CLI, ProviderKind.CLAUDE_CLI, ProviderKind.CODEX_CLI):
                try:
                    specs = self.registry.list_models(a.id) if a.kind is not ProviderKind.CODEX_CLI else []
                except Exception:
                    specs = []
            mids = [m.id for m in (specs or [])]
            if a.default_model and a.default_model not in mids:
                mids.insert(0, a.default_model)
            if not mids:
                mids = ["default"]
            model_box.configure(values=mids)
            if model_var.get() not in mids:
                model_var.set(mids[0])

        acc_box.bind("<<ComboboxSelected>>", populate_models)
        populate_models()

        def save():
            a = accounts[acc_labels.index(acc_var.get())]
            m = model_var.get().strip() or "default"
            ef = effort_var.get().strip() or "default"
            with self.app.office.office.transaction():
                self.app.office.db.execute(
                    "INSERT OR REPLACE INTO ui_multimodel_binding(agent, account_id, model, effort) VALUES(?,?,?,?)",
                    (agent["id"], a.id, m, ef),
                )
            self._last_agent_sig = None
            self.refresh(self.project)
            dialog.destroy()

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Vazgeç", command=dialog.destroy).pack(side="left")
        ttk.Button(footer, text="Ata", style="Accent.TButton", command=save).pack(side="right")
        self.app.show_dialog(dialog, acc_box)

    def _selected_team(self) -> list[AgentBinding]:
        sel = list(self.emp_tree.selection())
        if not sel:
            raise ValueError("Önce çalışan(lar) seçin.")
        if self.mode_var.get() == "Tek Çalışan" and len(sel) != 1:
            raise ValueError("Tek çalışan modunda bir çalışan seçin.")
        if self.mode_var.get() == "Paralel DAG Ekip":
            sel.sort(key=lambda aid: self.agent_map[aid]["role"] != "Manager")
            if len(sel) < 2 or self.agent_map[sel[0]]["role"] != "Manager":
                raise ValueError("Paralel DAG ekip için bir Yönetici ve en az bir uzman seçin.")

        bindings = {
            r[0]: (r[1], r[2], r[3])
            for r in self.app.office.db.execute("SELECT agent, account_id, model, effort FROM ui_multimodel_binding")
        }
        team: list[AgentBinding] = []
        for aid in sel:
            a = self.agent_map[aid]
            acc_id, model, effort = bindings.get(aid, ("mock-local", "mock-coder", "default"))
            skills = []
            for sk in self.app.office.assigned(aid):
                full = self.app.office.db.execute(
                    "SELECT s.* FROM demo_skill s WHERE s.id=? AND s.state='approved'", (sk["id"],)
                ).fetchone()
                if full and digest(full["content"]) == sk["digest"]:
                    skills.append({"name": sk["name"], "digest": sk["digest"], "content": full["content"]})
            team.append(
                AgentBinding(
                    id=a["id"],
                    name=a["name"],
                    role=a["role"],
                    department=a["department"],
                    account_id=acc_id,
                    model=model,
                    effort=effort,
                    skills=tuple(skills),
                )
            )
        return team

    def _confirm_consent(self, team: list[AgentBinding]) -> ExecutionConsent | None:
        accounts = {a.id: a for a in self._all_accounts()}
        used = []
        paid_accounts = []
        non_mock = False
        for member in team:
            acc = accounts.get(member.account_id)
            if not acc:
                raise ValueError(f"{member.name} için bağlı hesap bulunamadı.")
            if acc.kind is not ProviderKind.MOCK:
                non_mock = True
                if not self.enabled:
                    raise ValueError("İzole test modunda canlı sağlayıcı gönderimi kapalı (yalnız Mock çalışır).")
            if acc.is_paid_api:
                paid_accounts.append(acc)
            used.append(f"• {member.name} ({member.role}) → {acc.label} / {member.model} [{BILLING_LABELS[acc.billing_mode]}]")

        if non_mock:
            paid_warn = (
                "\n\nDİKKAT: Seçili ekipte ÜCRETLİ API hesabı var ("
                + ", ".join(f"{a.label} maks ${a.max_daily_usd:.2f}/gün" for a in paid_accounts)
                + ")."
                if paid_accounts
                else "\n\nÜcretli API hesabı yok (abonelik CLI / ücretsiz / yerel)."
            )
            ok = messagebox.askyesno(
                "Çoklu AI Ofis · Çalıştırma Onayı",
                "Aşağıdaki karma ekip paralel DAG motorunda çalıştırılacak:\n\n"
                + "\n".join(used)
                + paid_warn
                + "\n\nOnaylıyor musunuz?",
                parent=self.app.root,
            )
            if not ok:
                return None

        return ExecutionConsent(
            allowed_accounts=frozenset(m.account_id for m in team),
            allow_paid_api=bool(paid_accounts),
            allow_native_cli_tools=False,
            max_calls=36,
            expires_at=time.time() + 1800,
            confirmed_by_user=True,
        )

    def submit_job(self):
        if self.thread and self.thread.is_alive():
            raise ValueError("Zaten çalışan bir çoklu-ajan görevi var.")
        goal = self.goal_text.get("1.0", "end-1c").strip()
        if not goal:
            raise ValueError("Önce görev hedefini yazın.")
        team = self._selected_team()
        consent = self._confirm_consent(team)
        if consent is None:
            return
        job_id = self.orchestrator.create_job(
            self.project,
            goal,
            team,
            autonomy=int(self.app.auto.get()),
            max_revisions=int(self.rev_var.get()),
        )
        self.goal_text.delete("1.0", "end")
        self._stream_buffers[job_id] = []
        self.refresh_jobs(select_id=job_id)
        self._launch_job(job_id, consent)

    def resume_job(self):
        if self.thread and self.thread.is_alive():
            raise ValueError("Zaten çalışan bir görev var.")
        job_id = self.job_map.get(self.job_var.get())
        if not job_id:
            raise ValueError("Önce bir görev seçin.")
        job = self.orchestrator.get_job(job_id)
        team = [AgentBinding.from_dict(a) for a in json.loads(job["agents"])]
        consent = self._confirm_consent(team)
        if consent is None:
            return
        self.orchestrator.resume_quota_paused(job_id)
        self._launch_job(job_id, consent)

    def _launch_job(self, job_id: str, consent: ExecutionConsent):
        self.cancel_event.clear()
        self.status_var.set(f"Paralel DAG görevi çalışıyor ({job_id[:8]})…")

        def on_stream(jid: str, nid: str, agent_name: str, ev: TurnEvent):
            self.events.put(("stream", (jid, nid, agent_name, ev)))

        def worker():
            try:
                state = self.orchestrator.run(job_id, consent, cancel_event=self.cancel_event, on_stream=on_stream)
                self.events.put(("job_done", (job_id, state)))
            except Exception as exc:
                self.events.put(("job_err", (job_id, str(exc))))

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def refresh_jobs(self, select_id: str | None = None):
        if not self.project:
            return
        jobs = self.orchestrator.list_jobs(self.project)
        old = select_id or self.job_map.get(self.job_var.get())
        self.job_map = {f"{j['id'][:8]} · {j['state']} · {j['goal'][:42]}": j["id"] for j in jobs}
        self.job_box.configure(values=list(self.job_map))
        chosen = next((k for k, v in self.job_map.items() if v == old), next(iter(self.job_map), ""))
        self.job_var.set(chosen)
        self.render_selected_job()

    def render_selected_job(self):
        job_id = self.job_map.get(self.job_var.get())
        self.node_tree.delete(*self.node_tree.get_children())
        if not job_id:
            self.app.set_text(
                self.stream_log,
                "Henüz çoklu-ajan görevi yok. Çalışanlara farklı sağlayıcı/model atayıp hedef girin.",
            )
            return
        job = self.orchestrator.get_job(job_id)
        agents = {a["id"]: a for a in json.loads(job["agents"])}
        nodes = self.orchestrator.nodes(job_id)
        lines = [f"Görev [{job['state']}] · Tur {job['round']}/{job['max_revisions']}", f"Hedef: {job['goal']}"]
        if job["detail"]:
            lines.append(job["detail"])
        for n in nodes:
            aname = agents.get(n["agent_id"], {}).get("name", n["agent_id"])
            usage = json.loads(n["usage"] or "{}")
            tok = str(usage.get("total_tokens", "—"))
            self.node_tree.insert(
                "",
                "end",
                iid=n["node_id"],
                values=(n["node_id"], str(n["round"]), aname, n["model"], n["state"], n["verdict"] or "—", tok),
            )
            lines.append(f"\n── {n['node_id']} | {aname} ({n['model']}) [{n['state']}] ──")
            if n["answer"]:
                lines.append(n["answer"])
        live_buf = self._stream_buffers.get(job_id)
        if live_buf and job["state"] == "running":
            lines.append("\n── CANLI AKIŞ ──\n" + "".join(live_buf[-200:]))
        self.app.set_text(self.stream_log, "\n".join(lines))

    def poll(self):
        if self.closed:
            return
        needs_render = False
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "scan_done":
                    self.detected_cache = payload
                    lines = ["Yerel CLI & Ollama Tarama Sonucu (model çağrısı yapılmadı):"]
                    for pk, info in payload.items():
                        st = "KURULU" if info.get("installed") else "YOK"
                        lines.append(f"• {KIND_LABELS[pk]}: {st} | {info.get('version') or '—'} | {info.get('display_path') or '—'}")
                    self.app.set_text(self.provider_log, "\n".join(lines))
                    self.status_var.set("Yerel sağlayıcı taraması tamamlandı.")
                elif kind == "health_done":
                    acc_id, health, models = payload
                    self.model_cache[acc_id] = models
                    lines = [
                        f"Durum: {'OK' if health.ok else 'HATA'} — {health.detail}",
                        f"Sürüm: {health.version or '—'} | Yol: {health.binary_path or '—'}",
                        f"Modeller ({len(models)}):",
                    ]
                    lines.extend(f"  - {m.id} ({', '.join(m.efforts)})" for m in models[:40])
                    self.app.set_text(self.provider_log, "\n".join(lines))
                    self.status_var.set(health.detail)
                elif kind == "health_err":
                    self.app.set_text(self.provider_log, "Tanılama hatası: " + str(payload))
                    self.status_var.set("Sağlayıcı kontrolü başarısız.")
                elif kind == "stream":
                    jid, nid, aname, ev = payload
                    if ev.kind == "text_delta" and ev.text:
                        buf = self._stream_buffers.setdefault(jid, [])
                        if not buf or not buf[-1].startswith(f"[{nid}:{aname}]"):
                            buf.append(f"\n[{nid}:{aname}] ")
                        buf.append(ev.text)
                        needs_render = True
                    elif ev.kind in ("completed", "usage"):
                        needs_render = True
                elif kind == "job_done":
                    jid, st = payload
                    self.status_var.set(f"Çoklu-ajan görevi tamamlandı: {st} ({jid[:8]})")
                    self.refresh_jobs(select_id=jid)
                elif kind == "job_err":
                    jid, err = payload
                    self.status_var.set(f"Görev hatası ({jid[:8]}): {err}")
                    self.refresh_jobs(select_id=jid)
        except queue.Empty:
            pass
        if needs_render:
            self.render_selected_job()
        self.timer = self.app.root.after(200, self.poll)

    def close(self):
        self.closed = True
        self.cancel_event.set()
        if self.timer:
            try:
                self.app.root.after_cancel(self.timer)
            except tk.TclError:
                pass
            self.timer = None
        self.orchestrator.close()
        self.budget.close()
