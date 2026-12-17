"""Thermal, CPU power, and <= 8 GB DDR4 RAM governor (Windows 11/10/lower + Linux)."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import time
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass
class ThermalSnapshot:
    state: str  # ready | warm | cooling | ram_low | off
    cpu_temp_c: float | None
    ram_total_mb: int | None
    ram_avail_mb: int | None
    recommended_delay_ms: int
    recommended_max_threads: int
    platform: str
    timestamp_utc: str


class ThermalGovernor:
    """Keeps 8 GB DDR4 / older laptops & PCs cool, quiet, and OOM-free without changing global power plans."""

    def __init__(
        self,
        cool_temp_c: float = 72.0,
        hot_temp_c: float = 82.0,
        min_free_ram_mb: int = 768,
        cool_mode_threads: int = 1,
    ) -> None:
        self.cool_temp_c = cool_temp_c
        self.hot_temp_c = hot_temp_c
        self.min_free_ram_mb = min_free_ram_mb
        self.cool_mode_threads = max(1, cool_mode_threads)

    def read_cpu_temp_c(self) -> float | None:
        sys_name = platform.system().lower()
        if sys_name == "linux":
            temps: list[float] = []
            thermal_root = Path("/sys/class/thermal")
            if thermal_root.is_dir():
                for z in thermal_root.glob("thermal_zone*/temp"):
                    try:
                        val = int(z.read_text(encoding="utf-8").strip())
                        c = val / 1000.0 if val > 200 else float(val)
                        if 5.0 < c < 125.0:
                            temps.append(c)
                    except (OSError, ValueError):
                        continue
            return round(max(temps), 1) if temps else None
        # On Windows without admin/drivers, never install kernel drivers; return None safely
        return None

    def read_ram_mb(self) -> tuple[int | None, int | None]:
        sys_name = platform.system().lower()
        if sys_name == "linux":
            meminfo = Path("/proc/meminfo")
            if meminfo.is_file():
                total = avail = None
                for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1]) // 1024
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1]) // 1024
                return total, avail
        elif sys_name == "windows":
            try:
                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]
                stat = MEMORYSTATUSEX()
                stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                    return int(stat.ullTotalPhys // (1024 * 1024)), int(stat.ullAvailPhys // (1024 * 1024))
            except Exception:  # noqa: BLE001
                return None, None
        return None, None

    def apply_low_heat_process_priority(self) -> dict[str, object]:
        """Lowers ONLY this process's priority (never touches Windows Registry or global power plans)."""
        sys_name = platform.system().lower()
        if sys_name == "linux":
            try:
                os.nice(10)
                return {"applied": True, "method": "posix_nice(+10)"}
            except OSError as exc:
                return {"applied": False, "error": str(exc)}
        if sys_name == "windows":
            try:
                BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
                handle = ctypes.windll.kernel32.GetCurrentProcess()
                ok = bool(ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS))
                return {"applied": ok, "method": "win32_BELOW_NORMAL_PRIORITY_CLASS"}
            except Exception as exc:  # noqa: BLE001
                return {"applied": False, "error": str(exc)}
        return {"applied": False, "method": "unsupported_os"}

    def sample(self, master_off: bool = False) -> ThermalSnapshot:
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        temp = self.read_cpu_temp_c()
        total_mb, avail_mb = self.read_ram_mb()
        cores = os.cpu_count() or 2

        if master_off:
            return ThermalSnapshot("off", temp, total_mb, avail_mb, 0, 0, platform.platform(), ts)

        # Low-RAM safeguard for 8 GB DDR4 systems
        if avail_mb is not None and avail_mb < self.min_free_ram_mb:
            return ThermalSnapshot("ram_low", temp, total_mb, avail_mb, 500, 1, platform.platform(), ts)

        if temp is not None:
            if temp >= self.hot_temp_c:
                return ThermalSnapshot("cooling", temp, total_mb, avail_mb, 1500, 1, platform.platform(), ts)
            if temp >= self.cool_temp_c:
                return ThermalSnapshot("warm", temp, total_mb, avail_mb, 200, min(2, cores), platform.platform(), ts)

        # Cap threads conservatively on <= 8 GB systems
        max_threads = self.cool_mode_threads if (total_mb is not None and total_mb <= 8500) else max(1, min(4, cores // 2))
        return ThermalSnapshot("ready", temp, total_mb, avail_mb, 0, max_threads, platform.platform(), ts)

    def write_status(self, path: str | Path, master_off: bool = False) -> ThermalSnapshot:
        snap = self.sample(master_off=master_off)
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(snap), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, p)
        return snap


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check CPU thermal and RAM headroom.")
    parser.add_argument("--write", default="", help="Optional thermal.json output path")
    args = parser.parse_args(argv)
    gov = ThermalGovernor()
    snap = gov.write_status(args.write) if args.write else gov.sample()
    print(json.dumps(asdict(snap), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
