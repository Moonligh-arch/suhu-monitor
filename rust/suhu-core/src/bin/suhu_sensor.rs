//! suhu-sensor: Rust native backend for suhu-monitor (CLI, --json, --processes, --watch).

use std::env;
use std::io::{self, Write};
use std::thread;
use std::time::Duration;

use suhu_core::procs::{read_all_processes, ProcessEntry};
use suhu_core::sensors::{Snapshot, SystemMonitor};
use suhu_core::util::format_mem_kb;

fn print_usage() {
    println!(
        "suhu-sensor (Rust) — Pemantau utilitas, daya, memori, suhu & proses Linux\n\
         Penggunaan:\n\
         \tsuhu-sensor [OPSI]\n\n\
         Opsi:\n\
         \t--json        Keluarkan output format JSON (kompatibel sensor_reader.py)\n\
         \t--processes   Sertakan seluruh daftar proses aktif di /proc\n\
         \t--watch       Pantau live di terminal tiap 1 detik (Ctrl+C untuk berhenti)\n\
         \t-h, --help    Tampilkan bantuan ini"
    );
}

fn print_human(snap: &Snapshot, procs: Option<&[ProcessEntry]>) {
    let cpu = &snap.cpu;
    let gpu = &snap.gpu;
    let pwr = &snap.power;
    let mem = &snap.memory;
    let bat = &pwr.battery;

    println!("=== Utilitas, Daya & Memori Sistem ({}) ===", snap.time_str);
    let ghz_txt = match (cpu.avg_ghz, cpu.max_ghz) {
        (Some(avg), Some(mx)) => format!("Rata-rata {avg:.2} GHz (Maks {mx:.2} GHz)"),
        _ => String::new(),
    };
    println!(
        "Utility CPU : {:5.1}%   ({} · {} Core / {} Thread · {} aktif · {ghz_txt})",
        cpu.percent, cpu.model, cpu.physical_cores, cpu.threads, cpu.active_threads
    );
    let gpu_pwr = gpu
        .power_w
        .map(|w| format!("{w:.1} W ({}) · ", gpu.power_label))
        .unwrap_or_default();
    println!(
        "Utility GPU : {:5}%   ({} · {gpu_pwr}{} MHz)",
        gpu.busy_percent,
        gpu.name,
        gpu.freq_mhz.unwrap_or(0)
    );
    println!(
        "Daya Laptop : {:5.1} W  ({} · {})",
        pwr.display_watts, pwr.source_label, pwr.subtitle
    );
    if bat.present {
        println!(
            "Baterai     : {}% ({}) · Health {}% · {}/{} Wh (Desain {} Wh) · {} V · {} siklus",
            bat.capacity_percent.map(|v| v.to_string()).unwrap_or_else(|| "?".into()),
            bat.status,
            bat.health_percent.map(|v| format!("{v}")).unwrap_or_else(|| "?".into()),
            bat.energy_now_wh.map(|v| format!("{v}")).unwrap_or_else(|| "?".into()),
            bat.energy_full_wh.map(|v| format!("{v}")).unwrap_or_else(|| "?".into()),
            bat.energy_design_wh.map(|v| format!("{v}")).unwrap_or_else(|| "?".into()),
            bat.voltage_v.map(|v| format!("{v}")).unwrap_or_else(|| "?".into()),
            bat.cycle_count.map(|v| v.to_string()).unwrap_or_else(|| "?".into()),
        );
    }
    println!(
        "RAM Sistem  : {:5.2} / {:.2} GB ({:.1}% · Tersedia {:.2} GB)",
        mem.used_gb, mem.total_gb, mem.percent, mem.available_gb
    );
    println!(
        "VRAM GPU    : {:5.2} / {:.2} GB ({:.1}% · GTT Shared {:.2}/{:.2} GB)",
        gpu.vram_used_gb, gpu.vram_total_gb, gpu.vram_percent, gpu.gtt_used_gb, gpu.gtt_total_gb
    );
    println!(
        "Swap File   : {:5.2} / {:.2} GB ({:.1}% · {})",
        mem.swapfile_used_gb, mem.swapfile_total_gb, mem.swapfile_percent, mem.swapfile_name
    );
    println!(
        "ZRAM        : {:5.2} / {:.2} GB ({:.1}% · Fisik RAM {:.2} GB · Rasio {:.2}x)",
        mem.zram_used_gb, mem.zram_total_gb, mem.zram_percent, mem.zram_phys_ram_gb, mem.zram_ratio
    );

    println!("\n=== Suhu Hardware ===");
    for s in &snap.sensors {
        let badge = match s.status.as_str() {
            "normal" => "AMAN",
            "warm" => "HANGAT",
            "hot" => "PANAS",
            _ => "INFO",
        };
        println!("[{badge:6}] {:28} : {:5.1}°C  ({})", s.name, s.temp_c, s.subtitle);
    }

    if let Some(list) = procs {
        println!("\n=== Seluruh Proses Sistem ({} proses) ===", list.len());
        println!(
            "{:>7}  {:<12}  {:>10}  {:>6}  {:>10}  NAMA PROSES",
            "PID", "USER", "RAM (RSS)", "%RAM", "SWAP"
        );
        for p in list {
            let usr: String = p.user.chars().take(12).collect();
            println!(
                "{:7}  {:<12}  {:>10}  {:5.1}%  {:>10}  {}",
                p.pid,
                usr,
                format_mem_kb(p.rss_kb),
                p.ram_percent,
                format_mem_kb(p.swap_kb),
                p.name
            );
        }
    }
}

fn main() {
    let mut as_json = false;
    let mut show_procs = false;
    let mut watch = false;

    for arg in env::args().skip(1) {
        match arg.as_str() {
            "--json" => as_json = true,
            "--processes" => show_procs = true,
            "--watch" => watch = true,
            "-h" | "--help" => {
                print_usage();
                return;
            }
            other => {
                eprintln!("Argumen tidak dikenal: {other}");
                print_usage();
                std::process::exit(2);
            }
        }
    }

    let mut monitor = SystemMonitor::new();
    loop {
        let snap = monitor.read_all();
        let proc_list = if show_procs {
            Some(read_all_processes(snap.memory.total_kb))
        } else {
            None
        };

        if watch && !as_json {
            print!("\x1b[H\x1b[J");
            let _ = io::stdout().flush();
        }

        if as_json {
            println!("{}", snap.to_json(proc_list.as_deref()).to_json_string());
        } else {
            print_human(&snap, proc_list.as_deref());
        }

        if !watch {
            break;
        }
        thread::sleep(Duration::from_secs(1));
    }
}
