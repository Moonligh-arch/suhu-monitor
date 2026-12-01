#!/usr/bin/env python3
"""
Backend pemantau sistem lengkap untuk Linux:
1. Utilitas CPU & Frekuensi (/proc/stat, cpufreq)
2. Utilitas GPU, VRAM & GTT Shared (/sys/class/drm/card*/device)
3. Daya Laptop / APU & Status Baterai (/sys/class/power_supply, amdgpu PPT)
4. Memori Sistem: RAM (/proc/meminfo), Swap File (/proc/swaps), & ZRAM (/sys/block/zram*)
5. Suhu Hardware (/sys/class/hwmon)
6. Penggunaan RAM & Swap untuk 100% seluruh proses aktif (/proc/[pid])
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import pwd
import time
from typing import Any

_UID_CACHE: dict[int, str] = {}
_PREV_CPU_TIMES: tuple[int, int] | None = None
_CPU_SHM_STATE = "/dev/shm/moonlight_suhu_cpu.stat"
_CPU_MODEL_CACHE: str | None = None


def _read_text(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def _read_int(path: str) -> int | None:
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _status_for_temp(temp_c: float, warn_c: float = 70.0, crit_c: float = 85.0) -> str:
    if temp_c >= crit_c:
        return "hot"
    if temp_c >= warn_c:
        return "warm"
    return "normal"


def _resolve_username(uid: int) -> str:
    if uid < 0:
        return "?"
    if uid not in _UID_CACHE:
        try:
            _UID_CACHE[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            _UID_CACHE[uid] = str(uid)
    return _UID_CACHE[uid]


def _get_cpu_model_short() -> str:
    global _CPU_MODEL_CACHE
    if _CPU_MODEL_CACHE is not None:
        return _CPU_MODEL_CACHE
    model = "CPU"
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    raw = line.split(":", 1)[1].strip()
                    # Ringkas misal "AMD Ryzen 5 6600H with Radeon Graphics" -> "Ryzen 5 6600H"
                    raw = raw.replace("with Radeon Graphics", "").replace("AMD ", "").strip()
                    model = " ".join(raw.split())
                    break
    except OSError:
        pass
    _CPU_MODEL_CACHE = model
    return model


def _read_proc_stat_totals() -> tuple[int, int] | None:
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            first = f.readline()
        parts = first.split()
        if len(parts) < 5 or parts[0] != "cpu":
            return None
        vals = [int(x) for x in parts[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return idle, total
    except (OSError, ValueError):
        return None


def read_cpu_utilization() -> dict[str, Any]:
    global _PREV_CPU_TIMES

    cur = _read_proc_stat_totals()
    cpu_pct = 0.0

    if cur is not None:
        idle_now, total_now = cur
        prev = _PREV_CPU_TIMES

        # Jika dipanggil one-shot (misal dari widget QML / CLI), gunakan state di /dev/shm
        if prev is None:
            shm_raw = _read_text(_CPU_SHM_STATE)
            if shm_raw:
                try:
                    p_idle, p_total, p_ts = shm_raw.split()
                    if time.time() - float(p_ts) < 15.0 and total_now > int(p_total):
                        prev = (int(p_idle), int(p_total))
                except ValueError:
                    prev = None

        if prev is None:
            time.sleep(0.06)
            cur2 = _read_proc_stat_totals()
            if cur2 is not None:
                prev = (idle_now, total_now)
                idle_now, total_now = cur2

        if prev is not None:
            d_total = total_now - prev[1]
            d_idle = idle_now - prev[0]
            if d_total > 0:
                cpu_pct = max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0))

        _PREV_CPU_TIMES = (idle_now, total_now)
        try:
            with open(_CPU_SHM_STATE, "w", encoding="utf-8") as sf:
                sf.write(f"{idle_now} {total_now} {time.time():.3f}\n")
        except OSError:
            pass

    # Baca frekuensi core CPU saat ini
    freqs_khz: list[int] = []
    for fp in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
        val = _read_int(fp)
        if val is not None and val > 0:
            freqs_khz.append(val)

    avg_ghz = round((sum(freqs_khz) / len(freqs_khz)) / 1_000_000.0, 2) if freqs_khz else None
    max_ghz = round(max(freqs_khz) / 1_000_000.0, 2) if freqs_khz else None

    return {
        "percent": round(cpu_pct, 1),
        "model": _get_cpu_model_short(),
        "threads": len(freqs_khz) or (os.cpu_count() or 1),
        "avg_ghz": avg_ghz,
        "max_ghz": max_ghz,
    }


def read_gpu_metrics(apu_freq_mhz: int | None = None) -> dict[str, Any]:
    busy_pct: int | None = None
    vram_used_b: int | None = None
    vram_total_b: int | None = None
    gtt_used_b: int | None = None
    gtt_total_b: int | None = None

    for dev_dir in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        b = _read_int(os.path.join(dev_dir, "gpu_busy_percent"))
        vt = _read_int(os.path.join(dev_dir, "mem_info_vram_total"))
        if b is not None or vt is not None:
            busy_pct = b if b is not None else 0
            vram_total_b = vt
            vram_used_b = _read_int(os.path.join(dev_dir, "mem_info_vram_used"))
            gtt_total_b = _read_int(os.path.join(dev_dir, "mem_info_gtt_total"))
            gtt_used_b = _read_int(os.path.join(dev_dir, "mem_info_gtt_used"))
            break

    gib = 1024 * 1024 * 1024
    vram_used_gb = round(vram_used_b / gib, 2) if vram_used_b is not None else 0.0
    vram_total_gb = round(vram_total_b / gib, 2) if vram_total_b is not None else 0.0
    vram_pct = round((vram_used_b / vram_total_b) * 100.0, 1) if vram_used_b is not None and vram_total_b else 0.0

    gtt_used_gb = round(gtt_used_b / gib, 2) if gtt_used_b is not None else 0.0
    gtt_total_gb = round(gtt_total_b / gib, 2) if gtt_total_b is not None else 0.0
    gtt_pct = round((gtt_used_b / gtt_total_b) * 100.0, 1) if gtt_used_b is not None and gtt_total_b else 0.0

    return {
        "busy_percent": busy_pct if busy_pct is not None else 0,
        "freq_mhz": apu_freq_mhz,
        "vram_used_b": vram_used_b or 0,
        "vram_total_b": vram_total_b or 0,
        "vram_used_gb": vram_used_gb,
        "vram_total_gb": vram_total_gb,
        "vram_percent": vram_pct,
        "gtt_used_gb": gtt_used_gb,
        "gtt_total_gb": gtt_total_gb,
        "gtt_percent": gtt_pct,
    }


def read_memory_and_swap_details() -> dict[str, Any]:
    mem: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    val_parts = parts[1].strip().split()
                    if val_parts:
                        try:
                            mem[key] = int(val_parts[0])
                        except ValueError:
                            pass
    except OSError:
        pass

    total_kb = mem.get("MemTotal", 0)
    avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    used_kb = max(0, total_kb - avail_kb)
    swap_total_kb = mem.get("SwapTotal", 0)
    swap_free_kb = mem.get("SwapFree", 0)
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)

    # Pisahkan Swap File/Partisi Disk vs ZRAM dari /proc/swaps
    swapfile_total_kb = 0
    swapfile_used_kb = 0
    swapfile_names: list[str] = []

    zram_total_kb = 0
    zram_used_kb = 0
    zram_devices: list[str] = []

    try:
        with open("/proc/swaps", "r", encoding="utf-8") as sf:
            lines = sf.read().splitlines()
        for line in lines[1:]:
            cols = line.split()
            if len(cols) < 4:
                continue
            fname = cols[0]
            try:
                sz_kb = int(cols[2])
                us_kb = int(cols[3])
            except ValueError:
                continue
            if fname.startswith("/dev/zram"):
                zram_total_kb += sz_kb
                zram_used_kb += us_kb
                zram_devices.append(os.path.basename(fname))
            else:
                swapfile_total_kb += sz_kb
                swapfile_used_kb += us_kb
                swapfile_names.append(fname)
    except OSError:
        pass

    # Baca statistik kompresi fisik ZRAM (/sys/block/zram*/mm_stat)
    zram_orig_b = 0
    zram_compr_b = 0
    zram_ram_used_b = 0
    for zdev in zram_devices or [os.path.basename(p) for p in glob.glob("/sys/block/zram*")]:
        mm_raw = _read_text(f"/sys/block/{zdev}/mm_stat")
        if mm_raw:
            vals = mm_raw.split()
            if len(vals) >= 3:
                try:
                    zram_orig_b += int(vals[0])
                    zram_compr_b += int(vals[1])
                    zram_ram_used_b += int(vals[2])
                except ValueError:
                    pass
        if zram_total_kb == 0:
            ds = _read_int(f"/sys/block/{zdev}/disksize")
            if ds:
                zram_total_kb += ds // 1024

    zram_ratio = round(zram_orig_b / zram_compr_b, 2) if zram_compr_b > 0 else 1.0

    kib_per_gib = 1024 * 1024
    gib = 1024 * 1024 * 1024

    ram_pct = round((used_kb / total_kb) * 100.0, 1) if total_kb > 0 else 0.0
    swap_pct = round((swap_used_kb / swap_total_kb) * 100.0, 1) if swap_total_kb > 0 else 0.0
    swapfile_pct = round((swapfile_used_kb / swapfile_total_kb) * 100.0, 1) if swapfile_total_kb > 0 else 0.0
    zram_pct = round((zram_used_kb / zram_total_kb) * 100.0, 1) if zram_total_kb > 0 else 0.0

    return {
        "total_kb": total_kb,
        "used_kb": used_kb,
        "available_kb": avail_kb,
        "total_gb": round(total_kb / kib_per_gib, 2),
        "used_gb": round(used_kb / kib_per_gib, 2),
        "available_gb": round(avail_kb / kib_per_gib, 2),
        "percent": ram_pct,
        # Gabungan total swap kernel (SwapFile + ZRAM)
        "swap_total_kb": swap_total_kb,
        "swap_used_kb": swap_used_kb,
        "swap_total_gb": round(swap_total_kb / kib_per_gib, 2),
        "swap_used_gb": round(swap_used_kb / kib_per_gib, 2),
        "swap_percent": swap_pct,
        # Khusus Swap File / Partisi Disk
        "swapfile_active": swapfile_total_kb > 0,
        "swapfile_name": ", ".join(swapfile_names) if swapfile_names else "Tidak aktif",
        "swapfile_total_gb": round(swapfile_total_kb / kib_per_gib, 2),
        "swapfile_used_gb": round(swapfile_used_kb / kib_per_gib, 2),
        "swapfile_percent": swapfile_pct,
        # Khusus ZRAM
        "zram_active": zram_total_kb > 0,
        "zram_name": ", ".join(f"/dev/{d}" for d in zram_devices) if zram_devices else "Tidak aktif",
        "zram_total_gb": round(zram_total_kb / kib_per_gib, 2),
        "zram_used_gb": round(zram_used_kb / kib_per_gib, 2),
        "zram_percent": zram_pct,
        "zram_phys_ram_gb": round(zram_ram_used_b / gib, 2),
        "zram_ratio": zram_ratio,
    }


def read_power_metrics(apu_watts: float | None) -> dict[str, Any]:
    ac_online = False
    bat_status = "Unknown"
    bat_capacity: int | None = None
    bat_watts = 0.0

    for ps_dir in sorted(glob.glob("/sys/class/power_supply/*")):
        ps_type = _read_text(os.path.join(ps_dir, "type")) or ""
        if ps_type == "Mains":
            online_val = _read_int(os.path.join(ps_dir, "online"))
            if online_val == 1:
                ac_online = True
        elif ps_type == "Battery":
            bat_status = _read_text(os.path.join(ps_dir, "status")) or "Unknown"
            bat_capacity = _read_int(os.path.join(ps_dir, "capacity"))
            p_uw = _read_int(os.path.join(ps_dir, "power_now"))
            if p_uw is not None:
                bat_watts = round(abs(p_uw) / 1_000_000.0, 2)
            else:
                c_ua = _read_int(os.path.join(ps_dir, "current_now"))
                v_uv = _read_int(os.path.join(ps_dir, "voltage_now"))
                if c_ua is not None and v_uv is not None:
                    bat_watts = round((abs(c_ua) * abs(v_uv)) / 1_000_000_000_000.0, 2)

    apu_w = round(apu_watts, 1) if apu_watts is not None else 0.0
    cap_str = f"{bat_capacity}%" if bat_capacity is not None else "--%"

    if bat_status == "Discharging" and not ac_online:
        # Saat pakai baterai, sensor baterai mengukur total konsumsi seluruh laptop secara eksak
        display_watts = round(bat_watts if bat_watts > 0 else apu_w, 1)
        source_label = "Total Laptop (Baterai)"
        subtitle = f"Pakai Baterai ({cap_str}) · APU {apu_w:.1f} W"
    else:
        # Saat colok charger AC, tampilkan pemakaian daya chip APU real-time + info cas baterai
        display_watts = apu_w
        source_label = "Daya APU (Charger AC)"
        if bat_status == "Charging" and bat_watts > 0.2:
            subtitle = f"AC Aktif · Cas Bat +{bat_watts:.1f} W ({cap_str})"
        else:
            subtitle = f"AC Aktif · Baterai {cap_str}"

    return {
        "display_watts": display_watts,
        "apu_watts": apu_w,
        "battery_watts": round(bat_watts, 1),
        "ac_online": ac_online,
        "battery_status": bat_status,
        "battery_percent": bat_capacity,
        "source_label": source_label,
        "subtitle": subtitle,
    }


def read_all_processes_memory(total_ram_kb: int | None = None) -> list[dict[str, Any]]:
    """
    Membaca SELURUH proses yang ada di /proc tanpa filter/pengecualian:
    aplikasi GUI, background service, daemon root/sistem, maupun thread kernel.
    """
    if total_ram_kb is None or total_ram_kb <= 0:
        total_ram_kb = read_memory_and_swap_details()["total_kb"] or 1

    processes: list[dict[str, Any]] = []

    try:
        entries = list(os.scandir("/proc"))
    except OSError:
        return processes

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        status_path = f"/proc/{pid}/status"
        cmdline_path = f"/proc/{pid}/cmdline"

        try:
            with open(status_path, "r", encoding="utf-8", errors="replace") as sf:
                status_text = sf.read()
        except OSError:
            continue

        comm_name = ""
        state = ""
        uid = -1
        rss_kb = 0
        swap_kb = 0

        for line in status_text.splitlines():
            if line.startswith("Name:"):
                comm_name = line.split(":", 1)[1].strip()
            elif line.startswith("State:"):
                state = line.split(":", 1)[1].strip()
            elif line.startswith("Uid:"):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        uid = int(parts[1])
                    except ValueError:
                        uid = -1
            elif line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        rss_kb = int(parts[1])
                    except ValueError:
                        rss_kb = 0
            elif line.startswith("VmSwap:"):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        swap_kb = int(parts[1])
                    except ValueError:
                        swap_kb = 0

        raw_cmd = ""
        exe_base = ""
        try:
            with open(cmdline_path, "rb") as cf:
                raw_bytes = cf.read()
            if raw_bytes:
                parts_bytes = [p for p in raw_bytes.split(b"\x00") if p]
                if parts_bytes:
                    first_arg = parts_bytes[0].decode("utf-8", errors="replace").strip()
                    first_token = first_arg.split()[0] if first_arg else ""
                    exe_base = os.path.basename(first_token).rstrip(":")
                raw_cmd = raw_bytes.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
        except OSError:
            pass

        is_kernel = not raw_cmd
        if is_kernel:
            app_group = f"[{comm_name}]"
            display_name = f"[{comm_name}]"
            cmdline_str = f"[Kernel Thread: {comm_name}]"
        else:
            app_group = exe_base or comm_name
            if (
                exe_base
                and comm_name
                and exe_base.lower() != comm_name.lower()
                and not exe_base.lower().startswith(comm_name.lower())
            ):
                display_name = f"{exe_base} ({comm_name})"
            else:
                display_name = exe_base or comm_name
            cmdline_str = raw_cmd

        user_name = _resolve_username(uid)
        ram_pct = (rss_kb / total_ram_kb) * 100.0 if total_ram_kb > 0 else 0.0

        processes.append({
            "pid": pid,
            "name": display_name,
            "comm": comm_name,
            "app_group": app_group,
            "user": user_name,
            "state": state,
            "rss_kb": rss_kb,
            "swap_kb": swap_kb,
            "total_mem_kb": rss_kb + swap_kb,
            "ram_percent": round(ram_pct, 2),
            "cmdline": cmdline_str,
            "is_kernel": is_kernel,
        })

    processes.sort(key=lambda p: (p["rss_kb"], p["swap_kb"], -p["pid"]), reverse=True)
    return processes


def read_all_sensors() -> dict[str, Any]:
    sensors: list[dict[str, Any]] = []
    hwmon_dirs = sorted(glob.glob("/sys/class/hwmon/hwmon*"))

    nvme_index = 0
    apu_power_w: float | None = None
    gpu_freq_mhz: int | None = None
    cpu_model = _get_cpu_model_short()

    for hwdir in hwmon_dirs:
        driver = _read_text(os.path.join(hwdir, "name")) or ""
        if not driver:
            continue

        if driver in ("k10temp", "zenpower", "coretemp"):
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            temp_c = round(t_milli / 1000.0, 1)
            label = _read_text(os.path.join(hwdir, "temp1_label")) or "CPU"
            sensors.append({
                "id": "cpu",
                "category": "CPU",
                "name": f"CPU ({cpu_model})",
                "short_name": "CPU",
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": 75.0,
                "crit_c": 90.0,
                "status": _status_for_temp(temp_c, 75.0, 90.0),
                "subtitle": f"Sensor {label}",
                "extra": {},
                "priority": 10,
            })

        elif driver == "amdgpu":
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            temp_c = round(t_milli / 1000.0, 1)
            power_uw = _read_int(os.path.join(hwdir, "power1_input"))
            freq_hz = _read_int(os.path.join(hwdir, "freq1_input"))

            apu_power_w = round(power_uw / 1_000_000.0, 1) if power_uw is not None else None
            gpu_freq_mhz = int(round(freq_hz / 1_000_000.0)) if freq_hz is not None else None

            parts: list[str] = ["Radeon 680M"]
            if apu_power_w is not None:
                parts.append(f"{apu_power_w} W")
            if gpu_freq_mhz is not None:
                parts.append(f"{gpu_freq_mhz} MHz")

            sensors.append({
                "id": "gpu",
                "category": "GPU",
                "name": "GPU (Radeon 680M)",
                "short_name": "GPU",
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": 75.0,
                "crit_c": 90.0,
                "status": _status_for_temp(temp_c, 75.0, 90.0),
                "subtitle": " · ".join(parts),
                "extra": {
                    "power_w": apu_power_w,
                    "freq_mhz": gpu_freq_mhz,
                },
                "priority": 20,
            })

        elif driver == "nvme":
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            nvme_index += 1
            temp_c = round(t_milli / 1000.0, 1)
            model = _read_text(os.path.join(hwdir, "device", "model")) or f"NVMe {nvme_index}"
            model_clean = " ".join(model.split())

            max_milli = _read_int(os.path.join(hwdir, "temp1_max"))
            crit_milli = _read_int(os.path.join(hwdir, "temp1_crit"))
            warn_c = round(max_milli / 1000.0, 1) if max_milli and 40000 < max_milli < 150000 else 70.0
            crit_c = round(crit_milli / 1000.0, 1) if crit_milli and 45000 < crit_milli < 160000 else 85.0
            ui_warn_c = min(warn_c, 65.0)
            ui_crit_c = min(crit_c, 80.0)

            sub_temps: list[str] = []
            for idx in (2, 3, 4):
                sub_val = _read_int(os.path.join(hwdir, f"temp{idx}_input"))
                if sub_val is not None:
                    sub_lbl = _read_text(os.path.join(hwdir, f"temp{idx}_label")) or f"S{idx}"
                    sub_temps.append(f"{sub_lbl}: {sub_val / 1000.0:.1f}°C")

            subtitle = " · ".join(sub_temps) if sub_temps else f"Composite (Batas {crit_c:.0f}°C)"

            short_model = model_clean.split()[0] if model_clean else f"SSD {nvme_index}"
            sensors.append({
                "id": f"nvme{nvme_index}",
                "category": "SSD",
                "name": f"SSD {model_clean}",
                "short_name": f"SSD ({short_model})",
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": ui_warn_c,
                "crit_c": ui_crit_c,
                "status": _status_for_temp(temp_c, ui_warn_c, ui_crit_c),
                "subtitle": subtitle,
                "extra": {
                    "model": model_clean,
                    "hw_crit_c": crit_c,
                },
                "priority": 30 + nvme_index,
            })

        elif driver.startswith("mt7921") or "wifi" in driver or "iwlwifi" in driver or "ath" in driver:
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            temp_c = round(t_milli / 1000.0, 1)
            chip = "MediaTek MT7921" if driver.startswith("mt7921") else driver
            sensors.append({
                "id": "wifi",
                "category": "Wi-Fi",
                "name": f"Wi-Fi ({chip})",
                "short_name": "Wi-Fi",
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": 65.0,
                "crit_c": 80.0,
                "status": _status_for_temp(temp_c, 65.0, 80.0),
                "subtitle": f"Adapter {driver}",
                "extra": {},
                "priority": 50,
            })

        else:
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            temp_c = round(t_milli / 1000.0, 1)
            sensors.append({
                "id": f"other_{driver}",
                "category": "Lainnya",
                "name": driver.upper(),
                "short_name": driver,
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": 70.0,
                "crit_c": 85.0,
                "status": _status_for_temp(temp_c, 70.0, 85.0),
                "subtitle": f"Sensor {driver}",
                "extra": {},
                "priority": 90,
            })

    sensors.sort(key=lambda item: item["priority"])

    cpu_temp = next((s["temp_c"] for s in sensors if s["id"] == "cpu"), None)
    gpu_temp = next((s["temp_c"] for s in sensors if s["id"] == "gpu"), None)
    max_temp = max((s["temp_c"] for s in sensors), default=0.0)

    overall_status = "normal"
    if any(s["status"] == "hot" for s in sensors):
        overall_status = "hot"
    elif any(s["status"] == "warm" for s in sensors):
        overall_status = "warm"

    cpu_util = read_cpu_utilization()
    gpu_metrics = read_gpu_metrics(gpu_freq_mhz)
    memory = read_memory_and_swap_details()
    power = read_power_metrics(apu_power_w)

    return {
        "timestamp": time.time(),
        "time_str": time.strftime("%H:%M:%S"),
        "cpu_temp": cpu_temp,
        "gpu_temp": gpu_temp,
        "max_temp": max_temp,
        "overall_status": overall_status,
        "cpu": cpu_util,
        "gpu": gpu_metrics,
        "power": power,
        "memory": memory,
        "sensors": sensors,
    }


def format_mem_kb(kb: int) -> str:
    if kb >= 1024 * 1024:
        return f"{kb / (1024 * 1024):.2f} GB"
    if kb >= 1024:
        return f"{kb / 1024:.1f} MB"
    return f"{kb} KB"


def main() -> None:
    parser = argparse.ArgumentParser(description="Pemantau utilitas, daya, memori, suhu & proses Linux")
    parser.add_argument("--json", action="store_true", help="Tampilkan output dalam format JSON")
    parser.add_argument("--processes", action="store_true", help="Tampilkan daftar seluruh proses pengguna RAM")
    args = parser.parse_args()

    data = read_all_sensors()
    if args.json:
        if args.processes:
            data["processes"] = read_all_processes_memory(data["memory"]["total_kb"])
        print(json.dumps(data, ensure_ascii=False))
        return

    cpu = data["cpu"]
    gpu = data["gpu"]
    pwr = data["power"]
    mem = data["memory"]

    print(f"=== Utilitas, Daya & Memori Sistem ({data['time_str']}) ===")
    ghz_txt = f"Rata-rata {cpu['avg_ghz']:.2f} GHz (Maks {cpu['max_ghz']:.2f} GHz)" if cpu["avg_ghz"] else ""
    print(f"Utility CPU : {cpu['percent']:5.1f}%   ({cpu['model']} · {cpu['threads']} Thread · {ghz_txt})")
    print(f"Utility GPU : {gpu['busy_percent']:5d}%   (Radeon 680M · {gpu['freq_mhz'] or 0} MHz)")
    print(f"Daya Laptop : {pwr['display_watts']:5.1f} W  ({pwr['source_label']} · {pwr['subtitle']})")
    print(f"RAM Sistem  : {mem['used_gb']:5.2f} / {mem['total_gb']:.2f} GB ({mem['percent']:.1f}% · Tersedia {mem['available_gb']:.2f} GB)")
    print(f"VRAM GPU    : {gpu['vram_used_gb']:5.2f} / {gpu['vram_total_gb']:.2f} GB ({gpu['vram_percent']:.1f}% · GTT Shared {gpu['gtt_used_gb']:.2f}/{gpu['gtt_total_gb']:.2f} GB)")
    print(f"Swap File   : {mem['swapfile_used_gb']:5.2f} / {mem['swapfile_total_gb']:.2f} GB ({mem['swapfile_percent']:.1f}% · {mem['swapfile_name']})")
    print(f"ZRAM        : {mem['zram_used_gb']:5.2f} / {mem['zram_total_gb']:.2f} GB ({mem['zram_percent']:.1f}% · Fisik RAM {mem['zram_phys_ram_gb']:.2f} GB · Rasio {mem['zram_ratio']:.2f}x)")

    print("\n=== Suhu Hardware ===")
    for s in data["sensors"]:
        badge = {"normal": "AMAN", "warm": "HANGAT", "hot": "PANAS"}.get(s["status"], "INFO")
        print(f"[{badge:6}] {s['name']:28} : {s['temp_c']:5.1f}°C  ({s['subtitle']})")

    if args.processes:
        procs = read_all_processes_memory(mem["total_kb"])
        print(f"\n=== Seluruh Proses Sistem ({len(procs)} proses) ===")
        print(f"{'PID':>7}  {'USER':<12}  {'RAM (RSS)':>10}  {'%RAM':>6}  {'SWAP':>10}  NAMA PROSES")
        for p in procs:
            print(
                f"{p['pid']:7d}  {p['user'][:12]:<12}  {format_mem_kb(p['rss_kb']):>10}  "
                f"{p['ram_percent']:5.1f}%  {format_mem_kb(p['swap_kb']):>10}  {p['name']}"
            )


if __name__ == "__main__":
    main()
