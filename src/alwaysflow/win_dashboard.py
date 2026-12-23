"""AlwaysFlow API Status, Free/Paid Classifier & Token Optimizer Dashboard."""

from __future__ import annotations

import asyncio
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from PIL import Image, ImageTk

from .config import Config
from .providers.openrouter import list_models as fetch_openrouter_models
from .token_opt import (
    CURATED_MODELS,
    QuotaStatus,
    describe_model_api,
    fetch_openrouter_quota,
    get_token_budget,
    summarize_runs,
)
from .win_orb import alwaysflow_asset


def _fmt_tok(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


class AlwaysFlowDashboard:
    """Floating dark-mode Dashboard showing active APIs, Free/Paid pricing, and token savings."""

    def __init__(
        self,
        parent: tk.Tk,
        cfg: Config,
        *,
        token_saver_getter: Callable[[], bool],
        on_toggle_token_saver: Callable[[bool], None],
        on_select_model: Callable[[str], None],
        confirmations_getter: Callable[[], bool] | None = None,
        on_toggle_confirmations: Callable[[bool], None] | None = None,
    ) -> None:
        self.parent = parent
        self.cfg = cfg
        self._token_saver_getter = token_saver_getter
        self._on_toggle_token_saver = on_toggle_token_saver
        self._on_select_model = on_select_model
        self._confirmations_getter = confirmations_getter or (lambda: bool(cfg.confirmations))
        self._on_toggle_confirmations = on_toggle_confirmations

        self.win: tk.Toplevel | None = None
        self._logo_tk = None
        self._live_pricing: dict[str, tuple[float, float, float]] = {}
        self._live_catalog: list[tuple[str, str, str, bool]] = []
        self._filter_mode = "curated"  # "curated" | "free" | "all"
        self._active_tab = "models"  # "models" | "runs"
        self._loading_catalog = False
        self._quota: QuotaStatus | None = None

    def set_quota(self, quota: QuotaStatus | None) -> None:
        self._quota = quota
        self.refresh()

    def show(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            self.refresh()
            return
        self._build_window()
        self.refresh()
        self._fetch_quota_bg()

    def _fetch_quota_bg(self) -> None:
        def worker() -> None:
            q = fetch_openrouter_quota(
                self.cfg.api_key("openrouter"),
                self.cfg.base_url("openrouter") or "https://openrouter.ai/api/v1",
            )
            if q is not None:
                self._quota = q
                try:
                    self.parent.after(0, self.refresh)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _build_window(self) -> None:
        win = tk.Toplevel(self.parent)
        win.title("AlwaysFlow · API, Free/Paid & Token Optimizer Dashboard")
        win.geometry("820x610")
        win.configure(bg="#0b1120")
        win.attributes("-topmost", False)
        ico = alwaysflow_asset("alwaysflow.ico")
        if ico is not None:
            try:
                win.iconbitmap(default=str(ico))
            except Exception:
                pass
        win.protocol("WM_DELETE_WINDOW", self._on_close)
        self.win = win

        # Configure ttk dark styling once per Toplevel
        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "AF.Treeview",
            background="#0f172a",
            foreground="#e2e8f0",
            fieldbackground="#0f172a",
            borderwidth=0,
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            "AF.Treeview.Heading",
            background="#1e293b",
            foreground="#93c5fd",
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
        )
        style.map("AF.Treeview", background=[("selected", "#1d4ed8")], foreground=[("selected", "#ffffff")])

        # Top header
        hdr = tk.Frame(win, bg="#0f172a", highlightbackground="#1e293b", highlightthickness=1)
        hdr.pack(fill="x", padx=12, pady=(12, 8))

        logo_png = alwaysflow_asset("alwaysflow_logo.png")
        if logo_png is not None:
            try:
                im = Image.open(logo_png).convert("RGBA").resize((36, 36), Image.Resampling.LANCZOS)
                self._logo_tk = ImageTk.PhotoImage(im)
            except Exception:
                self._logo_tk = None
        if self._logo_tk is not None:
            tk.Label(hdr, image=self._logo_tk, bg="#0f172a").pack(side="left", padx=(12, 8), pady=8)

        title_box = tk.Frame(hdr, bg="#0f172a")
        title_box.pack(side="left", pady=8)
        tk.Label(
            title_box,
            text="AlwaysFlow Dashboard",
            fg="#f8fafc",
            bg="#0f172a",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="Live API Inspector · Free vs Paid Status · Token Optimizer",
            fg="#94a3b8",
            bg="#0f172a",
            font=("Segoe UI", 8),
        ).pack(anchor="w")

        btn_bar = tk.Frame(hdr, bg="#0f172a")
        btn_bar.pack(side="right", padx=12)

        self.eco_btn = tk.Button(
            btn_bar,
            text="Token Saver: ON",
            command=self._handle_eco_toggle,
            bg="#065f46",
            fg="#6ee7b7",
            activebackground="#047857",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.eco_btn.pack(side="left", padx=(0, 6))

        self.auto_btn = tk.Button(
            btn_bar,
            text="Mode: Auto",
            command=self._handle_auto_toggle,
            bg="#064e3b",
            fg="#6ee7b7",
            activebackground="#065f46",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.auto_btn.pack(side="left", padx=(0, 6))

        tk.Button(
            btn_bar,
            text="Refresh",
            command=self.refresh,
            bg="#1e293b",
            fg="#e2e8f0",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left")

        # Active API & Pipeline card
        api_card = tk.Frame(win, bg="#0f172a", highlightbackground="#334155", highlightthickness=1)
        api_card.pack(fill="x", padx=12, pady=(0, 8))
        self.api_title_lbl = tk.Label(
            api_card,
            text="",
            fg="#f8fafc",
            bg="#0f172a",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.api_title_lbl.pack(fill="x", padx=12, pady=(8, 2))
        self.api_meta_lbl = tk.Label(
            api_card,
            text="",
            fg="#cbd5e1",
            bg="#0f172a",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.api_meta_lbl.pack(fill="x", padx=12, pady=(0, 2))
        self.api_sub_lbl = tk.Label(
            api_card,
            text="",
            fg="#94a3b8",
            bg="#0f172a",
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.api_sub_lbl.pack(fill="x", padx=12, pady=(0, 8))

        # 4 KPI Cards
        kpi_row = tk.Frame(win, bg="#0b1120")
        kpi_row.pack(fill="x", padx=12, pady=(0, 8))
        self.kpi_labels: dict[str, tuple[tk.Label, tk.Label]] = {}
        for key, heading, accent in (
            ("runs", "TASKS & TURNS", "#93c5fd"),
            ("used", "TOKENS USED", "#e2e8f0"),
            ("saved", "TOKENS SAVED", "#34d399"),
            ("cost", "EST. API SPEND", "#fbbf24"),
        ):
            card = tk.Frame(kpi_row, bg="#0f172a", highlightbackground="#1e293b", highlightthickness=1)
            card.pack(side="left", fill="both", expand=True, padx=(0 if key == "runs" else 6, 0))
            tk.Label(card, text=heading, fg="#64748b", bg="#0f172a", font=("Segoe UI", 8, "bold")).pack(
                anchor="w", padx=10, pady=(8, 2)
            )
            val = tk.Label(card, text="—", fg=accent, bg="#0f172a", font=("Segoe UI", 13, "bold"))
            val.pack(anchor="w", padx=10)
            sub = tk.Label(card, text="", fg="#94a3b8", bg="#0f172a", font=("Segoe UI", 8))
            sub.pack(anchor="w", padx=10, pady=(0, 8))
            self.kpi_labels[key] = (val, sub)

        # Tabs + filter bar
        tab_bar = tk.Frame(win, bg="#0b1120")
        tab_bar.pack(fill="x", padx=12, pady=(2, 6))

        self.tab_models_btn = tk.Button(
            tab_bar,
            text="Models & Free/Paid APIs",
            command=lambda: self._switch_tab("models"),
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.tab_models_btn.pack(side="left", padx=(0, 6))

        self.tab_runs_btn = tk.Button(
            tab_bar,
            text="Run Logs & Token Breakdown",
            command=lambda: self._switch_tab("runs"),
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.tab_runs_btn.pack(side="left")

        self.catalog_status_lbl = tk.Label(tab_bar, text="", fg="#94a3b8", bg="#0b1120", font=("Segoe UI", 8))
        self.catalog_status_lbl.pack(side="right")

        # Tab Container
        self.body_frame = tk.Frame(win, bg="#0b1120")
        self.body_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self._build_models_tab()
        self._build_runs_tab()
        self._switch_tab("models")

    def _build_models_tab(self) -> None:
        f = tk.Frame(self.body_frame, bg="#0b1120")
        self.models_tab = f

        ctrl = tk.Frame(f, bg="#0b1120")
        ctrl.pack(fill="x", pady=(0, 6))

        for mode, lbl in (("curated", "Presets"), ("free", "Free ($0) Only"), ("all", "All Catalog")):
            tk.Button(
                ctrl,
                text=lbl,
                command=lambda m=mode: self._set_filter(m),
                bg="#1e293b",
                fg="#cbd5e1",
                activebackground="#334155",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                font=("Segoe UI", 8, "bold"),
                padx=8,
                pady=3,
                cursor="hand2",
            ).pack(side="left", padx=(0, 6))

        self.fetch_btn = tk.Button(
            ctrl,
            text="Fetch Live OpenRouter Free/Paid List",
            command=self._load_live_catalog,
            bg="#1d4ed8",
            fg="#ffffff",
            activebackground="#2563eb",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=3,
            cursor="hand2",
        )
        self.fetch_btn.pack(side="left", padx=(4, 0))

        tk.Button(
            ctrl,
            text="Use Selected Model",
            command=self._apply_selected_model,
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=3,
            cursor="hand2",
        ).pack(side="right")

        cols = ("name", "spec", "api", "tier", "in_price", "out_price", "key")
        tree = ttk.Treeview(f, columns=cols, show="headings", style="AF.Treeview")
        for cid, heading, w in (
            ("name", "Model", 170),
            ("spec", "Spec / ID", 220),
            ("api", "API Provider", 110),
            ("tier", "Free / Paid", 90),
            ("in_price", "$/1M In", 65),
            ("out_price", "$/1M Out", 65),
            ("key", "Key Status", 70),
        ):
            tree.heading(cid, text=heading)
            tree.column(cid, width=w, anchor="w")
        sb = ttk.Scrollbar(f, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="top", fill="both", expand=True)
        # Re-pack properly with scrollbar beside tree
        tree.pack_forget()
        tree_wrap = tk.Frame(f, bg="#0f172a")
        tree_wrap.pack(fill="both", expand=True)
        tree.pack(in_=tree_wrap, side="left", fill="both", expand=True)
        sb.pack(in_=tree_wrap, side="right", fill="y")
        tree.bind("<Double-1>", lambda _e: self._apply_selected_model())
        self.models_tree = tree

        # Custom model entry bar
        custom = tk.Frame(f, bg="#0f172a")
        custom.pack(fill="x", pady=(6, 0))
        tk.Label(custom, text="Custom spec:", fg="#94a3b8", bg="#0f172a", font=("Segoe UI", 8)).pack(
            side="left", padx=(8, 6), pady=6
        )
        self.custom_var = tk.StringVar()
        ent = tk.Entry(
            custom,
            textvariable=self.custom_var,
            bg="#1e293b",
            fg="#f8fafc",
            insertbackground="#22c55e",
            relief="flat",
            font=("Segoe UI", 9),
        )
        ent.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)
        tk.Button(
            custom,
            text="Apply Model",
            command=self._apply_custom_model,
            bg="#334155",
            fg="#f8fafc",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=3,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))

    def _build_runs_tab(self) -> None:
        f = tk.Frame(self.body_frame, bg="#0b1120")
        self.runs_tab = f
        cols = ("task", "model", "tier", "turns", "in_tok", "out_tok", "cached", "saved", "cost", "status")
        tree = ttk.Treeview(f, columns=cols, show="headings", style="AF.Treeview")
        for cid, heading, w in (
            ("task", "Task", 210),
            ("model", "Model / API", 160),
            ("tier", "Free?", 75),
            ("turns", "Turns", 45),
            ("in_tok", "In Tok", 65),
            ("out_tok", "Out Tok", 60),
            ("cached", "Cached", 55),
            ("saved", "Saved", 60),
            ("cost", "Cost ($)", 65),
            ("status", "Status", 70),
        ):
            tree.heading(cid, text=heading)
            tree.column(cid, width=w, anchor="w")
        sb = ttk.Scrollbar(f, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.runs_tree = tree

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        if tab == "models":
            self.runs_tab.pack_forget()
            self.models_tab.pack(fill="both", expand=True)
            self.tab_models_btn.configure(bg="#1d4ed8", fg="#ffffff")
            self.tab_runs_btn.configure(bg="#1e293b", fg="#94a3b8")
        else:
            self.models_tab.pack_forget()
            self.runs_tab.pack(fill="both", expand=True)
            self.tab_runs_btn.configure(bg="#1d4ed8", fg="#ffffff")
            self.tab_models_btn.configure(bg="#1e293b", fg="#94a3b8")

    def _set_filter(self, mode: str) -> None:
        self._filter_mode = mode
        if mode in {"free", "all"} and not self._live_catalog and not self._loading_catalog:
            self._load_live_catalog()
        self._populate_models_tree()

    def _handle_eco_toggle(self) -> None:
        cur = bool(self._token_saver_getter())
        self._on_toggle_token_saver(not cur)
        self.refresh()

    def _handle_auto_toggle(self) -> None:
        cur = bool(self._confirmations_getter())
        if self._on_toggle_confirmations is not None:
            self._on_toggle_confirmations(not cur)
        else:
            self.cfg.confirmations = not cur
        self.refresh()

    def _apply_selected_model(self) -> None:
        sel = self.models_tree.selection()
        if not sel:
            return
        vals = self.models_tree.item(sel[0], "values")
        if len(vals) >= 2 and vals[1]:
            self._on_select_model(str(vals[1]))
            self.refresh()

    def _apply_custom_model(self) -> None:
        spec = self.custom_var.get().strip()
        if spec:
            self._on_select_model(spec)
            self.refresh()

    def _load_live_catalog(self) -> None:
        if self._loading_catalog:
            return
        self._loading_catalog = True
        self.catalog_status_lbl.configure(text="Fetching live OpenRouter models...", fg="#38bdf8")

        def worker() -> None:
            rows: list[tuple[str, str, str, bool]] = []
            pricing: dict[str, tuple[float, float, float]] = {}
            err = ""
            try:
                base = self.cfg.base_url("openrouter") or "https://openrouter.ai/api/v1"
                data = asyncio.run(fetch_openrouter_models(base))
                for m in data:
                    mid = str(m.get("id") or "")
                    if not mid:
                        continue
                    mods = (m.get("architecture") or {}).get("input_modalities") or []
                    is_vis = "image" in mods
                    pr = m.get("pricing") or {}
                    try:
                        in_p = float(pr.get("prompt") or 0.0) * 1_000_000
                        out_p = float(pr.get("completion") or 0.0) * 1_000_000
                        cache_p = float(pr.get("input_cache_read") or pr.get("prompt") or 0.0) * 1_000_000
                    except (TypeError, ValueError):
                        in_p = out_p = cache_p = 0.0
                    spec = f"openrouter:{mid}"
                    pricing[spec] = (in_p, out_p, cache_p)
                    pricing[mid] = (in_p, out_p, cache_p)
                    if is_vis or mid.endswith(":free") or mid == "openrouter/free":
                        name = str(m.get("name") or mid)[:42]
                        rows.append((name, spec, "Live Catalog", is_vis))
            except Exception as exc:
                err = str(exc)[:80]

            def apply() -> None:
                self._loading_catalog = False
                if self.win is None or not self.win.winfo_exists():
                    return
                if err:
                    self.catalog_status_lbl.configure(text=f"Catalog fetch error: {err}", fg="#f87171")
                    return
                self._live_pricing.update(pricing)
                self._live_catalog = rows
                free_cnt = sum(
                    1 for _, sp, _, vis in rows if vis and (self._live_pricing.get(sp, (1,))[0] == 0.0)
                )
                self.catalog_status_lbl.configure(
                    text=f"Live catalog loaded: {len(rows)} vision/free models ({free_cnt} FREE vision)",
                    fg="#34d399",
                )
                self.refresh()

            try:
                self.parent.after(0, apply)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def refresh(self) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        eco = bool(self._token_saver_getter())
        ask_on = bool(self._confirmations_getter())
        budget = get_token_budget(eco, self.cfg)
        self.eco_btn.configure(
            text="Token Saver: ON (Eco)" if eco else "Token Saver: OFF",
            bg="#065f46" if eco else "#334155",
            fg="#6ee7b7" if eco else "#cbd5e1",
        )
        self.auto_btn.configure(
            text="Confirm: Ask" if ask_on else "Confirm: Auto",
            bg="#78350f" if ask_on else "#064e3b",
            fg="#fde68a" if ask_on else "#6ee7b7",
        )

        info = describe_model_api(self.cfg.provider, self.cfg, live_pricing=self._live_pricing)
        dec_info = describe_model_api(self.cfg.decider, self.cfg, live_pricing=self._live_pricing)
        price_str = (
            "FREE ($0.00)"
            if info.is_free
            else (
                f"${info.prompt_per_m:.2f}/1M in · ${info.completion_per_m:.2f}/1M out"
                if info.prompt_per_m is not None
                else "Paid API"
            )
        )
        key_txt = f"{info.key_env}: {'Ready' if info.key_ready else 'Missing'}"
        self.api_title_lbl.configure(
            text=f"Active Model: {info.spec}   [{info.tier} · {price_str}]",
            fg="#34d399" if info.is_free else "#f8fafc",
        )
        cache_txt = "Prompt Cache ON (90% read discount)" if info.supports_cache else "Standard Prompt"
        self.api_meta_lbl.configure(
            text=f"API: {info.vendor_name} ({info.base_url})  |  {key_txt}  |  {cache_txt}"
        )
        rate_part = ""
        if self._quota is not None:
            _, short_q, detail_q = self._quota.summary_for(self.cfg.provider)
            rate_part = f"  |  {short_q} ({detail_q})"
        self.api_sub_lbl.configure(
            text=(
                f"Decider: {dec_info.spec} ({dec_info.tier})  |  "
                f"Voice STT: {self.cfg.stt or 'Windows Speech (Offline FREE)'}{rate_part}"
            )
        )

        summary = summarize_runs(self.cfg.runs_dir, self.cfg, live_pricing=self._live_pricing)
        self.kpi_labels["runs"][0].configure(text=f"{summary['total_runs']} runs / {summary['total_turns']} turns")
        self.kpi_labels["runs"][1].configure(text="Logged telemetry runs")
        self.kpi_labels["used"][0].configure(text=_fmt_tok(summary["input_tokens"] + summary["output_tokens"]))
        self.kpi_labels["used"][1].configure(
            text=f"{_fmt_tok(summary['input_tokens'])} in · {_fmt_tok(summary['output_tokens'])} out"
        )
        self.kpi_labels["saved"][0].configure(text=_fmt_tok(summary["saved_tokens"]))
        cache_pct = (
            round(summary["cached_tokens"] * 100 / max(1, summary["input_tokens"]))
            if summary["input_tokens"] > 0
            else 0
        )
        self.kpi_labels["saved"][1].configure(text=f"{_fmt_tok(summary['cached_tokens'])} cached ({cache_pct}%)")
        self.kpi_labels["cost"][0].configure(text=f"${summary['total_cost_usd']:.4f}")
        self.kpi_labels["cost"][1].configure(text="Total estimated USD spend")

        self._populate_models_tree()
        self._populate_runs_tree(summary["runs"])

    def _populate_models_tree(self) -> None:
        self.models_tree.delete(*self.models_tree.get_children())
        seen_specs: set[str] = set()
        rows: list[tuple[str, str]] = []
        if self._filter_mode == "curated":
            rows.append((f"Current ({self.cfg.provider.split('/')[-1]})", self.cfg.provider))
            seen_specs.add(self.cfg.provider)
            for name, spec, _ in CURATED_MODELS:
                if spec not in seen_specs:
                    rows.append((name, spec))
                    seen_specs.add(spec)
        else:
            for name, spec, _ in CURATED_MODELS:
                if spec not in seen_specs:
                    rows.append((name, spec))
                    seen_specs.add(spec)
            for name, spec, _, _vis in self._live_catalog:
                if spec not in seen_specs:
                    rows.append((name, spec))
                    seen_specs.add(spec)

        for name, spec in rows:
            info = describe_model_api(spec, self.cfg, live_pricing=self._live_pricing)
            if self._filter_mode == "free" and not info.is_free:
                continue
            in_str = "$0" if info.is_free else (f"${info.prompt_per_m:.2f}" if info.prompt_per_m is not None else "?")
            out_str = "$0" if info.is_free else (f"${info.completion_per_m:.2f}" if info.completion_per_m is not None else "?")
            key_str = "Ready" if info.key_ready else f"Need {info.key_env}"
            self.models_tree.insert(
                "",
                "end",
                values=(name, spec, info.vendor_name, info.tier, in_str, out_str, key_str),
            )

    def _populate_runs_tree(self, runs) -> None:
        self.runs_tree.delete(*self.runs_tree.get_children())
        for r in runs:
            cost_s = "$0.0000" if r.cost_usd == 0.0 else (f"${r.cost_usd:.4f}" if r.cost_usd is not None else "—")
            self.runs_tree.insert(
                "",
                "end",
                values=(
                    r.task,
                    r.provider.split(":")[-1],
                    r.tier,
                    r.turns,
                    _fmt_tok(r.input_tokens),
                    _fmt_tok(r.output_tokens),
                    _fmt_tok(r.cached_tokens),
                    _fmt_tok(r.saved_tokens),
                    cost_s,
                    r.status,
                ),
            )

    def _on_close(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.withdraw()
