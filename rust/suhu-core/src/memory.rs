//! System RAM, Swap file, and ZRAM compression metrics.

use std::collections::HashMap;
use std::fs;
use std::path::Path;

use crate::json::Json;
use crate::util::{list_prefixed_dirs, read_text, read_u64, round_n};

#[derive(Clone, Debug)]
pub struct MemoryMetrics {
    pub total_kb: u64,
    pub used_kb: u64,
    pub available_kb: u64,
    pub total_gb: f64,
    pub used_gb: f64,
    pub available_gb: f64,
    pub percent: f64,
    pub swap_total_kb: u64,
    pub swap_used_kb: u64,
    pub swap_total_gb: f64,
    pub swap_used_gb: f64,
    pub swap_percent: f64,
    pub swapfile_active: bool,
    pub swapfile_name: String,
    pub swapfile_total_gb: f64,
    pub swapfile_used_gb: f64,
    pub swapfile_percent: f64,
    pub zram_active: bool,
    pub zram_name: String,
    pub zram_total_gb: f64,
    pub zram_used_gb: f64,
    pub zram_percent: f64,
    pub zram_phys_ram_gb: f64,
    pub zram_ratio: f64,
}

impl MemoryMetrics {
    pub fn to_json(&self) -> Json {
        Json::Object(vec![
            ("total_kb".into(), Json::UInt(self.total_kb)),
            ("used_kb".into(), Json::UInt(self.used_kb)),
            ("available_kb".into(), Json::UInt(self.available_kb)),
            ("total_gb".into(), Json::Float(self.total_gb)),
            ("used_gb".into(), Json::Float(self.used_gb)),
            ("available_gb".into(), Json::Float(self.available_gb)),
            ("percent".into(), Json::Float(self.percent)),
            ("swap_total_kb".into(), Json::UInt(self.swap_total_kb)),
            ("swap_used_kb".into(), Json::UInt(self.swap_used_kb)),
            ("swap_total_gb".into(), Json::Float(self.swap_total_gb)),
            ("swap_used_gb".into(), Json::Float(self.swap_used_gb)),
            ("swap_percent".into(), Json::Float(self.swap_percent)),
            ("swapfile_active".into(), Json::Bool(self.swapfile_active)),
            ("swapfile_name".into(), Json::Str(self.swapfile_name.clone())),
            ("swapfile_total_gb".into(), Json::Float(self.swapfile_total_gb)),
            ("swapfile_used_gb".into(), Json::Float(self.swapfile_used_gb)),
            ("swapfile_percent".into(), Json::Float(self.swapfile_percent)),
            ("zram_active".into(), Json::Bool(self.zram_active)),
            ("zram_name".into(), Json::Str(self.zram_name.clone())),
            ("zram_total_gb".into(), Json::Float(self.zram_total_gb)),
            ("zram_used_gb".into(), Json::Float(self.zram_used_gb)),
            ("zram_percent".into(), Json::Float(self.zram_percent)),
            ("zram_phys_ram_gb".into(), Json::Float(self.zram_phys_ram_gb)),
            ("zram_ratio".into(), Json::Float(self.zram_ratio)),
        ])
    }
}

pub fn read_memory_and_swap() -> MemoryMetrics {
    let mut mem: HashMap<String, u64> = HashMap::new();
    if let Ok(text) = fs::read_to_string("/proc/meminfo") {
        for line in text.lines() {
            if let Some((k, rest)) = line.split_once(':') {
                if let Some(num_str) = rest.split_whitespace().next() {
                    if let Ok(val) = num_str.parse::<u64>() {
                        mem.insert(k.trim().to_string(), val);
                    }
                }
            }
        }
    }

    let total_kb = *mem.get("MemTotal").unwrap_or(&0);
    let avail_kb = mem.get("MemAvailable").or_else(|| mem.get("MemFree")).copied().unwrap_or(0);
    let used_kb = total_kb.saturating_sub(avail_kb);
    let swap_total_kb = *mem.get("SwapTotal").unwrap_or(&0);
    let swap_free_kb = *mem.get("SwapFree").unwrap_or(&0);
    let swap_used_kb = swap_total_kb.saturating_sub(swap_free_kb);

    let mut swapfile_total_kb = 0u64;
    let mut swapfile_used_kb = 0u64;
    let mut swapfile_names = Vec::new();
    let mut zram_total_kb = 0u64;
    let mut zram_used_kb = 0u64;
    let mut zram_devices = Vec::new();

    if let Ok(swaps) = fs::read_to_string("/proc/swaps") {
        for line in swaps.lines().skip(1) {
            let cols: Vec<&str> = line.split_whitespace().collect();
            if cols.len() < 4 {
                continue;
            }
            let fname = cols[0];
            let Ok(sz_kb) = cols[2].parse::<u64>() else { continue };
            let Ok(us_kb) = cols[3].parse::<u64>() else { continue };
            if fname.starts_with("/dev/zram") {
                zram_total_kb += sz_kb;
                zram_used_kb += us_kb;
                if let Some(base) = Path::new(fname).file_name().and_then(|s| s.to_str()) {
                    zram_devices.push(base.to_string());
                }
            } else {
                swapfile_total_kb += sz_kb;
                swapfile_used_kb += us_kb;
                swapfile_names.push(fname.to_string());
            }
        }
    }

    let zram_scan = if zram_devices.is_empty() {
        list_prefixed_dirs("/sys/block", "zram")
            .into_iter()
            .filter_map(|p| p.file_name().and_then(|s| s.to_str()).map(|s| s.to_string()))
            .collect()
    } else {
        zram_devices.clone()
    };

    let mut zram_orig_b = 0u64;
    let mut zram_compr_b = 0u64;
    let mut zram_ram_used_b = 0u64;
    for zdev in &zram_scan {
        if let Some(mm) = read_text(format!("/sys/block/{zdev}/mm_stat")) {
            let vals: Vec<u64> = mm.split_whitespace().filter_map(|s| s.parse().ok()).collect();
            if vals.len() >= 3 {
                zram_orig_b += vals[0];
                zram_compr_b += vals[1];
                zram_ram_used_b += vals[2];
            }
        }
        if zram_total_kb == 0 {
            if let Some(ds) = read_u64(format!("/sys/block/{zdev}/disksize")) {
                zram_total_kb += ds / 1024;
            }
        }
    }

    let zram_ratio = if zram_compr_b > 0 {
        round_n(zram_orig_b as f64 / zram_compr_b as f64, 2)
    } else {
        1.0
    };

    let kib_per_gib = (1024u64 * 1024) as f64;
    let gib = (1024u64 * 1024 * 1024) as f64;

    let pct = |u: u64, t: u64| -> f64 {
        if t > 0 { round_n((u as f64 / t as f64) * 100.0, 1) } else { 0.0 }
    };

    MemoryMetrics {
        total_kb,
        used_kb,
        available_kb: avail_kb,
        total_gb: round_n(total_kb as f64 / kib_per_gib, 2),
        used_gb: round_n(used_kb as f64 / kib_per_gib, 2),
        available_gb: round_n(avail_kb as f64 / kib_per_gib, 2),
        percent: pct(used_kb, total_kb),
        swap_total_kb,
        swap_used_kb,
        swap_total_gb: round_n(swap_total_kb as f64 / kib_per_gib, 2),
        swap_used_gb: round_n(swap_used_kb as f64 / kib_per_gib, 2),
        swap_percent: pct(swap_used_kb, swap_total_kb),
        swapfile_active: swapfile_total_kb > 0,
        swapfile_name: if swapfile_names.is_empty() {
            "Tidak aktif".into()
        } else {
            swapfile_names.join(", ")
        },
        swapfile_total_gb: round_n(swapfile_total_kb as f64 / kib_per_gib, 2),
        swapfile_used_gb: round_n(swapfile_used_kb as f64 / kib_per_gib, 2),
        swapfile_percent: pct(swapfile_used_kb, swapfile_total_kb),
        zram_active: zram_total_kb > 0,
        zram_name: if zram_devices.is_empty() {
            "Tidak aktif".into()
        } else {
            zram_devices.iter().map(|d| format!("/dev/{d}")).collect::<Vec<_>>().join(", ")
        },
        zram_total_gb: round_n(zram_total_kb as f64 / kib_per_gib, 2),
        zram_used_gb: round_n(zram_used_kb as f64 / kib_per_gib, 2),
        zram_percent: pct(zram_used_kb, zram_total_kb),
        zram_phys_ram_gb: round_n(zram_ram_used_b as f64 / gib, 2),
        zram_ratio,
    }
}
