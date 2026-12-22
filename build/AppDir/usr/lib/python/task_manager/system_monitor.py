"""Collecteur temps réel des métriques système et processus Linux."""

from collections import defaultdict
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import psutil

from .desktop_registry import DesktopRegistry
from .models import (
    AppGroup,
    CpuMetrics,
    DiskDeviceMetrics,
    GpuMetrics,
    MemoryMetrics,
    MountUsage,
    NetworkInterfaceMetrics,
    ProcessInfo,
    SystemSnapshot,
    UserSummary,
)

_STATUS_FR = {
    psutil.STATUS_RUNNING: "En cours d'exécution",
    psutil.STATUS_SLEEPING: "En veille",
    psutil.STATUS_DISK_SLEEP: "Attente E/S",
    psutil.STATUS_STOPPED: "Suspendu",
    psutil.STATUS_TRACING_STOP: "Traçage",
    psutil.STATUS_ZOMBIE: "Zombie",
    psutil.STATUS_DEAD: "Terminé",
    psutil.STATUS_IDLE: "Inactif",
}

_PHYS_DISK_RE = re.compile(r"^(nvme\d+n\d+|sd[a-z]+|vd[a-z]+|hd[a-z]+|mmcblk\d+)$")


def _read_cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "Processeur Linux"


def _read_cgroup(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cgroup", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _read_disk_model(dev_name: str) -> str:
    for rel in (f"/sys/block/{dev_name}/device/model", f"/sys/block/{dev_name}/device/name"):
        p = Path(rel)
        if p.is_file():
            try:
                text = p.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    return text
            except OSError:
                pass
    return dev_name


def _parent_block_device(device_path: str, known_disks: set[str]) -> str | None:
    base = os.path.basename(device_path)
    if base in known_disks:
        return base
    # e.g. nvme0n1p2 -> nvme0n1, sda1 -> sda, mmcblk0p1 -> mmcblk0
    m = re.match(r"^(nvme\d+n\d+|mmcblk\d+)p\d+$", base)
    if m and m.group(1) in known_disks:
        return m.group(1)
    m2 = re.match(r"^([svh]d[a-z]+)\d+$", base)
    if m2 and m2.group(1) in known_disks:
        return m2.group(1)
    return None


class SystemMonitor:
    """Collects live Linux hardware, resource, and process snapshots."""

    def __init__(self) -> None:
        self.registry = DesktopRegistry()
        self.current_uid = os.getuid()
        self.cpu_model = _read_cpu_model()
        self.physical_cores = psutil.cpu_count(logical=False) or 1
        self.logical_cores = psutil.cpu_count(logical=True) or 1
        self.nvidia_smi = shutil.which("nvidia-smi")

        # Prime psutil counters
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)

        self._last_time = time.monotonic()
        self._last_cpu_stats = psutil.cpu_stats()
        self._last_proc_cpu: dict[int, float] = {}
        self._last_proc_io: dict[int, tuple[int, int]] = {}
        self._last_disk_io = psutil.disk_io_counters(perdisk=True) or {}
        self._last_net_io = psutil.net_io_counters(pernic=True) or {}

    def _probe_cpu_temp(self) -> float | None:
        try:
            temps = psutil.sensors_temperatures()
        except Exception:
            return None
        for key in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
            entries = temps.get(key)
            if entries:
                # Prefer Tctl / Package id 0 if present
                for e in entries:
                    if e.label in ("Tctl", "Package id 0", "Tdie", ""):
                        return float(e.current)
                return float(entries[0].current)
        return None

    def _probe_nvme_temp(self) -> float | None:
        try:
            temps = psutil.sensors_temperatures()
            entries = temps.get("nvme")
            if entries:
                return float(entries[0].current)
        except Exception:
            pass
        return None

    def _probe_gpus(self) -> list[GpuMetrics]:
        gpus: list[GpuMetrics] = []
        if self.nvidia_smi:
            try:
                res = subprocess.run(
                    [
                        self.nvidia_smi,
                        "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                if res.returncode == 0:
                    for line in res.stdout.strip().splitlines():
                        parts = [p.strip() for p in line.split(",")]
                        if len(parts) < 5:
                            continue
                        try:
                            idx = int(parts[0])
                            name = parts[1]
                            util = float(parts[2])
                            mem_used = float(parts[3])
                            mem_total = float(parts[4])
                            temp = float(parts[5]) if len(parts) > 5 and parts[5] not in ("N/A", "[N/A]") else None
                            power = float(parts[6]) if len(parts) > 6 and parts[6] not in ("N/A", "[N/A]") else None
                            gpus.append(
                                GpuMetrics(
                                    index=idx,
                                    name=name,
                                    vendor="NVIDIA",
                                    utilization_percent=util,
                                    memory_used_mb=mem_used,
                                    memory_total_mb=mem_total,
                                    temperature_c=temp,
                                    power_watts=power,
                                )
                            )
                        except ValueError:
                            continue
            except Exception:
                pass

        # Fallback / additional DRM sysfs GPUs (AMD / Intel) if no NVIDIA found
        if not gpus:
            drm = Path("/sys/class/drm")
            if drm.is_dir():
                for idx, card in enumerate(sorted(drm.glob("card[0-9]*"))):
                    dev = card / "device"
                    busy_file = dev / "gpu_busy_percent"
                    if not busy_file.is_file():
                        continue
                    try:
                        util = float(busy_file.read_text().strip())
                    except OSError, ValueError:
                        continue
                    vram_used = 0.0
                    vram_total = 0.0
                    try:
                        vram_used = int((dev / "mem_info_vram_used").read_text().strip()) / (1024 * 1024)
                        vram_total = int((dev / "mem_info_vram_total").read_text().strip()) / (1024 * 1024)
                    except OSError, ValueError:
                        pass
                    gpus.append(
                        GpuMetrics(
                            index=idx,
                            name=f"GPU ({card.name})",
                            vendor="DRM",
                            utilization_percent=util,
                            memory_used_mb=vram_used,
                            memory_total_mb=vram_total,
                        )
                    )
        return gpus

    def collect(self) -> SystemSnapshot:
        now = time.monotonic()
        dt = max(0.1, now - self._last_time)
        self._last_time = now

        # 1. CPU
        per_core = psutil.cpu_percent(interval=None, percpu=True)
        total_cpu = sum(per_core) / len(per_core) if per_core else psutil.cpu_percent(interval=None)
        freq = psutil.cpu_freq()
        freq_curr = freq.current if freq else 0.0
        freq_max = freq.max if freq and freq.max > 0 else freq_curr
        load_avg = os.getloadavg()
        uptime = time.time() - psutil.boot_time()
        cpu_stats = psutil.cpu_stats()
        ctx_rate = max(0.0, (cpu_stats.ctx_switches - self._last_cpu_stats.ctx_switches) / dt)
        intr_rate = max(0.0, (cpu_stats.interrupts - self._last_cpu_stats.interrupts) / dt)
        self._last_cpu_stats = cpu_stats

        # 2. Memory
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        memory = MemoryMetrics(
            total_bytes=vm.total,
            used_bytes=vm.used,
            available_bytes=vm.available,
            cached_bytes=getattr(vm, "cached", 0),
            buffers_bytes=getattr(vm, "buffers", 0),
            percent=vm.percent,
            swap_total_bytes=sw.total,
            swap_used_bytes=sw.used,
            swap_percent=sw.percent,
        )

        # 3. Processes
        processes: list[ProcessInfo] = []
        total_threads = 0
        new_proc_cpu: dict[int, float] = {}
        new_proc_io: dict[int, tuple[int, int]] = {}
        proc_by_pid: dict[int, ProcessInfo] = {}

        # Count open network sockets per pid quickly only if readable, avoid expensive global net_connections
        attrs = [
            "pid",
            "ppid",
            "name",
            "username",
            "uids",
            "status",
            "memory_info",
            "memory_percent",
            "num_threads",
            "nice",
            "cpu_times",
            "cmdline",
            "exe",
            "terminal",
            "create_time",
        ]
        for proc in psutil.process_iter(attrs=attrs):
            try:
                info = proc.info
                pid = info["pid"]
                ppid = info["ppid"] or 0
                name = info["name"] or f"pid-{pid}"
                uids = info["uids"]
                uid = uids.real if uids else -1
                username = info["username"] or str(uid)
                status = info["status"] or ""
                status_label = _STATUS_FR.get(status, status.capitalize())

                mem_info = info["memory_info"]
                rss = mem_info.rss if mem_info else 0
                vms = mem_info.vms if mem_info else 0
                mem_pct = float(info["memory_percent"] or 0.0)
                threads = int(info["num_threads"] or 1)
                total_threads += threads
                nice_val = int(info["nice"] or 0)

                ct = info["cpu_times"]
                cpu_total_t = (ct.user + ct.system) if ct else 0.0
                prev_t = self._last_proc_cpu.get(pid)
                if prev_t is not None:
                    raw_pct = max(0.0, (cpu_total_t - prev_t) / dt * 100.0)
                else:
                    raw_pct = 0.0
                new_proc_cpu[pid] = cpu_total_t
                norm_pct = min(100.0, raw_pct / self.logical_cores)

                # I/O counters (may raise AccessDenied for other users)
                io_read_rate = 0.0
                io_write_rate = 0.0
                try:
                    io = proc.io_counters()
                    prev_io = self._last_proc_io.get(pid)
                    if prev_io is not None:
                        io_read_rate = max(0.0, (io.read_bytes - prev_io[0]) / dt)
                        io_write_rate = max(0.0, (io.write_bytes - prev_io[1]) / dt)
                    new_proc_io[pid] = (io.read_bytes, io.write_bytes)
                except psutil.AccessDenied, psutil.NoSuchProcess, AttributeError:
                    pass

                cmdline_list = info["cmdline"] or []
                cmdline = " ".join(cmdline_list) if cmdline_list else f"[{name}]"
                exe = info["exe"] or ""
                has_tty = bool(info["terminal"])
                cgroup = _read_cgroup(pid) if uid == self.current_uid else ""

                display_name, icon_name, category, app_key = self.registry.classify(
                    proc_name=name,
                    exe=exe,
                    cmdline=cmdline,
                    uid=uid,
                    current_uid=self.current_uid,
                    cgroup=cgroup,
                    has_tty=has_tty,
                )

                pinfo = ProcessInfo(
                    pid=pid,
                    ppid=ppid,
                    name=name,
                    display_name=display_name,
                    category=category,
                    username=username,
                    status=status,
                    status_label=status_label,
                    cpu_percent=norm_pct,
                    cpu_raw_percent=raw_pct,
                    memory_rss=rss,
                    memory_vms=vms,
                    memory_percent=mem_pct,
                    io_read_rate=io_read_rate,
                    io_write_rate=io_write_rate,
                    threads=threads,
                    nice=nice_val,
                    cpu_time=cpu_total_t,
                    cmdline=cmdline,
                    exe=exe,
                    icon_name=icon_name,
                    cgroup=cgroup,
                    app_key=app_key,
                    create_time=float(info["create_time"] or 0.0),
                )
                processes.append(pinfo)
                proc_by_pid[pid] = pinfo
            except psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess:
                continue

        self._last_proc_cpu = new_proc_cpu
        self._last_proc_io = new_proc_io

        # Propagate app identity to user-owned child processes of GUI apps (e.g. Electron/Browser helpers)
        for p in processes:
            if p.category == "app" or p.username != proc_by_pid.get(os.getpid(), p).username:
                continue
            visited: set[int] = {p.pid}
            cur_ppid = p.ppid
            while cur_ppid > 1 and cur_ppid not in visited:
                visited.add(cur_ppid)
                parent = proc_by_pid.get(cur_ppid)
                if parent is None:
                    break
                if parent.category == "app":
                    p.category = "app"
                    p.app_key = parent.app_key
                    p.display_name = parent.display_name
                    p.icon_name = parent.icon_name
                    break
                cur_ppid = parent.ppid

        # 4. Group processes into AppGroups
        grouped: dict[str, list[ProcessInfo]] = defaultdict(list)
        for p in processes:
            grouped[p.app_key].append(p)

        app_groups: list[AppGroup] = []
        for key, children in grouped.items():
            # Primary process: lowest PID or highest RSS among root-most in group
            pid_set = {c.pid for c in children}
            roots = [c for c in children if c.ppid not in pid_set]
            primary = max(roots or children, key=lambda c: (c.memory_rss, -c.pid))
            children_sorted = sorted(children, key=lambda c: (c.cpu_percent, c.memory_rss), reverse=True)
            total_grp_cpu = min(100.0, sum(c.cpu_percent for c in children))
            total_grp_rss = sum(c.memory_rss for c in children)
            total_grp_mem_pct = sum(c.memory_percent for c in children)
            total_grp_read = sum(c.io_read_rate for c in children)
            total_grp_write = sum(c.io_write_rate for c in children)
            total_grp_threads = sum(c.threads for c in children)
            # Determine group status
            if any(c.status == psutil.STATUS_RUNNING for c in children):
                grp_status = "En cours d'exécution"
            elif any(c.status == psutil.STATUS_STOPPED for c in children):
                grp_status = "Suspendu"
            else:
                grp_status = primary.status_label

            app_groups.append(
                AppGroup(
                    key=key,
                    display_name=primary.display_name,
                    category=primary.category,
                    icon_name=primary.icon_name,
                    username=primary.username,
                    primary_pid=primary.pid,
                    pids=[c.pid for c in children_sorted],
                    children=children_sorted,
                    cpu_percent=total_grp_cpu,
                    memory_rss=total_grp_rss,
                    memory_percent=total_grp_mem_pct,
                    io_read_rate=total_grp_read,
                    io_write_rate=total_grp_write,
                    threads=total_grp_threads,
                    status_label=grp_status,
                )
            )

        # 5. Users summary
        user_map: dict[str, list[ProcessInfo]] = defaultdict(list)
        for p in processes:
            user_map[p.username].append(p)
        users: list[UserSummary] = []
        for uname, uprocs in user_map.items():
            app_keys = {p.app_key for p in uprocs if p.category == "app"}
            users.append(
                UserSummary(
                    username=uname,
                    process_count=len(uprocs),
                    app_count=len(app_keys),
                    cpu_percent=min(100.0, sum(p.cpu_percent for p in uprocs)),
                    memory_rss=sum(p.memory_rss for p in uprocs),
                    memory_percent=sum(p.memory_percent for p in uprocs),
                    processes=sorted(uprocs, key=lambda x: (x.cpu_percent, x.memory_rss), reverse=True),
                )
            )
        users.sort(key=lambda u: (u.cpu_percent, u.memory_rss), reverse=True)

        # 6. Disks & Mounts
        mounts: list[MountUsage] = []
        seen_mounts: set[str] = set()
        for part in psutil.disk_partitions(all=False):
            if part.mountpoint in seen_mounts:
                continue
            if part.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay"):
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            seen_mounts.add(part.mountpoint)
            mounts.append(
                MountUsage(
                    device=part.device,
                    mountpoint=part.mountpoint,
                    fstype=part.fstype,
                    total_bytes=usage.total,
                    used_bytes=usage.used,
                    free_bytes=usage.free,
                    percent=usage.percent,
                )
            )

        disk_io_now = psutil.disk_io_counters(perdisk=True) or {}
        known_phys = {d for d in disk_io_now if _PHYS_DISK_RE.match(d)}
        nvme_temp = self._probe_nvme_temp()
        disks: list[DiskDeviceMetrics] = []
        total_disk_read = 0.0
        total_disk_write = 0.0

        for dname in sorted(known_phys):
            cur = disk_io_now[dname]
            prev = self._last_disk_io.get(dname)
            if prev:
                r_rate = max(0.0, (cur.read_bytes - prev.read_bytes) / dt)
                w_rate = max(0.0, (cur.write_bytes - prev.write_bytes) / dt)
                busy_ms = max(0.0, getattr(cur, "busy_time", 0) - getattr(prev, "busy_time", 0))
                busy_pct = min(100.0, busy_ms / (dt * 1000.0) * 100.0)
            else:
                r_rate = 0.0
                w_rate = 0.0
                busy_pct = 0.0
            total_disk_read += r_rate
            total_disk_write += w_rate
            dev_mounts = [m for m in mounts if _parent_block_device(m.device, known_phys) == dname]
            disks.append(
                DiskDeviceMetrics(
                    name=dname,
                    model=_read_disk_model(dname),
                    read_bytes_per_sec=r_rate,
                    write_bytes_per_sec=w_rate,
                    busy_percent=busy_pct,
                    mounts=dev_mounts,
                    temperature_c=nvme_temp if dname.startswith("nvme") else None,
                )
            )
        self._last_disk_io = disk_io_now

        # 7. Network
        net_io_now = psutil.net_io_counters(pernic=True) or {}
        net_addrs = psutil.net_if_addrs()
        net_stats = psutil.net_if_stats()
        networks: list[NetworkInterfaceMetrics] = []
        total_rx = 0.0
        total_tx = 0.0

        for nic, cur in sorted(net_io_now.items()):
            if nic == "lo":
                continue
            stat = net_stats.get(nic)
            is_up = bool(stat.isup) if stat else False
            speed = int(stat.speed) if stat else 0
            addrs = net_addrs.get(nic, [])
            ipv4 = next((a.address for a in addrs if getattr(a.family, "name", "") == "AF_INET"), "—")
            ipv6 = next((a.address.split("%")[0] for a in addrs if getattr(a.family, "name", "") == "AF_INET6"), "—")
            mac = next((a.address for a in addrs if getattr(a.family, "name", "") == "AF_PACKET"), "—")

            prev = self._last_net_io.get(nic)
            if prev:
                rx_rate = max(0.0, (cur.bytes_recv - prev.bytes_recv) / dt)
                tx_rate = max(0.0, (cur.bytes_sent - prev.bytes_sent) / dt)
            else:
                rx_rate = 0.0
                tx_rate = 0.0
            if is_up:
                total_rx += rx_rate
                total_tx += tx_rate

            networks.append(
                NetworkInterfaceMetrics(
                    name=nic,
                    is_up=is_up,
                    speed_mbps=speed,
                    ipv4=ipv4,
                    ipv6=ipv6,
                    mac=mac,
                    rx_bytes_per_sec=rx_rate,
                    tx_bytes_per_sec=tx_rate,
                    rx_total_bytes=cur.bytes_recv,
                    tx_total_bytes=cur.bytes_sent,
                )
            )
        networks.sort(key=lambda n: (not n.is_up, -(n.rx_bytes_per_sec + n.tx_bytes_per_sec), n.name))
        self._last_net_io = net_io_now

        # 8. GPU
        gpus = self._probe_gpus()

        cpu_metrics = CpuMetrics(
            model_name=self.cpu_model,
            physical_cores=self.physical_cores,
            logical_cores=self.logical_cores,
            total_percent=total_cpu,
            per_core_percent=per_core,
            freq_current_mhz=freq_curr,
            freq_max_mhz=freq_max,
            load_avg=load_avg,
            uptime_seconds=uptime,
            process_count=len(processes),
            thread_count=total_threads,
            ctx_switches_per_sec=ctx_rate,
            interrupts_per_sec=intr_rate,
            temperature_c=self._probe_cpu_temp(),
        )

        return SystemSnapshot(
            timestamp=now,
            cpu=cpu_metrics,
            memory=memory,
            disks=disks,
            mounts=mounts,
            networks=networks,
            gpus=gpus,
            processes=processes,
            app_groups=app_groups,
            users=users,
            total_disk_read_rate=total_disk_read,
            total_disk_write_rate=total_disk_write,
            total_net_rx_rate=total_rx,
            total_net_tx_rate=total_tx,
        )
