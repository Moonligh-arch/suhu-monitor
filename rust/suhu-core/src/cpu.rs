//! CPU model, topology, per-thread utilization, and cpufreq reader.

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::thread;
use std::time::Duration;

use crate::json::Json;
use crate::util::{list_prefixed_dirs, read_text, read_u64, round_n, unix_timestamp_secs};

const SHM_STATE_PATH: &str = "/dev/shm/moonlight_suhu_cpu_rs.state";

#[derive(Clone, Copy, Debug)]
pub struct CpuTimes {
    pub idle: u64,
    pub total: u64,
}

#[derive(Clone, Debug)]
pub struct CoreUtil {
    pub id: usize,
    pub percent: f64,
    pub ghz: Option<f64>,
}

#[derive(Clone, Debug)]
pub struct CpuMetrics {
    pub percent: f64,
    pub model: String,
    pub physical_cores: usize,
    pub threads: usize,
    pub active_threads: usize,
    pub avg_ghz: Option<f64>,
    pub max_ghz: Option<f64>,
    pub per_core: Vec<CoreUtil>,
}

impl CpuMetrics {
    pub fn to_json(&self) -> Json {
        let per_core_json = self
            .per_core
            .iter()
            .map(|c| {
                Json::Object(vec![
                    ("id".into(), Json::UInt(c.id as u64)),
                    ("percent".into(), Json::Float(c.percent)),
                    ("ghz".into(), Json::opt_f64(c.ghz)),
                ])
            })
            .collect();

        Json::Object(vec![
            ("percent".into(), Json::Float(self.percent)),
            ("model".into(), Json::Str(self.model.clone())),
            ("physical_cores".into(), Json::UInt(self.physical_cores as u64)),
            ("threads".into(), Json::UInt(self.threads as u64)),
            ("active_threads".into(), Json::UInt(self.active_threads as u64)),
            ("avg_ghz".into(), Json::opt_f64(self.avg_ghz)),
            ("max_ghz".into(), Json::opt_f64(self.max_ghz)),
            ("per_core".into(), Json::Array(per_core_json)),
        ])
    }
}

pub struct CpuReader {
    cached_model: String,
    cached_physical_cores: usize,
    prev_total: Option<CpuTimes>,
    prev_cores: BTreeMap<usize, CpuTimes>,
}

impl CpuReader {
    pub fn new() -> Self {
        Self {
            cached_model: detect_cpu_model_short(),
            cached_physical_cores: detect_physical_cores(),
            prev_total: None,
            prev_cores: BTreeMap::new(),
        }
    }

    pub fn read(&mut self) -> CpuMetrics {
        let (mut cur_total, mut cur_cores) = read_proc_stat_all();

        // One-shot CLI / widget support via /dev/shm snapshot (< 15s stale window)
        if self.prev_total.is_none() {
            if let Some((t_saved, c_saved)) = load_shm_state(cur_total) {
                self.prev_total = Some(t_saved);
                self.prev_cores = c_saved;
            }
        }

        if self.prev_total.is_none() && cur_total.is_some() {
            thread::sleep(Duration::from_millis(60));
            let (cur2_total, cur2_cores) = read_proc_stat_all();
            if cur2_total.is_some() {
                self.prev_total = cur_total;
                self.prev_cores = cur_cores;
                cur_total = cur2_total;
                cur_cores = cur2_cores;
            }
        }

        let mut cpu_pct = 0.0;
        if let (Some(cur), Some(prev)) = (cur_total, self.prev_total) {
            let d_total = cur.total.saturating_sub(prev.total);
            let d_idle = cur.idle.saturating_sub(prev.idle);
            if d_total > 0 {
                cpu_pct = ((1.0 - (d_idle as f64 / d_total as f64)) * 100.0).clamp(0.0, 100.0);
            }
        }

        let mut per_core = Vec::with_capacity(cur_cores.len());
        let mut freqs_khz = Vec::with_capacity(cur_cores.len());
        let mut active_threads = 0usize;

        for (&cid, &cur_c) in &cur_cores {
            let mut c_pct = 0.0;
            if let Some(prev_c) = self.prev_cores.get(&cid) {
                let dt = cur_c.total.saturating_sub(prev_c.total);
                let di = cur_c.idle.saturating_sub(prev_c.idle);
                if dt > 0 {
                    c_pct = ((1.0 - (di as f64 / dt as f64)) * 100.0).clamp(0.0, 100.0);
                }
            }
            if c_pct >= 15.0 {
                active_threads += 1;
            }

            let freq_path = format!("/sys/devices/system/cpu/cpu{cid}/cpufreq/scaling_cur_freq");
            let ghz = read_u64(&freq_path).filter(|&k| k > 0).map(|khz| {
                freqs_khz.push(khz);
                round_n(khz as f64 / 1_000_000.0, 2)
            });

            per_core.push(CoreUtil {
                id: cid,
                percent: round_n(c_pct, 1),
                ghz,
            });
        }

        if let Some(cur) = cur_total {
            self.prev_total = Some(cur);
            self.prev_cores = cur_cores.clone();
            save_shm_state(cur, &cur_cores);
        }

        let avg_ghz = if freqs_khz.is_empty() {
            None
        } else {
            let sum: u64 = freqs_khz.iter().sum();
            Some(round_n((sum as f64 / freqs_khz.len() as f64) / 1_000_000.0, 2))
        };
        let max_ghz = freqs_khz
            .iter()
            .copied()
            .max()
            .map(|m| round_n(m as f64 / 1_000_000.0, 2));

        let threads = if !per_core.is_empty() {
            per_core.len()
        } else if !freqs_khz.is_empty() {
            freqs_khz.len()
        } else {
            thread::available_parallelism().map(|n| n.get()).unwrap_or(1)
        };

        CpuMetrics {
            percent: round_n(cpu_pct, 1),
            model: self.cached_model.clone(),
            physical_cores: self.cached_physical_cores,
            threads,
            active_threads,
            avg_ghz,
            max_ghz,
            per_core,
        }
    }
}

pub fn detect_cpu_model_short() -> String {
    let Ok(text) = fs::read_to_string("/proc/cpuinfo") else {
        return "CPU".to_string();
    };
    for line in text.lines() {
        if line.starts_with("model name") {
            if let Some((_, rhs)) = line.split_once(':') {
                let cleaned = rhs
                    .replace("with Radeon Graphics", "")
                    .replace("AMD ", "");
                let collapsed: Vec<&str> = cleaned.split_whitespace().collect();
                if !collapsed.is_empty() {
                    return collapsed.join(" ");
                }
            }
        }
    }
    "CPU".to_string()
}

fn detect_physical_cores() -> usize {
    let mut pairs: HashSet<(String, String)> = HashSet::new();
    for cpu_dir in list_prefixed_dirs("/sys/devices/system/cpu", "cpu") {
        let Some(fname) = cpu_dir.file_name().and_then(|s| s.to_str()) else {
            continue;
        };
        if !fname[3..].chars().all(|c| c.is_ascii_digit()) || fname.len() <= 3 {
            continue;
        }
        let pkg = read_text(cpu_dir.join("topology/physical_package_id")).unwrap_or_else(|| "0".into());
        if let Some(cid) = read_text(cpu_dir.join("topology/core_id")) {
            pairs.insert((pkg, cid));
        }
    }
    if !pairs.is_empty() {
        return pairs.len();
    }
    if let Ok(text) = fs::read_to_string("/proc/cpuinfo") {
        for line in text.lines() {
            if line.starts_with("cpu cores") {
                if let Some((_, rhs)) = line.split_once(':') {
                    if let Ok(val) = rhs.trim().parse::<usize>() {
                        if val > 0 {
                            return val;
                        }
                    }
                }
            }
        }
    }
    thread::available_parallelism().map(|n| n.get()).unwrap_or(1)
}

fn read_proc_stat_all() -> (Option<CpuTimes>, BTreeMap<usize, CpuTimes>) {
    let mut total_tuple = None;
    let mut cores = BTreeMap::new();
    let Ok(text) = fs::read_to_string("/proc/stat") else {
        return (total_tuple, cores);
    };
    for line in text.lines() {
        if !line.starts_with("cpu") {
            break;
        }
        let mut parts = line.split_whitespace();
        let Some(tag) = parts.next() else {
            continue;
        };
        let vals: Vec<u64> = parts.filter_map(|p| p.parse::<u64>().ok()).collect();
        if vals.len() < 4 {
            continue;
        }
        let idle = vals[3] + vals.get(4).copied().unwrap_or(0);
        let total: u64 = vals.iter().sum();
        let t = CpuTimes { idle, total };
        if tag == "cpu" {
            total_tuple = Some(t);
        } else if let Ok(cid) = tag[3..].parse::<usize>() {
            cores.insert(cid, t);
        }
    }
    (total_tuple, cores)
}

fn load_shm_state(cur_total: Option<CpuTimes>) -> Option<(CpuTimes, BTreeMap<usize, CpuTimes>)> {
    let cur = cur_total?;
    let raw = read_text(SHM_STATE_PATH)?;
    let mut lines = raw.lines();
    let ts: f64 = lines.next()?.parse().ok()?;
    if unix_timestamp_secs() - ts >= 15.0 {
        return None;
    }
    let tot_line = lines.next()?;
    let mut tp = tot_line.split_whitespace();
    let t_idle: u64 = tp.next()?.parse().ok()?;
    let t_total: u64 = tp.next()?.parse().ok()?;
    if cur.total <= t_total {
        return None;
    }
    let mut cores = BTreeMap::new();
    for l in lines {
        let mut p = l.split_whitespace();
        if let (Some(a), Some(b), Some(c)) = (p.next(), p.next(), p.next()) {
            if let (Ok(cid), Ok(idle), Ok(total)) = (a.parse(), b.parse(), c.parse()) {
                cores.insert(cid, CpuTimes { idle, total });
            }
        }
    }
    Some((
        CpuTimes {
            idle: t_idle,
            total: t_total,
        },
        cores,
    ))
}

fn save_shm_state(total: CpuTimes, cores: &BTreeMap<usize, CpuTimes>) {
    let mut buf = format!("{:.3}\n{} {}\n", unix_timestamp_secs(), total.idle, total.total);
    for (cid, t) in cores {
        buf.push_str(&format!("{cid} {} {}\n", t.idle, t.total));
    }
    let _ = fs::write(SHM_STATE_PATH, buf);
}
