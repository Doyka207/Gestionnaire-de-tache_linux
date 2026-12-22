"""Modèles de données pour le gestionnaire des tâches Linux."""

from dataclasses import dataclass, field
from typing import Literal

ProcessCategory = Literal["app", "background", "system"]


@dataclass
class ProcessInfo:
    """Instant snapshot of a single Linux process."""

    pid: int
    ppid: int
    name: str
    display_name: str
    category: ProcessCategory
    username: str
    status: str
    status_label: str
    cpu_percent: float  # Normalized 0..100 across total logical CPUs
    cpu_raw_percent: float  # Per-core unnormalized %
    memory_rss: int  # Bytes
    memory_vms: int  # Bytes
    memory_percent: float
    io_read_rate: float  # Bytes/s
    io_write_rate: float  # Bytes/s
    threads: int
    nice: int
    cpu_time: float  # Total user+sys seconds
    cmdline: str
    exe: str
    icon_name: str
    cgroup: str
    app_key: str
    connections_count: int = 0
    create_time: float = 0.0


@dataclass
class AppGroup:
    """Aggregated view of an application or background process group."""

    key: str
    display_name: str
    category: ProcessCategory
    icon_name: str
    username: str
    primary_pid: int
    pids: list[int] = field(default_factory=list)
    children: list[ProcessInfo] = field(default_factory=list)
    cpu_percent: float = 0.0
    memory_rss: int = 0
    memory_percent: float = 0.0
    io_read_rate: float = 0.0
    io_write_rate: float = 0.0
    threads: int = 0
    connections_count: int = 0
    status_label: str = "En cours d'exécution"


@dataclass
class CpuMetrics:
    model_name: str
    physical_cores: int
    logical_cores: int
    total_percent: float
    per_core_percent: list[float]
    freq_current_mhz: float
    freq_max_mhz: float
    load_avg: tuple[float, float, float]
    uptime_seconds: float
    process_count: int
    thread_count: int
    ctx_switches_per_sec: float
    interrupts_per_sec: float
    temperature_c: float | None = None


@dataclass
class MemoryMetrics:
    total_bytes: int
    used_bytes: int
    available_bytes: int
    cached_bytes: int
    buffers_bytes: int
    percent: float
    swap_total_bytes: int
    swap_used_bytes: int
    swap_percent: float


@dataclass
class MountUsage:
    device: str
    mountpoint: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float


@dataclass
class DiskDeviceMetrics:
    name: str
    model: str
    read_bytes_per_sec: float
    write_bytes_per_sec: float
    busy_percent: float
    mounts: list[MountUsage] = field(default_factory=list)
    temperature_c: float | None = None


@dataclass
class NetworkInterfaceMetrics:
    name: str
    is_up: bool
    speed_mbps: int
    ipv4: str
    ipv6: str
    mac: str
    rx_bytes_per_sec: float
    tx_bytes_per_sec: float
    rx_total_bytes: int
    tx_total_bytes: int


@dataclass
class GpuMetrics:
    index: int
    name: str
    vendor: str
    utilization_percent: float
    memory_used_mb: float
    memory_total_mb: float
    temperature_c: float | None = None
    power_watts: float | None = None


@dataclass
class StartupEntry:
    name: str
    comment: str
    exec_cmd: str
    icon_name: str
    enabled: bool
    scope: Literal["user", "system"]
    path: str


@dataclass
class SystemUnit:
    name: str
    scope: Literal["user", "system"]
    load_state: str
    active_state: str
    sub_state: str
    description: str


@dataclass
class UserSummary:
    username: str
    process_count: int
    app_count: int
    cpu_percent: float
    memory_rss: int
    memory_percent: float
    processes: list[ProcessInfo] = field(default_factory=list)


@dataclass
class SystemSnapshot:
    timestamp: float
    cpu: CpuMetrics
    memory: MemoryMetrics
    disks: list[DiskDeviceMetrics]
    mounts: list[MountUsage]
    networks: list[NetworkInterfaceMetrics]
    gpus: list[GpuMetrics]
    processes: list[ProcessInfo]
    app_groups: list[AppGroup]
    users: list[UserSummary]
    total_disk_read_rate: float
    total_disk_write_rate: float
    total_net_rx_rate: float
    total_net_tx_rate: float
