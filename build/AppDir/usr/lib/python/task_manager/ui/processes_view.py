"""Onglet Processus — Vue groupée/détaillée style Gestionnaire des tâches Windows."""

import signal
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ..formatters import format_bytes, format_net_bits, format_percent, format_rate
from ..models import AppGroup, ProcessInfo, SystemSnapshot
from ..process_actions import send_process_signal
from .process_dialog import ProcessDetailsDialog

_CAT_LABELS = {
    "app": "Application",
    "background": "Arrière-plan",
    "system": "Système",
}


class ProcessRowItem(GObject.Object):
    """Mutable GObject row item backing both AppGroup rows and child ProcessInfo rows."""

    __gsignals__ = {
        "updated": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, row_key: str, is_group: bool) -> None:
        super().__init__()
        self.row_key = row_key
        self.is_group = is_group
        self.child_count = 1
        self.display_name = ""
        self.subtitle = ""
        self.icon_name = "application-x-executable"
        self.category = "background"
        self.category_label = "Arrière-plan"
        self.primary_pid = 0
        self.pids: list[int] = []
        self.username = ""
        self.status_label = ""
        self.cpu_percent = 0.0
        self.memory_rss = 0
        self.memory_percent = 0.0
        self.io_read_rate = 0.0
        self.io_write_rate = 0.0
        self.io_total_rate = 0.0
        self.threads = 0
        self.proc_ref: ProcessInfo | None = None
        self.children_store: Gio.ListStore | None = (
            Gio.ListStore(item_type=ProcessRowItem) if is_group else None
        )
        self._child_map: dict[str, ProcessRowItem] = {}

    def update_from_group(self, grp: AppGroup) -> None:
        self.child_count = len(grp.children)
        self.display_name = grp.display_name
        self.subtitle = (
            f"{self.child_count} processus" if self.child_count > 1 else f"PID {grp.primary_pid}"
        )
        self.icon_name = grp.icon_name
        self.category = grp.category
        self.category_label = _CAT_LABELS.get(grp.category, grp.category)
        self.primary_pid = grp.primary_pid
        self.pids = list(grp.pids)
        self.username = grp.username
        self.status_label = grp.status_label
        self.cpu_percent = grp.cpu_percent
        self.memory_rss = grp.memory_rss
        self.memory_percent = grp.memory_percent
        self.io_read_rate = grp.io_read_rate
        self.io_write_rate = grp.io_write_rate
        self.io_total_rate = grp.io_read_rate + grp.io_write_rate
        self.threads = grp.threads
        self.proc_ref = grp.children[0] if grp.children else None

        # Sync child store only if group has > 1 process
        if self.children_store is not None:
            if len(grp.children) <= 1:
                if self.children_store.get_n_items() > 0:
                    self.children_store.remove_all()
                    self._child_map.clear()
            else:
                desired_keys = [f"pid:{c.pid}" for c in grp.children]
                desired_set = set(desired_keys)
                # Remove stale children
                for idx in range(self.children_store.get_n_items() - 1, -1, -1):
                    item = self.children_store.get_item(idx)
                    if item and item.row_key not in desired_set:
                        self.children_store.remove(idx)
                        self._child_map.pop(item.row_key, None)
                # Update or append children
                for child_proc in grp.children:
                    ckey = f"pid:{child_proc.pid}"
                    citem = self._child_map.get(ckey)
                    if citem is None:
                        citem = ProcessRowItem(ckey, is_group=False)
                        self._child_map[ckey] = citem
                        self.children_store.append(citem)
                    citem.update_from_process(child_proc)

        self.emit("updated")

    def update_from_process(self, proc: ProcessInfo) -> None:
        self.child_count = 1
        self.display_name = proc.name if not self.is_group else proc.display_name
        self.subtitle = f"PID {proc.pid}"
        self.icon_name = proc.icon_name
        self.category = proc.category
        self.category_label = _CAT_LABELS.get(proc.category, proc.category)
        self.primary_pid = proc.pid
        self.pids = [proc.pid]
        self.username = proc.username
        self.status_label = proc.status_label
        self.cpu_percent = proc.cpu_percent
        self.memory_rss = proc.memory_rss
        self.memory_percent = proc.memory_percent
        self.io_read_rate = proc.io_read_rate
        self.io_write_rate = proc.io_write_rate
        self.io_total_rate = proc.io_read_rate + proc.io_write_rate
        self.threads = proc.threads
        self.proc_ref = proc
        self.emit("updated")


def _apply_heat_class(widget: Gtk.Widget, percent: float, med: float = 15.0, high: float = 40.0, crit: float = 75.0) -> None:
    for cls in ("heat-med", "heat-high", "heat-crit"):
        widget.remove_css_class(cls)
    if percent >= crit:
        widget.add_css_class("heat-crit")
    elif percent >= high:
        widget.add_css_class("heat-high")
    elif percent >= med:
        widget.add_css_class("heat-med")


class ProcessesView(Gtk.Box):
    """Main Windows Task Manager-style Processes tab."""

    def __init__(self, on_navigate_perf=None, on_request_refresh=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.on_navigate_perf = on_navigate_perf
        self.on_request_refresh = on_request_refresh
        self._last_snapshot: SystemSnapshot | None = None
        self._category_filter: str = "all"
        self._grouped_mode: bool = True
        self._search_text: str = ""
        self._row_items: dict[str, ProcessRowItem] = {}

        self._build_kpi_strip()
        self._build_toolbar()
        self._build_table()
        self._build_footer()

    def _build_kpi_strip(self) -> None:
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        strip.add_css_class("kpi-strip")
        self.append(strip)

        self._kpi_widgets: dict[str, tuple[Gtk.Label, Gtk.Label]] = {}

        specs = [
            ("cpu", "PROCESSEUR", "cpu"),
            ("memory", "MÉMOIRE", "memory"),
            ("disk", "DISQUE", "disk"),
            ("network", "RÉSEAU", "network"),
            ("gpu", "GPU", "gpu"),
        ]
        for key, title, target in specs:
            btn = Gtk.Button()
            btn.add_css_class("kpi-pill")
            btn.set_hexpand(True)
            btn.connect("clicked", lambda _b, t=target: self._jump_perf(t))

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl_t = Gtk.Label(label=title, xalign=0)
            lbl_t.add_css_class("kpi-label")
            lbl_v = Gtk.Label(label="—", xalign=0)
            lbl_v.add_css_class("kpi-value")
            lbl_s = Gtk.Label(label="En attente…", xalign=0)
            lbl_s.add_css_class("kpi-sub")
            lbl_s.set_ellipsize(3)  # Pango.EllipsizeMode.END
            box.append(lbl_t)
            box.append(lbl_v)
            box.append(lbl_s)
            btn.set_child(box)
            strip.append(btn)
            self._kpi_widgets[key] = (lbl_v, lbl_s)
            if key == "gpu":
                btn.set_visible(False)
            self._gpu_kpi_btn = btn if key == "gpu" else getattr(self, "_gpu_kpi_btn", None)

    def _jump_perf(self, target: str) -> None:
        if self.on_navigate_perf:
            self.on_navigate_perf(target)

    def _build_toolbar(self) -> None:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_top(10)
        bar.set_margin_bottom(8)
        bar.set_margin_start(14)
        bar.set_margin_end(14)
        self.append(bar)

        # Search
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Rechercher une application, un processus ou un PID…")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", self._on_search_changed)
        bar.append(self.search_entry)

        # Category filter buttons
        cat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        cat_box.add_css_class("linked")
        bar.append(cat_box)

        self._filter_btns: dict[str, Gtk.ToggleButton] = {}
        first_btn: Gtk.ToggleButton | None = None
        for cid, label in (
            ("all", "Tout"),
            ("app", "Applications"),
            ("background", "Arrière-plan"),
            ("system", "Système"),
        ):
            btn = Gtk.ToggleButton(label=label)
            if first_btn is None:
                first_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_category_toggled, cid)
            cat_box.append(btn)
            self._filter_btns[cid] = btn

        # Group toggle
        self.group_btn = Gtk.ToggleButton(label="Grouper")
        self.group_btn.set_tooltip_text("Grouper les processus par application")
        self.group_btn.set_active(True)
        self.group_btn.connect("toggled", self._on_group_toggled)
        bar.append(self.group_btn)

        # Details button
        self.details_btn = Gtk.Button(label="Détails")
        self.details_btn.set_sensitive(False)
        self.details_btn.connect("clicked", self._on_inspect_selected)
        bar.append(self.details_btn)

        # End task button
        self.end_task_btn = Gtk.Button(label="Fin de tâche")
        self.end_task_btn.add_css_class("destructive-action")
        self.end_task_btn.set_sensitive(False)
        self.end_task_btn.connect("clicked", self._on_end_task_clicked)
        bar.append(self.end_task_btn)

    def _build_table(self) -> None:
        self.root_store = Gio.ListStore(item_type=ProcessRowItem)

        def create_child_model(item: ProcessRowItem):
            if item.children_store is not None and item.children_store.get_n_items() > 0:
                return item.children_store
            return None

        self.tree_model = Gtk.TreeListModel.new(self.root_store, False, False, create_child_model)

        self.column_view = Gtk.ColumnView()
        self.column_view.set_show_column_separators(False)
        self.column_view.set_show_row_separators(True)
        self.column_view.set_reorderable(False)

        self.tree_sorter = Gtk.TreeListRowSorter.new(self.column_view.get_sorter())
        self.sort_model = Gtk.SortListModel.new(self.tree_model, self.tree_sorter)
        self.selection = Gtk.SingleSelection.new(self.sort_model)
        self.selection.set_autoselect(False)
        self.selection.connect("selection-changed", self._on_selection_changed)
        self.column_view.set_model(self.selection)
        self.column_view.connect("activate", self._on_row_activated)

        # Build columns
        self.col_name = self._add_name_column()
        self.col_cat = self._add_text_column(
            "Type",
            width=110,
            getter=lambda it: it.category_label,
            sort_key=lambda it: it.category_label,
            badge=True,
        )
        self.col_pid = self._add_text_column(
            "PID",
            width=76,
            xalign=1.0,
            getter=lambda it: str(it.primary_pid),
            sort_key=lambda it: it.primary_pid,
            numeric=True,
        )
        self.col_status = self._add_text_column(
            "État",
            width=135,
            getter=lambda it: it.status_label,
            sort_key=lambda it: it.status_label,
        )
        self.col_cpu = self._add_metric_column(
            "Processeur",
            width=112,
            getter=lambda it: format_percent(it.cpu_percent),
            heat_getter=lambda it: it.cpu_percent,
            heat_thresholds=(12.0, 35.0, 70.0),
            sort_key=lambda it: it.cpu_percent,
        )
        self.col_mem = self._add_metric_column(
            "Mémoire",
            width=130,
            getter=lambda it: format_bytes(it.memory_rss),
            heat_getter=lambda it: it.memory_percent,
            heat_thresholds=(5.0, 15.0, 35.0),
            sort_key=lambda it: it.memory_rss,
        )
        self.col_disk = self._add_metric_column(
            "Disque",
            width=118,
            getter=lambda it: format_rate(it.io_total_rate) if it.io_total_rate >= 512 else "0 o/s",
            heat_getter=lambda it: min(100.0, it.io_total_rate / (1024 * 1024) * 2.0),
            heat_thresholds=(5.0, 25.0, 60.0),
            sort_key=lambda it: it.io_total_rate,
        )
        self.col_user = self._add_text_column(
            "Utilisateur",
            width=105,
            getter=lambda it: it.username,
            sort_key=lambda it: it.username.lower(),
        )

        # Default sort: CPU descending
        self.column_view.sort_by_column(self.col_cpu, Gtk.SortType.DESCENDING)

        # Context menu on right click
        self._build_context_menu()

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_hexpand(True)
        scroll.set_child(self.column_view)
        self.append(scroll)

    def _add_name_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def on_setup(_f, list_item: Gtk.ListItem) -> None:
            expander = Gtk.TreeExpander()
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.set_margin_top(4)
            row_box.set_margin_bottom(4)
            row_box.set_margin_end(6)

            img = Gtk.Image()
            img.set_pixel_size(20)
            row_box.append(img)

            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            lbl_title = Gtk.Label(xalign=0)
            lbl_title.set_ellipsize(3)
            lbl_sub = Gtk.Label(xalign=0)
            lbl_sub.add_css_class("dim-label")
            lbl_sub.set_ellipsize(3)
            text_box.append(lbl_title)
            text_box.append(lbl_sub)
            row_box.append(text_box)

            expander.set_child(row_box)
            list_item.set_child(expander)
            list_item._widgets = (expander, img, lbl_title, lbl_sub)  # type: ignore[attr-defined]

        def refresh_widgets(item: ProcessRowItem, widgets) -> None:
            expander, img, lbl_title, lbl_sub = widgets
            img.set_from_icon_name(item.icon_name or "application-x-executable")
            if item.is_group and item.child_count > 1:
                lbl_title.set_text(f"{item.display_name} ({item.child_count})")
            else:
                lbl_title.set_text(item.display_name)
            lbl_sub.set_text(item.subtitle)

        def on_bind(_f, list_item: Gtk.ListItem) -> None:
            tree_row: Gtk.TreeListRow = list_item.get_item()
            item: ProcessRowItem = tree_row.get_item()
            widgets = list_item._widgets  # type: ignore[attr-defined]
            widgets[0].set_list_row(tree_row)
            refresh_widgets(item, widgets)
            sig_id = item.connect("updated", lambda it: refresh_widgets(it, widgets))
            list_item._sig = (item, sig_id)  # type: ignore[attr-defined]

        def on_unbind(_f, list_item: Gtk.ListItem) -> None:
            sig = getattr(list_item, "_sig", None)
            if sig:
                item, sig_id = sig
                item.disconnect(sig_id)
                list_item._sig = None  # type: ignore[attr-defined]

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)

        col = Gtk.ColumnViewColumn(title="Nom", factory=factory)
        col.set_expand(True)
        col.set_resizable(True)
        sorter = Gtk.CustomSorter.new(
            lambda a, b, _d: (a.display_name.lower() > b.display_name.lower())
            - (a.display_name.lower() < b.display_name.lower())
        )
        col.set_sorter(sorter)
        self.column_view.append_column(col)
        return col

    def _add_text_column(
        self,
        title: str,
        width: int,
        getter,
        sort_key,
        xalign: float = 0.0,
        numeric: bool = False,
        badge: bool = False,
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def on_setup(_f, list_item: Gtk.ListItem) -> None:
            lbl = Gtk.Label(xalign=xalign)
            lbl.set_ellipsize(3)
            lbl.set_margin_start(6)
            lbl.set_margin_end(6)
            if numeric:
                lbl.add_css_class("tabular")
            if badge:
                lbl.add_css_class("category-badge")
                lbl.set_halign(Gtk.Align.START)
                lbl.set_valign(Gtk.Align.CENTER)
            list_item.set_child(lbl)

        def refresh_lbl(item: ProcessRowItem, lbl: Gtk.Label) -> None:
            lbl.set_text(getter(item))
            if badge:
                for c in ("badge-app", "badge-bg", "badge-sys"):
                    lbl.remove_css_class(c)
                if item.category == "app":
                    lbl.add_css_class("badge-app")
                elif item.category == "system":
                    lbl.add_css_class("badge-sys")
                else:
                    lbl.add_css_class("badge-bg")

        def on_bind(_f, list_item: Gtk.ListItem) -> None:
            tree_row: Gtk.TreeListRow = list_item.get_item()
            item: ProcessRowItem = tree_row.get_item()
            lbl: Gtk.Label = list_item.get_child()
            refresh_lbl(item, lbl)
            sig_id = item.connect("updated", lambda it: refresh_lbl(it, lbl))
            list_item._sig = (item, sig_id)  # type: ignore[attr-defined]

        def on_unbind(_f, list_item: Gtk.ListItem) -> None:
            sig = getattr(list_item, "_sig", None)
            if sig:
                item, sig_id = sig
                item.disconnect(sig_id)
                list_item._sig = None  # type: ignore[attr-defined]

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)

        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        col.set_fixed_width(width)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _d: (sort_key(a) > sort_key(b)) - (sort_key(a) < sort_key(b))
            )
        )
        self.column_view.append_column(col)
        return col

    def _add_metric_column(
        self,
        title: str,
        width: int,
        getter,
        heat_getter,
        heat_thresholds: tuple[float, float, float],
        sort_key,
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def on_setup(_f, list_item: Gtk.ListItem) -> None:
            lbl = Gtk.Label(xalign=1.0)
            lbl.add_css_class("heat-cell")
            lbl.set_margin_start(4)
            lbl.set_margin_end(4)
            lbl.set_valign(Gtk.Align.CENTER)
            list_item.set_child(lbl)

        def refresh_lbl(item: ProcessRowItem, lbl: Gtk.Label) -> None:
            lbl.set_text(getter(item))
            _apply_heat_class(lbl, heat_getter(item), *heat_thresholds)

        def on_bind(_f, list_item: Gtk.ListItem) -> None:
            tree_row: Gtk.TreeListRow = list_item.get_item()
            item: ProcessRowItem = tree_row.get_item()
            lbl: Gtk.Label = list_item.get_child()
            refresh_lbl(item, lbl)
            sig_id = item.connect("updated", lambda it: refresh_lbl(it, lbl))
            list_item._sig = (item, sig_id)  # type: ignore[attr-defined]

        def on_unbind(_f, list_item: Gtk.ListItem) -> None:
            sig = getattr(list_item, "_sig", None)
            if sig:
                item, sig_id = sig
                item.disconnect(sig_id)
                list_item._sig = None  # type: ignore[attr-defined]

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        factory.connect("unbind", on_unbind)

        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        col.set_fixed_width(width)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _d: (sort_key(a) > sort_key(b)) - (sort_key(a) < sort_key(b))
            )
        )
        self.column_view.append_column(col)
        return col

    def _build_context_menu(self) -> None:
        menu = Gio.Menu()
        menu.append("Inspecter les détails", "proc.inspect")
        menu.append("Terminer la tâche (SIGTERM)", "proc.term")
        menu.append("Forcer l'arrêt (SIGKILL)", "proc.kill")
        menu.append("Suspendre (SIGSTOP)", "proc.stop")
        menu.append("Reprendre (SIGCONT)", "proc.cont")

        self.popover = Gtk.PopoverMenu.new_from_model(menu)
        self.popover.set_parent(self.column_view)
        self.popover.set_has_arrow(False)

        group = Gio.SimpleActionGroup()
        for name, cb in (
            ("inspect", lambda *_: self._on_inspect_selected()),
            ("term", lambda *_: self._signal_selected(signal.SIGTERM)),
            ("kill", lambda *_: self._signal_selected(signal.SIGKILL)),
            ("stop", lambda *_: self._signal_selected(signal.SIGSTOP)),
            ("cont", lambda *_: self._signal_selected(signal.SIGCONT)),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            group.add_action(act)
        self.insert_action_group("proc", group)

        gesture = Gtk.GestureClick(button=3)
        gesture.connect("pressed", self._on_right_click)
        self.column_view.add_controller(gesture)

    def _on_right_click(self, _gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        if self._selected_row_item() is None:
            return
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self.popover.set_pointing_to(rect)
        self.popover.popup()

    def _build_footer(self) -> None:
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_margin_top(6)
        footer.set_margin_bottom(8)
        footer.set_margin_start(14)
        footer.set_margin_end(14)
        self.append(footer)

        self.footer_status = Gtk.Label(label="Collecte en cours…", xalign=0)
        self.footer_status.add_css_class("dim-label")
        self.footer_status.set_hexpand(True)
        footer.append(self.footer_status)

        self.action_feedback = Gtk.Label(label="", xalign=1)
        self.action_feedback.add_css_class("dim-label")
        footer.append(self.action_feedback)

    def _selected_row_item(self) -> ProcessRowItem | None:
        tree_row = self.selection.get_selected_item()
        if isinstance(tree_row, Gtk.TreeListRow):
            item = tree_row.get_item()
            if isinstance(item, ProcessRowItem):
                return item
        return None

    def _on_selection_changed(self, *_args) -> None:
        has = self._selected_row_item() is not None
        self.end_task_btn.set_sensitive(has)
        self.details_btn.set_sensitive(has)

    def _on_row_activated(self, _view, _pos: int) -> None:
        self._on_inspect_selected()

    def _on_inspect_selected(self, *_args) -> None:
        item = self._selected_row_item()
        if not item or not item.proc_ref:
            return
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            dlg = ProcessDetailsDialog(root, item.proc_ref, on_action_done=self.on_request_refresh)
            dlg.present()

    def _on_end_task_clicked(self, *_args) -> None:
        self._signal_selected(signal.SIGTERM)

    def _signal_selected(self, sig: signal.Signals) -> None:
        item = self._selected_row_item()
        if not item:
            return
        ok, errs = send_process_signal(item.pids, sig)
        if errs:
            self.action_feedback.set_text(errs[0])
        else:
            self.action_feedback.set_text(
                f"Signal {sig.name} envoyé à {item.display_name} ({ok} processus)."
            )
        if self.on_request_refresh:
            GLib.timeout_add(250, lambda: (self.on_request_refresh(), False)[1])

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text().strip().lower()
        if self._last_snapshot:
            self._sync_rows(self._last_snapshot)

    def _on_category_toggled(self, btn: Gtk.ToggleButton, cid: str) -> None:
        if btn.get_active():
            self._category_filter = cid
            if self._last_snapshot:
                self._sync_rows(self._last_snapshot)

    def _on_group_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._grouped_mode = btn.get_active()
        self._row_items.clear()
        self.root_store.remove_all()
        if self._last_snapshot:
            self._sync_rows(self._last_snapshot)

    def update_snapshot(self, snap: SystemSnapshot) -> None:
        self._last_snapshot = snap

        # Update KPI strip
        cpu_v, cpu_s = self._kpi_widgets["cpu"]
        cpu_v.set_text(format_percent(snap.cpu.total_percent, 0))
        temp_txt = f" • {snap.cpu.temperature_c:.0f}°C" if snap.cpu.temperature_c else ""
        cpu_s.set_text(f"{snap.cpu.process_count} proc • {snap.cpu.thread_count} threads{temp_txt}")

        mem_v, mem_s = self._kpi_widgets["memory"]
        mem_v.set_text(format_percent(snap.memory.percent, 0))
        mem_s.set_text(
            f"{format_bytes(snap.memory.used_bytes)} / {format_bytes(snap.memory.total_bytes)}"
        )

        d_v, d_s = self._kpi_widgets["disk"]
        max_busy = max((d.busy_percent for d in snap.disks), default=0.0)
        d_v.set_text(format_percent(max_busy, 0))
        d_s.set_text(
            f"L {format_rate(snap.total_disk_read_rate)} • E {format_rate(snap.total_disk_write_rate)}"
        )

        n_v, n_s = self._kpi_widgets["network"]
        n_v.set_text(format_net_bits(snap.total_net_rx_rate + snap.total_net_tx_rate))
        n_s.set_text(
            f"↓ {format_net_bits(snap.total_net_rx_rate)} • ↑ {format_net_bits(snap.total_net_tx_rate)}"
        )

        if self._gpu_kpi_btn is not None:
            if snap.gpus:
                self._gpu_kpi_btn.set_visible(True)
                g0 = snap.gpus[0]
                g_v, g_s = self._kpi_widgets["gpu"]
                g_v.set_text(format_percent(g0.utilization_percent, 0))
                g_temp = f" • {g0.temperature_c:.0f}°C" if g0.temperature_c is not None else ""
                g_s.set_text(f"{g0.memory_used_mb:.0f}/{g0.memory_total_mb:.0f} Mo{g_temp}")
            else:
                self._gpu_kpi_btn.set_visible(False)

        # Update dynamic category counts in filter pills
        apps_cnt = sum(1 for g in snap.app_groups if g.category == "app")
        bg_cnt = sum(1 for g in snap.app_groups if g.category == "background")
        sys_cnt = sum(1 for g in snap.app_groups if g.category == "system")
        self._filter_btns["all"].set_label(f"Tout ({len(snap.app_groups)})")
        self._filter_btns["app"].set_label(f"Applications ({apps_cnt})")
        self._filter_btns["background"].set_label(f"Arrière-plan ({bg_cnt})")
        self._filter_btns["system"].set_label(f"Système ({sys_cnt})")

        # Update column headers with live totals (Windows Task Manager signature!)
        self.col_cpu.set_title(f"{snap.cpu.total_percent:.0f} %  Processeur")
        self.col_mem.set_title(f"{snap.memory.percent:.0f} %  Mémoire")
        self.col_disk.set_title(f"{max_busy:.0f} %  Disque")

        self._sync_rows(snap)
        self.footer_status.set_text(
            f"{apps_cnt} applications actives  •  {snap.cpu.process_count} processus au total  •  "
            f"Double-clic ou clic droit pour inspecter / agir"
        )

    def _matches_filter(self, cat: str, name: str, pids: list[int], username: str, cmdline: str = "") -> bool:
        if self._category_filter != "all" and cat != self._category_filter:
            return False
        if not self._search_text:
            return True
        q = self._search_text
        if q in name.lower() or q in username.lower() or q in cmdline.lower():
            return True
        return any(q in str(pid) for pid in pids)

    def _sync_rows(self, snap: SystemSnapshot) -> None:
        # Preserve selected key across updates
        sel_item = self._selected_row_item()
        selected_key = sel_item.row_key if sel_item else None

        desired_keys: set[str] = set()

        if self._grouped_mode:
            for grp in snap.app_groups:
                cmd_joined = " ".join(c.cmdline for c in grp.children[:4])
                if not self._matches_filter(
                    grp.category, grp.display_name, grp.pids, grp.username, cmd_joined
                ):
                    continue
                desired_keys.add(grp.key)
                item = self._row_items.get(grp.key)
                if item is None:
                    item = ProcessRowItem(grp.key, is_group=True)
                    self._row_items[grp.key] = item
                    self.root_store.append(item)
                item.update_from_group(grp)
        else:
            for proc in snap.processes:
                if not self._matches_filter(
                    proc.category, f"{proc.display_name} {proc.name}", [proc.pid], proc.username, proc.cmdline
                ):
                    continue
                pkey = f"flat:{proc.pid}"
                desired_keys.add(pkey)
                item = self._row_items.get(pkey)
                if item is None:
                    item = ProcessRowItem(pkey, is_group=False)
                    self._row_items[pkey] = item
                    self.root_store.append(item)
                item.update_from_process(proc)

        # Remove vanished rows
        for idx in range(self.root_store.get_n_items() - 1, -1, -1):
            item = self.root_store.get_item(idx)
            if item and item.row_key not in desired_keys:
                self.root_store.remove(idx)
                self._row_items.pop(item.row_key, None)

        # Re-sort smoothly
        self.tree_sorter.changed(Gtk.SorterChange.DIFFERENT)

        # Restore selection if still present
        if selected_key:
            for pos in range(self.sort_model.get_n_items()):
                row = self.sort_model.get_item(pos)
                if isinstance(row, Gtk.TreeListRow):
                    it = row.get_item()
                    if isinstance(it, ProcessRowItem) and it.row_key == selected_key:
                        if self.selection.get_selected() != pos:
                            self.selection.set_selected(pos)
                        break
