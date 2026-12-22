"""Fenêtre principale du Gestionnaire des tâches Linux."""

import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from ..models import SystemSnapshot
from ..system_monitor import SystemMonitor
from .details_view import DetailsView
from .performance_view import PerformanceView
from .processes_view import ProcessesView
from .startup_users_view import StartupServicesView, UsersView


class TaskManagerWindow(Adw.ApplicationWindow):
    """Windows Task Manager-inspired clean main window for Linux."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app)
        self.set_title("Gestionnaire des tâches")
        self.set_default_size(1160, 740)
        self.set_size_request(820, 520)

        self.monitor = SystemMonitor()
        self._interval_ms = 1000
        self._paused = False
        self._collecting = False
        self._last_snapshot: SystemSnapshot | None = None
        self._timer_id: int | None = None
        self._current_tab = "processes"
        self._nav_buttons: dict[str, Gtk.Button] = {}
        self._dark_override: bool | None = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_content(root)

        self._build_header(root)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.set_vexpand(True)
        root.append(body)

        self._build_nav_rail(body)
        self._build_pages(body)

        self.connect("close-request", self._on_close)

        # Initial collection immediately, then start periodic timer
        self._trigger_collect()
        self._reschedule_timer()

    def _build_header(self, root: Gtk.Box) -> None:
        header = Adw.HeaderBar()
        root.append(header)

        title_widget = Adw.WindowTitle(
            title="Gestionnaire des tâches",
            subtitle="Moniteur système Linux",
        )
        header.set_title_widget(title_widget)

        # Refresh interval selector
        rates = Gtk.StringList.new(["0,5 s", "1,0 s", "2,0 s", "Pause"])
        self.rate_dropdown = Gtk.DropDown(model=rates)
        self.rate_dropdown.set_selected(1)
        self.rate_dropdown.set_tooltip_text("Fréquence d'actualisation")
        self.rate_dropdown.connect("notify::selected", self._on_rate_changed)
        header.pack_end(self.rate_dropdown)

        # Manual refresh
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Actualiser maintenant")
        refresh_btn.connect("clicked", lambda *_: self._trigger_collect())
        header.pack_end(refresh_btn)

        # Theme toggle
        self.theme_btn = Gtk.Button.new_from_icon_name("weather-clear-night-symbolic")
        self.theme_btn.set_tooltip_text("Basculer thème clair / sombre")
        self.theme_btn.connect("clicked", self._on_toggle_theme)
        header.pack_end(self.theme_btn)

    def _build_nav_rail(self, body: Gtk.Box) -> None:
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        rail.add_css_class("nav-rail")
        rail.set_size_request(196, -1)
        body.append(rail)

        nav_items = [
            ("processes", "Processus", "view-list-symbolic"),
            ("performance", "Performances", "utilities-system-monitor-symbolic"),
            ("startup", "Démarrage & Services", "system-run-symbolic"),
            ("users", "Utilisateurs", "system-users-symbolic"),
            ("details", "Détails", "view-grid-symbolic"),
        ]
        for key, label, icon_name in nav_items:
            btn = Gtk.Button()
            btn.add_css_class("nav-btn")
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            icon = Gtk.Image.new_from_icon_name(icon_name)
            icon.set_pixel_size(18)
            lbl = Gtk.Label(label=label, xalign=0)
            row.append(icon)
            row.append(lbl)
            btn.set_child(row)
            btn.connect("clicked", lambda _b, k=key: self.switch_tab(k))
            rail.append(btn)
            self._nav_buttons[key] = btn

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        rail.append(spacer)

        self.rail_footer = Gtk.Label(label="Linux • GTK4", xalign=0)
        self.rail_footer.add_css_class("dim-label")
        self.rail_footer.set_margin_start(10)
        self.rail_footer.set_margin_bottom(4)
        rail.append(self.rail_footer)

    def _build_pages(self, body: Gtk.Box) -> None:
        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        body.append(self.stack)

        self.processes_view = ProcessesView(
            on_navigate_perf=self._jump_to_perf,
            on_request_refresh=self._trigger_collect,
        )
        self.performance_view = PerformanceView()
        self.startup_view = StartupServicesView()
        self.users_view = UsersView()
        self.details_view = DetailsView(on_request_refresh=self._trigger_collect)

        self.stack.add_named(self.processes_view, "processes")
        self.stack.add_named(self.performance_view, "performance")
        self.stack.add_named(self.startup_view, "startup")
        self.stack.add_named(self.users_view, "users")
        self.stack.add_named(self.details_view, "details")

        self.switch_tab("processes")

    def switch_tab(self, key: str) -> None:
        self._current_tab = key
        self.stack.set_visible_child_name(key)
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")
        if key == "startup":
            self.startup_view.ensure_loaded()
        elif key == "users" and self._last_snapshot is not None:
            self.users_view.update_snapshot(self._last_snapshot)

    def _jump_to_perf(self, component_prefix: str) -> None:
        self.switch_tab("performance")
        self.performance_view.select_component(component_prefix)

    def _on_rate_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        idx = dropdown.get_selected()
        if idx == 0:
            self._paused = False
            self._interval_ms = 500
        elif idx == 1:
            self._paused = False
            self._interval_ms = 1000
        elif idx == 2:
            self._paused = False
            self._interval_ms = 2000
        else:
            self._paused = True
        self._reschedule_timer()

    def _on_toggle_theme(self, _btn: Gtk.Button) -> None:
        sm = Adw.StyleManager.get_default()
        currently_dark = sm.get_dark()
        if currently_dark:
            sm.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            self.theme_btn.set_icon_name("weather-clear-night-symbolic")
        else:
            sm.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            self.theme_btn.set_icon_name("weather-clear-symbolic")

    def _reschedule_timer(self) -> None:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        if not self._paused:
            self._timer_id = GLib.timeout_add(self._interval_ms, self._on_timer_tick)

    def _on_timer_tick(self) -> bool:
        if not self._paused:
            self._trigger_collect()
        return True

    def _trigger_collect(self) -> None:
        if self._collecting:
            return
        self._collecting = True

        def worker() -> None:
            snap = self.monitor.collect()
            GLib.idle_add(self._apply_snapshot, snap)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_snapshot(self, snap: SystemSnapshot) -> bool:
        self._collecting = False
        self._last_snapshot = snap
        self.processes_view.update_snapshot(snap)
        self.performance_view.update_snapshot(snap)
        self.details_view.update_snapshot(snap)
        if self._current_tab == "users":
            self.users_view.update_snapshot(snap)
        return False

    def _on_close(self, *_args) -> bool:
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
            self._timer_id = None
        return False
