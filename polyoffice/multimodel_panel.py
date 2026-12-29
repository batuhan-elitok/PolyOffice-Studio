"""Clean, high-DPI-safe Multi-Model AI Office UI (Auto + Manual Team/Model/Skill Planner & Parallel DAG)."""
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .auto_planner import (
    DraftMember,
    DraftTask,
    PlanDraft,
    approved_skills_catalog,
    collect_model_pool,
    ensure_sample_skills_approved,
    materialize_plan,
    plan_deterministic,
    plan_with_manager_ai,
)
from .budget_guard import (
    AccountProfile,
    BillingMode,
    BudgetGuard,
    EFFORT_LEVELS,
    ExecutionConsent,
    ProviderKind,
    default_billing_mode,
)
from .orchestrator import AgentBinding, MultiAgentOrchestrator
from .providers import INSTALL_HINTS, ModelSpec, ProviderRegistry, TurnEvent
from .team import ROLE_DEPARTMENTS
from .ui_widgets import (
    BG,
    CARD_BG,
    CARD_BORDER,
    FG,
    MUTED,
    ScrollablePane,
    SectionCard,
    SegmentedBar,
    StatusPill,
    WrapLabel,
    WrapToolbar,
)
from .vault_v2 import ProviderVault

KIND_LABELS = {
    ProviderKind.ANTIGRAVITY_CLI: "Antigravity CLI (Neon · Carbon · Claude)",
    ProviderKind.CODEX_CLI: "Codex CLI (ChatGPT Abonelik)",
    ProviderKind.GEMINI_CLI: "Gemini CLI (Google Abonelik)",
    ProviderKind.CLAUDE_CLI: "Claude Code CLI (Abonelik)",
    ProviderKind.OLLAMA_LOCAL: "Ollama (Yerel Loopback)",
    ProviderKind.GEMINI_API: "Gemini API (AI Studio)",
    ProviderKind.ANTHROPIC_API: "Anthropic Claude API",
    ProviderKind.OPENAI_API: "OpenAI GPT API",
    ProviderKind.MOCK: "Yerel Simülasyon (Mock)",
}

KIND_SHORT = {
    ProviderKind.ANTIGRAVITY_CLI: "Antigravity (agy)",
    ProviderKind.CODEX_CLI: "Codex CLI",
    ProviderKind.GEMINI_CLI: "Gemini CLI",
    ProviderKind.CLAUDE_CLI: "Claude CLI",
    ProviderKind.OLLAMA_LOCAL: "Ollama",
    ProviderKind.GEMINI_API: "Gemini API",
    ProviderKind.ANTHROPIC_API: "Claude API",
    ProviderKind.OPENAI_API: "OpenAI API",
    ProviderKind.MOCK: "Mock",
}

BILLING_LABELS = {
    BillingMode.SUBSCRIPTION_CLI: "Abonelik CLI",
    BillingMode.LOCAL_ZERO_COST: "Yerel Ücretsiz",
    BillingMode.FREE_TIER: "Ücretsiz Katman",
    BillingMode.API_BUDGETED: "API (Bütçeli)",
    BillingMode.MOCK: "Simülasyon",
}

SPECIALIST_ROLES = ("Developer", "Researcher", "QA", "Critic", "UX", "Prompt Architect")


class _TestVaultCipher:
    """In-memory XOR cipher used ONLY in isolated test mode (never Windows production)."""

    def seal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in raw)

    def unseal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in raw)


class MultiModelPanel:
    """Redesigned 3-view Multi-Model AI Office panel with zero horizontal clipping."""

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
        self.current_draft: PlanDraft | None = None
        self.manager_choices: list[tuple[str, str, str, str]] = []  # (label, acc_id, model, effort)
        self.job_map: dict[str, str] = {}
        self._stream_buffers: dict[str, list[str]] = {}
        self._cli_rows: dict[ProviderKind, tuple[StatusPill, tk.Label]] = {}
        self._rendering_job = False
        self._font = "Segoe UI" if os.name == "nt" else "DejaVu Sans"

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

        # Card-matched checkbutton style so checkboxes blend cleanly on SectionCard surfaces
        st = ttk.Style(app.root)
        st.configure("Card.TCheckbutton", background=CARD_BG, foreground=FG, indicatorcolor="#1d1e22", padding=3)
        st.map(
            "Card.TCheckbutton",
            background=[("active", CARD_BG), ("disabled", CARD_BG), ("!disabled", CARD_BG)],
            foreground=[("disabled", MUTED), ("!disabled", FG)],
            indicatorcolor=[("selected", "#93cdbc"), ("!selected", "#1d1e22")],
        )

        # ---- Top Header + Clean 3-Way Segmented Switcher ----
        top = tk.Frame(page, bg=BG)
        top.pack(fill="x", padx=2, pady=(0, 6))
        tk.Label(
            top,
            text="Çoklu AI Ofis",
            bg=BG,
            fg=FG,
            font=(self._font, 11, "bold"),
        ).pack(side="left")
        self.status_pill = StatusPill(
            top,
            "HAZIR" if enabled else "TEST MODU",
            "ok" if enabled else "info",
            font_family=self._font,
        )
        self.status_pill.pack(side="right")

        self.status_var = tk.StringVar(
            value="Yönetici AI görevi analiz edip en uygun alt modelleri ve Skill'leri atar; her şeyi manuel düzenleyebilirsin."
            if enabled
            else "İzole test modu · Mock ile otomatik/manuel ekip planlama ve paralel DAG denenebilir."
        )
        WrapLabel(
            page,
            textvariable=self.status_var,
            bg=BG,
            fg=MUTED,
            font=(self._font, 9),
        ).pack(fill="x", padx=2, pady=(0, 6))

        self.switcher = SegmentedBar(
            page,
            [
                ("plan", "1 · Görev & Ekip Planı"),
                ("live", "2 · Canlı DAG & Dosyalar"),
                ("providers", "3 · Sağlayıcılar (CLI · API)"),
            ],
            self.show_view,
            font_family=self._font,
            px=app.px,
        )
        self.switcher.pack(fill="x", padx=2, pady=(0, 8))

        self.view_host = tk.Frame(page, bg=BG)
        self.view_host.pack(fill="both", expand=True)
        self.views: dict[str, ScrollablePane] = {}
        for key in ("plan", "live", "providers"):
            self.views[key] = ScrollablePane(self.view_host, bg=BG)

        self._build_plan_view(self.views["plan"].inner)
        self._build_live_view(self.views["live"].inner)
        self._build_providers_view(self.views["providers"].inner)

        self.show_view("plan")
        self.refresh_accounts()
        self.timer = app.root.after(220, self.poll)

    def show_view(self, key: str):
        for k, pane in self.views.items():
            if k == key:
                pane.pack(fill="both", expand=True)
            else:
                pane.pack_forget()
        if self.switcher.current != key:
            self.switcher.select(key, notify=False)
        if key == "live":
            self.refresh_jobs()
        self.app.root.after(20, self.relayout_toolbars)

    def relayout_toolbars(self):
        if self.closed:
            return
        for tb in (self.plan_toolbar, self.team_toolbar, self.dag_toolbar, self.live_toolbar, self.cli_toolbar, self.acc_toolbar):
            if tb.winfo_exists():
                tb.relayout()

    # =====================================================================
    # VIEW 1: GÖREV & OTOMATİK / MANUEL EKİP PLANLAYICI
    # =====================================================================
    def _build_plan_view(self, root):
        # Card 1: Goal & Manager Controls
        c1 = SectionCard(root, "Görev & Yönetici", subtitle="Otomatik veya Manuel", font_family=self._font, px=self.app.px)
        c1.pack(fill="x", pady=(0, 8))
        b1 = c1.body

        # Responsive 2-column grid for Manager, Mode, Revisions, Options
        grid = tk.Frame(b1, bg=CARD_BG)
        grid.pack(fill="x", pady=(0, 6))
        grid.grid_columnconfigure(1, weight=1)
        grid.grid_columnconfigure(3, weight=1)

        tk.Label(grid, text="Yönetici:", bg=CARD_BG, fg=MUTED, font=(self._font, 9)).grid(row=0, column=0, sticky="w", padx=(0, 6), pady=3)
        self.mgr_var = tk.StringVar()
        self.mgr_box = ttk.Combobox(grid, textvariable=self.mgr_var, state="readonly")
        self.mgr_box.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=3)

        tk.Label(grid, text="Mod:", bg=CARD_BG, fg=MUTED, font=(self._font, 9)).grid(row=0, column=2, sticky="w", padx=(0, 6), pady=3)
        self.exec_mode_var = tk.StringVar(value="Önce Planla & Düzenle")
        ttk.Combobox(
            grid,
            textvariable=self.exec_mode_var,
            values=("Önce Planla & Düzenle", "Otomatik (Planla & Başlat)"),
            state="readonly",
            width=22,
        ).grid(row=0, column=3, sticky="ew", pady=3)

        tk.Label(grid, text="QA Revizyon:", bg=CARD_BG, fg=MUTED, font=(self._font, 9)).grid(row=1, column=0, sticky="w", padx=(0, 6), pady=3)
        self.rev_var = tk.StringVar(value="2")
        ttk.Combobox(grid, textvariable=self.rev_var, values=("0", "1", "2", "3", "4", "5"), state="readonly", width=6).grid(row=1, column=1, sticky="w", pady=3)

        opts = tk.Frame(grid, bg=CARD_BG)
        opts.grid(row=1, column=2, columnspan=2, sticky="w", pady=3)
        self.include_files_var = tk.BooleanVar(value=False)
        self.allow_paid_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Proje dosyalarını ekle", variable=self.include_files_var, style="Card.TCheckbutton").pack(side="left", padx=(0, 10))
        ttk.Checkbutton(opts, text="Ücretli API izni", variable=self.allow_paid_var, style="Card.TCheckbutton").pack(side="left")

        tk.Label(b1, text="Görev Hedefi (Yönetici bu hedefe göre ekip, model ve Skill seçer):", bg=CARD_BG, fg=MUTED, font=(self._font, 9)).pack(anchor="w", pady=(2, 3))
        goal_wrap = tk.Frame(b1, bg="#1d1e22", highlightthickness=1, highlightbackground="#3e4149")
        goal_wrap.pack(fill="x", pady=(0, 6))
        self.goal_text = tk.Text(
            goal_wrap,
            height=3,
            bg="#1d1e22",
            fg=FG,
            insertbackground=FG,
            relief="flat",
            bd=0,
            wrap="word",
            font=(self._font, 10),
            padx=8,
            pady=6,
        )
        self.goal_text.pack(fill="x", expand=True)
        self.goal_text.bind("<Control-Return>", lambda e: (self._guard(self.smart_action), "break")[1])

        self.plan_toolbar = WrapToolbar(b1, bg=CARD_BG)
        self.plan_toolbar.pack(fill="x")
        self.plan_toolbar.add(ttk.Button(self.plan_toolbar, text="Yönetici AI ile Planla", command=lambda: self._guard(self.run_ai_planner)))
        self.plan_toolbar.add(ttk.Button(self.plan_toolbar, text="Hızlı Plan (Yerel)", command=lambda: self._guard(self.run_local_planner)))
        self.plan_toolbar.add(ttk.Button(self.plan_toolbar, text="Planı Başlat", style="Accent.TButton", command=lambda: self._guard(self.start_plan)))
        self.plan_toolbar.add(ttk.Button(self.plan_toolbar, text="Örnek Skill'leri Yükle", command=lambda: self._guard(self.load_sample_skills)))
        self.plan_toolbar.add(ttk.Button(self.plan_toolbar, text="Durdur", command=self.cancel_event.set))

        # Card 2: Proposed / Manually Editable Team, Models & Skills
        c2 = SectionCard(root, "Ekip, Model & Skill Planı", subtitle="Çift tıkla: her ayarı manuel düzenle", font_family=self._font, px=self.app.px)
        c2.pack(fill="x", pady=(0, 8))
        b2 = c2.body

        self.rationale_var = tk.StringVar(value="Henüz plan oluşturulmadı. Yukarıya görev yazıp 'Yönetici AI ile Planla' veya 'Hızlı Plan' seçin.")
        WrapLabel(b2, textvariable=self.rationale_var, bg=CARD_BG, fg="#9ec9ef", font=(self._font, 9)).pack(fill="x", pady=(0, 6))

        tbox = tk.Frame(b2, bg=CARD_BG)
        tbox.pack(fill="x", pady=(0, 6))
        self.team_tree = ttk.Treeview(
            tbox,
            columns=("role", "name", "provider", "model", "skills", "lock"),
            show="headings",
            height=5,
            selectmode="browse",
        )
        for col, title, w in (
            ("role", "Rol", 82),
            ("name", "Çalışan", 84),
            ("provider", "Sağlayıcı", 108),
            ("model", "Model / Efor", 136),
            ("skills", "Skill'ler", 130),
            ("lock", "Kilit", 42),
        ):
            self.team_tree.heading(col, text=title)
            self.team_tree.column(col, width=w, minwidth=38)
        self.team_tree.pack(side="left", fill="x", expand=True)
        tsb = ttk.Scrollbar(tbox, command=self.team_tree.yview)
        tsb.pack(side="right", fill="y")
        self.team_tree.configure(yscrollcommand=tsb.set)
        self.team_tree.bind("<Double-1>", lambda e: self._guard(self.edit_draft_member))

        self.team_toolbar = WrapToolbar(b2, bg=CARD_BG)
        self.team_toolbar.pack(fill="x")
        self.team_toolbar.add(ttk.Button(self.team_toolbar, text="+ Uzman Ekle", command=lambda: self._guard(self.add_draft_member)))
        self.team_toolbar.add(ttk.Button(self.team_toolbar, text="Model & Skill Düzenle", command=lambda: self._guard(self.edit_draft_member)))
        self.team_toolbar.add(ttk.Button(self.team_toolbar, text="Kilitle / Aç", command=lambda: self._guard(self.toggle_draft_lock)))
        self.team_toolbar.add(ttk.Button(self.team_toolbar, text="Çıkar", command=lambda: self._guard(self.remove_draft_member)))

        # Card 3: Parallel DAG Tasks
        c3 = SectionCard(root, "Paralel Görev Akışı (DAG)", subtitle="Bağımlılığı boş görevler eşzamanlı çalışır", font_family=self._font, px=self.app.px)
        c3.pack(fill="x", pady=(0, 8))
        b3 = c3.body

        dbox = tk.Frame(b3, bg=CARD_BG)
        dbox.pack(fill="x", pady=(0, 6))
        self.dag_tree = ttk.Treeview(
            dbox,
            columns=("id", "agent", "deps", "task"),
            show="headings",
            height=5,
            selectmode="browse",
        )
        for col, title, w in (
            ("id", "ID", 64),
            ("agent", "Çalışan", 110),
            ("deps", "Akış / Bağımlılık", 125),
            ("task", "Görev Tanımı", 260),
        ):
            self.dag_tree.heading(col, text=title)
            self.dag_tree.column(col, width=w, minwidth=44)
        self.dag_tree.pack(side="left", fill="x", expand=True)
        dsb = ttk.Scrollbar(dbox, command=self.dag_tree.yview)
        dsb.pack(side="right", fill="y")
        self.dag_tree.configure(yscrollcommand=dsb.set)
        self.dag_tree.bind("<Double-1>", lambda e: self._guard(self.edit_draft_task))

        self.dag_toolbar = WrapToolbar(b3, bg=CARD_BG)
        self.dag_toolbar.pack(fill="x")
        self.dag_toolbar.add(ttk.Button(self.dag_toolbar, text="+ Görev Ekle", command=lambda: self._guard(self.add_draft_task)))
        self.dag_toolbar.add(ttk.Button(self.dag_toolbar, text="Görevi Düzenle", command=lambda: self._guard(self.edit_draft_task)))
        self.dag_toolbar.add(ttk.Button(self.dag_toolbar, text="Görevi Sil", command=lambda: self._guard(self.remove_draft_task)))

    # =====================================================================
    # VIEW 2: CANLI DAG AKIŞI & STAGED DOSYALAR
    # =====================================================================
    def _build_live_view(self, root):
        c1 = SectionCard(root, "Çalışan / Geçmiş Görevler", font_family=self._font, px=self.app.px)
        c1.pack(fill="x", pady=(0, 8))
        b1 = c1.body

        self.job_var = tk.StringVar()
        self.job_box = ttk.Combobox(b1, textvariable=self.job_var, state="readonly")
        self.job_box.pack(fill="x", pady=(0, 6))
        self.job_box.bind("<<ComboboxSelected>>", lambda e: self.render_selected_job())

        self.live_toolbar = WrapToolbar(b1, bg=CARD_BG)
        self.live_toolbar.pack(fill="x")
        self.live_toolbar.add(ttk.Button(self.live_toolbar, text="Kotayı Devam Ettir", command=lambda: self._guard(self.resume_job)))
        self.live_toolbar.add(ttk.Button(self.live_toolbar, text="Durdur", command=self.cancel_event.set))
        self.artifact_btn = ttk.Button(self.live_toolbar, text="Dosya Çıktıları (0)", style="Accent.TButton", command=lambda: self._guard(self.open_artifacts_dialog))
        self.live_toolbar.add(self.artifact_btn)
        self.live_toolbar.add(ttk.Button(self.live_toolbar, text="Raporu Kaydet", command=lambda: self._guard(self.export_job_report)))

        c2 = SectionCard(root, "Paralel DAG Düğüm Durumları", subtitle="Satır seç: çıktıyı filtrele", font_family=self._font, px=self.app.px)
        c2.pack(fill="x", pady=(0, 8))
        b2 = c2.body

        nbox = tk.Frame(b2, bg=CARD_BG)
        nbox.pack(fill="x")
        self.node_tree = ttk.Treeview(
            nbox,
            columns=("node", "round", "agent", "model", "state", "verdict", "tokens"),
            show="headings",
            height=6,
            selectmode="browse",
        )
        for col, title, w in (
            ("node", "Düğüm", 80),
            ("round", "Tur", 36),
            ("agent", "Çalışan", 105),
            ("model", "Model", 135),
            ("state", "Durum", 85),
            ("verdict", "QA", 64),
            ("tokens", "Token", 60),
        ):
            self.node_tree.heading(col, text=title)
            self.node_tree.column(col, width=w, minwidth=36)
        self.node_tree.pack(side="left", fill="x", expand=True)
        nsb = ttk.Scrollbar(nbox, command=self.node_tree.yview)
        nsb.pack(side="right", fill="y")
        self.node_tree.configure(yscrollcommand=nsb.set)
        self.node_tree.bind("<<TreeviewSelect>>", lambda e: None if self._rendering_job else self.render_selected_job())

        c3 = SectionCard(root, "Canlı Akış & Ajan Çıktıları", font_family=self._font, px=self.app.px)
        c3.pack(fill="both", expand=True, pady=(0, 8))
        b3 = c3.body

        frow = tk.Frame(b3, bg=CARD_BG)
        frow.pack(fill="x", pady=(0, 6))
        tk.Label(frow, text="Görünüm:", bg=CARD_BG, fg=MUTED, font=(self._font, 9)).pack(side="left", padx=(0, 6))
        self.node_filter_var = tk.StringVar(value="Tümü (Özet + Canlı Akış)")
        self.node_filter_box = ttk.Combobox(frow, textvariable=self.node_filter_var, values=("Tümü (Özet + Canlı Akış)",), state="readonly", width=34)
        self.node_filter_box.pack(side="left", fill="x", expand=True)
        self.node_filter_box.bind("<<ComboboxSelected>>", lambda e: self.render_selected_job())

        self.stream_log = self.app.text(b3, 12, read=True, bg="#191a1e", mono=True)

    # =====================================================================
    # VIEW 3: SAĞLAYICILAR (ANTIGRAVITY · CODEX · GEMINI · CLAUDE · OLLAMA · API)
    # =====================================================================
    def _build_providers_view(self, root):
        c1 = SectionCard(root, "Yerel CLI & Antigravity Durumu", subtitle="Abonelik öncelikli", font_family=self._font, px=self.app.px)
        c1.pack(fill="x", pady=(0, 8))
        b1 = c1.body

        self.cli_toolbar = WrapToolbar(b1, bg=CARD_BG)
        self.cli_toolbar.pack(fill="x", pady=(0, 6))
        self.cli_toolbar.add(ttk.Button(self.cli_toolbar, text="Yerel CLI'ları Tara", style="Accent.TButton", command=lambda: self._guard(self.scan_local)))
        self.cli_toolbar.add(ttk.Button(self.cli_toolbar, text="Bulunanları Hesaplara Ekle", command=lambda: self._guard(self.add_detected)))

        self._cli_rows.clear()
        for kind in (
            ProviderKind.ANTIGRAVITY_CLI,
            ProviderKind.CODEX_CLI,
            ProviderKind.GEMINI_CLI,
            ProviderKind.CLAUDE_CLI,
            ProviderKind.OLLAMA_LOCAL,
        ):
            r = tk.Frame(b1, bg="#212328", highlightthickness=1, highlightbackground="#31343b")
            r.pack(fill="x", pady=2)
            # Pack fixed left/right items BEFORE the expanding middle label so buttons NEVER clip!
            pill = StatusPill(r, "TARANMADI", "muted", font_family=self._font)
            pill.pack(side="left", padx=(8, 6), pady=5)
            tk.Label(r, text=KIND_SHORT[kind], bg="#212328", fg=FG, font=(self._font, 9, "bold"), width=15, anchor="w").pack(side="left")
            ttk.Button(r, text="Komut Kopyala", command=lambda k=kind: self.copy_install_hint(k)).pack(side="right", padx=6, pady=3)
            detail_lbl = WrapLabel(r, text="Taramak için 'Yerel CLI'ları Tara' tıklayın.", bg="#212328", fg=MUTED, font=(self._font, 8))
            detail_lbl.pack(side="left", fill="x", expand=True, padx=4, pady=3)
            self._cli_rows[kind] = (pill, detail_lbl)

        c2 = SectionCard(root, "Kayıtlı Sağlayıcı Hesapları", subtitle="Windows DPAPI şifreli kasa", font_family=self._font, px=self.app.px)
        c2.pack(fill="x", pady=(0, 8))
        b2 = c2.body

        self.acc_toolbar = WrapToolbar(b2, bg=CARD_BG)
        self.acc_toolbar.pack(fill="x", pady=(0, 6))
        self.acc_toolbar.add(ttk.Button(self.acc_toolbar, text="+ Hesap Ekle (CLI / API)", style="Accent.TButton", command=lambda: self._guard(self.open_add_account)))
        self.acc_toolbar.add(ttk.Button(self.acc_toolbar, text="Sağlık & Modelleri Oku", command=lambda: self._guard(self.check_selected_account)))
        self.acc_toolbar.add(ttk.Button(self.acc_toolbar, text="Hesabı Sil", command=lambda: self._guard(self.delete_selected_account)))

        abox = tk.Frame(b2, bg=CARD_BG)
        abox.pack(fill="x")
        self.acc_tree = ttk.Treeview(
            abox,
            columns=("label", "kind", "billing", "concurrency", "limits"),
            show="headings",
            height=5,
            selectmode="browse",
        )
        for col, title, w in (
            ("label", "Hesap Etiketi", 165),
            ("kind", "Sağlayıcı", 145),
            ("billing", "Mod", 95),
            ("concurrency", "Paralel", 52),
            ("limits", "Günlük Limit", 105),
        ):
            self.acc_tree.heading(col, text=title)
            self.acc_tree.column(col, width=w, minwidth=44)
        self.acc_tree.pack(side="left", fill="x", expand=True)
        asb = ttk.Scrollbar(abox, command=self.acc_tree.yview)
        asb.pack(side="right", fill="y")
        self.acc_tree.configure(yscrollcommand=asb.set)

        c3 = SectionCard(root, "Tanılama & Model Kataloğu", font_family=self._font, px=self.app.px)
        c3.pack(fill="both", expand=True, pady=(0, 8))
        self.provider_log = self.app.text(c3.body, 8, read=True, bg="#191a1e", mono=True)
        self.app.set_text(
            self.provider_log,
            "• Antigravity (Gemini 4 Neon / Carbon / Hydrogen) için: irm https://antigravity.google/cli/install.ps1 | iex\n"
            "• Gemini CLI için: npm install -g @google/gemini-cli\n"
            "• Claude Code CLI için: npm install -g @anthropic-ai/claude-code\n"
            "• Kurulu CLI'ları ekledikten sonra '1 · Görev & Ekip Planı' sekmesinde Yönetici otomatik ekip kurabilir.",
        )

    # =====================================================================
    # DATA & ACCOUNT HELPERS
    # =====================================================================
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
        return [*self.vault.list_accounts(), mock_acc]

    def copy_install_hint(self, kind: ProviderKind):
        cmd = INSTALL_HINTS.get(kind, "")
        if not cmd:
            return
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(cmd)
        self.status_var.set(f"Kurulum komutu panoya kopyalandı: {cmd}")
        self.app.set_text(
            self.provider_log,
            f"[{KIND_LABELS[kind]}]\nPowerShell'de çalıştırın:\n\n  {cmd}\n\nKurulumdan sonra 'Yerel CLI'ları Tara' tıklayın.",
        )

    def refresh_accounts(self):
        selected = self.acc_tree.selection()
        self.acc_tree.delete(*self.acc_tree.get_children())
        accounts = self._all_accounts()
        for acc in accounts:
            lim = f"{acc.max_daily_calls} çağrı" + (f" / ${acc.max_daily_usd:.2f}" if acc.is_paid_api else "")
            self.acc_tree.insert(
                "",
                "end",
                iid=acc.id,
                values=(
                    acc.label,
                    KIND_SHORT.get(acc.kind, acc.kind.value),
                    BILLING_LABELS.get(acc.billing_mode, acc.billing_mode.value),
                    str(acc.max_concurrency),
                    lim,
                ),
            )
        if selected and self.acc_tree.exists(selected[0]):
            self.acc_tree.selection_set(selected[0])

        # Rebuild Manager model selector from all available models
        pool = collect_model_pool(accounts, model_cache=self.model_cache, allow_paid_api=True)
        self.manager_choices = []
        seen = set()
        for c in pool:
            lbl = f"{c.account_label} · {c.model} ({c.effort})"
            if lbl not in seen:
                seen.add(lbl)
                self.manager_choices.append((lbl, c.account_id, c.model, c.effort))
        labels = [x[0] for x in self.manager_choices]
        self.mgr_box.configure(values=labels)
        if self.mgr_var.get() not in labels and labels:
            self.mgr_var.set(labels[0])

    def refresh(self, project: str):
        changed = self.project != project
        self.project = project
        if changed:
            self.current_draft = None
            self._render_draft()
            self.refresh_jobs()

    def _selected_manager_choice(self) -> tuple[str, str, str]:
        cur = self.mgr_var.get()
        for lbl, aid, mod, eff in self.manager_choices:
            if lbl == cur:
                return aid, mod, eff
        if self.manager_choices:
            _, aid, mod, eff = self.manager_choices[0]
            return aid, mod, eff
        return "mock-local", "mock-manager", "medium"

    def _collect_reference_context(self) -> str:
        if not self.include_files_var.get() or not self.project:
            return ""
        chunks = []
        total = 0
        for path, is_dir in self.app.workspace.entries(self.project):
            if is_dir:
                continue
            try:
                text, _ = self.app.workspace.read(self.project, path)
            except (ValueError, OSError):
                continue
            piece = f"### {path}\n{text[:4000]}\n"
            if total + len(piece.encode("utf-8")) > 40_000:
                break
            chunks.append(piece)
            total += len(piece.encode("utf-8"))
        return "\n".join(chunks)

    # =====================================================================
    # AUTO + MANUAL PLANNER ACTIONS
    # =====================================================================
    def load_sample_skills(self):
        count = ensure_sample_skills_approved(self.app.office, self.project)
        self.app.refresh()
        total = len(approved_skills_catalog(self.app.office))
        self.status_var.set(f"{count} yeni örnek Skill onaylandı (toplam {total} onaylı Skill hazır).")

    def smart_action(self):
        if self.exec_mode_var.get().startswith("Otomatik"):
            self.run_ai_planner(auto_launch=True)
        elif self.current_draft is not None:
            self.start_plan()
        else:
            self.run_local_planner()

    def run_local_planner(self):
        goal = self.goal_text.get("1.0", "end-1c").strip()
        if not goal:
            raise ValueError("Önce görev hedefini yazın.")
        ref = self._collect_reference_context()
        draft = plan_deterministic(
            self.app.office,
            self.project,
            goal,
            accounts=self._all_accounts(),
            model_cache=self.model_cache,
            manager_choice=self._selected_manager_choice(),
            allow_paid_api=self.allow_paid_var.get(),
            reference=ref,
            max_revisions=int(self.rev_var.get()),
        )
        self.current_draft = draft
        self._render_draft()
        self.status_var.set("Hızlı çoklu-model ekip & DAG planı oluşturuldu. İstediğin satıra çift tıklayıp manuel düzenleyebilir veya başlatabilirsin.")
        if self.exec_mode_var.get().startswith("Otomatik"):
            self.start_plan()

    def run_ai_planner(self, *, auto_launch: bool = False):
        if self.thread and self.thread.is_alive():
            raise ValueError("Zaten çalışan bir işlem var.")
        goal = self.goal_text.get("1.0", "end-1c").strip()
        if not goal:
            raise ValueError("Önce görev hedefini yazın.")
        mgr_acc_id, mgr_model, mgr_effort = self._selected_manager_choice()
        accounts = self._all_accounts()
        acc_map = {a.id: a for a in accounts}
        mgr_acc = acc_map.get(mgr_acc_id)
        if not mgr_acc:
            raise ValueError("Seçilen Yönetici hesabı bulunamadı.")
        if mgr_acc.kind is not ProviderKind.MOCK and not self.enabled:
            raise ValueError("İzole test modunda dış AI çağrısı kapalı; 'Hızlı Plan (Yerel)' veya Mock kullanın.")

        consent = ExecutionConsent(
            allowed_accounts=frozenset({mgr_acc_id}),
            allow_paid_api=self.allow_paid_var.get() or mgr_acc.is_paid_api,
            max_calls=2,
            expires_at=time.time() + 300,
            confirmed_by_user=True,
        )
        if mgr_acc.kind is not ProviderKind.MOCK:
            ok = messagebox.askyesno(
                "Yönetici AI Planlama Onayı",
                f"Yönetici ({mgr_acc.label} · {mgr_model}) mevcut tüm sağlayıcı modellerini ve onaylı Skill'leri "
                f"inceleyerek ekip + paralel DAG planı üretecek.\n\nDevam edilsin mi?",
                parent=self.app.root,
            )
            if not ok:
                return

        ref = self._collect_reference_context()
        self.cancel_event.clear()
        self.status_pill.set_status("PLANLANIYOR", "info")
        self.status_var.set(f"Yönetici AI ({mgr_model}) ekip, model ve Skill planı oluşturuyor…")
        auto_go = auto_launch or self.exec_mode_var.get().startswith("Otomatik")

        def worker():
            try:
                draft = plan_with_manager_ai(
                    self.app.office,
                    self.registry,
                    self.project,
                    goal,
                    consent,
                    accounts=accounts,
                    manager_choice=(mgr_acc_id, mgr_model, mgr_effort),
                    model_cache=self.model_cache,
                    allow_paid_api=self.allow_paid_var.get(),
                    reference=ref,
                    max_revisions=int(self.rev_var.get()),
                    cancel_event=self.cancel_event,
                )
                self.events.put(("plan_ready", (draft, auto_go)))
            except Exception as exc:
                self.events.put(("plan_err", str(exc)))

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def _render_draft(self):
        self.team_tree.delete(*self.team_tree.get_children())
        self.dag_tree.delete(*self.dag_tree.get_children())
        d = self.current_draft
        if d is None:
            self.rationale_var.set("Henüz plan oluşturulmadı. Hedef yazıp 'Yönetici AI ile Planla' veya 'Hızlı Plan (Yerel)' tıklayın.")
            return
        src_badge = "Yönetici AI" if d.source == "manager_ai" else "Manuel Düzenlenmiş" if d.source == "manual" else "Yerel Akıllı Plan"
        self.rationale_var.set(f"[{src_badge}] {d.rationale}")

        for m in [d.manager, *d.members]:
            sk = ", ".join(m.skills) if m.skills else "—"
            self.team_tree.insert(
                "",
                "end",
                iid=m.temp_id,
                values=(m.role, m.name, m.account_label, f"{m.model} / {m.effort}", sk, "Kilitli" if m.locked else "Açık"),
            )
        for t in d.tasks:
            dep_str = "PARALEL" if not t.depends_on else "← " + ", ".join(t.depends_on)
            self.dag_tree.insert("", "end", iid=t.id, values=(t.id, f"{t.agent_name} ({t.role})", dep_str, t.task[:120]))

    def _ensure_draft(self) -> PlanDraft:
        if self.current_draft is None:
            goal = self.goal_text.get("1.0", "end-1c").strip() or "Manuel ekip planı"
            self.current_draft = plan_deterministic(
                self.app.office,
                self.project,
                goal,
                accounts=self._all_accounts(),
                model_cache=self.model_cache,
                manager_choice=self._selected_manager_choice(),
                allow_paid_api=self.allow_paid_var.get(),
                max_revisions=int(self.rev_var.get()),
            )
        return self.current_draft

    def add_draft_member(self):
        d = self._ensure_draft()
        accounts = self._all_accounts()
        acc = accounts[0]
        new_id = f"m{len(d.members) + 1}_{int(time.time()) % 1000}"
        member = DraftMember(
            temp_id=new_id,
            name=f"Uzman {len(d.members) + 1}",
            role="Developer",
            department="Mühendislik",
            account_id=acc.id,
            account_label=acc.label,
            model=acc.default_model or "default",
            effort="medium",
            skills=[],
            rationale="Manuel eklendi",
        )
        d.members.append(member)
        d.source = "manual"
        self._render_draft()
        self.team_tree.selection_set(new_id)
        self.edit_draft_member()

    def edit_draft_member(self):
        if self.current_draft is None:
            raise ValueError("Önce bir plan oluşturun.")
        sel = self.team_tree.selection()
        if not sel:
            raise ValueError("Düzenlemek için ekip tablosundan bir çalışan seçin.")
        tid = sel[0]
        d = self.current_draft
        member = d.manager if tid == d.manager.temp_id else next((m for m in d.members if m.temp_id == tid), None)
        if member is None:
            return
        if member.locked:
            raise ValueError("Bu çalışan kilitli. Önce 'Kilitle / Aç' ile kilidi kaldırın.")

        accounts = self._all_accounts()
        acc_labels = [f"{a.label} [{KIND_SHORT[a.kind]}]" for a in accounts]
        all_skills = approved_skills_catalog(self.app.office)

        dialog, card = self.app.dialog_shell(f"Çalışan Düzenle · {member.name}")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        name_var = tk.StringVar(value=member.name)
        role_var = tk.StringVar(value=member.role)
        idx = next((i for i, a in enumerate(accounts) if a.id == member.account_id), 0)
        acc_var = tk.StringVar(value=acc_labels[idx])
        model_var = tk.StringVar(value=member.model)
        effort_var = tk.StringVar(value=member.effort)

        def row(lbl, w):
            f = ttk.Frame(body)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=lbl, width=18).pack(side="left")
            w.pack(side="left", fill="x", expand=True)

        row("Ad", ttk.Entry(body, textvariable=name_var))
        if member.role != "Manager":
            row("Rol", ttk.Combobox(body, textvariable=role_var, values=SPECIALIST_ROLES, state="readonly"))
        acc_box = ttk.Combobox(body, textvariable=acc_var, values=acc_labels, state="readonly")
        row("Sağlayıcı Hesabı", acc_box)
        model_box = ttk.Combobox(body, textvariable=model_var, values=())
        row("Model", model_box)
        row("Düşünme / Efor", ttk.Combobox(body, textvariable=effort_var, values=EFFORT_LEVELS, state="readonly"))

        def populate_models(_=None):
            a = accounts[acc_labels.index(acc_var.get())]
            pool = collect_model_pool([a], model_cache=self.model_cache, allow_paid_api=True)
            mids = [c.model for c in pool]
            if a.default_model and a.default_model not in mids:
                mids.insert(0, a.default_model)
            if not mids:
                mids = ["default"]
            model_box.configure(values=mids)
            if model_var.get() not in mids:
                model_var.set(mids[0])

        acc_box.bind("<<ComboboxSelected>>", populate_models)
        populate_models()

        ttk.Label(body, text="Atanacak Onaylı Skill'ler (en fazla 3):").pack(anchor="w", pady=(8, 2))
        skill_vars: dict[str, tk.BooleanVar] = {}
        sk_frame = ttk.Frame(body)
        sk_frame.pack(fill="x", pady=(0, 6))
        if not all_skills:
            ttk.Label(sk_frame, text="Onaylı Skill yok ('Örnek Skill'leri Yükle' ile eklenebilir).", style="Muted.TLabel").pack(anchor="w")
        else:
            for i, sk in enumerate(all_skills[:18]):
                var = tk.BooleanVar(value=sk["name"] in member.skills)
                skill_vars[sk["name"]] = var
                ttk.Checkbutton(sk_frame, text=sk["name"], variable=var).grid(row=i // 2, column=i % 2, sticky="w", padx=4, pady=1)

        def save():
            chosen_skills = [n for n, v in skill_vars.items() if v.get()]
            if len(chosen_skills) > 3:
                messagebox.showwarning("Skill Sınırı", "Bir çalışana en fazla 3 Skill atanabilir.", parent=dialog)
                return
            a = accounts[acc_labels.index(acc_var.get())]
            member.name = name_var.get().strip() or member.name
            if member.role != "Manager":
                member.role = role_var.get()
                member.department = ROLE_DEPARTMENTS.get(member.role, "Mühendislik")
            member.account_id = a.id
            member.account_label = a.label
            member.model = model_var.get().strip() or "default"
            member.effort = effort_var.get().strip() or "default"
            member.skills = chosen_skills
            for t in d.tasks:
                if t.member_id == member.temp_id:
                    t.agent_name = member.name
                    t.role = member.role
            d.source = "manual"
            self._render_draft()
            dialog.destroy()

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Vazgeç", command=dialog.destroy).pack(side="left")
        ttk.Button(footer, text="Kaydet", style="Accent.TButton", command=save).pack(side="right")
        self.app.show_dialog(dialog, acc_box)

    def toggle_draft_lock(self):
        if self.current_draft is None:
            raise ValueError("Önce plan oluşturun.")
        sel = self.team_tree.selection()
        if not sel:
            raise ValueError("Bir çalışan seçin.")
        tid = sel[0]
        d = self.current_draft
        member = d.manager if tid == d.manager.temp_id else next((m for m in d.members if m.temp_id == tid), None)
        if member:
            member.locked = not member.locked
            self._render_draft()

    def remove_draft_member(self):
        if self.current_draft is None:
            raise ValueError("Önce plan oluşturun.")
        sel = self.team_tree.selection()
        if not sel:
            raise ValueError("Çıkarılacak uzmanı seçin.")
        tid = sel[0]
        d = self.current_draft
        if tid == d.manager.temp_id:
            raise ValueError("Yönetici ekipten çıkarılamaz (modelini değiştirebilirsiniz).")
        d.members = [m for m in d.members if m.temp_id != tid]
        removed_tasks = {t.id for t in d.tasks if t.member_id == tid}
        d.tasks = [t for t in d.tasks if t.member_id != tid]
        for t in d.tasks:
            t.depends_on = [dep for dep in t.depends_on if dep not in removed_tasks]
        d.source = "manual"
        self._render_draft()

    def add_draft_task(self):
        d = self._ensure_draft()
        if not d.members:
            raise ValueError("Önce ekibe en az bir uzman ekleyin.")
        m = d.members[0]
        tid = f"t{len(d.tasks) + 1}"
        while any(t.id == tid for t in d.tasks):
            tid += "x"
        d.tasks.append(DraftTask(tid, m.temp_id, m.name, m.role, "Yeni alt görev tanımı", []))
        d.source = "manual"
        self._render_draft()
        self.dag_tree.selection_set(tid)
        self.edit_draft_task()

    def edit_draft_task(self):
        if self.current_draft is None:
            raise ValueError("Önce plan oluşturun.")
        sel = self.dag_tree.selection()
        if not sel:
            raise ValueError("Düzenlemek için bir görev seçin.")
        tid = sel[0]
        d = self.current_draft
        task = next((t for t in d.tasks if t.id == tid), None)
        if task is None:
            return

        dialog, card = self.app.dialog_shell(f"Görev Düzenle · {task.id}")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        member_labels = [f"{m.name} ({m.role} · {m.model})" for m in d.members]
        cur_idx = next((i for i, m in enumerate(d.members) if m.temp_id == task.member_id), 0)
        mem_var = tk.StringVar(value=member_labels[cur_idx])
        deps_var = tk.StringVar(value=", ".join(task.depends_on))

        ttk.Label(body, text="Atanan Çalışan").pack(anchor="w")
        mem_box = ttk.Combobox(body, textvariable=mem_var, values=member_labels, state="readonly", width=46)
        mem_box.pack(fill="x", pady=(2, 8))
        ttk.Label(body, text="Bağımlı Olduğu Görev ID'leri (virgülle, boş = PARALEL)").pack(anchor="w")
        ttk.Entry(body, textvariable=deps_var).pack(fill="x", pady=(2, 8))
        ttk.Label(body, text="Görev Talimatı").pack(anchor="w")
        txt = self.app.text(body, 5, expand=False)
        txt.insert("1.0", task.task)

        def save():
            m = d.members[member_labels.index(mem_var.get())]
            new_deps = [x.strip() for x in deps_var.get().split(",") if x.strip() and x.strip() != task.id]
            old_state = (task.member_id, task.agent_name, task.role, task.task, list(task.depends_on))
            task.member_id, task.agent_name, task.role = m.temp_id, m.name, m.role
            task.task = txt.get("1.0", "end-1c").strip() or task.task
            task.depends_on = new_deps
            try:
                d.validate()
            except ValueError as exc:
                task.member_id, task.agent_name, task.role, task.task, task.depends_on = old_state
                messagebox.showwarning("DAG Hatası", str(exc), parent=dialog)
                return
            d.source = "manual"
            self._render_draft()
            dialog.destroy()

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Vazgeç", command=dialog.destroy).pack(side="left")
        ttk.Button(footer, text="Kaydet", style="Accent.TButton", command=save).pack(side="right")
        self.app.show_dialog(dialog, mem_box)

    def remove_draft_task(self):
        if self.current_draft is None:
            raise ValueError("Önce plan oluşturun.")
        sel = self.dag_tree.selection()
        if not sel:
            raise ValueError("Silinecek görevi seçin.")
        tid = sel[0]
        d = self.current_draft
        d.tasks = [t for t in d.tasks if t.id != tid]
        for t in d.tasks:
            t.depends_on = [dep for dep in t.depends_on if dep != tid]
        d.source = "manual"
        self._render_draft()

    # =====================================================================
    # LAUNCH & PARALLEL EXECUTION
    # =====================================================================
    def _confirm_consent(self, team: list[AgentBinding]) -> ExecutionConsent | None:
        accounts = {a.id: a for a in self._all_accounts()}
        used = []
        paid_accounts = []
        non_mock = False
        for m in team:
            acc = accounts.get(m.account_id)
            if not acc:
                raise ValueError(f"{m.name} için hesap bulunamadı.")
            if acc.kind is not ProviderKind.MOCK:
                non_mock = True
                if not self.enabled:
                    raise ValueError("İzole test modunda dış sağlayıcı çağrısı kapalı (Mock kullanın).")
            if acc.is_paid_api:
                paid_accounts.append(acc)
            sk = f" | Skill: {', '.join(s['name'] for s in m.skills)}" if m.skills else ""
            used.append(f"• {m.name} ({m.role}) → {acc.label} / {m.model}{sk}")

        if non_mock:
            paid_note = (
                "\n\nDİKKAT: Ekipte ÜCRETLİ API hesabı var (" + ", ".join(a.label for a in paid_accounts) + ")."
                if paid_accounts
                else "\n\nÜcretli API kullanılmıyor (abonelik CLI / ücretsiz / yerel)."
            )
            ok = messagebox.askyesno(
                "Çoklu AI Ofis · Paralel Çalıştırma Onayı",
                "Planlanan karma ekip paralel DAG motorunda başlatılacak:\n\n" + "\n".join(used) + paid_note + "\n\nOnaylıyor musunuz?",
                parent=self.app.root,
            )
            if not ok:
                return None

        return ExecutionConsent(
            allowed_accounts=frozenset(m.account_id for m in team),
            allow_paid_api=bool(paid_accounts),
            allow_native_cli_tools=False,
            max_calls=40,
            expires_at=time.time() + 1800,
            confirmed_by_user=True,
        )

    def start_plan(self):
        if self.thread and self.thread.is_alive():
            raise ValueError("Zaten çalışan bir görev var.")
        if self.current_draft is None:
            self.run_local_planner()
            if self.current_draft is None:
                return
        self.current_draft.max_revisions = int(self.rev_var.get())
        self.current_draft.validate()
        bindings, prebuilt_tasks = materialize_plan(self.app.office, self.project, self.current_draft)
        consent = self._confirm_consent(bindings)
        if consent is None:
            return
        job_id = self.orchestrator.create_job(
            self.project,
            self.current_draft.goal,
            bindings,
            reference=self.current_draft.reference,
            autonomy=int(self.app.auto.get()),
            max_revisions=self.current_draft.max_revisions,
            prebuilt_tasks=prebuilt_tasks,
        )
        self._stream_buffers[job_id] = []
        self.app.refresh()
        self.show_view("live")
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
        self.status_pill.set_status("ÇALIŞIYOR", "info")
        self.status_var.set(f"Paralel DAG görevi yürütülüyor ({job_id[:8]})…")

        def on_stream(jid: str, nid: str, aname: str, ev: TurnEvent):
            self.events.put(("stream", (jid, nid, aname, ev)))

        def worker():
            try:
                state = self.orchestrator.run(job_id, consent, cancel_event=self.cancel_event, on_stream=on_stream)
                self.events.put(("job_done", (job_id, state)))
            except Exception as exc:
                self.events.put(("job_err", (job_id, str(exc))))

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    # =====================================================================
    # LIVE VIEW RENDERING & STAGED FILE ARTIFACTS
    # =====================================================================
    def refresh_jobs(self, select_id: str | None = None):
        if not self.project:
            return
        jobs = self.orchestrator.list_jobs(self.project)
        old = select_id or self.job_map.get(self.job_var.get())
        self.job_map = {f"{j['id'][:8]} · {j['state']} · {j['goal'][:45]}": j["id"] for j in jobs}
        self.job_box.configure(values=list(self.job_map))
        chosen = next((k for k, v in self.job_map.items() if v == old), next(iter(self.job_map), ""))
        self.job_var.set(chosen)
        self.render_selected_job()

    def render_selected_job(self):
        if self._rendering_job:
            return
        self._rendering_job = True
        try:
            job_id = self.job_map.get(self.job_var.get())
            prev_sel = self.node_tree.selection()
            self.node_tree.delete(*self.node_tree.get_children())
            if not job_id:
                self.artifact_btn.configure(text="Dosya Çıktıları (0)")
                self.app.set_text(self.stream_log, "Henüz çalışan görev yok. '1 · Görev & Ekip Planı' sekmesinden plan oluşturup başlatın.")
                return

            job = self.orchestrator.get_job(job_id)
            agents = {a["id"]: a for a in json.loads(job["agents"])}
            nodes = self.orchestrator.nodes(job_id)
            arts = self.orchestrator.artifacts(job_id)
            self.artifact_btn.configure(text=f"Dosya Çıktıları ({len(arts)})")

            filter_opts = ["Tümü (Özet + Canlı Akış)"]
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
                filter_opts.append(f"{n['node_id']} · {aname}")
            if prev_sel and self.node_tree.exists(prev_sel[0]):
                self.node_tree.selection_set(prev_sel[0])

            self.node_filter_box.configure(values=filter_opts)
            if self.node_filter_var.get() not in filter_opts:
                self.node_filter_var.set(filter_opts[0])

            selected_filter = self.node_filter_var.get()
            tree_sel = self.node_tree.selection()
            chosen_node_id = None
            if selected_filter != "Tümü (Özet + Canlı Akış)":
                chosen_node_id = selected_filter.split(" · ", 1)[0]
            elif tree_sel:
                chosen_node_id = tree_sel[0]

            lines = [f"Görev [{job['state']}] · Tur {job['round']}/{job['max_revisions']} · Üretilen dosya: {len(arts)}", f"Hedef: {job['goal']}"]
            if job["detail"]:
                lines.append(job["detail"])
            for n in nodes:
                if chosen_node_id and n["node_id"] != chosen_node_id:
                    continue
                aname = agents.get(n["agent_id"], {}).get("name", n["agent_id"])
                lines.append(f"\n── {n['node_id']} | {aname} ({n['model']}) [{n['state']}] ──")
                if n["answer"]:
                    lines.append(n["answer"])
            live_buf = self._stream_buffers.get(job_id)
            if live_buf and job["state"] == "running" and not chosen_node_id:
                lines.append("\n── CANLI AKIŞ ──\n" + "".join(live_buf[-200:]))
            self.app.set_text(self.stream_log, "\n".join(lines))
        finally:
            self._rendering_job = False

    def open_artifacts_dialog(self):
        job_id = self.job_map.get(self.job_var.get())
        if not job_id:
            raise ValueError("Önce bir görev seçin.")
        arts = self.orchestrator.artifacts(job_id)
        if not arts:
            raise ValueError("Bu görevde ajanların ürettiği <<<FILE:...>>> dosya çıktısı bulunmuyor.")

        dialog, card = self.app.dialog_shell("Üretilen Dosyalar · Diff & Projeye Uygula")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        tree = ttk.Treeview(body, columns=("path", "bytes", "state"), show="headings", height=5, selectmode="extended")
        for col, title, w in (("path", "Dosya Yolu", 320), ("bytes", "Boyut", 80), ("state", "Durum", 100)):
            tree.heading(col, text=title)
            tree.column(col, width=w)
        tree.pack(fill="x", pady=(0, 6))
        diff_box = self.app.text(body, 14, read=True, bg="#191a1c", mono=True, wrap="none")

        def render_list():
            tree.delete(*tree.get_children())
            for a in self.orchestrator.artifacts(job_id):
                sz = f"{len(a['content'].encode('utf-8'))} B"
                tree.insert("", "end", iid=a["path"], values=(a["path"], sz, "Uygulandı" if a["published"] else "Aday"))
            children = tree.get_children()
            if children:
                tree.selection_set(children[0])
                show_diff()

        def show_diff(_=None):
            sel = tree.selection()
            if not sel:
                return
            dtxt = self.orchestrator.artifact_diff(job_id, sel[0], self.app.workspace, self.project)
            self.app.set_text(diff_box, dtxt)

        def apply_selected(all_files=False):
            paths = list(tree.get_children()) if all_files else list(tree.selection())
            if not paths:
                messagebox.showwarning("Dosya Uygula", "Önce dosya seçin.", parent=dialog)
                return
            if not messagebox.askyesno(
                "Projeye Uygula",
                f"{len(paths)} dosya mevcut çalışma alanına yazılacak:\n" + "\n".join(f"• {p}" for p in paths[:10]) + "\n\nOnaylıyor musunuz?",
                parent=dialog,
            ):
                return
            written = self.orchestrator.publish_artifacts(job_id, paths, self.app.workspace, self.project)
            self.app.refresh_files(True)
            render_list()
            messagebox.showinfo("Uygulandı", f"{len(written)} dosya çalışma alanına yazıldı.", parent=dialog)

        tree.bind("<<TreeviewSelect>>", show_diff)
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Kapat", command=dialog.destroy).pack(side="left")
        ttk.Button(footer, text="Seçileni Uygula", command=lambda: apply_selected(False)).pack(side="right", padx=(6, 0))
        ttk.Button(footer, text="Tümünü Uygula", style="Accent.TButton", command=lambda: apply_selected(True)).pack(side="right")
        render_list()
        self.app.show_dialog(dialog, tree)

    def export_job_report(self):
        job_id = self.job_map.get(self.job_var.get())
        if not job_id:
            raise ValueError("Önce bir görev seçin.")
        name = simpledialog.askstring("Raporu Kaydet", "Yeni rapor dosya adı:", initialvalue=f"dag-{job_id[:8]}.md", parent=self.app.root)
        if not name:
            return
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "report.md"
            src.write_text(self.stream_log.get("1.0", "end-1c"), encoding="utf-8")
            self.app.workspace.import_file(self.project, src, name)
        self.app.refresh_files(True)

    # =====================================================================
    # PROVIDERS VIEW ACTIONS
    # =====================================================================
    def scan_local(self):
        self.status_pill.set_status("TARANIYOR", "info")
        self.status_var.set("Antigravity (agy), Codex, Gemini, Claude CLI ve Ollama taranıyor…")

        def worker():
            found = self.registry.detect_local()
            self.events.put(("scan_done", found))

        threading.Thread(target=worker, daemon=True).start()

    def add_detected(self):
        if not self.detected_cache:
            self.detected_cache = self.registry.detect_local()
        to_add = {kind: info.get("display_path", "") for kind, info in self.detected_cache.items() if info.get("installed")}
        added = self.vault.ensure_detected_accounts(to_add)
        self.refresh_accounts()
        self.status_var.set(f"{len(added)} yeni yerel sağlayıcı hesabı eklendi." if added else "Yeni eklenecek kurulu CLI bulunamadı.")

    def open_add_account(self):
        dialog, card = self.app.dialog_shell("Yeni Sağlayıcı Hesabı Ekle")
        body = ttk.Frame(card, padding=14)
        body.pack(fill="both", expand=True)

        kind_choices = [k for k in ProviderKind if k is not ProviderKind.MOCK]
        kind_names = [KIND_LABELS[k] for k in kind_choices]
        kind_var = tk.StringVar(value=kind_names[0])
        label_var = tk.StringVar()
        billing_var = tk.StringVar()
        secret_var = tk.StringVar()
        path_var = tk.StringVar()
        model_var = tk.StringVar()
        conc_var = tk.StringVar(value="2")
        calls_var = tk.StringVar(value="200")
        usd_var = tk.StringVar(value="0.0")

        def row(title, widget):
            f = ttk.Frame(body)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=title, width=22).pack(side="left")
            widget.pack(side="left", fill="x", expand=True)

        kind_box = ttk.Combobox(body, textvariable=kind_var, values=kind_names, state="readonly")
        row("Sağlayıcı türü", kind_box)
        row("Hesap etiketi", ttk.Entry(body, textvariable=label_var))
        row("Faturalama modu", ttk.Combobox(body, textvariable=billing_var, values=[b.value for b in BillingMode if b is not BillingMode.MOCK], state="readonly"))
        row("API anahtarı (yalnız API)", ttk.Entry(body, textvariable=secret_var, show="*"))
        row("CLI yolu / Ollama URL", ttk.Entry(body, textvariable=path_var))
        row("Varsayılan model", ttk.Entry(body, textvariable=model_var))
        row("Eşzamanlılık (1–8)", ttk.Entry(body, textvariable=conc_var))
        row("Günlük çağrı tavanı", ttk.Entry(body, textvariable=calls_var))
        row("Günlük USD tavanı", ttk.Entry(body, textvariable=usd_var))

        def on_kind(_=None):
            k = kind_choices[kind_names.index(kind_var.get())]
            bm = default_billing_mode(k)
            billing_var.set(bm.value)
            label_var.set(KIND_SHORT[k])
            if k is ProviderKind.ANTIGRAVITY_CLI:
                model_var.set("gemini-4-neon-high")
            elif k is ProviderKind.CODEX_CLI:
                model_var.set("gpt-5.4")
            elif k is ProviderKind.CLAUDE_CLI:
                model_var.set("sonnet")
            elif k is ProviderKind.GEMINI_CLI:
                model_var.set("gemini-2.5-pro")
            usd_var.set("5.0" if bm is BillingMode.API_BUDGETED else "0.0")

        kind_box.bind("<<ComboboxSelected>>", on_kind)
        on_kind()

        def save():
            try:
                k = kind_choices[kind_names.index(kind_var.get())]
                is_api = k in (ProviderKind.OPENAI_API, ProviderKind.GEMINI_API, ProviderKind.ANTHROPIC_API)
                self.vault.add_account(
                    label=label_var.get().strip(),
                    kind=k,
                    billing_mode=BillingMode(billing_var.get()),
                    secret=secret_var.get().strip() if is_api else None,
                    cli_path=path_var.get().strip() if k.value.endswith("_cli") else "",
                    base_url=path_var.get().strip() if k is ProviderKind.OLLAMA_LOCAL else "",
                    default_model=model_var.get().strip(),
                    max_concurrency=int(conc_var.get()),
                    max_daily_calls=int(calls_var.get()),
                    max_daily_usd=float(usd_var.get()),
                )
                self.refresh_accounts()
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
        self.status_pill.set_status("KONTROL", "info")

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
        if messagebox.askyesno("Hesabı Sil", "Seçili hesap kasadan silinsin mi?", parent=self.app.root):
            self.vault.delete_account(sel[0])
            self.refresh_accounts()

    # =====================================================================
    # EVENT QUEUE POLLING
    # =====================================================================
    def poll(self):
        if self.closed:
            return
        needs_render = False
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "scan_done":
                    self.detected_cache = payload
                    lines = ["Yerel CLI & Antigravity Tarama Sonucu (model çağrısı yapılmadı):"]
                    for pk, info in payload.items():
                        installed = bool(info.get("installed"))
                        if pk in self._cli_rows:
                            pill, lbl = self._cli_rows[pk]
                            pill.set_status("KURULU" if installed else "YOK", "ok" if installed else "muted")
                            lbl.configure(
                                text=f"{info.get('version') or 'kurulu'} · {info.get('display_path') or ''}"
                                if installed
                                else f"Kurulu değil — Kurulum: {info.get('install_hint', '')}"
                            )
                        lines.append(f"• {KIND_LABELS[pk]}: {'KURULU' if installed else 'YOK'} | {info.get('version') or '—'}")
                    self.app.set_text(self.provider_log, "\n".join(lines))
                    self.status_pill.set_status("HAZIR", "ok")
                    self.status_var.set("Yerel tarama tamamlandı. 'Bulunanları Hesaplara Ekle' ile kaydedebilirsin.")
                elif kind == "health_done":
                    acc_id, health, models = payload
                    self.model_cache[acc_id] = models
                    self.refresh_accounts()
                    lines = [
                        f"Durum: {'OK' if health.ok else 'HATA'} — {health.detail}",
                        f"Sürüm: {health.version or '—'} | Yol: {health.binary_path or '—'}",
                    ]
                    usage_rows = (health.diagnostics or {}).get("usage") or []
                    if usage_rows:
                        lines.append("Canlı Kota Durumu:")
                        for ur in usage_rows:
                            lines.append(f"  • {ur['bucket']} · {ur['window']}: {ur['remaining']} kalan (reset: {ur['reset_at'] or '—'})")
                    lines.append(f"Modeller ({len(models)}):")
                    lines.extend(f"  - {m.id} ({', '.join(m.efforts)})" for m in models[:40])
                    self.app.set_text(self.provider_log, "\n".join(lines))
                    self.status_pill.set_status("OK" if health.ok else "HATA", "ok" if health.ok else "err")
                    self.status_var.set(health.detail)
                elif kind == "health_err":
                    self.app.set_text(self.provider_log, "Tanılama hatası: " + str(payload))
                    self.status_pill.set_status("HATA", "err")
                elif kind == "plan_ready":
                    draft, auto_go = payload
                    self.current_draft = draft
                    self._render_draft()
                    self.status_pill.set_status("PLAN HAZIR", "ok")
                    self.status_var.set("Yönetici AI ekip ve paralel DAG planını oluşturdu.")
                    if auto_go:
                        self._guard(self.start_plan)
                elif kind == "plan_err":
                    self.status_pill.set_status("HATA", "err")
                    self.status_var.set("Yönetici planlama hatası: " + str(payload))
                    messagebox.showwarning("Yönetici Planlayıcı", str(payload), parent=self.app.root)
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
                    tone = "ok" if st == "completed" else "warn" if st in ("quota_paused", "needs_review") else "err"
                    self.status_pill.set_status(st.upper(), tone)
                    self.status_var.set(f"Çoklu-ajan görevi bitti: {st} ({jid[:8]})")
                    self.refresh_jobs(select_id=jid)
                elif kind == "job_err":
                    jid, err = payload
                    self.status_pill.set_status("HATA", "err")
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
