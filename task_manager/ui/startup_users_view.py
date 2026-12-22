"""Onglets Démarrage & Services (systemd/XDG) et Utilisateurs."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from ..formatters import format_bytes, format_percent
from ..models import StartupEntry, SystemSnapshot, SystemUnit
from ..process_actions import (
    list_startup_entries,
    list_system_units,
    toggle_user_startup_entry,
)


class StartupServicesView(Gtk.Box):
    """Combined Startup Applications & Systemd Services view for Linux."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._mode = "startup"
        self._entries: list[StartupEntry] = []
        self._units: list[SystemUnit] = []
        self._loaded = False

        # Toolbar
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.set_margin_top(10)
        bar.set_margin_bottom(8)
        bar.set_margin_start(14)
        bar.set_margin_end(14)
        self.append(bar)

        seg = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        seg.add_css_class("linked")
        bar.append(seg)

        self.btn_startup = Gtk.ToggleButton(label="Applications au démarrage")
        self.btn_startup.set_active(True)
        self.btn_services = Gtk.ToggleButton(label="Services systemd")
        self.btn_services.set_group(self.btn_startup)
        self.btn_startup.connect("toggled", self._on_mode_changed, "startup")
        self.btn_services.connect("toggled", self._on_mode_changed, "services")
        seg.append(self.btn_startup)
        seg.append(self.btn_services)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Rechercher une application de démarrage ou un service…")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", lambda *_: self._render())
        bar.append(self.search_entry)

        refresh_btn = Gtk.Button(label="Actualiser")
        refresh_btn.connect("clicked", lambda *_: self.reload())
        bar.append(refresh_btn)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self.append(scroll)

        self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.content_box.set_margin_top(8)
        self.content_box.set_margin_bottom(16)
        self.content_box.set_margin_start(16)
        self.content_box.set_margin_end(16)
        scroll.set_child(self.content_box)

    def ensure_loaded(self) -> None:
        if not self._loaded:
            self.reload()

    def reload(self) -> None:
        self._entries = list_startup_entries()
        self._units = list_system_units()
        self._loaded = True
        self._render()

    def _on_mode_changed(self, btn: Gtk.ToggleButton, mode: str) -> None:
        if btn.get_active():
            self._mode = mode
            self.ensure_loaded()
            self._render()

    def _clear(self) -> None:
        while c := self.content_box.get_first_child():
            self.content_box.remove(c)

    def _render(self) -> None:
        self._clear()
        q = self.search_entry.get_text().strip().lower()

        if self._mode == "startup":
            group = Adw.PreferencesGroup(
                title="Applications lancées à l'ouverture de session",
                description="Entrées XDG Autostart (~/.config/autostart et /etc/xdg/autostart)",
            )
            self.content_box.append(group)
            shown = 0
            for entry in self._entries:
                if q and q not in entry.name.lower() and q not in entry.exec_cmd.lower():
                    continue
                shown += 1
                row = Adw.ActionRow(use_markup=False)
                row.set_title(entry.name)
                row.set_subtitle(
                    f"{entry.exec_cmd}  •  Portée : {'Utilisateur' if entry.scope == 'user' else 'Système'}"
                )
                row.add_prefix(Gtk.Image.new_from_icon_name(entry.icon_name or "application-x-executable"))
                sw = Gtk.Switch()
                sw.set_active(entry.enabled)
                sw.set_valign(Gtk.Align.CENTER)
                sw.connect("state-set", self._on_toggle_startup, entry)
                row.add_suffix(sw)
                group.add(row)

            if shown == 0:
                group.add(Adw.ActionRow(title="Aucune application de démarrage trouvée"))
        else:
            group = Adw.PreferencesGroup(
                title="Services systemd",
                description=f"{len(self._units)} unités chargées (session utilisateur et système)",
            )
            self.content_box.append(group)
            shown = 0
            for unit in self._units:
                if q and q not in unit.name.lower() and q not in unit.description.lower():
                    continue
                if shown >= 250:
                    break
                shown += 1
                row = Adw.ActionRow(use_markup=False)
                row.set_title(f"{unit.name}  ({unit.scope})")
                row.set_subtitle(unit.description or "Service systemd")
                badge = Gtk.Label(label=f"{unit.active_state} ({unit.sub_state})")
                badge.add_css_class("category-badge")
                badge.add_css_class(
                    "badge-running" if unit.active_state == "active" else "badge-bg"
                )
                badge.set_valign(Gtk.Align.CENTER)
                row.add_suffix(badge)
                group.add(row)

            if shown == 0:
                group.add(Adw.ActionRow(title="Aucun service correspondant"))

    def _on_toggle_startup(self, _sw: Gtk.Switch, state: bool, entry: StartupEntry) -> bool:
        ok, _err = toggle_user_startup_entry(entry, state)
        if ok:
            entry.enabled = state
        return False


class UsersView(Gtk.Box):
    """Per-user resource consumption view."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self.append(scroll)

        self.container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.container.set_margin_top(14)
        self.container.set_margin_bottom(16)
        self.container.set_margin_start(18)
        self.container.set_margin_end(18)
        scroll.set_child(self.container)

        self.group = Adw.PreferencesGroup(
            title="Ressources par utilisateur Linux",
            description="Consommation agrégée des processus actifs par compte utilisateur",
        )
        self.container.append(self.group)
        self._user_rows: dict[str, tuple[Adw.ExpanderRow, list[tuple[Adw.ActionRow, Gtk.Label]]]] = {}

    def update_snapshot(self, snap: SystemSnapshot) -> None:
        active_users = {u.username for u in snap.users}

        for uname in list(self._user_rows):
            if uname not in active_users:
                exp, _ = self._user_rows.pop(uname)
                self.group.remove(exp)

        for user in snap.users:
            subtitle = (
                f"{user.app_count} applications  •  {user.process_count} processus  •  "
                f"CPU {format_percent(user.cpu_percent)}  •  RAM {format_bytes(user.memory_rss)} ({format_percent(user.memory_percent)})"
            )
            entry = self._user_rows.get(user.username)
            if entry is None:
                exp = Adw.ExpanderRow(use_markup=False)
                exp.set_title(user.username)
                exp.add_prefix(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
                self.group.add(exp)
                child_rows: list[tuple[Adw.ActionRow, Gtk.Label]] = []
                self._user_rows[user.username] = (exp, child_rows)
            else:
                exp, child_rows = entry

            exp.set_subtitle(subtitle)

            top_procs = user.processes[:15]
            # Remove excess rows if process count dropped below 15
            while len(child_rows) > len(top_procs):
                old_row, _ = child_rows.pop()
                exp.remove(old_row)

            for idx, p in enumerate(top_procs):
                if idx < len(child_rows):
                    sub, metrics = child_rows[idx]
                else:
                    sub = Adw.ActionRow(use_markup=False)
                    metrics = Gtk.Label()
                    metrics.add_css_class("tabular")
                    metrics.add_css_class("dim-label")
                    metrics.set_valign(Gtk.Align.CENTER)
                    sub.add_suffix(metrics)
                    exp.add_row(sub)
                    child_rows.append((sub, metrics))

                sub.set_title(f"{p.display_name}  (PID {p.pid})")
                sub.set_subtitle(p.cmdline[:100])
                metrics.set_text(f"{format_percent(p.cpu_percent)}  |  {format_bytes(p.memory_rss)}")
