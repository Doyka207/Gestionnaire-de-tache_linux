"""Onglet Performances — Graphiques temps réel des composants et principaux consommateurs."""

from collections import deque
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from ..formatters import (
    format_bytes,
    format_freq,
    format_net_bits,
    format_percent,
    format_rate,
    format_uptime,
)
from ..models import SystemSnapshot
from .charts import LiveAreaChart, SparklineChart

_HISTORY_LEN = 60

_COLORS = {
    "cpu": "#3584e4",
    "memory": "#9141ac",
    "disk": "#26a269",
    "network": "#e66100",
    "gpu": "#c01c28",
}


class PerformanceView(Gtk.Box):
    """Windows Task Manager-style Performance tab with component sidebar & live graphs."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._selected_id: str = "cpu"
        self._last_snapshot: SystemSnapshot | None = None
        self._cpu_per_core_mode = False

        # Rolling histories (60 points)
        self._cpu_hist: deque[float] = deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN)
        self._core_hists: list[deque[float]] = []
        self._mem_hist: deque[float] = deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN)
        self._disk_hist: dict[str, deque[float]] = {}
        self._net_rx_hist: dict[str, deque[float]] = {}
        self._net_tx_hist: dict[str, deque[float]] = {}
        self._gpu_hist: dict[int, deque[float]] = {}

        self._sidebar_cards: dict[str, tuple[Gtk.Button, SparklineChart, Gtk.Label]] = {}
        self._core_charts: list[tuple[LiveAreaChart, Gtk.Label]] = []

        self._build_sidebar()
        self._build_detail_pane()

    def _build_sidebar(self) -> None:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(255, -1)
        scroll.set_vexpand(True)

        self.sidebar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.sidebar_box.set_margin_top(10)
        self.sidebar_box.set_margin_bottom(10)
        self.sidebar_box.set_margin_start(10)
        self.sidebar_box.set_margin_end(8)
        scroll.set_child(self.sidebar_box)

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        self.append(scroll)
        self.append(sep)

    def _build_detail_pane(self) -> None:
        scroll = Gtk.ScrolledWindow()
        scroll.set_hexpand(True)
        scroll.set_vexpand(True)
        self.append(scroll)

        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        pane.set_margin_top(14)
        pane.set_margin_bottom(16)
        pane.set_margin_start(18)
        pane.set_margin_end(18)
        scroll.set_child(pane)

        # Header
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        pane.append(hdr)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_col.set_hexpand(True)
        self.title_lbl = Gtk.Label(label="Processeur", xalign=0)
        self.title_lbl.add_css_class("title-2")
        self.subtitle_lbl = Gtk.Label(label="—", xalign=0)
        self.subtitle_lbl.add_css_class("dim-label")
        title_col.append(self.title_lbl)
        title_col.append(self.subtitle_lbl)
        hdr.append(title_col)

        self.cpu_mode_btn = Gtk.ToggleButton(label="Cœurs logiques")
        self.cpu_mode_btn.set_valign(Gtk.Align.CENTER)
        self.cpu_mode_btn.connect("toggled", self._on_cpu_mode_toggled)
        hdr.append(self.cpu_mode_btn)

        # Chart stack (single graph vs per-core grid)
        self.chart_stack = Gtk.Stack()
        self.chart_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.chart_stack.set_size_request(-1, 220)
        pane.append(self.chart_stack)

        chart_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        chart_card.add_css_class("clean-card")
        self.chart_legend = Gtk.Label(label="Utilisation (%) — 60 dernières secondes", xalign=0)
        self.chart_legend.add_css_class("dim-label")
        chart_card.append(self.chart_legend)

        self.main_chart = LiveAreaChart()
        chart_card.append(self.main_chart)
        self.chart_stack.add_named(chart_card, "single")

        self.cores_flow = Gtk.FlowBox()
        self.cores_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.cores_flow.set_max_children_per_line(6)
        self.cores_flow.set_min_children_per_line(2)
        self.cores_flow.set_column_spacing(8)
        self.cores_flow.set_row_spacing(8)
        cores_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        cores_wrap.add_css_class("clean-card")
        cores_wrap.append(self.cores_flow)
        self.chart_stack.add_named(cores_wrap, "cores")

        # Metrics grid card
        self.stats_flow = Gtk.FlowBox()
        self.stats_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.stats_flow.set_homogeneous(True)
        self.stats_flow.set_max_children_per_line(4)
        self.stats_flow.set_min_children_per_line(2)
        self.stats_flow.set_column_spacing(10)
        self.stats_flow.set_row_spacing(10)
        pane.append(self.stats_flow)

        # Extra card (e.g. Disk partitions or top consumers)
        self.extra_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.extra_box.add_css_class("clean-card")
        pane.append(self.extra_box)

        # Top consumers by application
        self.consumers_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.consumers_box.add_css_class("clean-card")
        pane.append(self.consumers_box)

    def select_component(self, target_prefix: str) -> None:
        """Select component by exact id or prefix ('cpu', 'memory', 'disk', 'network', 'gpu')."""
        if target_prefix in self._sidebar_cards:
            self._selected_id = target_prefix
        else:
            for cid in self._sidebar_cards:
                if cid.startswith(target_prefix):
                    self._selected_id = cid
                    break
        self._update_sidebar_selection()
        if self._last_snapshot:
            self._render_detail(self._last_snapshot)

    def _on_cpu_mode_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._cpu_per_core_mode = btn.get_active()
        if self._last_snapshot:
            self._render_detail(self._last_snapshot)

    def _ensure_sidebar_card(self, cid: str, title: str, color: str, max_val: float) -> Gtk.Label:
        if cid not in self._sidebar_cards:
            btn = Gtk.Button()
            btn.add_css_class("perf-sidebar-card")
            btn.connect("clicked", lambda _b, k=cid: self.select_component(k))

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            spark = SparklineChart(color_hex=color, max_value=max_val)
            row.append(spark)

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.set_hexpand(True)
            t_lbl = Gtk.Label(label=title, xalign=0)
            t_lbl.set_ellipsize(3)
            v_lbl = Gtk.Label(label="—", xalign=0)
            v_lbl.add_css_class("dim-label")
            v_lbl.add_css_class("tabular")
            v_lbl.set_ellipsize(3)
            col.append(t_lbl)
            col.append(v_lbl)
            row.append(col)

            btn.set_child(row)
            self.sidebar_box.append(btn)
            self._sidebar_cards[cid] = (btn, spark, v_lbl)
        return self._sidebar_cards[cid][2]

    def _update_sidebar_selection(self) -> None:
        for cid, (btn, _, _) in self._sidebar_cards.items():
            if cid == self._selected_id:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def update_snapshot(self, snap: SystemSnapshot) -> None:
        self._last_snapshot = snap

        # Record histories
        self._cpu_hist.append(snap.cpu.total_percent)
        if len(self._core_hists) != len(snap.cpu.per_core_percent):
            self._core_hists = [
                deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN)
                for _ in snap.cpu.per_core_percent
            ]
        for idx, val in enumerate(snap.cpu.per_core_percent):
            self._core_hists[idx].append(val)

        self._mem_hist.append(snap.memory.percent)

        for d in snap.disks:
            hist = self._disk_hist.setdefault(d.name, deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN))
            hist.append(d.busy_percent)

        for n in snap.networks:
            rxh = self._net_rx_hist.setdefault(n.name, deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN))
            txh = self._net_tx_hist.setdefault(n.name, deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN))
            rxh.append(n.rx_bytes_per_sec)
            txh.append(n.tx_bytes_per_sec)

        for g in snap.gpus:
            gh = self._gpu_hist.setdefault(g.index, deque([0.0] * _HISTORY_LEN, maxlen=_HISTORY_LEN))
            gh.append(g.utilization_percent)

        # Sync sidebar cards
        cpu_lbl = self._ensure_sidebar_card("cpu", "Processeur", _COLORS["cpu"], 100.0)
        cpu_lbl.set_text(
            f"{snap.cpu.total_percent:.0f} %  •  {format_freq(snap.cpu.freq_current_mhz)}"
        )
        self._sidebar_cards["cpu"][1].set_data(self._cpu_hist, 100.0)

        mem_lbl = self._ensure_sidebar_card("memory", "Mémoire", _COLORS["memory"], 100.0)
        mem_lbl.set_text(
            f"{format_bytes(snap.memory.used_bytes)} / {format_bytes(snap.memory.total_bytes)} ({snap.memory.percent:.0f}%)"
        )
        self._sidebar_cards["memory"][1].set_data(self._mem_hist, 100.0)

        for d in snap.disks:
            cid = f"disk:{d.name}"
            lbl = self._ensure_sidebar_card(cid, f"Disque ({d.name})", _COLORS["disk"], 100.0)
            lbl.set_text(f"{d.busy_percent:.0f} %  •  L {format_rate(d.read_bytes_per_sec)}")
            self._sidebar_cards[cid][1].set_data(self._disk_hist[d.name], 100.0)

        for n in snap.networks:
            cid = f"network:{n.name}"
            title = f"Réseau ({n.name})"
            lbl = self._ensure_sidebar_card(cid, title, _COLORS["network"], 0.0)
            if n.is_up:
                lbl.set_text(
                    f"↓ {format_net_bits(n.rx_bytes_per_sec)}  ↑ {format_net_bits(n.tx_bytes_per_sec)}"
                )
            else:
                lbl.set_text("Déconnecté")
            self._sidebar_cards[cid][1].set_data(self._net_rx_hist[n.name], 0.0)

        for g in snap.gpus:
            cid = f"gpu:{g.index}"
            lbl = self._ensure_sidebar_card(cid, f"GPU {g.index}", _COLORS["gpu"], 100.0)
            lbl.set_text(
                f"{g.utilization_percent:.0f} %  •  {g.memory_used_mb:.0f}/{g.memory_total_mb:.0f} Mo"
            )
            self._sidebar_cards[cid][1].set_data(self._gpu_hist[g.index], 100.0)

        self._update_sidebar_selection()
        self._render_detail(snap)

    def _clear_box(self, box: Gtk.Box) -> None:
        while child := box.get_first_child():
            box.remove(child)

    def _set_stats_cards(self, items: list[tuple[str, str]]) -> None:
        while child := self.stats_flow.get_first_child():
            self.stats_flow.remove(child)
        for title, val in items:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            card.add_css_class("clean-card")
            t = Gtk.Label(label=title, xalign=0)
            t.add_css_class("stat-title")
            v = Gtk.Label(label=val, xalign=0)
            v.add_css_class("stat-number")
            v.set_ellipsize(3)
            card.append(t)
            card.append(v)
            self.stats_flow.append(card)

    def _render_consumers(self, snap: SystemSnapshot, mode: str) -> None:
        self._clear_box(self.consumers_box)
        if mode == "cpu":
            title = "Principales applications consommatrices — Processeur"
            top = sorted(snap.app_groups, key=lambda g: g.cpu_percent, reverse=True)[:6]
            val_fn = lambda g: format_percent(g.cpu_percent)
            frac_fn = lambda g: min(1.0, g.cpu_percent / 100.0)
        elif mode == "memory":
            title = "Principales applications consommatrices — Mémoire"
            top = sorted(snap.app_groups, key=lambda g: g.memory_rss, reverse=True)[:6]
            val_fn = lambda g: f"{format_bytes(g.memory_rss)} ({format_percent(g.memory_percent)})"
            frac_fn = lambda g: min(1.0, g.memory_percent / 100.0)
        else:
            title = "Principales applications actives — Disque (E/S)"
            top = sorted(
                snap.app_groups,
                key=lambda g: g.io_read_rate + g.io_write_rate,
                reverse=True,
            )[:6]
            val_fn = lambda g: format_rate(g.io_read_rate + g.io_write_rate)
            peak = max((g.io_read_rate + g.io_write_rate for g in top), default=1.0) or 1.0
            frac_fn = lambda g: min(1.0, (g.io_read_rate + g.io_write_rate) / peak)

        hdr = Gtk.Label(label=title, xalign=0)
        hdr.add_css_class("heading")
        self.consumers_box.append(hdr)

        for grp in top:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon = Gtk.Image.new_from_icon_name(grp.icon_name or "application-x-executable")
            icon.set_pixel_size(18)
            row.append(icon)

            name_lbl = Gtk.Label(label=grp.display_name, xalign=0)
            name_lbl.set_size_request(190, -1)
            name_lbl.set_ellipsize(3)
            row.append(name_lbl)

            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.0, min(1.0, frac_fn(grp))))
            bar.set_hexpand(True)
            bar.set_valign(Gtk.Align.CENTER)
            row.append(bar)

            val_lbl = Gtk.Label(label=val_fn(grp), xalign=1)
            val_lbl.add_css_class("tabular")
            val_lbl.set_size_request(130, -1)
            row.append(val_lbl)
            self.consumers_box.append(row)

    def _ensure_core_charts(self, n_cores: int) -> None:
        if len(self._core_charts) == n_cores:
            return
        while child := self.cores_flow.get_first_child():
            self.cores_flow.remove(child)
        self._core_charts.clear()
        for i in range(n_cores):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            lbl_id = Gtk.Label(label=f"CPU {i}", xalign=0)
            lbl_id.add_css_class("stat-title")
            lbl_id.set_hexpand(True)
            lbl_pct = Gtk.Label(label="0 %", xalign=1)
            lbl_pct.add_css_class("tabular")
            lbl_pct.add_css_class("stat-title")
            top.append(lbl_id)
            top.append(lbl_pct)
            chart = LiveAreaChart(primary_color=_COLORS["cpu"], max_value=100.0)
            chart.set_size_request(110, 62)
            box.append(top)
            box.append(chart)
            self.cores_flow.append(box)
            self._core_charts.append((chart, lbl_pct))

    def _render_detail(self, snap: SystemSnapshot) -> None:
        cid = self._selected_id
        self.cpu_mode_btn.set_visible(cid == "cpu")
        self.extra_box.set_visible(False)

        if cid == "cpu":
            self.title_lbl.set_text("Processeur")
            self.subtitle_lbl.set_text(snap.cpu.model_name)
            if self._cpu_per_core_mode:
                self.chart_stack.set_visible_child_name("cores")
                self._ensure_core_charts(len(snap.cpu.per_core_percent))
                for idx, (chart, lbl) in enumerate(self._core_charts):
                    chart.set_series(self._core_hists[idx])
                    lbl.set_text(f"{snap.cpu.per_core_percent[idx]:.0f} %")
            else:
                self.chart_stack.set_visible_child_name("single")
                self.chart_legend.set_text("Utilisation globale (%) — 60 dernières secondes")
                self.main_chart.configure(
                    primary_color=_COLORS["cpu"],
                    max_value=100.0,
                    unit_label="%",
                    formatter=lambda v: f"{v:.1f} %",
                )
                self.main_chart.set_series(self._cpu_hist)

            temp_str = f"{snap.cpu.temperature_c:.0f} °C" if snap.cpu.temperature_c is not None else "—"
            load_str = f"{snap.cpu.load_avg[0]:.2f} / {snap.cpu.load_avg[1]:.2f} / {snap.cpu.load_avg[2]:.2f}"
            self._set_stats_cards(
                [
                    ("Utilisation", format_percent(snap.cpu.total_percent)),
                    ("Fréquence", format_freq(snap.cpu.freq_current_mhz)),
                    ("Cœurs / Threads", f"{snap.cpu.physical_cores} cœurs / {snap.cpu.logical_cores} logiques"),
                    ("Température", temp_str),
                    ("Processus / Threads", f"{snap.cpu.process_count} / {snap.cpu.thread_count}"),
                    ("Charge moyenne (1/5/15m)", load_str),
                    ("Durée de fonctionnement", format_uptime(snap.cpu.uptime_seconds)),
                    ("Changements de contexte", f"{int(snap.cpu.ctx_switches_per_sec):,} /s".replace(",", " ")),
                ]
            )
            self._render_consumers(snap, "cpu")

        elif cid == "memory":
            self.title_lbl.set_text("Mémoire")
            self.subtitle_lbl.set_text(f"{format_bytes(snap.memory.total_bytes)} RAM physique")
            self.chart_stack.set_visible_child_name("single")
            self.chart_legend.set_text("Utilisation mémoire (%) — 60 dernières secondes")
            self.main_chart.configure(
                primary_color=_COLORS["memory"],
                max_value=100.0,
                unit_label="%",
                formatter=lambda v: f"{v:.1f} %",
            )
            self.main_chart.set_series(self._mem_hist)

            self._set_stats_cards(
                [
                    ("En cours d'utilisation", f"{format_bytes(snap.memory.used_bytes)} ({snap.memory.percent:.0f}%)"),
                    ("Disponible", format_bytes(snap.memory.available_bytes)),
                    ("Cache + Tampons", format_bytes(snap.memory.cached_bytes + snap.memory.buffers_bytes)),
                    (
                        "Fichier d'échange (Swap)",
                        f"{format_bytes(snap.memory.swap_used_bytes)} / {format_bytes(snap.memory.swap_total_bytes)}"
                        if snap.memory.swap_total_bytes > 0
                        else "Désactivé",
                    ),
                ]
            )
            self._render_consumers(snap, "memory")

        elif cid.startswith("disk:"):
            dname = cid.split(":", 1)[1]
            dev = next((d for d in snap.disks if d.name == dname), None)
            if not dev:
                return
            self.title_lbl.set_text(f"Disque ({dev.name})")
            self.subtitle_lbl.set_text(dev.model)
            self.chart_stack.set_visible_child_name("single")
            self.chart_legend.set_text("Temps d'activité (%) — 60 dernières secondes")
            self.main_chart.configure(
                primary_color=_COLORS["disk"],
                max_value=100.0,
                unit_label="%",
                formatter=lambda v: f"{v:.1f} %",
            )
            self.main_chart.set_series(self._disk_hist.get(dname, []))

            temp_str = f"{dev.temperature_c:.0f} °C" if dev.temperature_c is not None else "—"
            self._set_stats_cards(
                [
                    ("Temps d'activité", format_percent(dev.busy_percent)),
                    ("Vitesse de lecture", format_rate(dev.read_bytes_per_sec)),
                    ("Vitesse d'écriture", format_rate(dev.write_bytes_per_sec)),
                    ("Température", temp_str),
                ]
            )

            if dev.mounts:
                self.extra_box.set_visible(True)
                self._clear_box(self.extra_box)
                h = Gtk.Label(label="Partitions montées", xalign=0)
                h.add_css_class("heading")
                self.extra_box.append(h)
                for m in dev.mounts:
                    r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                    lbl = Gtk.Label(label=f"{m.mountpoint} ({m.fstype})", xalign=0)
                    lbl.set_size_request(180, -1)
                    lbl.set_ellipsize(3)
                    bar = Gtk.ProgressBar()
                    bar.set_fraction(min(1.0, m.percent / 100.0))
                    bar.set_hexpand(True)
                    bar.set_valign(Gtk.Align.CENTER)
                    val = Gtk.Label(
                        label=f"{format_bytes(m.used_bytes)} / {format_bytes(m.total_bytes)} ({m.percent:.0f}%)",
                        xalign=1,
                    )
                    val.add_css_class("tabular")
                    r.append(lbl)
                    r.append(bar)
                    r.append(val)
                    self.extra_box.append(r)

            self._render_consumers(snap, "disk")

        elif cid.startswith("network:"):
            nic = cid.split(":", 1)[1]
            net = next((n for n in snap.networks if n.name == nic), None)
            if not net:
                return
            self.title_lbl.set_text(f"Réseau ({net.name})")
            self.subtitle_lbl.set_text(
                f"Connecté • {net.speed_mbps} Mbps" if net.is_up and net.speed_mbps > 0 else (
                    "Connecté" if net.is_up else "Déconnecté"
                )
            )
            self.chart_stack.set_visible_child_name("single")
            self.chart_legend.set_text("Débit Réception (continu) / Envoi (pointillé)")
            self.main_chart.configure(
                primary_color=_COLORS["network"],
                secondary_color="#3584e4",
                max_value=0.0,
                unit_label="",
                formatter=format_net_bits,
            )
            self.main_chart.set_series(
                self._net_rx_hist.get(nic, []),
                self._net_tx_hist.get(nic, []),
            )
            self._set_stats_cards(
                [
                    ("Réception (↓)", format_net_bits(net.rx_bytes_per_sec)),
                    ("Envoi (↑)", format_net_bits(net.tx_bytes_per_sec)),
                    ("Adresse IPv4", net.ipv4),
                    ("Adresse MAC", net.mac),
                    ("Total reçu", format_bytes(net.rx_total_bytes)),
                    ("Total envoyé", format_bytes(net.tx_total_bytes)),
                ]
            )
            self._render_consumers(snap, "cpu")

        elif cid.startswith("gpu:"):
            idx = int(cid.split(":", 1)[1])
            gpu = next((g for g in snap.gpus if g.index == idx), None)
            if not gpu:
                return
            self.title_lbl.set_text(f"GPU {gpu.index}")
            self.subtitle_lbl.set_text(gpu.name)
            self.chart_stack.set_visible_child_name("single")
            self.chart_legend.set_text("Utilisation GPU (%) — 60 dernières secondes")
            self.main_chart.configure(
                primary_color=_COLORS["gpu"],
                max_value=100.0,
                unit_label="%",
                formatter=lambda v: f"{v:.1f} %",
            )
            self.main_chart.set_series(self._gpu_hist.get(idx, []))

            vram_pct = (gpu.memory_used_mb / gpu.memory_total_mb * 100.0) if gpu.memory_total_mb > 0 else 0.0
            self._set_stats_cards(
                [
                    ("Utilisation 3D / Calcul", format_percent(gpu.utilization_percent)),
                    (
                        "Mémoire vidéo (VRAM)",
                        f"{gpu.memory_used_mb:.0f} / {gpu.memory_total_mb:.0f} Mo ({vram_pct:.0f}%)",
                    ),
                    (
                        "Température",
                        f"{gpu.temperature_c:.0f} °C" if gpu.temperature_c is not None else "—",
                    ),
                    (
                        "Consommation",
                        f"{gpu.power_watts:.1f} W" if gpu.power_watts is not None else "—",
                    ),
                ]
            )
            self._render_consumers(snap, "cpu")
