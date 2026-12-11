//! Shared sysfs/procfs file readers, rounding, and formatting helpers.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn read_text(path: impl AsRef<Path>) -> Option<String> {
    fs::read_to_string(path).ok().map(|s| s.trim().to_string())
}

pub fn read_int(path: impl AsRef<Path>) -> Option<i64> {
    read_text(path)?.parse::<i64>().ok()
}

pub fn read_u64(path: impl AsRef<Path>) -> Option<u64> {
    read_text(path)?.parse::<u64>().ok()
}

pub fn round_n(val: f64, decimals: u32) -> f64 {
    let factor = 10f64.powi(decimals as i32);
    (val * factor).round() / factor
}

pub fn status_for_temp(temp_c: f64, warn_c: f64, crit_c: f64) -> &'static str {
    if temp_c >= crit_c {
        "hot"
    } else if temp_c >= warn_c {
        "warm"
    } else {
        "normal"
    }
}

pub fn unix_timestamp_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

#[repr(C)]
struct LibcTm {
    tm_sec: i32,
    tm_min: i32,
    tm_hour: i32,
    _rest: [i32; 6],
    _gmtoff: isize,
    _zone: usize,
}

extern "C" {
    fn tzset();
    fn localtime_r(timep: *const i64, result: *mut LibcTm) -> *mut LibcTm;
}

pub fn local_hms() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    let mut tm = LibcTm {
        tm_sec: 0,
        tm_min: 0,
        tm_hour: 0,
        _rest: [0; 6],
        _gmtoff: 0,
        _zone: 0,
    };
    unsafe {
        tzset();
        if !localtime_r(&secs, &mut tm).is_null() {
            return format!("{:02}:{:02}:{:02}", tm.tm_hour, tm.tm_min, tm.tm_sec);
        }
    }
    "00:00:00".to_string()
}

pub fn format_mem_kb(kb: u64) -> String {
    if kb >= 1024 * 1024 {
        format!("{:.2} GB", kb as f64 / (1024.0 * 1024.0))
    } else if kb >= 1024 {
        format!("{:.1} MB", kb as f64 / 1024.0)
    } else {
        format!("{kb} KB")
    }
}

/// Lists sorted subdirectories matching prefix inside a sysfs directory (e.g., `/sys/class/hwmon`, `hwmon`).
pub fn list_prefixed_dirs(base: &str, prefix: &str) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(entries) = fs::read_dir(base) else {
        return out;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let name_str = name.to_string_lossy();
        if name_str.starts_with(prefix) {
            out.push(entry.path());
        }
    }
    out.sort();
    out
}

pub fn command_exists(bin: &str) -> bool {
    let Some(paths) = std::env::var_os("PATH") else {
        return false;
    };
    std::env::split_paths(&paths).any(|dir| dir.join(bin).is_file())
}
