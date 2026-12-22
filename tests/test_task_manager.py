"""Tests unitaires et de fumée GTK4 pour le Gestionnaire des tâches Linux."""

import os
import shutil
import subprocess
import time
import unittest

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

from task_manager.desktop_registry import DesktopRegistry
from task_manager.formatters import format_bytes, format_net_bits, format_rate, format_uptime
from task_manager.process_actions import inspect_process_details, list_startup_entries, list_system_units
from task_manager.system_monitor import SystemMonitor
from task_manager.ui.window import TaskManagerWindow


class TestFormatters(unittest.TestCase):
    def test_format_bytes(self):
        self.assertEqual(format_bytes(512), "512 o")
        self.assertEqual(format_bytes(2048), "2.0 Ko")
        self.assertEqual(format_bytes(5 * 1024 * 1024), "5.0 Mo")

    def test_format_rates_and_uptime(self):
        self.assertEqual(format_rate(1536), "1.5 Ko/s")
        self.assertEqual(format_net_bits(125_000), "1.0 Mbps")
        self.assertEqual(format_uptime(3661), "01:01:01")


class TestDesktopRegistryAndMonitor(unittest.TestCase):
    def test_cgroup_parsing(self):
        reg = DesktopRegistry()
        unit, hint = reg.extract_cgroup_app(
            "0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-antigravity\\x2dapp-32758.scope"
        )
        self.assertEqual(unit, "app-antigravity-app-32758.scope")
        self.assertEqual(hint, "antigravity-app")

    def test_collect_snapshot(self):
        mon = SystemMonitor()
        time.sleep(0.15)
        snap = mon.collect()
        self.assertGreater(snap.cpu.logical_cores, 0)
        self.assertGreater(snap.memory.total_bytes, 0)
        self.assertGreaterEqual(len(snap.processes), 1)
        self.assertGreaterEqual(len(snap.app_groups), 1)
        self.assertGreater(len(snap.users), 0)

    def test_process_details_self(self):
        details = inspect_process_details(os.getpid())
        self.assertTrue(details["exists"])
        self.assertNotEqual(details["exe"], "—")

    def test_startup_and_units(self):
        entries = list_startup_entries()
        self.assertIsInstance(entries, list)
        units = list_system_units()
        self.assertIsInstance(units, list)


class TestGtkUiSmoke(unittest.TestCase):
    def test_window_lifecycle_and_tabs(self):
        script = """
import cairo
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib
from task_manager.main import TaskManagerApp
from task_manager.ui.process_dialog import ProcessDetailsDialog

app = TaskManagerApp()
app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
errors = []

def on_activate(a):
    try:
        win = a.window
        assert win is not None
        snap = win.monitor.collect()
        win._apply_snapshot(snap)
        for tab in ("processes", "performance", "startup", "users", "details"):
            win.switch_tab(tab)
        # Exercise filtering and ungrouped mode in ProcessesView
        win.processes_view.search_entry.set_text("python")
        win.processes_view.group_btn.set_active(False)
        win.processes_view.group_btn.set_active(True)
        win.processes_view.search_entry.set_text("")
        # Exercise DetailsView search and StartupServicesView switch
        win.details_view.search_entry.set_text("python")
        win.details_view.search_entry.set_text("")
        win.startup_view.btn_services.set_active(True)
        win.startup_view.btn_startup.set_active(True)
        # Ensure UsersView keeps an ExpanderRow expanded across snapshots
        win.switch_tab("users")
        win._apply_snapshot(win.monitor.collect())
        assert win.users_view._user_rows, "Expected at least one user row"
        first_exp, _ = next(iter(win.users_view._user_rows.values()))
        first_exp.set_expanded(True)
        win._apply_snapshot(win.monitor.collect())
        assert first_exp.get_expanded(), "UsersView collapsed expanded row on refresh"

        for comp in ("cpu", "memory", "disk", "network"):
            win.performance_view.select_component(comp)
        win.performance_view.cpu_mode_btn.set_active(True)
        win._apply_snapshot(win.monitor.collect())

        # Render Cairo charts onto an image surface to verify draw code
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 200)
        cr = cairo.Context(surf)
        win.performance_view.main_chart._on_draw(win.performance_view.main_chart, cr, 400, 200)

        # Open ProcessDetailsDialog for current process
        if snap.processes:
            dlg = ProcessDetailsDialog(win, snap.processes[0])
            dlg.close()

        win.close()
    except Exception as exc:
        errors.append(repr(exc))
    finally:
        a.quit()

app.connect_after("activate", on_activate)
GLib.timeout_add(5000, lambda: (app.quit(), False)[1])
app.run([])
assert not errors, f"UI smoke errors: {errors}"
print("UI_SMOKE_OK")
"""
        env = os.environ.copy()
        broadway_proc = None
        cache_dir = None
        sock_path = None
        if not Gtk.init_check() or Gdk.Display.get_default() is None:
            broadway_bin = shutil.which("gtk4-broadwayd")
            if not broadway_bin:
                self.skipTest("No display backend available")
            cache_dir = f"/tmp/tm-cache-{os.getpid()}"
            os.makedirs(cache_dir, exist_ok=True)
            sock_path = f"/tmp/broadway-http-{os.getpid()}.sock"
            if os.path.exists(sock_path):
                os.unlink(sock_path)
            broadway_env = os.environ.copy()
            broadway_env["XDG_CACHE_HOME"] = cache_dir
            broadway_proc = subprocess.Popen(
                [broadway_bin, "-u", sock_path, ":14"],
                env=broadway_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            display_sock = os.path.join(cache_dir, "broadway15.socket")
            for _ in range(30):
                if os.path.exists(display_sock):
                    break
                if broadway_proc.poll() is not None:
                    out, err = broadway_proc.communicate()
                    self.fail(f"broadwayd exited early: {out} {err}")
                time.sleep(0.1)
            env["XDG_CACHE_HOME"] = cache_dir
            env["GDK_BACKEND"] = "broadway"
            env["BROADWAY_DISPLAY"] = ":14"
            env.pop("WAYLAND_DISPLAY", None)
            env.pop("DISPLAY", None)

        try:
            res = subprocess.run(
                ["python3", "-c", script],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
            self.assertIn("UI_SMOKE_OK", res.stdout)

            # Verify `python3 -m task_manager.main` (used by AppRun) actually stays running
            mod_proc = subprocess.Popen(
                ["python3", "-m", "task_manager.main"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                time.sleep(0.8)
                self.assertIsNone(
                    mod_proc.poll(),
                    msg=f"python3 -m task_manager.main exited prematurely (rc={mod_proc.returncode})",
                )
            finally:
                mod_proc.terminate()
                out, err = mod_proc.communicate(timeout=3)
                _ = out, err
        finally:
            if broadway_proc is not None:
                broadway_proc.terminate()
                broadway_proc.wait(timeout=2)
                if broadway_proc.stdout:
                    broadway_proc.stdout.close()
                if broadway_proc.stderr:
                    broadway_proc.stderr.close()
            if cache_dir and os.path.isdir(cache_dir):
                shutil.rmtree(cache_dir, ignore_errors=True)
            if sock_path and os.path.exists(sock_path):
                os.unlink(sock_path)


if __name__ == "__main__":
    unittest.main()
