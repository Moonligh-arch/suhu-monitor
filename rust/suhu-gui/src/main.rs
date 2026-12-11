//! Native Rust desktop GUI (eframe/egui) for Pemantau Suhu (Rust).

mod theme;

use std::collections::{BTreeMap, VecDeque};
use std::env;
use std::f32::consts::{FRAC_PI_2, PI};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use eframe::egui::{
    self, Align, Color32, Frame, Layout, Margin, Painter, Pos2, Rect, RichText,
    Rounding, ScrollArea, Sense, Stroke, Ui, Vec2,
};
use suhu_core::procs::{read_all_processes, ProcessEntry};
use suhu_core::sensors::{Snapshot, SystemMonitor};
use suhu_core::util::format_mem_kb;

use theme::{load_saved_theme, presets, save_theme, Theme};

const HISTORY_LEN: usize = 60;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Page {
    Summary,
    Thermal,
    Memory,
    Themes,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum SortCol {
    Pid,
    Name,
    User,
    Ram,
    Pct,
    Swap,
}

struct SharedData {
    snapshot: Option<Snapshot>,
    processes: Vec<ProcessEntry>,
    history: BTreeMap<String, VecDeque<f64>>,
    min_max: BTreeMap<String, (f64, f64)>,
}

struct SuhuApp {
    shared: Arc<Mutex<SharedData>>,
    page: Page,
    theme: Theme,
    search: String,
    group_by_app: bool,
    sort_col: SortCol,
    sort_desc: bool,
}

impl SuhuApp {
    fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let theme = load_saved_theme();
        apply_visuals(&cc.egui_ctx, &theme);

        let mut monitor = SystemMonitor::new();
        let initial_snap = monitor.read_all();
        let initial_procs = read_all_processes(initial_snap.memory.total_kb);

        let mut init_data = SharedData {
            snapshot: None,
            processes: initial_procs,
            history: BTreeMap::new(),
            min_max: BTreeMap::new(),
        };
        record_history(&mut init_data, &initial_snap);
        init_data.snapshot = Some(initial_snap);

        let shared = Arc::new(Mutex::new(init_data));
        let shared_bg = Arc::clone(&shared);
        let ctx_bg = cc.egui_ctx.clone();

        thread::spawn(move || {
            loop {
                thread::sleep(Duration::from_secs(1));
                let snap = monitor.read_all();
                let procs = read_all_processes(snap.memory.total_kb);
                if let Ok(mut guard) = shared_bg.lock() {
                    record_history(&mut guard, &snap);
                    guard.snapshot = Some(snap);
                    guard.processes = procs;
                }
                ctx_bg.request_repaint();
            }
        });

        Self {
            shared,
            page: Page::Summary,
            theme,
            search: String::new(),
            group_by_app: false,
            sort_col: SortCol::Ram,
            sort_desc: true,
        }
    }

    fn card_frame(&self) -> Frame {
        Frame::none()
            .fill(self.theme.bg_card)
            .rounding(Rounding::same(12.0))
            .stroke(Stroke::new(1.0_f32, self.theme.border))
            .inner_margin(Margin::same(14.0))
    }

    fn draw_sidebar(&mut self, ctx: &egui::Context, snap: Option<&Snapshot>) {
        egui::SidePanel::left("sidebar")
            .resizable(false)
            .exact_width(210.0)
            .frame(
                Frame::none()
                    .fill(self.theme.bg_sidebar)
                    .stroke(Stroke::new(1.0_f32, self.theme.border))
                    .inner_margin(Margin::symmetric(12.0, 16.0)),
            )
            .show(ctx, |ui| {
                ui.label(
                    RichText::new("Pemantau Suhu")
                        .size(18.0)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.label(
                    RichText::new("Versi Rust Native (eframe)")
                        .size(11.5)
                        .color(self.theme.accent),
                );
                ui.add_space(16.0);

                let nav_items = [
                    (Page::Summary, "Ringkasan"),
                    (Page::Thermal, "Thermal & Grafik"),
                    (Page::Memory, "Memori & Proses"),
                    (Page::Themes, "Tema & Warna"),
                ];

                for (p, label) in nav_items {
                    let active = self.page == p;
                    let fill = if active {
                        self.theme.accent_soft
                    } else {
                        Color32::TRANSPARENT
                    };
                    let stroke = if active {
                        Stroke::new(1.0_f32, self.theme.accent)
                    } else {
                        Stroke::NONE
                    };
                    let txt_col = if active {
                        self.theme.text_primary
                    } else {
                        self.theme.text_secondary
                    };
                    let btn = egui::Button::new(RichText::new(label).size(13.5).color(txt_col))
                        .fill(fill)
                        .stroke(stroke)
                        .rounding(Rounding::same(8.0))
                        .min_size(Vec2::new(ui.available_width(), 36.0));
                    if ui.add(btn).clicked() {
                        self.page = p;
                    }
                    ui.add_space(4.0);
                }

                ui.with_layout(Layout::bottom_up(Align::LEFT), |ui| {
                    if let Some(s) = snap {
                        let status_col = self.theme.status_color(&s.overall_status);
                        let badge = match s.overall_status.as_str() {
                            "hot" => "PANAS",
                            "warm" => "HANGAT",
                            _ => "AMAN",
                        };
                        Frame::none()
                            .fill(self.theme.bg_card)
                            .rounding(Rounding::same(10.0))
                            .stroke(Stroke::new(1.0_f32, self.theme.border))
                            .inner_margin(Margin::same(10.0))
                            .show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                ui.horizontal(|ui| {
                                    ui.label(
                                        RichText::new(format!("Status: {badge}"))
                                            .size(12.0)
                                            .strong()
                                            .color(status_col),
                                    );
                                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                        ui.label(
                                            RichText::new(&s.time_str)
                                                .size(11.5)
                                                .color(self.theme.text_muted),
                                        );
                                    });
                                });
                                ui.label(
                                    RichText::new(format!(
                                        "Puncak {:.1}°C · {:.1} W",
                                        s.max_temp, s.power.display_watts
                                    ))
                                    .size(11.5)
                                    .color(self.theme.text_secondary),
                                );
                            });
                    }
                });
            });
    }

    fn draw_summary(&self, ui: &mut Ui, snap: &Snapshot) {
        ui.label(
            RichText::new("Ringkasan Sistem (Command Center)")
                .size(20.0)
                .strong()
                .color(self.theme.text_primary),
        );
        ui.add_space(10.0);

        // Hero CPU & GPU cards
        ui.columns(2, |cols| {
            self.card_frame().show(&mut cols[0], |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    draw_arc_gauge(
                        ui,
                        snap.cpu.percent as f32 / 100.0,
                        self.theme.sensor_color("cpu"),
                        self.theme.bg_elevated,
                        format!("{:.0}%", snap.cpu.percent),
                        self.theme.text_primary,
                        78.0,
                    );
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        ui.label(
                            RichText::new(format!("CPU · {}", snap.cpu.model))
                                .size(14.5)
                                .strong()
                                .color(self.theme.text_primary),
                        );
                        let temp_str = snap
                            .cpu_temp
                            .map(|t| format!("{t:.1}°C"))
                            .unwrap_or_else(|| "--°C".into());
                        let ghz_str = snap
                            .cpu
                            .avg_ghz
                            .map(|g| format!("{g:.2} GHz avg"))
                            .unwrap_or_else(|| "-- GHz".into());
                        let max_str = snap
                            .cpu
                            .max_ghz
                            .map(|g| format!("(Maks {g:.2})"))
                            .unwrap_or_default();
                        ui.label(
                            RichText::new(format!("{temp_str} · {ghz_str} {max_str}"))
                                .size(12.5)
                                .color(self.theme.text_secondary),
                        );
                        ui.label(
                            RichText::new(format!(
                                "{} Core / {} Thread ({} aktif)",
                                snap.cpu.physical_cores,
                                snap.cpu.threads,
                                snap.cpu.active_threads
                            ))
                            .size(12.0)
                            .color(self.theme.text_muted),
                        );
                    });
                });
            });

            self.card_frame().show(&mut cols[1], |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    draw_arc_gauge(
                        ui,
                        snap.gpu.busy_percent as f32 / 100.0,
                        self.theme.sensor_color("gpu"),
                        self.theme.bg_elevated,
                        format!("{}%", snap.gpu.busy_percent),
                        self.theme.text_primary,
                        78.0,
                    );
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        ui.label(
                            RichText::new(format!("GPU · {}", snap.gpu.name))
                                .size(14.5)
                                .strong()
                                .color(self.theme.text_primary),
                        );
                        let temp_str = snap
                            .gpu_temp
                            .map(|t| format!("{t:.1}°C"))
                            .unwrap_or_else(|| "--°C".into());
                        let pwr_str = snap
                            .gpu
                            .power_w
                            .map(|w| format!("{w:.1} W ({})", snap.gpu.power_label))
                            .unwrap_or_else(|| "-- W".into());
                        let freq_str = snap
                            .gpu
                            .freq_mhz
                            .map(|m| format!("{m} MHz"))
                            .unwrap_or_else(|| "-- MHz".into());
                        ui.label(
                            RichText::new(format!("{temp_str} · {pwr_str} · {freq_str}"))
                                .size(12.5)
                                .color(self.theme.text_secondary),
                        );
                        ui.label(
                            RichText::new(format!(
                                "VRAM {:.2}/{:.2} GB ({:.0}%) · GTT {:.2}/{:.2} GB",
                                snap.gpu.vram_used_gb,
                                snap.gpu.vram_total_gb,
                                snap.gpu.vram_percent,
                                snap.gpu.gtt_used_gb,
                                snap.gpu.gtt_total_gb
                            ))
                            .size(12.0)
                            .color(self.theme.text_muted),
                        );
                    });
                });
            });
        });

        ui.add_space(10.0);

        // Per-thread CPU grid
        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(
                RichText::new(format!("Beban & Frekuensi Per-Thread ({} Thread)", snap.cpu.threads))
                    .size(13.5)
                    .strong()
                    .color(self.theme.text_primary),
            );
            ui.add_space(8.0);
            let cols = 6usize.min(snap.cpu.per_core.len().max(1));
            for chunk in snap.cpu.per_core.chunks(cols) {
                ui.columns(cols, |uis| {
                    for (i, core) in chunk.iter().enumerate() {
                        Frame::none()
                            .fill(self.theme.bg_elevated)
                            .rounding(Rounding::same(8.0))
                            .inner_margin(Margin::symmetric(8.0, 6.0))
                            .show(&mut uis[i], |ui| {
                                ui.set_width(ui.available_width());
                                ui.horizontal(|ui| {
                                    ui.label(
                                        RichText::new(format!("T{}", core.id))
                                            .size(11.5)
                                            .strong()
                                            .color(self.theme.text_secondary),
                                    );
                                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                        let col = if core.percent >= 80.0 {
                                            self.theme.status_hot
                                        } else if core.percent >= 45.0 {
                                            self.theme.status_warm
                                        } else {
                                            self.theme.accent
                                        };
                                        ui.label(
                                            RichText::new(format!("{:.0}%", core.percent))
                                                .size(11.5)
                                                .strong()
                                                .color(col),
                                        );
                                    });
                                });
                                draw_bar(
                                    ui,
                                    (core.percent / 100.0) as f32,
                                    self.theme.accent,
                                    self.theme.bg_root,
                                    4.0,
                                );
                                let ghz = core
                                    .ghz
                                    .map(|g| format!("{g:.2} GHz"))
                                    .unwrap_or_else(|| "--".into());
                                ui.label(
                                    RichText::new(ghz)
                                        .size(10.5)
                                        .color(self.theme.text_muted),
                                );
                            });
                    }
                });
                ui.add_space(6.0);
            }
        });

        ui.add_space(10.0);

        // Power & Memory quick summary
        ui.columns(2, |cols| {
            self.card_frame().show(&mut cols[0], |ui| {
                ui.set_width(ui.available_width());
                ui.label(
                    RichText::new("Daya & Kesehatan Baterai")
                        .size(13.5)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(6.0);
                ui.label(
                    RichText::new(format!("{:.1} W — {}", snap.power.display_watts, snap.power.source_label))
                        .size(15.0)
                        .strong()
                        .color(self.theme.accent),
                );
                ui.label(
                    RichText::new(&snap.power.subtitle)
                        .size(12.0)
                        .color(self.theme.text_secondary),
                );
                let bat = &snap.power.battery;
                if bat.present {
                    ui.add_space(6.0);
                    let hp = bat.health_percent.map(|h| format!("{h:.1}%")).unwrap_or_else(|| "--".into());
                    let en = bat.energy_now_wh.map(|v| format!("{v:.1}")).unwrap_or_else(|| "--".into());
                    let ef = bat.energy_full_wh.map(|v| format!("{v:.1}")).unwrap_or_else(|| "--".into());
                    let ed = bat.energy_design_wh.map(|v| format!("{v:.1}")).unwrap_or_else(|| "--".into());
                    let vv = bat.voltage_v.map(|v| format!("{v:.2} V")).unwrap_or_else(|| "--".into());
                    let cyc = bat.cycle_count.map(|c| c.to_string()).unwrap_or_else(|| "--".into());
                    ui.label(
                        RichText::new(format!("Health: {hp} · {en} / {ef} Wh (Desain {ed} Wh)"))
                            .size(12.0)
                            .color(self.theme.text_primary),
                    );
                    ui.label(
                        RichText::new(format!("Status: {} · {vv} · {cyc} siklus", bat.status))
                            .size(11.5)
                            .color(self.theme.text_muted),
                    );
                }
            });

            self.card_frame().show(&mut cols[1], |ui| {
                ui.set_width(ui.available_width());
                ui.label(
                    RichText::new("Ringkasan Memori & Swap")
                        .size(13.5)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(6.0);
                let m = &snap.memory;
                draw_labeled_bar(
                    ui,
                    &format!("RAM ({:.2}/{:.2} GB · {:.1}%)", m.used_gb, m.total_gb, m.percent),
                    (m.percent / 100.0) as f32,
                    self.theme.accent,
                    &self.theme,
                );
                ui.add_space(5.0);
                draw_labeled_bar(
                    ui,
                    &format!(
                        "ZRAM ({:.2}/{:.2} GB · Fisik {:.2} GB · {:.2}x)",
                        m.zram_used_gb, m.zram_total_gb, m.zram_phys_ram_gb, m.zram_ratio
                    ),
                    (m.zram_percent / 100.0) as f32,
                    self.theme.status_normal,
                    &self.theme,
                );
                ui.add_space(5.0);
                draw_labeled_bar(
                    ui,
                    &format!("Swap File ({:.2}/{:.2} GB · {:.1}%)", m.swapfile_used_gb, m.swapfile_total_gb, m.swapfile_percent),
                    (m.swapfile_percent / 100.0) as f32,
                    self.theme.status_warm,
                    &self.theme,
                );
            });
        });
    }

    fn draw_thermal(
        &self,
        ui: &mut Ui,
        snap: &Snapshot,
        history: &BTreeMap<String, VecDeque<f64>>,
        min_max: &BTreeMap<String, (f64, f64)>,
    ) {
        ui.label(
            RichText::new("Thermal & Grafik Suhu (60 Detik)")
                .size(20.0)
                .strong()
                .color(self.theme.text_primary),
        );
        ui.add_space(10.0);

        // Sensor cards
        let cols = 3usize.min(snap.sensors.len().max(1));
        for chunk in snap.sensors.chunks(cols) {
            ui.columns(cols, |uis| {
                for (i, s) in chunk.iter().enumerate() {
                    self.card_frame().show(&mut uis[i], |ui| {
                        ui.set_width(ui.available_width());
                        let scol = self.theme.sensor_color(&s.id);
                        let st_col = self.theme.status_color(&s.status);
                        let badge = match s.status.as_str() {
                            "hot" => "PANAS",
                            "warm" => "HANGAT",
                            _ => "AMAN",
                        };
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new(&s.short_name)
                                    .size(14.0)
                                    .strong()
                                    .color(scol),
                            );
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                ui.label(
                                    RichText::new(badge)
                                        .size(11.0)
                                        .strong()
                                        .color(st_col),
                                );
                            });
                        });
                        ui.label(
                            RichText::new(format!("{:.1}°C", s.temp_c))
                                .size(26.0)
                                .strong()
                                .color(self.theme.text_primary),
                        );
                        if let Some((mn, mx)) = min_max.get(&s.id) {
                            ui.label(
                                RichText::new(format!("Min {mn:.1}°C · Maks {mx:.1}°C"))
                                    .size(11.5)
                                    .color(self.theme.text_secondary),
                            );
                        }
                        ui.label(
                            RichText::new(&s.subtitle)
                                .size(11.0)
                                .color(self.theme.text_muted),
                        );
                    });
                }
            });
            ui.add_space(8.0);
        }

        // 60s Chart
        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(
                    RichText::new("Riwayat Suhu 60 Detik")
                        .size(14.0)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(12.0);
                for s in &snap.sensors {
                    let col = self.theme.sensor_color(&s.id);
                    ui.label(
                        RichText::new(format!("● {} ({:.1}°C)", s.short_name, s.temp_c))
                            .size(11.5)
                            .color(col),
                    );
                    ui.add_space(6.0);
                }
            });
            ui.add_space(8.0);
            draw_temp_chart(ui, snap, history, &self.theme, 250.0);
        });
    }

    fn draw_memory_and_processes(&mut self, ui: &mut Ui, snap: &Snapshot, procs: &[ProcessEntry]) {
        ui.label(
            RichText::new("Memori & Proses Aktif")
                .size(20.0)
                .strong()
                .color(self.theme.text_primary),
        );
        ui.add_space(10.0);

        let m = &snap.memory;
        ui.columns(4, |cols| {
            self.card_frame().show(&mut cols[0], |ui| {
                ui.set_width(ui.available_width());
                ui.label(RichText::new("RAM Sistem").strong().color(self.theme.text_primary));
                ui.label(
                    RichText::new(format!("{:.2} / {:.2} GB", m.used_gb, m.total_gb))
                        .size(16.0)
                        .strong()
                        .color(self.theme.accent),
                );
                draw_bar(ui, (m.percent / 100.0) as f32, self.theme.accent, self.theme.bg_root, 6.0);
                ui.label(RichText::new(format!("{:.1}% · Sisa {:.2} GB", m.percent, m.available_gb)).size(11.0).color(self.theme.text_muted));
            });
            self.card_frame().show(&mut cols[1], |ui| {
                ui.set_width(ui.available_width());
                ui.label(RichText::new("VRAM + GTT").strong().color(self.theme.text_primary));
                ui.label(
                    RichText::new(format!("{:.2} / {:.2} GB", snap.gpu.vram_used_gb, snap.gpu.vram_total_gb))
                        .size(16.0)
                        .strong()
                        .color(self.theme.sensor_color("gpu")),
                );
                draw_bar(ui, (snap.gpu.vram_percent / 100.0) as f32, self.theme.sensor_color("gpu"), self.theme.bg_root, 6.0);
                ui.label(RichText::new(format!("GTT {:.2}/{:.2} GB ({:.0}%)", snap.gpu.gtt_used_gb, snap.gpu.gtt_total_gb, snap.gpu.gtt_percent)).size(11.0).color(self.theme.text_muted));
            });
            self.card_frame().show(&mut cols[2], |ui| {
                ui.set_width(ui.available_width());
                ui.label(RichText::new("ZRAM").strong().color(self.theme.text_primary));
                ui.label(
                    RichText::new(format!("{:.2} / {:.2} GB", m.zram_used_gb, m.zram_total_gb))
                        .size(16.0)
                        .strong()
                        .color(self.theme.status_normal),
                );
                draw_bar(ui, (m.zram_percent / 100.0) as f32, self.theme.status_normal, self.theme.bg_root, 6.0);
                ui.label(RichText::new(format!("Fisik {:.2} GB · Rasio {:.2}x", m.zram_phys_ram_gb, m.zram_ratio)).size(11.0).color(self.theme.text_muted));
            });
            self.card_frame().show(&mut cols[3], |ui| {
                ui.set_width(ui.available_width());
                ui.label(RichText::new("Swap File").strong().color(self.theme.text_primary));
                ui.label(
                    RichText::new(format!("{:.2} / {:.2} GB", m.swapfile_used_gb, m.swapfile_total_gb))
                        .size(16.0)
                        .strong()
                        .color(self.theme.status_warm),
                );
                draw_bar(ui, (m.swapfile_percent / 100.0) as f32, self.theme.status_warm, self.theme.bg_root, 6.0);
                ui.label(RichText::new(format!("{:.1}% · {}", m.swapfile_percent, m.swapfile_name)).size(11.0).color(self.theme.text_muted));
            });
        });

        ui.add_space(10.0);

        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new(format!("Daftar Proses (/proc: {} proses)", procs.len()))
                        .size(14.0)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(12.0);
                ui.add(
                    egui::TextEdit::singleline(&mut self.search)
                        .hint_text("Cari proses / PID / user...")
                        .desired_width(220.0),
                );
                ui.checkbox(&mut self.group_by_app, "Gabungkan per nama aplikasi");
            });
            ui.add_space(8.0);

            let mut rows = build_process_rows(procs, &self.search, self.group_by_app);
            sort_process_rows(&mut rows, self.sort_col, self.sort_desc);

            // Header row
            ui.horizontal(|ui| {
                self.sort_hdr(ui, "PID", SortCol::Pid, 64.0);
                self.sort_hdr(ui, if self.group_by_app { "Aplikasi (Jumlah)" } else { "Nama Proses" }, SortCol::Name, 220.0);
                self.sort_hdr(ui, "User", SortCol::User, 110.0);
                self.sort_hdr(ui, "RAM (RSS)", SortCol::Ram, 100.0);
                self.sort_hdr(ui, "%RAM", SortCol::Pct, 70.0);
                self.sort_hdr(ui, "Swap", SortCol::Swap, 95.0);
                ui.label(RichText::new("Cmdline").size(12.0).strong().color(self.theme.text_muted));
            });
            ui.separator();

            let row_h = 22.0;
            ScrollArea::vertical()
                .max_height((ui.available_height() - 10.0).max(200.0))
                .show_rows(ui, row_h, rows.len(), |ui, range| {
                    for idx in range {
                        let r = &rows[idx];
                        ui.horizontal(|ui| {
                            ui.add_sized([64.0, row_h], egui::Label::new(RichText::new(r.pid_label.as_str()).size(12.0).color(self.theme.text_muted)));
                            ui.add_sized([220.0, row_h], egui::Label::new(RichText::new(r.name.as_str()).size(12.0).color(self.theme.text_primary)).truncate());
                            ui.add_sized([110.0, row_h], egui::Label::new(RichText::new(r.user.as_str()).size(12.0).color(self.theme.text_secondary)).truncate());
                            ui.add_sized([100.0, row_h], egui::Label::new(RichText::new(format_mem_kb(r.rss_kb)).size(12.0).color(self.theme.accent)));
                            ui.add_sized([70.0, row_h], egui::Label::new(RichText::new(format!("{:.1}%", r.ram_percent)).size(12.0).color(self.theme.text_secondary)));
                            ui.add_sized([95.0, row_h], egui::Label::new(RichText::new(format_mem_kb(r.swap_kb)).size(12.0).color(self.theme.text_muted)));
                            ui.add(egui::Label::new(RichText::new(r.cmdline.as_str()).size(11.5).color(self.theme.text_muted)).truncate());
                        });
                    }
                });
        });
    }

    fn sort_hdr(&mut self, ui: &mut Ui, label: &str, col: SortCol, width: f32) {
        let arrow = if self.sort_col == col {
            if self.sort_desc { " ▼" } else { " ▲" }
        } else {
            ""
        };
        let txt_col = if self.sort_col == col {
            self.theme.accent
        } else {
            self.theme.text_secondary
        };
        let resp = ui.add_sized(
            [width, 22.0],
            egui::Button::new(RichText::new(format!("{label}{arrow}")).size(12.0).strong().color(txt_col))
                .fill(Color32::TRANSPARENT),
        );
        if resp.clicked() {
            if self.sort_col == col {
                self.sort_desc = !self.sort_desc;
            } else {
                self.sort_col = col;
                self.sort_desc = true;
            }
        }
    }

    fn draw_themes(&mut self, ui: &mut Ui, ctx: &egui::Context) {
        ui.label(
            RichText::new("Tema & Warna")
                .size(20.0)
                .strong()
                .color(self.theme.text_primary),
        );
        ui.add_space(10.0);

        let mut changed = false;

        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(
                RichText::new("Preset Tema Bawaan")
                    .size(14.0)
                    .strong()
                    .color(self.theme.text_primary),
            );
            ui.add_space(8.0);
            for preset in presets() {
                let active = self.theme.preset_id == preset.preset_id;
                let fill = if active { self.theme.accent_soft } else { self.theme.bg_elevated };
                let stroke = Stroke::new(1.0_f32, if active { self.theme.accent } else { self.theme.border });
                Frame::none()
                    .fill(fill)
                    .rounding(Rounding::same(10.0))
                    .stroke(stroke)
                    .inner_margin(Margin::same(10.0))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            ui.vertical(|ui| {
                                ui.label(RichText::new(&preset.name).strong().color(self.theme.text_primary));
                                ui.label(RichText::new(&preset.desc).size(11.5).color(self.theme.text_secondary));
                            });
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                if ui.button(if active { "Aktif" } else { "Pakai" }).clicked() {
                                    self.theme = preset;
                                    changed = true;
                                }
                            });
                        });
                    });
                ui.add_space(6.0);
            }
        });

        ui.add_space(10.0);

        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new("Kustomisasi Warna UI & Grafik")
                        .size(14.0)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if ui.button("Reset Default").clicked() {
                        self.theme = theme::by_id("steel_storm_blue");
                        changed = true;
                    }
                });
            });
            ui.add_space(8.0);
            ui.columns(2, |cols| {
                changed |= color_row(&mut cols[0], "Latar Utama", &mut self.theme.bg_root);
                changed |= color_row(&mut cols[0], "Latar Sidebar", &mut self.theme.bg_sidebar);
                changed |= color_row(&mut cols[0], "Kartu", &mut self.theme.bg_card);
                changed |= color_row(&mut cols[0], "Aksen Utama", &mut self.theme.accent);

                for (key, lbl) in [
                    ("cpu", "Grafik CPU"),
                    ("gpu", "Grafik GPU"),
                    ("nvme1", "Grafik SSD 1"),
                    ("wifi", "Grafik Wi-Fi"),
                ] {
                    if let Some(col) = self.theme.sensor_colors.get_mut(key) {
                        changed |= color_row(&mut cols[1], lbl, col);
                    }
                }
            });
        });

        if changed {
            apply_visuals(ctx, &self.theme);
            save_theme(&self.theme);
        }
    }
}

impl eframe::App for SuhuApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        let (snap_opt, procs, history, min_max) = {
            let guard = self.shared.lock().unwrap();
            let s = guard.snapshot.as_ref().map(clone_snap_light);
            (s, guard.processes.clone(), guard.history.clone(), guard.min_max.clone())
        };

        self.draw_sidebar(ctx, snap_opt.as_ref());

        egui::CentralPanel::default()
            .frame(
                Frame::none()
                    .fill(self.theme.bg_root)
                    .inner_margin(Margin::same(16.0)),
            )
            .show(ctx, |ui| {
                ScrollArea::vertical().show(ui, |ui| {
                    if let Some(snap) = snap_opt.as_ref() {
                        match self.page {
                            Page::Summary => self.draw_summary(ui, snap),
                            Page::Thermal => self.draw_thermal(ui, snap, &history, &min_max),
                            Page::Memory => self.draw_memory_and_processes(ui, snap, &procs),
                            Page::Themes => self.draw_themes(ui, ctx),
                        }
                    } else {
                        ui.label("Membaca sensor sistem...");
                    }
                });
            });
    }
}

fn clone_snap_light(s: &Snapshot) -> Snapshot {
    Snapshot {
        timestamp: s.timestamp,
        time_str: s.time_str.clone(),
        cpu_temp: s.cpu_temp,
        gpu_temp: s.gpu_temp,
        max_temp: s.max_temp,
        overall_status: s.overall_status.clone(),
        cpu: s.cpu.clone(),
        gpu: s.gpu.clone(),
        power: s.power.clone(),
        memory: s.memory.clone(),
        sensors: s.sensors.clone(),
    }
}

fn record_history(data: &mut SharedData, snap: &Snapshot) {
    for s in &snap.sensors {
        let q = data.history.entry(s.id.clone()).or_insert_with(VecDeque::new);
        q.push_back(s.temp_c);
        while q.len() > HISTORY_LEN {
            q.pop_front();
        }
        let mm = data.min_max.entry(s.id.clone()).or_insert((s.temp_c, s.temp_c));
        mm.0 = mm.0.min(s.temp_c);
        mm.1 = mm.1.max(s.temp_c);
    }
}

fn apply_visuals(ctx: &egui::Context, t: &Theme) {
    let mut v = egui::Visuals::dark();
    v.window_fill = t.bg_root;
    v.panel_fill = t.bg_root;
    v.widgets.noninteractive.bg_fill = t.bg_card;
    v.widgets.inactive.bg_fill = t.bg_elevated;
    v.widgets.hovered.bg_fill = t.accent_soft;
    v.widgets.active.bg_fill = t.accent;
    v.selection.bg_fill = t.accent_soft;
    v.override_text_color = Some(t.text_primary);
    ctx.set_visuals(v);
}

fn color_row(ui: &mut Ui, label: &str, color: &mut Color32) -> bool {
    let mut changed = false;
    ui.horizontal(|ui| {
        if ui.color_edit_button_srgba(color).changed() {
            changed = true;
        }
        ui.label(label);
    });
    changed
}

fn draw_bar(ui: &mut Ui, frac: f32, fg: Color32, bg: Color32, height: f32) {
    let w = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter();
    p.rect_filled(rect, height / 2.0, bg);
    let fill_w = (rect.width() * frac.clamp(0.0, 1.0)).max(0.0);
    if fill_w > 0.5 {
        let fill_rect = Rect::from_min_size(rect.min, Vec2::new(fill_w, rect.height()));
        p.rect_filled(fill_rect, height / 2.0, fg);
    }
}

fn draw_labeled_bar(ui: &mut Ui, label: &str, frac: f32, fg: Color32, t: &Theme) {
    ui.label(RichText::new(label).size(12.0).color(t.text_secondary));
    draw_bar(ui, frac, fg, t.bg_root, 6.0);
}

fn draw_arc_gauge(
    ui: &mut Ui,
    frac: f32,
    fg: Color32,
    track: Color32,
    center_text: String,
    text_col: Color32,
    size: f32,
) {
    let (rect, _) = ui.allocate_exact_size(Vec2::splat(size), Sense::hover());
    let p = ui.painter();
    let center = rect.center();
    let radius = size * 0.42;
    let stroke_w = 7.0_f32;

    let start = FRAC_PI_2 + 0.55;
    let sweep_max = 2.0 * PI - 1.10;
    paint_arc(p, center, radius, start, sweep_max, Stroke::new(stroke_w, track));
    let val_sweep = sweep_max * frac.clamp(0.0, 1.0);
    if val_sweep > 0.02 {
        paint_arc(p, center, radius, start, val_sweep, Stroke::new(stroke_w, fg));
    }
    p.text(
        center,
        egui::Align2::CENTER_CENTER,
        center_text,
        egui::FontId::proportional(16.0),
        text_col,
    );
}

fn paint_arc(p: &Painter, center: Pos2, radius: f32, start: f32, sweep: f32, stroke: Stroke) {
    let steps = 36;
    let pts: Vec<Pos2> = (0..=steps)
        .map(|i| {
            let a = start + sweep * (i as f32 / steps as f32);
            Pos2::new(center.x + radius * a.cos(), center.y + radius * a.sin())
        })
        .collect();
    p.add(egui::Shape::line(pts, stroke));
}

fn draw_temp_chart(
    ui: &mut Ui,
    snap: &Snapshot,
    history: &BTreeMap<String, VecDeque<f64>>,
    t: &Theme,
    height: f32,
) {
    let w = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter_at(rect);
    p.rect_filled(rect, 8.0, t.bg_root);

    let pad_l = 36.0;
    let pad_r = 12.0;
    let pad_t = 12.0;
    let pad_b = 18.0;
    let plot = Rect::from_min_max(
        Pos2::new(rect.left() + pad_l, rect.top() + pad_t),
        Pos2::new(rect.right() - pad_r, rect.bottom() - pad_b),
    );

    let min_t = 25.0f32;
    let max_t = 100.0f32;
    for deg in [30.0f32, 50.0, 70.0, 90.0] {
        let y = plot.bottom() - ((deg - min_t) / (max_t - min_t)) * plot.height();
        p.line_segment(
            [Pos2::new(plot.left(), y), Pos2::new(plot.right(), y)],
            Stroke::new(1.0_f32, t.border),
        );
        p.text(
            Pos2::new(rect.left() + 4.0, y),
            egui::Align2::LEFT_CENTER,
            format!("{deg:.0}°"),
            egui::FontId::proportional(10.5),
            t.text_muted,
        );
    }

    for s in &snap.sensors {
        let Some(vals) = history.get(&s.id) else { continue };
        if vals.len() < 2 {
            continue;
        }
        let col = t.sensor_color(&s.id);
        let pts: Vec<Pos2> = vals
            .iter()
            .enumerate()
            .map(|(i, &val)| {
                let x_frac = i as f32 / (HISTORY_LEN - 1) as f32;
                let offset_start = 1.0 - ((vals.len() - 1) as f32 / (HISTORY_LEN - 1) as f32);
                let x = plot.left() + (offset_start + x_frac) * plot.width();
                let y_frac = ((val as f32 - min_t) / (max_t - min_t)).clamp(0.0, 1.0);
                let y = plot.bottom() - y_frac * plot.height();
                Pos2::new(x, y)
            })
            .collect();
        p.add(egui::Shape::line(pts, Stroke::new(2.0_f32, col)));
    }
}

struct DisplayProc {
    pid_num: u32,
    pid_label: String,
    name: String,
    user: String,
    rss_kb: u64,
    ram_percent: f64,
    swap_kb: u64,
    cmdline: String,
}

fn build_process_rows(procs: &[ProcessEntry], search: &str, grouped: bool) -> Vec<DisplayProc> {
    let q = search.trim().to_ascii_lowercase();
    let matches = |p: &ProcessEntry| -> bool {
        if q.is_empty() {
            return true;
        }
        p.name.to_ascii_lowercase().contains(&q)
            || p.app_group.to_ascii_lowercase().contains(&q)
            || p.user.to_ascii_lowercase().contains(&q)
            || p.cmdline.to_ascii_lowercase().contains(&q)
            || p.pid.to_string().contains(&q)
    };

    if !grouped {
        return procs
            .iter()
            .filter(|p| matches(p))
            .map(|p| DisplayProc {
                pid_num: p.pid,
                pid_label: p.pid.to_string(),
                name: p.name.clone(),
                user: p.user.clone(),
                rss_kb: p.rss_kb,
                ram_percent: p.ram_percent,
                swap_kb: p.swap_kb,
                cmdline: p.cmdline.clone(),
            })
            .collect();
    }

    let mut groups: BTreeMap<String, (usize, u32, String, u64, f64, u64, String)> = BTreeMap::new();
    for p in procs.iter().filter(|p| matches(p)) {
        let e = groups
            .entry(p.app_group.clone())
            .or_insert((0, p.pid, p.user.clone(), 0, 0.0, 0, p.cmdline.clone()));
        e.0 += 1;
        e.1 = e.1.min(p.pid);
        e.3 += p.rss_kb;
        e.4 += p.ram_percent;
        e.5 += p.swap_kb;
    }

    groups
        .into_iter()
        .map(|(gname, (cnt, pid, user, rss, pct, swap, cmd))| DisplayProc {
            pid_num: pid,
            pid_label: format!("{cnt}x"),
            name: format!("{gname} ({cnt})"),
            user,
            rss_kb: rss,
            ram_percent: pct,
            swap_kb: swap,
            cmdline: cmd,
        })
        .collect()
}

fn sort_process_rows(rows: &mut [DisplayProc], col: SortCol, desc: bool) {
    rows.sort_by(|a, b| {
        let ord = match col {
            SortCol::Pid => a.pid_num.cmp(&b.pid_num),
            SortCol::Name => a.name.to_ascii_lowercase().cmp(&b.name.to_ascii_lowercase()),
            SortCol::User => a.user.cmp(&b.user),
            SortCol::Ram => a.rss_kb.cmp(&b.rss_kb),
            SortCol::Pct => a.ram_percent.total_cmp(&b.ram_percent),
            SortCol::Swap => a.swap_kb.cmp(&b.swap_kb),
        };
        if desc { ord.reverse() } else { ord }
    });
}

fn main() -> eframe::Result<()> {
    if env::args().any(|a| a == "--smoke-test") {
        let mut mon = SystemMonitor::new();
        let snap = mon.read_all();
        let procs = read_all_processes(snap.memory.total_kb);
        let theme = load_saved_theme();
        println!(
            "SMOKE_OK sensors={} procs={} theme={}",
            snap.sensors.len(),
            procs.len(),
            theme.preset_id
        );
        return Ok(());
    }

    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1120.0, 740.0])
            .with_min_inner_size([860.0, 560.0])
            .with_app_id("suhu-monitor-rust"),
        ..Default::default()
    };

    eframe::run_native(
        "Pemantau Suhu (Rust)",
        opts,
        Box::new(|cc| Ok(Box::new(SuhuApp::new(cc)))),
    )
}
