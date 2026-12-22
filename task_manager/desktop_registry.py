"""Résolution des applications Linux (.desktop, cgroups systemd) et classification."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex

from .models import ProcessCategory


@dataclass
class DesktopAppMeta:
    desktop_id: str
    name: str
    icon_name: str
    exec_bin: str
    startup_wm_class: str
    no_display: bool
    is_terminal: bool


_KNOWN_TERMINALS = {
    "konsole",
    "gnome-terminal",
    "gnome-terminal-server",
    "kitty",
    "alacritty",
    "wezterm",
    "wezterm-gui",
    "foot",
    "tilix",
    "terminator",
    "xfce4-terminal",
    "xterm",
    "urxvt",
    "ghostty",
}

_KNOWN_GUI_BINARIES = {
    "firefox",
    "firefox-bin",
    "chromium",
    "chrome",
    "google-chrome",
    "brave",
    "vivaldi-bin",
    "opera",
    "code",
    "code-oss",
    "codium",
    "antigravity",
    "discord",
    "slack",
    "telegram-desktop",
    "spotify",
    "steam",
    "vlc",
    "mpv",
    "obs",
    "gimp",
    "inkscape",
    "blender",
    "libreoffice",
    "soffice.bin",
    "dolphin",
    "nautilus",
    "thunar",
    "nemo",
    "kate",
    "gedit",
    "gnome-text-editor",
    "okular",
    "evince",
    "spectacle",
    "ark",
    "kwrite",
    "systemsettings",
    "gnome-control-center",
    "plasma-systemmonitor",
    "btop",
    "htop",
    "pavucontrol",
    "thunderbird",
    "obsidian",
    "notion-app",
    "zoom",
    "teams",
    "krita",
    "kdenlive",
    "audacity",
}

_SYSTEM_DESKTOP_HELPERS = {
    "plasmashell",
    "kwin_wayland",
    "kwin_x11",
    "gnome-shell",
    "xdg-desktop-portal",
    "xdg-desktop-portal-kde",
    "xdg-desktop-portal-gtk",
    "pipewire",
    "wireplumber",
    "pulseaudio",
    "dbus-daemon",
    "dbus-broker",
    "systemd",
    "kded6",
    "kded5",
    "ksmserver",
    "kglobalacceld",
    "kactivitymanagerd",
    "polkit-kde-authentication-agent-1",
    "xwaylandvideobridge",
    "ibus-daemon",
    "fcitx5",
    "at-spi-bus-launcher",
    "at-spi2-registryd",
    "gvfsd",
}

_SYSTEMD_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")


def _unescape_systemd_unit(name: str) -> str:
    return _SYSTEMD_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), name)


def _desktop_search_dirs() -> list[Path]:
    dirs = [
        Path.home() / ".local/share/applications",
        Path.home() / ".local/share/flatpak/exports/share/applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    ]
    xdg_dirs = os.environ.get("XDG_DATA_DIRS", "")
    for d in xdg_dirs.split(":"):
        if d:
            p = Path(d) / "applications"
            if p not in dirs:
                dirs.append(p)
    return [d for d in dirs if d.is_dir()]


def _parse_desktop_file(path: Path) -> DesktopAppMeta | None:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    in_entry = False
    values: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key not in values:
            values[key] = val.strip()

    if values.get("Type", "Application") != "Application":
        return None

    name = values.get("Name[fr]") or values.get("Name")
    if not name:
        return None

    exec_raw = values.get("Exec", "")
    exec_bin = ""
    if exec_raw:
        try:
            tokens = shlex.split(exec_raw)
        except ValueError:
            tokens = exec_raw.split()
        for tok in tokens:
            if "=" in tok and not tok.startswith("/"):
                continue
            if tok in ("env", "flatpak", "run", "/usr/bin/env"):
                continue
            exec_bin = os.path.basename(tok).lower()
            break

    icon_name = values.get("Icon", "application-x-executable")
    no_display = values.get("NoDisplay", "").lower() == "true"
    is_terminal = values.get("Terminal", "").lower() == "true"
    wm_class = values.get("StartupWMClass", "").lower()
    desktop_id = path.stem.lower()

    return DesktopAppMeta(
        desktop_id=desktop_id,
        name=name,
        icon_name=icon_name,
        exec_bin=exec_bin,
        startup_wm_class=wm_class,
        no_display=no_display,
        is_terminal=is_terminal,
    )


class DesktopRegistry:
    """Indexes installed .desktop applications for friendly names, icons, and classification."""

    def __init__(self) -> None:
        self.by_id: dict[str, DesktopAppMeta] = {}
        self.by_bin: dict[str, DesktopAppMeta] = {}
        self.by_wm_class: dict[str, DesktopAppMeta] = {}
        self._refresh()

    def _refresh(self) -> None:
        for directory in _desktop_search_dirs():
            try:
                files = sorted(directory.glob("*.desktop"))
            except OSError:
                continue
            for path in files:
                meta = _parse_desktop_file(path)
                if not meta:
                    continue
                if meta.desktop_id not in self.by_id:
                    self.by_id[meta.desktop_id] = meta
                if meta.exec_bin and meta.exec_bin not in self.by_bin:
                    # Prefer visible GUI entries over NoDisplay helpers
                    self.by_bin[meta.exec_bin] = meta
                elif (
                    meta.exec_bin
                    and self.by_bin[meta.exec_bin].no_display
                    and not meta.no_display
                ):
                    self.by_bin[meta.exec_bin] = meta
                if meta.startup_wm_class and meta.startup_wm_class not in self.by_wm_class:
                    self.by_wm_class[meta.startup_wm_class] = meta

    def extract_cgroup_app(self, cgroup: str) -> tuple[str | None, str | None]:
        """Extract (scope_or_unit_key, desktop_hint) from systemd cgroup path."""
        if not cgroup:
            return None, None
        parts = cgroup.strip().split("/")
        for part in reversed(parts):
            if part.startswith("app-") and (part.endswith(".scope") or part.endswith(".service")):
                unit = _unescape_systemd_unit(part)
                # e.g. app-firefox-1234.scope -> firefox; app-org.kde.konsole@abc.service -> org.kde.konsole
                stem = unit[4:]
                stem = re.sub(r"\.(scope|service)$", "", stem)
                stem = re.sub(r"@.*$", "", stem)
                stem = re.sub(r"-\d+$", "", stem)
                # Also handle gnome launched prefix like gnome-launched-foo.desktop
                stem = re.sub(r"^gnome-launched-", "", stem)
                stem = re.sub(r"\.desktop$", "", stem)
                return unit, stem.lower()
        return None, None

    def match_meta(
        self,
        proc_name: str,
        exe_name: str,
        cmdline: str,
        cgroup_hint: str | None,
    ) -> DesktopAppMeta | None:
        candidates = []
        if cgroup_hint:
            candidates.append(cgroup_hint)
            if "." in cgroup_hint:
                candidates.append(cgroup_hint.split(".")[-1])
        if exe_name:
            candidates.append(exe_name.lower())
        if proc_name:
            candidates.append(proc_name.lower())

        for cand in candidates:
            if cand in self.by_id:
                return self.by_id[cand]
            if cand in self.by_wm_class:
                return self.by_wm_class[cand]
            if cand in self.by_bin:
                return self.by_bin[cand]

        # Heuristic for Electron / Python / Java apps launched with desktop path or app name
        cmd_lower = cmdline.lower()
        for app_id, meta in self.by_id.items():
            if len(app_id) >= 4 and not meta.no_display and f"/{app_id}" in cmd_lower:
                return meta
        return None

    def classify(
        self,
        proc_name: str,
        exe: str,
        cmdline: str,
        uid: int,
        current_uid: int,
        cgroup: str,
        has_tty: bool,
    ) -> tuple[str, str, ProcessCategory, str]:
        """Return (display_name, icon_name, category, app_key)."""
        exe_base = os.path.basename(exe).lower() if exe else ""
        proc_lower = proc_name.lower()
        unit_key, cgroup_hint = self.extract_cgroup_app(cgroup)

        # Kernel threads or root/system users
        if uid != current_uid:
            meta = self.match_meta(proc_name, exe_base, cmdline, cgroup_hint)
            name = meta.name if meta else proc_name
            icon = meta.icon_name if meta else "system-run-symbolic"
            return name, icon, "system", f"sys:{proc_lower}"

        # Known background desktop daemons stay in background even if user-owned
        if proc_lower in _SYSTEM_DESKTOP_HELPERS or exe_base in _SYSTEM_DESKTOP_HELPERS:
            return proc_name, "system-run-symbolic", "background", f"bg:{proc_lower}"

        meta = self.match_meta(proc_name, exe_base, cmdline, cgroup_hint)

        is_in_app_slice = "/app.slice/" in cgroup or unit_key is not None
        is_known_gui = (
            proc_lower in _KNOWN_GUI_BINARIES
            or exe_base in _KNOWN_GUI_BINARIES
            or proc_lower in _KNOWN_TERMINALS
            or exe_base in _KNOWN_TERMINALS
        )

        if meta and not meta.no_display:
            icon = meta.icon_name or "application-x-executable"
            app_key = f"app:{unit_key or meta.desktop_id}"
            category: ProcessCategory = "app" if (not meta.is_terminal or is_in_app_slice or is_known_gui) else "app"
            return meta.name, icon, category, app_key

        if is_in_app_slice and cgroup_hint:
            pretty = cgroup_hint.replace("-app", "").replace("-", " ").title()
            return pretty, "application-x-executable", "app", f"app:{unit_key}"

        if is_known_gui:
            pretty = proc_name.capitalize() if proc_name.islower() else proc_name
            return pretty, "application-x-executable", "app", f"app:{exe_base or proc_lower}"

        if has_tty and proc_lower not in {"bash", "zsh", "fish", "sh", "systemd"}:
            return proc_name, "utilities-terminal-symbolic", "background", f"bg:{proc_lower}"

        return proc_name, "application-x-executable-symbolic", "background", f"bg:{proc_lower}"
