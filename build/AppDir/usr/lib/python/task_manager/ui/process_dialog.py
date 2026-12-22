"""Boîte de dialogue d'inspection détaillée d'un processus Linux."""

import signal
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from ..formatters import format_bytes, format_cpu_time, format_percent, format_rate
from ..models import ProcessInfo
from ..process_actions import inspect_process_details, send_process_signal, set_process_nice


class ProcessDetailsDialog(Adw.Window):
    """Detailed inspector window for a selected Linux process."""

    def __init__(self, parent: Gtk.Window, proc: ProcessInfo, on_action_done=None) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.proc = proc
        self.on_action_done = on_action_done
        self.set_title(f"{proc.display_name} — PID {proc.pid}")
        self.set_default_size(640, 620)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_content(root)

        header = Adw.HeaderBar()
        root.append(header)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        root.append(scroll)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        body.set_margin_top(16)
        body.set_margin_bottom(16)
        body.set_margin_start(18)
        body.set_margin_end(18)
        scroll.set_child(body)

        # Header summary card
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hero.add_css_class("clean-card")
        icon = Gtk.Image.new_from_icon_name(proc.icon_name or "application-x-executable")
        icon.set_pixel_size(40)
        hero.append(icon)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_box.set_hexpand(True)
        lbl_name = Gtk.Label(label=proc.display_name, xalign=0)
        lbl_name.add_css_class("title-3")
        lbl_sub = Gtk.Label(
            label=f"PID {proc.pid}  •  PPID {proc.ppid}  •  Utilisateur : {proc.username}  •  {proc.status_label}",
            xalign=0,
        )
        lbl_sub.add_css_class("dim-label")
        title_box.append(lbl_name)
        title_box.append(lbl_sub)
        hero.append(title_box)
        body.append(hero)

        # Live runtime stats grid
        stats_group = Adw.PreferencesGroup(title="Ressources instantanées")
        body.append(stats_group)

        details = inspect_process_details(proc.pid)
        rows = [
            ("Processeur (CPU)", f"{format_percent(proc.cpu_percent)} (brut {format_percent(proc.cpu_raw_percent)})"),
            ("Mémoire physique (RSS)", f"{format_bytes(proc.memory_rss)} ({format_percent(proc.memory_percent)})"),
            ("Mémoire virtuelle (VMS)", format_bytes(proc.memory_vms)),
            (
                "Disque E/S (débit)",
                f"Lecture {format_rate(proc.io_read_rate)}  /  Écriture {format_rate(proc.io_write_rate)}",
            ),
            ("Threads / Priorité (nice)", f"{proc.threads} threads  •  nice {proc.nice}"),
            ("Temps CPU cumulé", format_cpu_time(proc.cpu_time)),
            ("Exécutable", details["exe"]),
            ("Répertoire de travail", details["cwd"]),
            ("Ligne de commande", details["cmdline"]),
        ]
        if proc.cgroup:
            rows.append(("Groupe de contrôle (cgroup)", proc.cgroup))
        if details["io_read"] is not None:
            rows.append(
                (
                    "E/S totales cumulées",
                    f"Lu : {format_bytes(details['io_read'])}  •  Écrit : {format_bytes(details['io_write'])}",
                )
            )

        for key, val in rows:
            row = Adw.ActionRow(use_markup=False)
            row.set_title(key)
            row.set_subtitle(str(val))
            row.set_subtitle_selectable(True)
            stats_group.add(row)

        # Signal & priority controls
        actions_group = Adw.PreferencesGroup(title="Contrôle du processus")
        body.append(actions_group)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_margin_top(6)
        btn_box.set_margin_bottom(6)

        btn_term = Gtk.Button(label="Terminer (SIGTERM)")
        btn_term.add_css_class("destructive-action")
        btn_term.connect("clicked", lambda *_: self._send_sig(signal.SIGTERM))

        btn_kill = Gtk.Button(label="Forcer l'arrêt (SIGKILL)")
        btn_kill.add_css_class("destructive-action")
        btn_kill.connect("clicked", lambda *_: self._send_sig(signal.SIGKILL))

        btn_stop = Gtk.Button(label="Suspendre (SIGSTOP)")
        btn_stop.connect("clicked", lambda *_: self._send_sig(signal.SIGSTOP))

        btn_cont = Gtk.Button(label="Reprendre (SIGCONT)")
        btn_cont.connect("clicked", lambda *_: self._send_sig(signal.SIGCONT))

        for b in (btn_term, btn_kill, btn_stop, btn_cont):
            btn_box.append(b)
        actions_group.add(btn_box)

        nice_row = Adw.ActionRow(
            title="Priorité Linux (nice)",
            subtitle="Plus bas = plus prioritaire (-20 à +19)",
        )
        spin = Gtk.SpinButton.new_with_range(-20, 19, 1)
        spin.set_value(proc.nice)
        spin.set_valign(Gtk.Align.CENTER)
        apply_nice = Gtk.Button(label="Appliquer")
        apply_nice.set_valign(Gtk.Align.CENTER)
        apply_nice.connect("clicked", lambda *_: self._apply_nice(int(spin.get_value())))
        nice_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        nice_box.append(spin)
        nice_box.append(apply_nice)
        nice_row.add_suffix(nice_box)
        actions_group.add(nice_row)

        self.feedback_lbl = Gtk.Label(label="", xalign=0)
        self.feedback_lbl.add_css_class("dim-label")
        body.append(self.feedback_lbl)

        # Open files & connections expanders
        files_exp = Adw.ExpanderRow(
            title="Fichiers ouverts",
            subtitle=f"{len(details['open_files'])} descripteurs visibles",
        )
        for fp in details["open_files"]:
            r = Adw.ActionRow(use_markup=False)
            r.set_title(fp)
            files_exp.add_row(r)
        if not details["open_files"]:
            files_exp.add_row(Adw.ActionRow(title="Aucun fichier accessible ou accès restreint"))

        conn_exp = Adw.ExpanderRow(
            title="Connexions réseau",
            subtitle=f"{len(details['connections'])} sockets actifs",
        )
        for c in details["connections"]:
            r = Adw.ActionRow(use_markup=False)
            r.set_title(c)
            conn_exp.add_row(r)
        if not details["connections"]:
            conn_exp.add_row(Adw.ActionRow(title="Aucune connexion réseau ouverte"))

        net_group = Adw.PreferencesGroup(title="Ressources associées")
        net_group.add(files_exp)
        net_group.add(conn_exp)
        body.append(net_group)

    def _send_sig(self, sig: signal.Signals) -> None:
        ok, errs = send_process_signal([self.proc.pid], sig)
        if errs:
            self.feedback_lbl.set_text(errs[0])
        elif ok:
            self.feedback_lbl.set_text(f"Signal {sig.name} envoyé au PID {self.proc.pid}.")
            if self.on_action_done:
                self.on_action_done()
            if sig in (signal.SIGTERM, signal.SIGKILL):
                self.close()

    def _apply_nice(self, value: int) -> None:
        ok, err = set_process_nice(self.proc.pid, value)
        if ok:
            self.feedback_lbl.set_text(f"Priorité nice mise à jour vers {value}.")
            if self.on_action_done:
                self.on_action_done()
        else:
            self.feedback_lbl.set_text(err)
