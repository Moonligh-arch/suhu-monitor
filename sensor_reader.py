#!/usr/bin/env python3
"""
Backend pemantau sistem lengkap & universal untuk Linux:
1. Utilitas CPU total, per-core/thread & frekuensi (/proc/stat, cpufreq, /proc/cpuinfo)
2. Utilitas GPU, nama GPU dinamis, daya (Watt), VRAM & GTT (/sys/class/drm, hwmon, nvidia-smi)
3. Daya Laptop / APU & detail kesehatan baterai Wh / mAh / Voltase / Cycle (/sys/class/power_supply)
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
import re
import shutil
import subprocess
import time
from typing import Any

_UID_CACHE: dict[int, str] = {}
_PREV_CPU_TIMES: tuple[int, int] | None = None
_PREV_CORE_TIMES: dict[int, tuple[int, int]] = {}
_CPU_SHM_STATE = "/dev/shm/moonlight_suhu_cpu_v2.json"
_CPU_MODEL_CACHE: str | None = None
_PHYSICAL_CORES_CACHE: int | None = None
_GPU_NAME_CACHE: str | None = None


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
                    raw = raw.replace("with Radeon Graphics", "").replace("AMD ", "").strip()
                    model = " ".join(raw.split())
                    break
    except OSError:
        pass
    _CPU_MODEL_CACHE = model
    return model


def _get_physical_cores() -> int:
    global _PHYSICAL_CORES_CACHE
    if _PHYSICAL_CORES_CACHE is not None:
        return _PHYSICAL_CORES_CACHE

    pairs: set[tuple[str, str]] = set()
    try:
        for cpu_dir in glob.glob("/sys/devices/system/cpu/cpu[0-9]*"):
            pkg = _read_text(os.path.join(cpu_dir, "topology", "physical_package_id")) or "0"
            cid = _read_text(os.path.join(cpu_dir, "topology", "core_id"))
            if cid is not None:
                pairs.add((pkg, cid))
    except OSError:
        pass

    if pairs:
        _PHYSICAL_CORES_CACHE = len(pairs)
        return _PHYSICAL_CORES_CACHE

    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("cpu cores"):
                    val = int(line.split(":", 1)[1].strip())
                    if val > 0:
                        _PHYSICAL_CORES_CACHE = val
                        return val
    except (OSError, ValueError):
        pass

    _PHYSICAL_CORES_CACHE = os.cpu_count() or 1
    return _PHYSICAL_CORES_CACHE


def _read_proc_stat_all() -> tuple[tuple[int, int] | None, dict[int, tuple[int, int]]]:
    total_tuple: tuple[int, int] | None = None
    cores: dict[int, tuple[int, int]] = {}
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            for line in f:
                if not line.startswith("cpu"):
                    break
                parts = line.split()
                if len(parts) < 5:
                    continue
                tag = parts[0]
                try:
                    vals = [int(x) for x in parts[1:]]
                except ValueError:
                    continue
                idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                total = sum(vals)
                if tag == "cpu":
                    total_tuple = (idle, total)
                elif tag[3:].isdigit():
                    cores[int(tag[3:])] = (idle, total)
    except OSError:
        pass
    return total_tuple, cores


def read_cpu_utilization() -> dict[str, Any]:
    global _PREV_CPU_TIMES, _PREV_CORE_TIMES

    cur_total, cur_cores = _read_proc_stat_all()
    cpu_pct = 0.0
    prev_total = _PREV_CPU_TIMES
    prev_cores = _PREV_CORE_TIMES

    # Jika dipanggil one-shot (CLI / widget QML), pakai state di /dev/shm
    if prev_total is None and cur_total is not None:
        shm_raw = _read_text(_CPU_SHM_STATE)
        if shm_raw:
            try:
                saved = json.loads(shm_raw)
                if time.time() - float(saved.get("ts", 0.0)) < 15.0:
                    st = saved.get("total")
                    if isinstance(st, list) and len(st) == 2 and cur_total[1] > int(st[1]):
                        prev_total = (int(st[0]), int(st[1]))
                        sc = saved.get("cores", {})
                        prev_cores = {
                            int(k): (int(v[0]), int(v[1]))
                            for k, v in sc.items()
                            if isinstance(v, list) and len(v) == 2
                        }
            except (ValueError, TypeError, json.JSONDecodeError):
                prev_total = None

    if prev_total is None and cur_total is not None:
        time.sleep(0.06)
        cur2_total, cur2_cores = _read_proc_stat_all()
        if cur2_total is not None:
            prev_total = cur_total
            prev_cores = cur_cores
            cur_total = cur2_total
            cur_cores = cur2_cores

    if cur_total is not None and prev_total is not None:
        d_total = cur_total[1] - prev_total[1]
        d_idle = cur_total[0] - prev_total[0]
        if d_total > 0:
            cpu_pct = max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0))

    # Hitung beban & frekuensi per thread/core
    per_core: list[dict[str, Any]] = []
    freqs_khz: list[int] = []
    active_threads = 0

    for cid in sorted(cur_cores.keys()):
        c_idle, c_total = cur_cores[cid]
        c_pct = 0.0
        if cid in prev_cores:
            p_idle, p_total = prev_cores[cid]
            dt = c_total - p_total
            di = c_idle - p_idle
            if dt > 0:
                c_pct = max(0.0, min(100.0, (1.0 - (di / dt)) * 100.0))
        if c_pct >= 15.0:
            active_threads += 1

        freq_khz = _read_int(f"/sys/devices/system/cpu/cpu{cid}/cpufreq/scaling_cur_freq")
        ghz: float | None = None
        if freq_khz is not None and freq_khz > 0:
            freqs_khz.append(freq_khz)
            ghz = round(freq_khz / 1_000_000.0, 2)

        per_core.append({
            "id": cid,
            "percent": round(c_pct, 1),
            "ghz": ghz,
        })

    if cur_total is not None:
        _PREV_CPU_TIMES = cur_total
        _PREV_CORE_TIMES = cur_cores
        try:
            payload = {
                "ts": time.time(),
                "total": [cur_total[0], cur_total[1]],
                "cores": {str(k): [v[0], v[1]] for k, v in cur_cores.items()},
            }
            with open(_CPU_SHM_STATE, "w", encoding="utf-8") as sf:
                sf.write(json.dumps(payload))
        except OSError:
            pass

    avg_ghz = round((sum(freqs_khz) / len(freqs_khz)) / 1_000_000.0, 2) if freqs_khz else None
    max_ghz = round(max(freqs_khz) / 1_000_000.0, 2) if freqs_khz else None
    threads = len(per_core) or len(freqs_khz) or (os.cpu_count() or 1)

    return {
        "percent": round(cpu_pct, 1),
        "model": _get_cpu_model_short(),
        "physical_cores": _get_physical_cores(),
        "threads": threads,
        "active_threads": active_threads,
        "avg_ghz": avg_ghz,
        "max_ghz": max_ghz,
        "per_core": per_core,
    }


def _detect_gpu_name(pci_slot: str | None = None, driver: str = "") -> str:
    global _GPU_NAME_CACHE
    if _GPU_NAME_CACHE is not None:
        return _GPU_NAME_CACHE

    # 1. Coba nvidia-smi jika ada GPU NVIDIA aktif
    if shutil.which("nvidia-smi") and (not driver or "nvidia" in driver):
        try:
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                _GPU_NAME_CACHE = res.stdout.strip().splitlines()[0].strip()
                return _GPU_NAME_CACHE
        except (OSError, subprocess.SubprocessError):
            pass

    # 2. Coba lspci berdasarkan slot PCI dari DRM
    if shutil.which("lspci"):
        try:
            cmd = ["lspci", "-s", pci_slot] if pci_slot else ["lspci"]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5, check=False)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    low = line.lower()
                    if pci_slot or any(k in low for k in ("vga compatible", "3d controller", "display controller")):
                        desc = line.split(":", 2)[-1].strip()
                        desc = re.sub(r"\s*\(rev [^)]+\)\s*$", "", desc).strip()
                        brackets = re.findall(r"\[([^\]]+)\]", desc)
                        if brackets:
                            # Ambil kurung terakhir yang spesifik produk (mis. "Radeon 680M")
                            for cand in reversed(brackets):
                                if cand.upper() not in ("AMD/ATI", "INTEL", "NVIDIA"):
                                    _GPU_NAME_CACHE = cand.strip()
                                    return _GPU_NAME_CACHE
                        _GPU_NAME_CACHE = desc[:38]
                        return _GPU_NAME_CACHE
        except (OSError, subprocess.SubprocessError):
            pass

    if "amd" in driver:
        _GPU_NAME_CACHE = "AMD Radeon Graphics"
    elif "i915" in driver or "xe" in driver:
        _GPU_NAME_CACHE = "Intel Graphics"
    elif "nvidia" in driver:
        _GPU_NAME_CACHE = "NVIDIA GPU"
    else:
        _GPU_NAME_CACHE = "GPU Sistem"
    return _GPU_NAME_CACHE


def _read_nvidia_smi_fallback() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,clocks.current.graphics,memory.used,memory.total,power.draw,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 7:
            return None

        def _f(val: str) -> float | None:
            try:
                return float(val)
            except ValueError:
                return None

        vram_used_mb = _f(parts[3]) or 0.0
        vram_total_mb = _f(parts[4]) or 0.0
        return {
            "name": parts[0],
            "busy_percent": int(round(_f(parts[1]) or 0.0)),
            "freq_mhz": int(round(_f(parts[2]) or 0.0)) if _f(parts[2]) is not None else None,
            "vram_used_gb": round(vram_used_mb / 1024.0, 2),
            "vram_total_gb": round(vram_total_mb / 1024.0, 2),
            "vram_percent": round((vram_used_mb / vram_total_mb) * 100.0, 1) if vram_total_mb > 0 else 0.0,
            "power_w": round(_f(parts[5]), 1) if _f(parts[5]) is not None else None,
            "power_label": "GPU",
            "temp_c": round(_f(parts[6]), 1) if _f(parts[6]) is not None else None,
        }
    except (OSError, subprocess.SubprocessError):
        return None


def read_gpu_metrics(
    apu_freq_mhz: int | None = None,
    gpu_power_w: float | None = None,
    gpu_power_label: str | None = None,
    detected_driver: str = "",
    pci_slot: str | None = None,
) -> dict[str, Any]:
    busy_pct: int | None = None
    vram_used_b: int | None = None
    vram_total_b: int | None = None
    gtt_used_b: int | None = None
    gtt_total_b: int | None = None
    drm_slot = pci_slot
    drm_driver = detected_driver

    for dev_dir in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        b = _read_int(os.path.join(dev_dir, "gpu_busy_percent"))
        vt = _read_int(os.path.join(dev_dir, "mem_info_vram_total"))
        uevent = _read_text(os.path.join(dev_dir, "uevent")) or ""
        if b is not None or vt is not None:
            busy_pct = b if b is not None else 0
            vram_total_b = vt
            vram_used_b = _read_int(os.path.join(dev_dir, "mem_info_vram_used"))
            gtt_total_b = _read_int(os.path.join(dev_dir, "mem_info_gtt_total"))
            gtt_used_b = _read_int(os.path.join(dev_dir, "mem_info_gtt_used"))
            for line in uevent.splitlines():
                if line.startswith("PCI_SLOT_NAME="):
                    drm_slot = line.split("=", 1)[1].strip()
                elif line.startswith("DRIVER="):
                    drm_driver = line.split("=", 1)[1].strip()
            break

    # Jika DRM sysfs tidak punya metrik (mis. laptop NVIDIA-only), coba nvidia-smi
    if busy_pct is None and vram_total_b is None:
        nv = _read_nvidia_smi_fallback()
        if nv is not None:
            return {
                "name": nv["name"],
                "busy_percent": nv["busy_percent"],
                "freq_mhz": nv["freq_mhz"],
                "power_w": nv["power_w"],
                "power_label": nv["power_label"],
                "vram_used_b": int(nv["vram_used_gb"] * (1024**3)),
                "vram_total_b": int(nv["vram_total_gb"] * (1024**3)),
                "vram_used_gb": nv["vram_used_gb"],
                "vram_total_gb": nv["vram_total_gb"],
                "vram_percent": nv["vram_percent"],
                "gtt_used_gb": 0.0,
                "gtt_total_gb": 0.0,
                "gtt_percent": 0.0,
            }

    gib = 1024 * 1024 * 1024
    vram_used_gb = round(vram_used_b / gib, 2) if vram_used_b is not None else 0.0
    vram_total_gb = round(vram_total_b / gib, 2) if vram_total_b is not None else 0.0
    vram_pct = round((vram_used_b / vram_total_b) * 100.0, 1) if vram_used_b is not None and vram_total_b else 0.0

    gtt_used_gb = round(gtt_used_b / gib, 2) if gtt_used_b is not None else 0.0
    gtt_total_gb = round(gtt_total_b / gib, 2) if gtt_total_b is not None else 0.0
    gtt_pct = round((gtt_used_b / gtt_total_b) * 100.0, 1) if gtt_used_b is not None and gtt_total_b else 0.0

    return {
        "name": _detect_gpu_name(drm_slot, drm_driver),
        "busy_percent": busy_pct if busy_pct is not None else 0,
        "freq_mhz": apu_freq_mhz,
        "power_w": gpu_power_w,
        "power_label": gpu_power_label or "GPU",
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
        "swap_total_kb": swap_total_kb,
        "swap_used_kb": swap_used_kb,
        "swap_total_gb": round(swap_total_kb / kib_per_gib, 2),
        "swap_used_gb": round(swap_used_kb / kib_per_gib, 2),
        "swap_percent": swap_pct,
        "swapfile_active": swapfile_total_kb > 0,
        "swapfile_name": ", ".join(swapfile_names) if swapfile_names else "Tidak aktif",
        "swapfile_total_gb": round(swapfile_total_kb / kib_per_gib, 2),
        "swapfile_used_gb": round(swapfile_used_kb / kib_per_gib, 2),
        "swapfile_percent": swapfile_pct,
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
    bat_present = False
    bat_status = "Unknown"
    bat_capacity: int | None = None
    bat_watts = 0.0
    bat_info: dict[str, Any] = {"present": False}

    for ps_dir in sorted(glob.glob("/sys/class/power_supply/*")):
        ps_type = _read_text(os.path.join(ps_dir, "type")) or ""
        if ps_type == "Mains":
            online_val = _read_int(os.path.join(ps_dir, "online"))
            if online_val == 1:
                ac_online = True
        elif ps_type == "Battery" and not bat_present:
            present_val = _read_int(os.path.join(ps_dir, "present"))
            if present_val == 0:
                continue
            bat_present = True
            bat_status = _read_text(os.path.join(ps_dir, "status")) or "Unknown"
            bat_capacity = _read_int(os.path.join(ps_dir, "capacity"))

            v_uv = _read_int(os.path.join(ps_dir, "voltage_now"))
            v_design_uv = _read_int(os.path.join(ps_dir, "voltage_min_design"))
            voltage_v = round(v_uv / 1_000_000.0, 2) if v_uv else None
            design_v = round(v_design_uv / 1_000_000.0, 2) if v_design_uv else voltage_v

            p_uw = _read_int(os.path.join(ps_dir, "power_now"))
            if p_uw is not None:
                bat_watts = round(abs(p_uw) / 1_000_000.0, 2)
            else:
                c_ua = _read_int(os.path.join(ps_dir, "current_now"))
                if c_ua is not None and v_uv is not None:
                    bat_watts = round((abs(c_ua) * abs(v_uv)) / 1_000_000_000_000.0, 2)

            e_now = _read_int(os.path.join(ps_dir, "energy_now"))
            e_full = _read_int(os.path.join(ps_dir, "energy_full"))
            e_design = _read_int(os.path.join(ps_dir, "energy_full_design"))

            c_now = _read_int(os.path.join(ps_dir, "charge_now"))
            c_full = _read_int(os.path.join(ps_dir, "charge_full"))
            c_design = _read_int(os.path.join(ps_dir, "charge_full_design"))

            nom_v = design_v or voltage_v or 0.0
            if e_full is not None and e_design is not None:
                wh_now = round(e_now / 1_000_000.0, 1) if e_now is not None else None
                wh_full = round(e_full / 1_000_000.0, 1)
                wh_design = round(e_design / 1_000_000.0, 1)
                health_pct = round((e_full / e_design) * 100.0, 1) if e_design > 0 else None
            elif c_full is not None and c_design is not None and nom_v > 0:
                wh_now = round((c_now / 1_000_000.0) * nom_v, 1) if c_now is not None else None
                wh_full = round((c_full / 1_000_000.0) * nom_v, 1)
                wh_design = round((c_design / 1_000_000.0) * nom_v, 1)
                health_pct = round((c_full / c_design) * 100.0, 1) if c_design > 0 else None
            else:
                wh_now = None
                wh_full = None
                wh_design = None
                health_pct = None

            cycle_cnt = _read_int(os.path.join(ps_dir, "cycle_count"))
            bat_info = {
                "present": True,
                "name": _read_text(os.path.join(ps_dir, "model_name")) or os.path.basename(ps_dir),
                "manufacturer": _read_text(os.path.join(ps_dir, "manufacturer")) or "",
                "technology": _read_text(os.path.join(ps_dir, "technology")) or "Li-ion",
                "status": bat_status,
                "capacity_percent": bat_capacity,
                "health_percent": health_pct,
                "energy_now_wh": wh_now,
                "energy_full_wh": wh_full,
                "energy_design_wh": wh_design,
                "charge_now_mah": round(c_now / 1000) if c_now is not None else None,
                "charge_full_mah": round(c_full / 1000) if c_full is not None else None,
                "charge_design_mah": round(c_design / 1000) if c_design is not None else None,
                "voltage_v": voltage_v,
                "design_voltage_v": design_v,
                "power_watts": round(bat_watts, 1),
                "cycle_count": cycle_cnt,
            }

    apu_w = round(apu_watts, 1) if apu_watts is not None else 0.0
    cap_str = f"{bat_capacity}%" if bat_capacity is not None else "--%"

    if not bat_present:
        display_watts = apu_w
        source_label = "Daya Paket (AC Desktop)"
        subtitle = "Sumber daya listrik langsung (tanpa baterai)"
    elif bat_status == "Discharging" and not ac_online:
        display_watts = round(bat_watts if bat_watts > 0 else apu_w, 1)
        source_label = "Total Laptop (Baterai)"
        subtitle = f"Pakai Baterai ({cap_str}) · Paket {apu_w:.1f} W"
    else:
        display_watts = apu_w
        source_label = "Daya Paket (Charger AC)"
        if bat_status == "Charging" and bat_watts > 0.2:
            subtitle = f"AC Aktif · Mengisi +{bat_watts:.1f} W ({cap_str})"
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
        "battery": bat_info,
    }


def read_all_processes_memory(total_ram_kb: int | None = None) -> list[dict[str, Any]]:
    """Membaca SELURUH proses yang ada di /proc tanpa filter/pengecualian."""
    if total_ram_kb is None or total_ram_kb <= 0:
        mem = read_memory_and_swap_details()
        total_ram_kb = max(1, mem["total_kb"])

    processes: list[dict[str, Any]] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return processes

    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        pdir = f"/proc/{pid}"

        try:
            with open(f"{pdir}/status", "r", encoding="utf-8", errors="replace") as f:
                status_text = f.read()
        except OSError:
            continue

        name = ""
        uid = -1
        rss_kb = 0
        swap_kb = 0
        threads = 1

        for line in status_text.splitlines():
            if line.startswith("Name:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("Uid:"):
                parts = line.split(":", 1)[1].split()
                if parts:
                    try:
                        uid = int(parts[0])
                    except ValueError:
                        uid = -1
            elif line.startswith("VmRSS:"):
                parts = line.split(":", 1)[1].split()
                if parts:
                    try:
                        rss_kb = int(parts[0])
                    except ValueError:
                        pass
            elif line.startswith("VmSwap:"):
                parts = line.split(":", 1)[1].split()
                if parts:
                    try:
                        swap_kb = int(parts[0])
                    except ValueError:
                        pass
            elif line.startswith("Threads:"):
                parts = line.split(":", 1)[1].split()
                if parts:
                    try:
                        threads = int(parts[0])
                    except ValueError:
                        pass

        cmdline = ""
        try:
            with open(f"{pdir}/cmdline", "rb") as cf:
                raw_cmd = cf.read()
            if raw_cmd:
                cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
        except OSError:
            pass

        is_kernel = False
        if not cmdline:
            cmdline = f"[{name}]"
            is_kernel = True

        app_group = name
        if not is_kernel:
            first_arg = cmdline.split()[0]
            base = os.path.basename(first_arg)
            if base and not base.startswith("-") and len(base) <= 40:
                if base not in ("python3", "python", "bash", "sh", "zsh", "node", "java", "env"):
                    app_group = base
                elif len(cmdline.split()) > 1:
                    second = os.path.basename(cmdline.split()[1])
                    if second and not second.startswith("-"):
                        app_group = f"{base} ({second[:24]})"

        user_name = _resolve_username(uid)
        ram_pct = round((rss_kb / total_ram_kb) * 100.0, 2) if total_ram_kb > 0 else 0.0

        processes.append({
            "pid": pid,
            "name": name or f"pid-{pid}",
            "app_group": app_group or name,
            "user": user_name,
            "rss_kb": rss_kb,
            "swap_kb": swap_kb,
            "total_mem_kb": rss_kb + swap_kb,
            "ram_percent": ram_pct,
            "threads": threads,
            "is_kernel": is_kernel,
            "cmdline": cmdline[:220],
        })

    processes.sort(key=lambda p: (p["rss_kb"], p["swap_kb"], -p["pid"]), reverse=True)
    return processes


def read_all_sensors() -> dict[str, Any]:
    sensors: list[dict[str, Any]] = []
    hwmon_dirs = sorted(glob.glob("/sys/class/hwmon/hwmon*"))

    nvme_index = 0
    apu_power_w: float | None = None
    gpu_power_w: float | None = None
    gpu_power_label: str | None = None
    gpu_freq_mhz: int | None = None
    gpu_driver = ""
    gpu_slot: str | None = None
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

        elif driver in ("amdgpu", "nouveau"):
            t_milli = _read_int(os.path.join(hwdir, "temp1_input"))
            if t_milli is None:
                continue
            temp_c = round(t_milli / 1000.0, 1)
            power_uw = _read_int(os.path.join(hwdir, "power1_input"))
            if power_uw is None:
                power_uw = _read_int(os.path.join(hwdir, "power1_average"))
            p_lbl = _read_text(os.path.join(hwdir, "power1_label")) or "GPU"
            freq_hz = _read_int(os.path.join(hwdir, "freq1_input"))

            uevent = _read_text(os.path.join(hwdir, "device", "uevent")) or ""
            for line in uevent.splitlines():
                if line.startswith("PCI_SLOT_NAME="):
                    gpu_slot = line.split("=", 1)[1].strip()
            gpu_driver = driver

            gpu_power_w = round(power_uw / 1_000_000.0, 1) if power_uw is not None else None
            gpu_power_label = p_lbl
            apu_power_w = gpu_power_w
            gpu_freq_mhz = int(round(freq_hz / 1_000_000.0)) if freq_hz is not None else None
            gpu_name = _detect_gpu_name(gpu_slot, driver)

            parts: list[str] = [gpu_name]
            if gpu_power_w is not None:
                parts.append(f"{gpu_power_w} W ({p_lbl})")
            if gpu_freq_mhz is not None:
                parts.append(f"{gpu_freq_mhz} MHz")

            sensors.append({
                "id": "gpu",
                "category": "GPU",
                "name": f"GPU ({gpu_name})",
                "short_name": "GPU",
                "driver": driver,
                "temp_c": temp_c,
                "warn_c": 75.0,
                "crit_c": 90.0,
                "status": _status_for_temp(temp_c, 75.0, 90.0),
                "subtitle": " · ".join(parts),
                "extra": {
                    "power_w": gpu_power_w,
                    "power_label": p_lbl,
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

    # Fallback sensor suhu GPU jika pakai NVIDIA proprietary tanpa hwmon
    if not any(s["id"] == "gpu" for s in sensors):
        nv = _read_nvidia_smi_fallback()
        if nv is not None and nv.get("temp_c") is not None:
            sensors.append({
                "id": "gpu",
                "category": "GPU",
                "name": f"GPU ({nv['name']})",
                "short_name": "GPU",
                "driver": "nvidia",
                "temp_c": nv["temp_c"],
                "warn_c": 78.0,
                "crit_c": 90.0,
                "status": _status_for_temp(nv["temp_c"], 78.0, 90.0),
                "subtitle": f"{nv['name']} · {nv['power_w'] or '--'} W · {nv['freq_mhz'] or '--'} MHz",
                "extra": {"power_w": nv["power_w"], "freq_mhz": nv["freq_mhz"]},
                "priority": 20,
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
    gpu_metrics = read_gpu_metrics(
        gpu_freq_mhz,
        gpu_power_w=gpu_power_w,
        gpu_power_label=gpu_power_label,
        detected_driver=gpu_driver,
        pci_slot=gpu_slot,
    )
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
    bat = pwr.get("battery", {})

    print(f"=== Utilitas, Daya & Memori Sistem ({data['time_str']}) ===")
    ghz_txt = f"Rata-rata {cpu['avg_ghz']:.2f} GHz (Maks {cpu['max_ghz']:.2f} GHz)" if cpu["avg_ghz"] else ""
    print(
        f"Utility CPU : {cpu['percent']:5.1f}%   ({cpu['model']} · {cpu['physical_cores']} Core / "
        f"{cpu['threads']} Thread · {cpu['active_threads']} aktif · {ghz_txt})"
    )
    gpu_pwr = f"{gpu['power_w']:.1f} W ({gpu['power_label']}) · " if gpu.get("power_w") is not None else ""
    print(f"Utility GPU : {gpu['busy_percent']:5d}%   ({gpu['name']} · {gpu_pwr}{gpu['freq_mhz'] or 0} MHz)")
    print(f"Daya Laptop : {pwr['display_watts']:5.1f} W  ({pwr['source_label']} · {pwr['subtitle']})")
    if bat.get("present"):
        print(
            f"Baterai     : {bat.get('capacity_percent')}% ({bat.get('status')}) · "
            f"Health {bat.get('health_percent')}% · {bat.get('energy_now_wh')}/{bat.get('energy_full_wh')} Wh "
            f"(Desain {bat.get('energy_design_wh')} Wh) · {bat.get('voltage_v')} V · {bat.get('cycle_count')} siklus"
        )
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
