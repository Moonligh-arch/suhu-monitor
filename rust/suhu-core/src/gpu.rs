//! GPU busy %, frequency, power, VRAM/GTT metrics via DRM sysfs, lspci, and nvidia-smi.

use std::fs;
use std::process::Command;

use crate::json::Json;
use crate::util::{command_exists, list_prefixed_dirs, read_text, read_u64, round_n};

const GPU_SHM_CACHE: &str = "/dev/shm/moonlight_suhu_gpu_rs.cache";

#[derive(Clone, Debug)]
pub struct NvidiaFallback {
    pub name: String,
    pub busy_percent: u64,
    pub freq_mhz: Option<u64>,
    pub vram_used_gb: f64,
    pub vram_total_gb: f64,
    pub vram_percent: f64,
    pub power_w: Option<f64>,
    pub temp_c: Option<f64>,
}

#[derive(Clone, Debug)]
pub struct GpuMetrics {
    pub name: String,
    pub busy_percent: u64,
    pub freq_mhz: Option<u64>,
    pub power_w: Option<f64>,
    pub power_label: String,
    pub vram_used_b: u64,
    pub vram_total_b: u64,
    pub vram_used_gb: f64,
    pub vram_total_gb: f64,
    pub vram_percent: f64,
    pub gtt_used_gb: f64,
    pub gtt_total_gb: f64,
    pub gtt_percent: f64,
}

impl GpuMetrics {
    pub fn to_json(&self) -> Json {
        Json::Object(vec![
            ("name".into(), Json::Str(self.name.clone())),
            ("busy_percent".into(), Json::UInt(self.busy_percent)),
            ("freq_mhz".into(), Json::opt_u64(self.freq_mhz)),
            ("power_w".into(), Json::opt_f64(self.power_w)),
            ("power_label".into(), Json::Str(self.power_label.clone())),
            ("vram_used_b".into(), Json::UInt(self.vram_used_b)),
            ("vram_total_b".into(), Json::UInt(self.vram_total_b)),
            ("vram_used_gb".into(), Json::Float(self.vram_used_gb)),
            ("vram_total_gb".into(), Json::Float(self.vram_total_gb)),
            ("vram_percent".into(), Json::Float(self.vram_percent)),
            ("gtt_used_gb".into(), Json::Float(self.gtt_used_gb)),
            ("gtt_total_gb".into(), Json::Float(self.gtt_total_gb)),
            ("gtt_percent".into(), Json::Float(self.gtt_percent)),
        ])
    }
}

pub fn read_nvidia_smi_fallback() -> Option<NvidiaFallback> {
    if !command_exists("nvidia-smi") {
        return None;
    }
    let out = Command::new("nvidia-smi")
        .args([
            "--query-gpu=name,utilization.gpu,clocks.current.graphics,memory.used,memory.total,power.draw,temperature.gpu",
            "--format=csv,noheader,nounits",
        ])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let stdout = String::from_utf8_lossy(&out.stdout);
    let line = stdout.lines().next()?.trim();
    if line.is_empty() {
        return None;
    }
    let parts: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
    if parts.len() < 7 {
        return None;
    }

    let busy = parts[1].parse::<f64>().unwrap_or(0.0).round() as u64;
    let freq_mhz = parts[2].parse::<f64>().ok().map(|v| v.round() as u64);
    let vram_used_mb = parts[3].parse::<f64>().unwrap_or(0.0);
    let vram_total_mb = parts[4].parse::<f64>().unwrap_or(0.0);
    let vram_pct = if vram_total_mb > 0.0 {
        round_n((vram_used_mb / vram_total_mb) * 100.0, 1)
    } else {
        0.0
    };

    Some(NvidiaFallback {
        name: parts[0].to_string(),
        busy_percent: busy,
        freq_mhz,
        vram_used_gb: round_n(vram_used_mb / 1024.0, 2),
        vram_total_gb: round_n(vram_total_mb / 1024.0, 2),
        vram_percent: vram_pct,
        power_w: parts[5].parse::<f64>().ok().map(|v| round_n(v, 1)),
        temp_c: parts[6].parse::<f64>().ok().map(|v| round_n(v, 1)),
    })
}

pub fn detect_gpu_name(pci_slot: Option<&str>, driver: &str, cached: &mut Option<String>) -> String {
    if let Some(name) = cached {
        return name.clone();
    }

    let slot_key = pci_slot.unwrap_or("-");
    if let Some(raw) = read_text(GPU_SHM_CACHE) {
        if let Some((saved_slot, saved_name)) = raw.split_once('|') {
            if saved_slot == slot_key && !saved_name.is_empty() {
                *cached = Some(saved_name.to_string());
                return saved_name.to_string();
            }
        }
    }

    let resolved = resolve_gpu_name_slow(pci_slot, driver);
    let _ = fs::write(GPU_SHM_CACHE, format!("{slot_key}|{resolved}"));
    *cached = Some(resolved.clone());
    resolved
}

fn resolve_gpu_name_slow(pci_slot: Option<&str>, driver: &str) -> String {
    if command_exists("nvidia-smi") && (driver.is_empty() || driver.contains("nvidia")) {
        if let Ok(out) = Command::new("nvidia-smi")
            .args(["--query-gpu=name", "--format=csv,noheader"])
            .output()
        {
            if out.status.success() {
                let s = String::from_utf8_lossy(&out.stdout);
                if let Some(first) = s.lines().next().map(|l| l.trim()).filter(|l| !l.is_empty()) {
                    return first.to_string();
                }
            }
        }
    }

    if command_exists("lspci") {
        let mut cmd = Command::new("lspci");
        if let Some(slot) = pci_slot {
            cmd.args(["-s", slot]);
        }
        if let Ok(out) = cmd.output() {
            if out.status.success() {
                let text = String::from_utf8_lossy(&out.stdout);
                for line in text.lines() {
                    let low = line.to_ascii_lowercase();
                    if pci_slot.is_some()
                        || low.contains("vga compatible")
                        || low.contains("3d controller")
                        || low.contains("display controller")
                    {
                        let mut desc = line.splitn(3, ':').last().unwrap_or(line).trim().to_string();
                        if let Some(idx) = desc.rfind("(rev ") {
                            desc.truncate(idx);
                            desc = desc.trim().to_string();
                        }
                        let brackets = extract_brackets(&desc);
                        for cand in brackets.iter().rev() {
                            let up = cand.to_ascii_uppercase();
                            if up != "AMD/ATI" && up != "INTEL" && up != "NVIDIA" {
                                return cand.trim().to_string();
                            }
                        }
                        return desc.chars().take(38).collect();
                    }
                }
            }
        }
    }

    if driver.contains("amd") {
        "AMD Radeon Graphics"
    } else if driver.contains("i915") || driver.contains("xe") {
        "Intel Graphics"
    } else if driver.contains("nvidia") {
        "NVIDIA GPU"
    } else {
        "GPU Sistem"
    }
    .to_string()
}

fn extract_brackets(s: &str) -> Vec<String> {
    let mut res = Vec::new();
    let mut start = None;
    for (i, ch) in s.char_indices() {
        if ch == '[' {
            start = Some(i + 1);
        } else if ch == ']' {
            if let Some(st) = start.take() {
                if st < i {
                    res.push(s[st..i].to_string());
                }
            }
        }
    }
    res
}

pub fn read_gpu_metrics(
    apu_freq_mhz: Option<u64>,
    gpu_power_w: Option<f64>,
    gpu_power_label: Option<&str>,
    detected_driver: &str,
    pci_slot: Option<&str>,
    name_cache: &mut Option<String>,
) -> GpuMetrics {
    let mut busy_pct = None;
    let mut vram_used_b = None;
    let mut vram_total_b = None;
    let mut gtt_used_b = None;
    let mut gtt_total_b = None;
    let mut drm_slot = pci_slot.map(|s| s.to_string());
    let mut drm_driver = detected_driver.to_string();

    for card_dir in list_prefixed_dirs("/sys/class/drm", "card") {
        let Some(fname) = card_dir.file_name().and_then(|s| s.to_str()) else {
            continue;
        };
        if fname.contains('-') {
            continue;
        }
        let dev_dir = card_dir.join("device");
        let b = read_u64(dev_dir.join("gpu_busy_percent"));
        let vt = read_u64(dev_dir.join("mem_info_vram_total"));
        if b.is_some() || vt.is_some() {
            busy_pct = Some(b.unwrap_or(0));
            vram_total_b = vt;
            vram_used_b = read_u64(dev_dir.join("mem_info_vram_used"));
            gtt_total_b = read_u64(dev_dir.join("mem_info_gtt_total"));
            gtt_used_b = read_u64(dev_dir.join("mem_info_gtt_used"));
            if let Some(uevent) = read_text(dev_dir.join("uevent")) {
                for line in uevent.lines() {
                    if let Some(v) = line.strip_prefix("PCI_SLOT_NAME=") {
                        drm_slot = Some(v.trim().to_string());
                    } else if let Some(v) = line.strip_prefix("DRIVER=") {
                        drm_driver = v.trim().to_string();
                    }
                }
            }
            break;
        }
    }

    if busy_pct.is_none() && vram_total_b.is_none() {
        if let Some(nv) = read_nvidia_smi_fallback() {
            let gib = (1024u64 * 1024 * 1024) as f64;
            return GpuMetrics {
                name: nv.name,
                busy_percent: nv.busy_percent,
                freq_mhz: nv.freq_mhz,
                power_w: nv.power_w,
                power_label: "GPU".to_string(),
                vram_used_b: (nv.vram_used_gb * gib) as u64,
                vram_total_b: (nv.vram_total_gb * gib) as u64,
                vram_used_gb: nv.vram_used_gb,
                vram_total_gb: nv.vram_total_gb,
                vram_percent: nv.vram_percent,
                gtt_used_gb: 0.0,
                gtt_total_gb: 0.0,
                gtt_percent: 0.0,
            };
        }
    }

    let gib = (1024u64 * 1024 * 1024) as f64;
    let vu = vram_used_b.unwrap_or(0);
    let vt = vram_total_b.unwrap_or(0);
    let gu = gtt_used_b.unwrap_or(0);
    let gt = gtt_total_b.unwrap_or(0);

    GpuMetrics {
        name: detect_gpu_name(drm_slot.as_deref(), &drm_driver, name_cache),
        busy_percent: busy_pct.unwrap_or(0),
        freq_mhz: apu_freq_mhz,
        power_w: gpu_power_w,
        power_label: gpu_power_label.unwrap_or("GPU").to_string(),
        vram_used_b: vu,
        vram_total_b: vt,
        vram_used_gb: round_n(vu as f64 / gib, 2),
        vram_total_gb: round_n(vt as f64 / gib, 2),
        vram_percent: if vt > 0 { round_n((vu as f64 / vt as f64) * 100.0, 1) } else { 0.0 },
        gtt_used_gb: round_n(gu as f64 / gib, 2),
        gtt_total_gb: round_n(gt as f64 / gib, 2),
        gtt_percent: if gt > 0 { round_n((gu as f64 / gt as f64) * 100.0, 1) } else { 0.0 },
    }
}
