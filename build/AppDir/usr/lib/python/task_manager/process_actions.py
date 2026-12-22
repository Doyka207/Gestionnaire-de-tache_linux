"""Actions sur les processus, démarrage autostart et services systemd."""

from pathlib import Path
import os
import shutil
import signal
import subprocess
from typing import Any

import psutil

from .models import StartupEntry, SystemUnit


def send_process_signal(pids: list[int], sig: signal.Signals) -> tuple[int, list[str]]:
    """Send a POSIX signal to one or more PIDs. Returns (succeeded_count, error_messages)."""
    ok = 0
    errors: list[str] = []
    for pid in pids:
        try:
            os.kill(pid, sig)
            ok += 1
        except ProcessLookupError:
            # Already exited
            ok += 1
        except PermissionError:
            errors.append(f"PID {pid} : permission refusée")
        except OSError as exc:
            errors.append(f"PID {pid} : {exc}")
    return ok, errors


def set_process_nice(pid: int, nice_value: int) -> tuple[bool, str]:
    """Adjust process niceness (-20 to 19)."""
    try:
        proc = psutil.Process(pid)
        proc.nice(max(-20, min(19, nice_value)))
        return True, ""
    except psutil.AccessDenied:
        return False, "Permission refusée pour modifier la priorité."
    except psutil.NoSuchProcess:
        return False, "Ce processus n'existe plus."
    except OSError as exc:
        return False, str(exc)


def inspect_process_details(pid: int) -> dict[str, Any]:
    """Collect detailed runtime metadata for a single PID."""
    details: dict[str, Any] = {
        "pid": pid,
        "exists": False,
        "open_files": [],
        "connections": [],
        "memory_maps_count": 0,
        "cwd": "—",
        "exe": "—",
        "cmdline": "—",
        "environ": {},
        "ctx_switches": None,
        "io_read": None,
        "io_write": None,
    }
    try:
        proc = psutil.Process(pid)
        details["exists"] = True
        with proc.oneshot():
            try:
                details["cwd"] = proc.cwd()
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                details["exe"] = proc.exe() or "—"
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                cmd = proc.cmdline()
                details["cmdline"] = " ".join(cmd) if cmd else f"[{proc.name()}]"
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                details["ctx_switches"] = proc.num_ctx_switches()
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                io = proc.io_counters()
                details["io_read"] = io.read_bytes
                details["io_write"] = io.write_bytes
            except psutil.AccessDenied, psutil.NoSuchProcess, AttributeError:
                pass
            try:
                details["open_files"] = [f.path for f in proc.open_files()[:80]]
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                conns = proc.net_connections()
                formatted = []
                for c in conns[:60]:
                    laddr = f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "—"
                    raddr = f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "—"
                    formatted.append(f"{laddr} → {raddr} ({c.status})")
                details["connections"] = formatted
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
            try:
                details["environ"] = dict(list(proc.environ().items())[:40])
            except psutil.AccessDenied, psutil.NoSuchProcess:
                pass
    except psutil.NoSuchProcess:
        pass
    return details


def list_startup_entries() -> list[StartupEntry]:
    """Read XDG autostart entries from user and system directories."""
    user_dir = Path.home() / ".config/autostart"
    sys_dir = Path("/etc/xdg/autostart")
    seen: dict[str, StartupEntry] = {}

    for scope, directory in (("user", user_dir), ("system", sys_dir)):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.desktop")):
            if path.name in seen:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            in_entry = False
            kv: dict[str, str] = {}
            for raw in text.splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if in_entry and "=" in line:
                    k, v = line.split("=", 1)
                    kv.setdefault(k.strip(), v.strip())

            name = kv.get("Name[fr]") or kv.get("Name") or path.stem
            comment = kv.get("Comment[fr]") or kv.get("Comment") or ""
            exec_cmd = kv.get("Exec", "")
            icon_name = kv.get("Icon", "application-x-executable")
            hidden = kv.get("Hidden", "").lower() == "true"
            enabled_val = kv.get("X-GNOME-Autostart-enabled", "true").lower() != "false"
            seen[path.name] = StartupEntry(
                name=name,
                comment=comment,
                exec_cmd=exec_cmd,
                icon_name=icon_name,
                enabled=not hidden and enabled_val,
                scope=scope,
                path=str(path),
            )

    return sorted(seen.values(), key=lambda e: (not e.enabled, e.name.lower()))


def toggle_user_startup_entry(entry: StartupEntry, enabled: bool) -> tuple[bool, str]:
    """Enable or disable an XDG autostart entry by writing to ~/.config/autostart."""
    src = Path(entry.path)
    user_dir = Path.home() / ".config/autostart"
    user_dir.mkdir(parents=True, exist_ok=True)
    target = user_dir / src.name

    try:
        content = src.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, str(exc)

    lines = content.splitlines()
    new_lines: list[str] = []
    has_hidden = False
    has_gnome_enabled = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("Hidden="):
            new_lines.append(f"Hidden={'false' if enabled else 'true'}")
            has_hidden = True
        elif stripped.startswith("X-GNOME-Autostart-enabled="):
            new_lines.append(f"X-GNOME-Autostart-enabled={'true' if enabled else 'false'}")
            has_gnome_enabled = True
        else:
            new_lines.append(line)

    if not has_hidden:
        new_lines.append(f"Hidden={'false' if enabled else 'true'}")
    if not has_gnome_enabled:
        new_lines.append(f"X-GNOME-Autostart-enabled={'true' if enabled else 'false'}")

    try:
        target.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return True, ""
    except OSError as exc:
        return False, str(exc)


def list_system_units() -> list[SystemUnit]:
    """List active and loaded systemd services (user and system)."""
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return []

    units: list[SystemUnit] = []
    for scope, extra_args in (("user", ["--user"]), ("system", [])):
        try:
            res = subprocess.run(
                [
                    systemctl,
                    *extra_args,
                    "list-units",
                    "--type=service",
                    "--all",
                    "--no-pager",
                    "--no-legend",
                    "--plain",
                ],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode != 0:
                continue
            for line in res.stdout.splitlines():
                parts = line.split(None, 4)
                if len(parts) < 4:
                    continue
                name, load_s, active_s, sub_s = parts[:4]
                desc = parts[4].strip() if len(parts) > 4 else ""
                units.append(
                    SystemUnit(
                        name=name,
                        scope=scope,
                        load_state=load_s,
                        active_state=active_s,
                        sub_state=sub_s,
                        description=desc,
                    )
                )
        except Exception:
            continue

    return units
