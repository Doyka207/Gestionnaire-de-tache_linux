"""Onglet Détails — Tableau technique complet des processus Linux."""

import signal
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, GObject, Gtk

from ..formatters import format_bytes, format_cpu_time, format_percent
from ..models import ProcessInfo, SystemSnapshot
from ..process_actions import send_process_signal
from .process_dialog import ProcessDetailsDialog


class DetailRowItem(GObject.Object):
    __gsignals__ = {"updated": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, pid: int) -> None:
        super().__init__()
        self.pid = pid
        self.ppid = 0
        self.name = ""
        self.status_label = ""
        self.username = ""
        self.cpu_percent = 0.0
        self.memory_rss = 0
        self.memory_vms = 0
        self.threads = 1
        self.nice = 0
        self.cpu_time = 0.0
        self.cmdline = ""
        self.proc_ref: ProcessInfo | None = None

    def update(self, p: ProcessInfo) -> None:
        self.ppid = p.ppid
        self.name = p.name
        self.status_label = p.status_label
        self.username = p.username
        self.cpu_percent = p.cpu_percent
        self.memory_rss = p.memory_rss
        self.memory_vms = p.memory_vms
        self.threads = p.threads
        self.nice = p.nice
        self.cpu_time = p.cpu_time
        self.cmdline = p.cmdline
        self.proc_ref = p
        self.emit("updated")


class DetailsView(Gtk.Box):
    """Flat technical process table akin to Windows Task Manager Details tab."""

    def __init__(self, on_request_refresh=None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.on_request_refresh = on_request_refresh
        self._last_snapshot: SystemSnapshot | None = None
        self._search_text = ""
        self._items: dict[int, DetailRowItem] = {}

        # Toolbar
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_top(10)
        bar.set_margin_bottom(8)
        bar.set_margin_start(14)
        bar.set_margin_end(14)
        self.append(bar)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Filtrer par nom, PID, utilisateur ou commande…")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", self._on_search)
        bar.append(self.search_entry)

        self.inspect_btn = Gtk.Button(label="Inspecter")
        self.inspect_btn.set_sensitive(False)
        self.inspect_btn.connect("clicked", self._on_inspect)
        bar.append(self.inspect_btn)

        self.kill_btn = Gtk.Button(label="Terminer (SIGTERM)")
        self.kill_btn.add_css_class("destructive-action")
        self.kill_btn.set_sensitive(False)
        self.kill_btn.connect("clicked", self._on_terminate)
        bar.append(self.kill_btn)

        # ColumnView
        self.store = Gio.ListStore(item_type=DetailRowItem)
        self.col_view = Gtk.ColumnView()
        self.col_view.set_show_row_separators(True)
        self.sort_model = Gtk.SortListModel.new(self.store, self.col_view.get_sorter())
        self.selection = Gtk.SingleSelection.new(self.sort_model)
        self.selection.set_autoselect(False)
        self.selection.connect("selection-changed", self._on_sel_changed)
        self.col_view.set_model(self.selection)
        self.col_view.connect("activate", lambda *_: self._on_inspect())

        self._add_col("Nom", 170, lambda i: i.name, lambda i: i.name.lower())
        col_pid = self._add_col("PID", 76, lambda i: str(i.pid), lambda i: i.pid, xalign=1.0, tabular=True)
        self._add_col("PPID", 76, lambda i: str(i.ppid), lambda i: i.ppid, xalign=1.0, tabular=True)
        self._add_col("Utilisateur", 105, lambda i: i.username, lambda i: i.username.lower())
        self._add_col("État", 130, lambda i: i.status_label, lambda i: i.status_label)
        col_cpu = self._add_col(
            "CPU",
            86,
            lambda i: format_percent(i.cpu_percent),
            lambda i: i.cpu_percent,
            xalign=1.0,
            tabular=True,
        )
        self._add_col(
            "Mémoire RSS",
            115,
            lambda i: format_bytes(i.memory_rss),
            lambda i: i.memory_rss,
            xalign=1.0,
            tabular=True,
        )
        self._add_col(
            "Mémoire VMS",
            115,
            lambda i: format_bytes(i.memory_vms),
            lambda i: i.memory_vms,
            xalign=1.0,
            tabular=True,
        )
        self._add_col("Threads", 78, lambda i: str(i.threads), lambda i: i.threads, xalign=1.0, tabular=True)
        self._add_col("Nice", 62, lambda i: str(i.nice), lambda i: i.nice, xalign=1.0, tabular=True)
        self._add_col(
            "Temps CPU",
            92,
            lambda i: format_cpu_time(i.cpu_time),
            lambda i: i.cpu_time,
            xalign=1.0,
            tabular=True,
        )
        self._add_col("Ligne de commande", 320, lambda i: i.cmdline, lambda i: i.cmdline.lower(), expand=True, mono=True)

        self.col_view.sort_by_column(col_cpu, Gtk.SortType.DESCENDING)
        _ = col_pid

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_hexpand(True)
        scroll.set_child(self.col_view)
        self.append(scroll)

    def _add_col(
        self,
        title: str,
        width: int,
        getter,
        sort_key,
        xalign: float = 0.0,
        tabular: bool = False,
        expand: bool = False,
        mono: bool = False,
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()

        def setup(_f, li: Gtk.ListItem) -> None:
            lbl = Gtk.Label(xalign=xalign)
            lbl.set_ellipsize(3)
            lbl.set_margin_start(6)
            lbl.set_margin_end(6)
            lbl.set_margin_top(4)
            lbl.set_margin_bottom(4)
            if tabular:
                lbl.add_css_class("tabular")
            if mono:
                lbl.add_css_class("mono")
            li.set_child(lbl)

        def bind(_f, li: Gtk.ListItem) -> None:
            item: DetailRowItem = li.get_item()
            lbl: Gtk.Label = li.get_child()
            lbl.set_text(getter(item))
            sid = item.connect("updated", lambda it: lbl.set_text(getter(it)))
            li._sig = (item, sid)  # type: ignore[attr-defined]

        def unbind(_f, li: Gtk.ListItem) -> None:
            sig = getattr(li, "_sig", None)
            if sig:
                item, sid = sig
                item.disconnect(sid)
                li._sig = None  # type: ignore[attr-defined]

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        factory.connect("unbind", unbind)

        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        if expand:
            col.set_expand(True)
        else:
            col.set_fixed_width(width)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _d: (sort_key(a) > sort_key(b)) - (sort_key(a) < sort_key(b))
            )
        )
        self.col_view.append_column(col)
        return col

    def _selected(self) -> DetailRowItem | None:
        item = self.selection.get_selected_item()
        return item if isinstance(item, DetailRowItem) else None

    def _on_sel_changed(self, *_args) -> None:
        has = self._selected() is not None
        self.inspect_btn.set_sensitive(has)
        self.kill_btn.set_sensitive(has)

    def _on_inspect(self, *_args) -> None:
        item = self._selected()
        if not item or not item.proc_ref:
            return
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            ProcessDetailsDialog(root, item.proc_ref, on_action_done=self.on_request_refresh).present()

    def _on_terminate(self, *_args) -> None:
        item = self._selected()
        if not item:
            return
        send_process_signal([item.pid], signal.SIGTERM)
        if self.on_request_refresh:
            GLib.timeout_add(250, lambda: (self.on_request_refresh(), False)[1])

    def _on_search(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text().strip().lower()
        if self._last_snapshot:
            self._sync(self._last_snapshot)

    def update_snapshot(self, snap: SystemSnapshot) -> None:
        self._last_snapshot = snap
        self._sync(snap)

    def _sync(self, snap: SystemSnapshot) -> None:
        sel = self._selected()
        sel_pid = sel.pid if sel else None
        desired: set[int] = set()

        for p in snap.processes:
            if self._search_text:
                q = self._search_text
                if (
                    q not in p.name.lower()
                    and q not in str(p.pid)
                    and q not in p.username.lower()
                    and q not in p.cmdline.lower()
                ):
                    continue
            desired.add(p.pid)
            item = self._items.get(p.pid)
            if item is None:
                item = DetailRowItem(p.pid)
                self._items[p.pid] = item
                self.store.append(item)
            item.update(p)

        for idx in range(self.store.get_n_items() - 1, -1, -1):
            it = self.store.get_item(idx)
            if it and it.pid not in desired:
                self.store.remove(idx)
                self._items.pop(it.pid, None)

        sorter = self.col_view.get_sorter()
        if sorter:
            sorter.changed(Gtk.SorterChange.DIFFERENT)

        if sel_pid is not None:
            for pos in range(self.sort_model.get_n_items()):
                it = self.sort_model.get_item(pos)
                if isinstance(it, DetailRowItem) and it.pid == sel_pid:
                    if self.selection.get_selected() != pos:
                        self.selection.set_selected(pos)
                    break
