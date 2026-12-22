"""Utilitaires de formatage lisibles pour l'interface utilisateur."""


def format_bytes(num_bytes: float, precision: int = 1) -> str:
    """Format byte count in human-readable IEC units (Ko, Mo, Go, To)."""
    if num_bytes < 0:
        num_bytes = 0
    units = ("o", "Ko", "Mo", "Go", "To")
    value = float(num_bytes)
    for unit in units[:-1]:
        if value < 1024.0:
            if unit == "o":
                return f"{int(value)} {unit}"
            return f"{value:.{precision}f} {unit}"
        value /= 1024.0
    return f"{value:.{precision}f} {units[-1]}"


def format_rate(bytes_per_sec: float) -> str:
    """Format data transfer rate in Ko/s or Mo/s."""
    if bytes_per_sec < 1024:
        return f"{int(bytes_per_sec)} o/s"
    if bytes_per_sec < 1024 * 1024:
        return f"{bytes_per_sec / 1024:.1f} Ko/s"
    if bytes_per_sec < 1024 * 1024 * 1024:
        return f"{bytes_per_sec / (1024 * 1024):.1f} Mo/s"
    return f"{bytes_per_sec / (1024 * 1024 * 1024):.2f} Go/s"


def format_net_bits(bytes_per_sec: float) -> str:
    """Format network throughput in bits/s (Kbps, Mbps, Gbps) like Windows Task Manager."""
    bits = max(0.0, bytes_per_sec) * 8.0
    if bits < 1_000:
        return f"{int(bits)} bps"
    if bits < 1_000_000:
        return f"{bits / 1_000:.1f} Kbps"
    if bits < 1_000_000_000:
        return f"{bits / 1_000_000:.1f} Mbps"
    return f"{bits / 1_000_000_000:.2f} Gbps"


def format_uptime(seconds: float) -> str:
    """Format uptime duration as J:HH:MM:SS."""
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days} j {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_cpu_time(seconds: float) -> str:
    """Format accumulated CPU time as H:MM:SS."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def format_freq(mhz: float) -> str:
    """Format CPU frequency in GHz or MHz."""
    if mhz <= 0:
        return "—"
    if mhz >= 1000:
        return f"{mhz / 1000:.2f} GHz"
    return f"{mhz:.0f} MHz"


def format_percent(val: float, decimals: int = 1) -> str:
    """Format percentage consistently."""
    return f"{val:.{decimals}f} %"
