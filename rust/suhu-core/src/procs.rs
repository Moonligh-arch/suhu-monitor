//! Active /proc process memory & swap scanner.

use std::collections::HashMap;
use std::fs;
use std::path::Path;

use crate::json::Json;
use crate::util::round_n;

#[derive(Clone, Debug)]
pub struct ProcessEntry {
    pub pid: u32,
    pub name: String,
    pub app_group: String,
    pub user: String,
    pub rss_kb: u64,
    pub swap_kb: u64,
    pub total_mem_kb: u64,
    pub ram_percent: f64,
    pub threads: u64,
    pub is_kernel: bool,
    pub cmdline: String,
}

impl ProcessEntry {
    pub fn to_json(&self) -> Json {
        Json::Object(vec![
            ("pid".into(), Json::UInt(self.pid as u64)),
            ("name".into(), Json::Str(self.name.clone())),
            ("app_group".into(), Json::Str(self.app_group.clone())),
            ("user".into(), Json::Str(self.user.clone())),
            ("rss_kb".into(), Json::UInt(self.rss_kb)),
            ("swap_kb".into(), Json::UInt(self.swap_kb)),
            ("total_mem_kb".into(), Json::UInt(self.total_mem_kb)),
            ("ram_percent".into(), Json::Float(self.ram_percent)),
            ("threads".into(), Json::UInt(self.threads)),
            ("is_kernel".into(), Json::Bool(self.is_kernel)),
            ("cmdline".into(), Json::Str(self.cmdline.clone())),
        ])
    }
}

fn load_passwd_map() -> HashMap<i64, String> {
    let mut map = HashMap::new();
    let Ok(text) = fs::read_to_string("/etc/passwd") else {
        return map;
    };
    for line in text.lines() {
        let mut parts = line.split(':');
        let Some(name) = parts.next() else { continue };
        let _pw = parts.next();
        let Some(uid_str) = parts.next() else { continue };
        if let Ok(uid) = uid_str.parse::<i64>() {
            map.entry(uid).or_insert_with(|| name.to_string());
        }
    }
    map
}

pub fn read_all_processes(total_ram_kb: u64) -> Vec<ProcessEntry> {
    let total_kb = total_ram_kb.max(1);
    let uid_map = load_passwd_map();
    let mut processes = Vec::new();

    let Ok(entries) = fs::read_dir("/proc") else {
        return processes;
    };

    for entry in entries.flatten() {
        let fname = entry.file_name();
        let Some(pid_str) = fname.to_str() else { continue };
        let Ok(pid) = pid_str.parse::<u32>() else { continue };

        let pdir = entry.path();
        let Ok(status_text) = fs::read_to_string(pdir.join("status")) else {
            continue;
        };

        let mut name = String::new();
        let mut uid: i64 = -1;
        let mut rss_kb: u64 = 0;
        let mut swap_kb: u64 = 0;
        let mut threads: u64 = 1;

        for line in status_text.lines() {
            if let Some(v) = line.strip_prefix("Name:") {
                name = v.trim().to_string();
            } else if let Some(v) = line.strip_prefix("Uid:") {
                if let Some(first) = v.split_whitespace().next() {
                    uid = first.parse::<i64>().unwrap_or(-1);
                }
            } else if let Some(v) = line.strip_prefix("VmRSS:") {
                if let Some(first) = v.split_whitespace().next() {
                    rss_kb = first.parse::<u64>().unwrap_or(0);
                }
            } else if let Some(v) = line.strip_prefix("VmSwap:") {
                if let Some(first) = v.split_whitespace().next() {
                    swap_kb = first.parse::<u64>().unwrap_or(0);
                }
            } else if let Some(v) = line.strip_prefix("Threads:") {
                if let Some(first) = v.split_whitespace().next() {
                    threads = first.parse::<u64>().unwrap_or(1);
                }
            }
        }

        let mut cmdline = String::new();
        if let Ok(raw_cmd) = fs::read(pdir.join("cmdline")) {
            if !raw_cmd.is_empty() {
                let replaced: Vec<u8> = raw_cmd
                    .into_iter()
                    .map(|b| if b == 0 { b' ' } else { b })
                    .collect();
                cmdline = String::from_utf8_lossy(&replaced).trim().to_string();
            }
        }

        let is_kernel = cmdline.is_empty();
        if is_kernel {
            cmdline = format!("[{name}]");
        }

        let mut app_group = name.clone();
        if !is_kernel {
            let mut words = cmdline.split_whitespace();
            if let Some(first_arg) = words.next() {
                let base = Path::new(first_arg)
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("");
                if !base.is_empty() && !base.starts_with('-') && base.len() <= 40 {
                    let is_interp = matches!(
                        base,
                        "python3" | "python" | "bash" | "sh" | "zsh" | "node" | "java" | "env"
                    );
                    if !is_interp {
                        app_group = base.to_string();
                    } else if let Some(second_arg) = words.next() {
                        let second = Path::new(second_arg)
                            .file_name()
                            .and_then(|s| s.to_str())
                            .unwrap_or("");
                        if !second.is_empty() && !second.starts_with('-') {
                            let short: String = second.chars().take(24).collect();
                            app_group = format!("{base} ({short})");
                        }
                    }
                }
            }
        }

        let user = if uid < 0 {
            "?".to_string()
        } else {
            uid_map.get(&uid).cloned().unwrap_or_else(|| uid.to_string())
        };

        let ram_percent = round_n((rss_kb as f64 / total_kb as f64) * 100.0, 2);
        let cmdline_short: String = cmdline.chars().take(220).collect();

        processes.push(ProcessEntry {
            pid,
            name: if name.is_empty() { format!("pid-{pid}") } else { name },
            app_group: if app_group.is_empty() { "unknown".into() } else { app_group },
            user,
            rss_kb,
            swap_kb,
            total_mem_kb: rss_kb + swap_kb,
            ram_percent,
            threads,
            is_kernel,
            cmdline: cmdline_short,
        });
    }

    processes.sort_by(|a, b| {
        b.rss_kb
            .cmp(&a.rss_kb)
            .then_with(|| b.swap_kb.cmp(&a.swap_kb))
            .then_with(|| a.pid.cmp(&b.pid))
    });
    processes
}
