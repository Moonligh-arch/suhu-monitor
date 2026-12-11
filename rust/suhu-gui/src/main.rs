//! Native Rust desktop GUI (eframe/egui) for Pemantau Suhu (Rust).

mod theme;
mod tray;

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::env;
use std::fs;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use eframe::egui::{
    self, Align, Color32, FontData, FontDefinitions, FontFamily, FontId, Frame, IconData,
    Layout, Margin, Mesh, Painter, Pos2, Rect, RichText, Rounding, ScrollArea, Sense, Stroke, Ui,
    Vec2,
};
use ksni::blocking::Handle;
use suhu_core::procs::{read_all_processes, ProcessEntry};
use suhu_core::sensors::{Snapshot, SystemMonitor};
use suhu_core::util::format_mem_kb;

use theme::{load_saved_theme, presets, save_theme, Theme};
use tray::{
    render_temp_icon_rgba, rgba_to_argb, send_hot_notification, spawn_tray,
    start_single_instance_listener, try_activate_existing_instance, SuhuTray, TrayBridge,
    TrayCommand, ICON_SIZE,
};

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
    cpu_hist: VecDeque<f64>,
    gpu_hist: VecDeque<f64>,
    theme: Theme,
}

struct SuhuApp {
    shared: Arc<Mutex<SharedData>>,
    bridge: Arc<Mutex<TrayBridge>>,
    tray_slot: Arc<Mutex<Option<Handle<SuhuTray>>>>,
    page: Page,
    theme: Theme,
    search: String,
    group_by_app: bool,
    sort_col: SortCol,
    sort_desc: bool,
    hidden_sensors: BTreeSet<String>,
    tray_enabled: bool,
    paused: bool,
    force_quit: bool,
    has_x11: bool,
}

impl SuhuApp {
    fn new(
        cc: &eframe::CreationContext<'_>,
        start_minimized: bool,
        has_x11: bool,
    ) -> Self {
        setup_fonts(&cc.egui_ctx);
        let theme = load_saved_theme();
        apply_visuals(&cc.egui_ctx, &theme);

        let mut monitor = SystemMonitor::new();
        let initial_snap = monitor.read_all();
        let initial_procs = read_all_processes(initial_snap.memory.total_kb);

        let bridge = Arc::new(Mutex::new(TrayBridge::new(start_minimized)));
        if let Ok(mut b) = bridge.lock() {
            b.ctx = Some(cc.egui_ctx.clone());
        }

        let init_status_col = theme.status_color(&initial_snap.overall_status);
        let init_rgba = render_temp_icon_rgba(initial_snap.cpu_temp, init_status_col);
        let tray_slot = Arc::new(Mutex::new(spawn_tray(
            Arc::clone(&bridge),
            &init_rgba,
            !start_minimized,
        )));
        start_single_instance_listener(Arc::clone(&bridge));

        let mut init_data = SharedData {
            snapshot: None,
            processes: initial_procs,
            history: BTreeMap::new(),
            min_max: BTreeMap::new(),
            cpu_hist: VecDeque::with_capacity(HISTORY_LEN),
            gpu_hist: VecDeque::with_capacity(HISTORY_LEN),
            theme: theme.clone(),
        };
        record_history(&mut init_data, &initial_snap);
        if let Ok(slot) = tray_slot.lock() {
            sync_tray_from_snap(
                slot.as_ref(),
                &initial_snap,
                &theme,
                true,
                false,
                !start_minimized,
            );
        }
        init_data.snapshot = Some(initial_snap);

        let shared = Arc::new(Mutex::new(init_data));
        let shared_bg = Arc::clone(&shared);
        let bridge_bg = Arc::clone(&bridge);
        let tray_bg = Arc::clone(&tray_slot);
        let ctx_bg = cc.egui_ctx.clone();

        thread::spawn(move || {
            let mut alert_sent = false;
            let mut last_badge_key: Option<(i32, String)> = None;

            loop {
                thread::sleep(Duration::from_secs(1));

                let (paused, reset_req, tray_enabled, win_vis) = if let Ok(mut b) = bridge_bg.lock() {
                    let r = b.reset_requested;
                    b.reset_requested = false;
                    (b.paused, r, b.tray_enabled, b.window_visible)
                } else {
                    (false, false, true, true)
                };

                if reset_req {
                    if let Ok(mut guard) = shared_bg.lock() {
                        guard.history.clear();
                        guard.min_max.clear();
                        guard.cpu_hist.clear();
                        guard.gpu_hist.clear();
                    }
                }

                if paused && !reset_req {
                    continue;
                }

                let snap = monitor.read_all();
                let procs = read_all_processes(snap.memory.total_kb);
                let theme_now = {
                    let mut guard = shared_bg.lock().unwrap();
                    record_history(&mut guard, &snap);
                    let th = guard.theme.clone();
                    if tray_enabled {
                        if let Ok(slot) = tray_bg.lock() {
                            sync_tray_from_snap(
                                slot.as_ref(),
                                &snap,
                                &th,
                                tray_enabled,
                                paused,
                                win_vis,
                            );
                        }
                    }
                    if snap.overall_status == "hot" {
                        if !alert_sent {
                            alert_sent = true;
                            send_hot_notification(snap.max_temp);
                        }
                    } else {
                        alert_sent = false;
                    }
                    guard.snapshot = Some(clone_snap_light(&snap));
                    guard.processes = procs;
                    th
                };

                let cur_deg = snap.cpu_temp.unwrap_or(0.0).round() as i32;
                let badge_key = (cur_deg, snap.overall_status.clone());
                if last_badge_key.as_ref() != Some(&badge_key) {
                    last_badge_key = Some(badge_key);
                    let rgba = render_temp_icon_rgba(
                        snap.cpu_temp,
                        theme_now.status_color(&snap.overall_status),
                    );
                    ctx_bg.send_viewport_cmd(egui::ViewportCommand::Icon(Some(Arc::new(IconData {
                        rgba,
                        width: ICON_SIZE as u32,
                        height: ICON_SIZE as u32,
                    }))));
                }

                if win_vis {
                    ctx_bg.request_repaint();
                }
            }
        });

        Self {
            shared,
            bridge,
            tray_slot,
            page: Page::Summary,
            theme,
            search: String::new(),
            group_by_app: false,
            sort_col: SortCol::Ram,
            sort_desc: true,
            hidden_sensors: BTreeSet::new(),
            tray_enabled: true,
            paused: false,
            force_quit: false,
            has_x11,
        }
    }

    fn card_frame(&self) -> Frame {
        let subtle_border = Color32::from_rgba_unmultiplied(
            self.theme.border.r(),
            self.theme.border.g(),
            self.theme.border.b(),
            70,
        );
        Frame::none()
            .fill(self.theme.bg_card)
            .rounding(Rounding::same(8.0))
            .stroke(Stroke::new(1.0_f32, subtle_border))
            .inner_margin(Margin::same(14.0))
    }

    fn draw_sidebar(&mut self, ctx: &egui::Context, snap: Option<&Snapshot>) {
        egui::SidePanel::left("sidebar")
            .resizable(false)
            .exact_width(214.0)
            .frame(
                Frame::none()
                    .fill(self.theme.bg_sidebar)
                    .stroke(Stroke::new(1.0_f32, self.theme.border))
                    .inner_margin(Margin::symmetric(13.0, 16.0)),
            )
            .show(ctx, |ui| {
                ui.label(
                    RichText::new("Pemantau Suhu")
                        .size(17.5)
                        .strong()
                        .color(self.theme.text_primary),
                );
                let sub = snap
                    .map(|s| s.cpu.model.as_str())
                    .unwrap_or("Hardware Telemetry");
                ui.add(
                    egui::Label::new(
                        RichText::new(sub)
                            .size(11.0)
                            .color(self.theme.text_muted),
                    )
                    .truncate(),
                );
                ui.add_space(16.0);

                let (cpu_badge, therm_badge, therm_col, mem_badge) = if let Some(s) = snap {
                    let tc = self.theme.status_color(&s.overall_status);
                    (
                        Some(format!("{:.0}%", s.cpu.percent)),
                        Some(format!("{:.0}°", s.max_temp.round())),
                        tc,
                        Some(format!("{:.0}%", s.memory.percent)),
                    )
                } else {
                    (None, None, self.theme.text_muted, None)
                };

                let nav_items: [(Page, &str, Option<String>, Color32); 4] = [
                    (Page::Summary, "Ringkasan", cpu_badge, self.theme.text_muted),
                    (Page::Thermal, "Thermal & Grafik", therm_badge, therm_col),
                    (Page::Memory, "Memori & Proses", mem_badge, self.theme.text_muted),
                    (Page::Themes, "Tema & Warna", None, self.theme.text_muted),
                ];

                for (p, label, badge_txt, badge_col) in nav_items {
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
                    let (rect, resp) =
                        ui.allocate_exact_size(Vec2::new(ui.available_width(), 34.0), Sense::click());
                    let bg = if resp.hovered() && !active {
                        self.theme.bg_card
                    } else {
                        fill
                    };
                    let painter = ui.painter();
                    painter.rect_filled(rect, 7.0, bg);
                    if stroke != Stroke::NONE {
                        painter.rect_stroke(rect, 7.0, stroke);
                    }
                    painter.text(
                        Pos2::new(rect.left() + 10.0, rect.center().y),
                        egui::Align2::LEFT_CENTER,
                        label,
                        FontId::proportional(13.0),
                        txt_col,
                    );
                    if let Some(bt) = badge_txt {
                        painter.text(
                            Pos2::new(rect.right() - 10.0, rect.center().y),
                            egui::Align2::RIGHT_CENTER,
                            bt,
                            FontId::monospace(11.5),
                            badge_col,
                        );
                    }
                    if resp.clicked() {
                        self.page = p;
                    }
                    ui.add_space(4.0);
                }

                if let Some(s) = snap {
                    ui.add_space(10.0);
                    ui.separator();
                    ui.add_space(8.0);
                    sidebar_kv(
                        ui,
                        "Daya Paket",
                        &format!("{:.1} W", s.power.display_watts),
                        &self.theme,
                    );
                    if s.power.battery.present {
                        let bp = s
                            .power
                            .battery
                            .capacity_percent
                            .map(|c| format!("{c:.0}% · {}", s.power.battery.status))
                            .unwrap_or_else(|| s.power.battery.status.clone());
                        sidebar_kv(ui, "Baterai", &bp, &self.theme);
                    }
                    sidebar_kv(
                        ui,
                        "GPU Clock",
                        &s.gpu
                            .freq_mhz
                            .map(|m| format!("{m} MHz"))
                            .unwrap_or_else(|| "--".into()),
                        &self.theme,
                    );
                }

                let footer_h = if self.tray_enabled { 164.0 } else { 128.0 };
                let spare = (ui.available_height() - footer_h).max(12.0);
                ui.add_space(spare);

                ui.separator();
                ui.add_space(6.0);
                if draw_toggle_switch(
                    ui,
                    &mut self.tray_enabled,
                    "Latar Belakang (Tray)",
                    &self.theme,
                ) {
                    self.apply_tray_enabled(snap);
                }

                if self.tray_enabled {
                    ui.add_space(6.0);
                    let hide_btn = egui::Button::new(
                        RichText::new("Sembunyikan ke Tray")
                            .size(12.0)
                            .color(self.theme.accent),
                    )
                    .fill(self.theme.bg_card)
                    .stroke(Stroke::new(1.0_f32, self.theme.border))
                    .rounding(Rounding::same(7.0));
                    if ui.add_sized([ui.available_width(), 29.0], hide_btn).clicked() {
                        if let Ok(mut b) = self.bridge.lock() {
                            self.set_window_visible(ctx, &mut b, false);
                        }
                    }
                }

                ui.add_space(6.0);
                ui.columns(2, |cols| {
                    let pause_lbl = if self.paused { "Lanjut" } else { "Jeda" };
                    if cols[0]
                        .add_sized(
                            [cols[0].available_width(), 29.0],
                            egui::Button::new(pause_lbl).rounding(Rounding::same(7.0)),
                        )
                        .clicked()
                    {
                        self.paused = !self.paused;
                        if let Ok(mut b) = self.bridge.lock() {
                            b.paused = self.paused;
                        }
                        if let Ok(slot) = self.tray_slot.lock() {
                            if let Some(h) = slot.as_ref() {
                                let p = self.paused;
                                h.update(|t| t.paused = p);
                            }
                        }
                    }
                    if cols[1]
                        .add_sized(
                            [cols[1].available_width(), 29.0],
                            egui::Button::new("Reset").rounding(Rounding::same(7.0)),
                        )
                        .clicked()
                    {
                        if let Ok(mut guard) = self.shared.lock() {
                            guard.history.clear();
                            guard.min_max.clear();
                            guard.cpu_hist.clear();
                            guard.gpu_hist.clear();
                        }
                        if let Ok(mut b) = self.bridge.lock() {
                            b.reset_requested = true;
                        }
                    }
                });

                if let Some(s) = snap {
                    ui.add_space(8.0);
                    let status_col = self.theme.status_color(&s.overall_status);
                    let badge = match s.overall_status.as_str() {
                        "hot" => "PANAS",
                        "warm" => "HANGAT",
                        _ => "AMAN",
                    };
                    Frame::none()
                        .fill(self.theme.bg_card)
                        .rounding(Rounding::same(8.0))
                        .stroke(Stroke::new(1.0_f32, self.theme.border))
                        .inner_margin(Margin::same(10.0))
                        .show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            ui.horizontal(|ui| {
                                ui.label(
                                    RichText::new(badge)
                                        .size(11.5)
                                        .strong()
                                        .color(status_col),
                                );
                                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                    ui.label(
                                        RichText::new(&s.time_str)
                                            .font(FontId::monospace(11.0))
                                            .color(self.theme.text_muted),
                                    );
                                });
                            });
                            ui.add_space(2.0);
                            ui.label(
                                RichText::new(format!(
                                    "{:.1}°C puncak · {:.1} W",
                                    s.max_temp, s.power.display_watts
                                ))
                                .font(FontId::monospace(11.5))
                                .color(self.theme.text_secondary),
                            );
                        });
                }
            });
    }

    fn draw_summary(
        &mut self,
        ui: &mut Ui,
        snap: &Snapshot,
        procs: &[ProcessEntry],
        history: &BTreeMap<String, VecDeque<f64>>,
        cpu_hist: &VecDeque<f64>,
        gpu_hist: &VecDeque<f64>,
    ) {
        ui.horizontal(|ui| {
            ui.label(
                RichText::new("Ringkasan")
                    .size(20.0)
                    .strong()
                    .color(self.theme.text_primary),
            );
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                let st_col = self.theme.status_color(&snap.overall_status);
                let st_lbl = match snap.overall_status.as_str() {
                    "hot" => "PANAS",
                    "warm" => "HANGAT",
                    _ => "AMAN",
                };
                ui.label(
                    RichText::new(st_lbl)
                        .size(11.5)
                        .strong()
                        .color(st_col),
                );
                ui.add_space(6.0);
                ui.label(
                    RichText::new(format!(
                        "{}  ·  Puncak {:.1}°C  ·  {:.1} W",
                        snap.time_str, snap.max_temp, snap.power.display_watts
                    ))
                    .font(FontId::monospace(11.5))
                    .color(self.theme.text_muted),
                );
            });
        });
        ui.add_space(10.0);

        // ZONA 1: Thermal Hero Strip + Live 60s Temperature Area Chart (Overview First!)
        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new("Suhu Perangkat")
                        .size(13.5)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    let link = egui::Button::new(
                        RichText::new("Detail Sensor ->")
                            .size(11.5)
                            .color(self.theme.accent),
                    )
                    .frame(false);
                    if ui.add(link).clicked() {
                        self.page = Page::Thermal;
                    }
                });
            });
            ui.add_space(8.0);

            ui.columns(2, |cols| {
                // Left: Clean primary temperature readouts (large tabular numbers, semantic dots)
                cols[0].vertical(|ui| {
                    ui.set_min_height(132.0);
                    if snap.sensors.is_empty() {
                        ui.label(
                            RichText::new("Tidak ada sensor thermal")
                                .size(12.0)
                                .color(self.theme.text_muted),
                        );
                    } else {
                        let per_row = 3usize.min(snap.sensors.len().max(1));
                        for chunk in snap.sensors.chunks(per_row) {
                            ui.columns(per_row, |sc| {
                                for (i, s) in chunk.iter().enumerate() {
                                    let st_col = self.theme.status_color(&s.status);
                                    let line_col = self.theme.sensor_color(&s.id);
                                    Frame::none()
                                        .fill(self.theme.bg_elevated)
                                        .rounding(Rounding::same(6.0))
                                        .inner_margin(Margin::symmetric(10.0, 8.0))
                                        .show(&mut sc[i], |ui| {
                                            ui.set_width(ui.available_width());
                                            ui.horizontal(|ui| {
                                                let (dot_r, _) = ui.allocate_exact_size(
                                                    Vec2::splat(7.0),
                                                    Sense::hover(),
                                                );
                                                ui.painter().circle_filled(
                                                    dot_r.center(),
                                                    3.5,
                                                    line_col,
                                                );
                                                ui.label(
                                                    RichText::new(&s.short_name)
                                                        .size(11.5)
                                                        .color(self.theme.text_secondary),
                                                );
                                            });
                                            ui.add_space(2.0);
                                            ui.horizontal(|ui| {
                                                ui.label(
                                                    RichText::new(format!("{:.1}°", s.temp_c))
                                                        .font(FontId::monospace(21.0))
                                                        .strong()
                                                        .color(if s.status == "normal" {
                                                            self.theme.text_primary
                                                        } else {
                                                            st_col
                                                        }),
                                                );
                                            });
                                        });
                                }
                            });
                            ui.add_space(6.0);
                        }
                    }
                });

                // Right: Live 60s filled temperature area chart right on the overview
                cols[1].vertical(|ui| {
                    draw_temp_chart(
                        ui,
                        snap,
                        history,
                        &self.hidden_sensors,
                        &self.theme,
                        136.0,
                    );
                });
            });
        });

        ui.add_space(10.0);

        // ZONA 2: Compute & Graphics Split (Large hero number + 12 Equalizer Bars + Filled Area Chart)
        ui.columns(2, |cols| {
            self.card_frame().show(&mut cols[0], |ui| {
                ui.set_width(ui.available_width());
                ui.set_min_height(152.0);
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new("Prosesor")
                            .size(13.5)
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.add_space(6.0);
                    ui.add(
                        egui::Label::new(
                            RichText::new(&snap.cpu.model)
                                .size(11.5)
                                .color(self.theme.text_muted),
                        )
                        .truncate(),
                    );
                });
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(format!("{:.0}%", snap.cpu.percent))
                            .font(FontId::monospace(28.0))
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        let avg_g = snap
                            .cpu
                            .avg_ghz
                            .map(|g| format!("{g:.2} GHz"))
                            .unwrap_or_else(|| "--".into());
                        let max_g = snap
                            .cpu
                            .max_ghz
                            .map(|g| format!("{g:.2} GHz"))
                            .unwrap_or_else(|| "--".into());
                        ui.label(
                            RichText::new(format!("Avg {avg_g} · Puncak {max_g}"))
                                .font(FontId::monospace(11.5))
                                .color(self.theme.text_secondary),
                        );
                        ui.label(
                            RichText::new(format!(
                                "{} Core / {} Thread ({} aktif)",
                                snap.cpu.physical_cores,
                                snap.cpu.threads,
                                snap.cpu.active_threads
                            ))
                            .size(11.0)
                            .color(self.theme.text_muted),
                        );
                    });
                });
                ui.add_space(6.0);
                draw_thread_equalizer(ui, &snap.cpu.per_core, &self.theme, 52.0);
                ui.add_space(4.0);
                draw_sparkline(
                    ui,
                    cpu_hist,
                    100.0,
                    self.theme.sensor_color("cpu"),
                    self.theme.bg_elevated,
                    26.0,
                );
            });

            self.card_frame().show(&mut cols[1], |ui| {
                ui.set_width(ui.available_width());
                ui.set_min_height(152.0);
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new("Grafis")
                            .size(13.5)
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.add_space(6.0);
                    ui.add(
                        egui::Label::new(
                            RichText::new(&snap.gpu.name)
                                .size(11.5)
                                .color(self.theme.text_muted),
                        )
                        .truncate(),
                    );
                });
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(format!("{}%", snap.gpu.busy_percent))
                            .font(FontId::monospace(28.0))
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        let f = snap
                            .gpu
                            .freq_mhz
                            .map(|m| format!("{m} MHz"))
                            .unwrap_or_else(|| "--".into());
                        let w = snap
                            .gpu
                            .power_w
                            .map(|pw| format!("{pw:.1} W"))
                            .unwrap_or_else(|| "--".into());
                        ui.label(
                            RichText::new(format!("Clock {f} · Daya {w}"))
                                .font(FontId::monospace(11.5))
                                .color(self.theme.text_secondary),
                        );
                        ui.label(
                            RichText::new(format!(
                                "VRAM {:.2}/{:.1} GB · GTT {:.2}/{:.1} GB",
                                snap.gpu.vram_used_gb,
                                snap.gpu.vram_total_gb,
                                snap.gpu.gtt_used_gb,
                                snap.gpu.gtt_total_gb
                            ))
                            .font(FontId::monospace(11.0))
                            .color(self.theme.text_muted),
                        );
                    });
                });
                ui.add_space(8.0);
                draw_labeled_bar(
                    ui,
                    &format!(
                        "VRAM Terpakai ({:.2}/{:.2} GB · {:.0}%)",
                        snap.gpu.vram_used_gb, snap.gpu.vram_total_gb, snap.gpu.vram_percent
                    ),
                    (snap.gpu.vram_percent / 100.0) as f32,
                    self.theme.sensor_color("gpu"),
                    &self.theme,
                );
                ui.add_space(8.0);
                draw_sparkline(
                    ui,
                    gpu_hist,
                    100.0,
                    self.theme.sensor_color("gpu"),
                    self.theme.bg_elevated,
                    44.0,
                );
            });
        });

        ui.add_space(10.0);

        // ZONA 3: Balanced Equal-Height Bottom Row (Daya & Baterai | Memori & Swap | Top Proses)
        let top_procs = build_process_rows(procs, "", true);
        let mut sorted_procs = top_procs;
        sort_process_rows(&mut sorted_procs, SortCol::Ram, true);

        ui.columns(3, |cols| {
            self.card_frame().show(&mut cols[0], |ui| {
                ui.set_width(ui.available_width());
                ui.set_min_height(142.0);
                ui.label(
                    RichText::new("Daya & Baterai")
                        .size(13.5)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(8.0);
                kv_row(
                    ui,
                    &snap.power.source_label,
                    &format!("{:.1} W", snap.power.display_watts),
                    self.theme.text_primary,
                    &self.theme,
                );
                let bat = &snap.power.battery;
                if bat.present {
                    let cap = bat
                        .capacity_percent
                        .map(|c| format!("{c:.0}% · {}", bat.status))
                        .unwrap_or_else(|| bat.status.clone());
                    kv_row(ui, "Status Baterai", &cap, self.theme.text_primary, &self.theme);
                    let hp = bat
                        .health_percent
                        .map(|h| format!("{h:.1}%"))
                        .unwrap_or_else(|| "--".into());
                    let en = bat
                        .energy_now_wh
                        .map(|v| format!("{v:.1}"))
                        .unwrap_or_else(|| "--".into());
                    let ef = bat
                        .energy_full_wh
                        .map(|v| format!("{v:.1}"))
                        .unwrap_or_else(|| "--".into());
                    kv_row(
                        ui,
                        "Kapasitas / Health",
                        &format!("{en}/{ef} Wh ({hp})"),
                        self.theme.text_secondary,
                        &self.theme,
                    );
                    let vv = bat
                        .voltage_v
                        .map(|v| format!("{v:.2} V"))
                        .unwrap_or_else(|| "--".into());
                    let cyc = bat
                        .cycle_count
                        .map(|c| c.to_string())
                        .unwrap_or_else(|| "--".into());
                    kv_row(
                        ui,
                        "Tegangan / Siklus",
                        &format!("{vv} · {cyc}x"),
                        self.theme.text_muted,
                        &self.theme,
                    );
                } else {
                    kv_row(ui, "Sumber", &snap.power.subtitle, self.theme.text_secondary, &self.theme);
                }
            });

            self.card_frame().show(&mut cols[1], |ui| {
                ui.set_width(ui.available_width());
                ui.set_min_height(142.0);
                let m = &snap.memory;
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new("Memori & Swap")
                            .size(13.5)
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.label(
                            RichText::new(format!("{:.1}%", m.percent))
                                .font(FontId::monospace(12.0))
                                .strong()
                                .color(self.theme.text_primary),
                        );
                    });
                });
                ui.add_space(6.0);
                // Stacked composition bar: Physical RAM + ZRAM phys share
                let ram_frac = (m.percent / 100.0).clamp(0.0, 1.0) as f32;
                let zram_phys_frac = if m.total_gb > 0.0 {
                    (m.zram_phys_ram_gb / m.total_gb).clamp(0.0, 1.0) as f32
                } else {
                    0.0
                };
                let app_gb = (m.used_gb - m.zram_phys_ram_gb).max(0.0);
                let bar_resp = draw_stacked_bar(
                    ui,
                    (ram_frac - zram_phys_frac).max(0.0),
                    zram_phys_frac,
                    self.theme.accent,
                    self.theme.status_normal,
                    self.theme.bg_elevated,
                    7.0,
                );
                bar_resp.on_hover_text(format!(
                    "Aplikasi/OS: {:.2} GB · ZRAM di RAM: {:.2} GB · Sisa: {:.2} GB",
                    app_gb, m.zram_phys_ram_gb, m.available_gb
                ));
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    legend_dot(ui, self.theme.accent, "Aplikasi", &self.theme);
                    ui.add_space(8.0);
                    legend_dot(ui, self.theme.status_normal, "ZRAM", &self.theme);
                    ui.add_space(8.0);
                    legend_dot(ui, self.theme.text_muted, "Sisa", &self.theme);
                });
                ui.add_space(6.0);
                kv_dot_row(
                    ui,
                    Some(self.theme.accent),
                    "RAM Fisik",
                    &format!("{:.2} / {:.2} GB", m.used_gb, m.total_gb),
                    self.theme.text_primary,
                    &self.theme,
                );
                kv_dot_row(
                    ui,
                    Some(self.theme.status_normal),
                    "ZRAM",
                    &format!("{:.2} / {:.2} GB ({:.1}x)", m.zram_used_gb, m.zram_total_gb, m.zram_ratio),
                    self.theme.text_secondary,
                    &self.theme,
                );
                kv_row(
                    ui,
                    "Swap File",
                    &format!("{:.2} / {:.2} GB ({:.1}%)", m.swapfile_used_gb, m.swapfile_total_gb, m.swapfile_percent),
                    self.theme.text_muted,
                    &self.theme,
                );
            });

            self.card_frame().show(&mut cols[2], |ui| {
                ui.set_width(ui.available_width());
                ui.set_min_height(142.0);
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new("Proses Terberat")
                            .size(13.5)
                            .strong()
                            .color(self.theme.text_primary),
                    );
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let link = egui::Button::new(
                            RichText::new("Semua ->")
                                .size(11.5)
                                .color(self.theme.accent),
                        )
                        .frame(false);
                        if ui.add(link).clicked() {
                            self.page = Page::Memory;
                        }
                    });
                });
                ui.add_space(6.0);
                for p in sorted_procs.iter().take(4) {
                    kv_row(
                        ui,
                        &p.name,
                        &format_mem_kb(p.rss_kb),
                        self.theme.text_primary,
                        &self.theme,
                    );
                }
            });
        });
    }

    fn draw_thermal(
        &mut self,
        ui: &mut Ui,
        snap: &Snapshot,
        history: &BTreeMap<String, VecDeque<f64>>,
        min_max: &BTreeMap<String, (f64, f64)>,
    ) {
        ui.label(
            RichText::new("Thermal & Grafik Suhu")
                .size(20.0)
                .strong()
                .color(self.theme.text_primary),
        );
        ui.add_space(10.0);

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
                                    .size(13.5)
                                    .strong()
                                    .color(scol),
                            );
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                ui.label(
                                    RichText::new(badge)
                                        .size(10.5)
                                        .strong()
                                        .color(st_col),
                                );
                            });
                        });
                        ui.label(
                            RichText::new(format!("{:.1}°C", s.temp_c))
                                .font(FontId::monospace(24.0))
                                .strong()
                                .color(self.theme.text_primary),
                        );
                        if let Some((mn, mx)) = min_max.get(&s.id) {
                            ui.label(
                                RichText::new(format!("Min {mn:.1}°C · Maks {mx:.1}°C"))
                                    .font(FontId::monospace(11.0))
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

        // Interactive 60s Chart (clickable legend + hover crosshair)
        self.card_frame().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(
                    RichText::new("Riwayat 60 Detik")
                        .size(14.0)
                        .strong()
                        .color(self.theme.text_primary),
                );
                ui.add_space(8.0);
                for s in &snap.sensors {
                    let visible = !self.hidden_sensors.contains(&s.id);
                    let col = if visible {
                        self.theme.sensor_color(&s.id)
                    } else {
                        self.theme.text_muted
                    };
                    let chip_fill = if visible {
                        self.theme.bg_elevated
                    } else {
                        Color32::TRANSPARENT
                    };
                    let chip = egui::Button::new(
                        RichText::new(format!("● {} {:.1}°C", s.short_name, s.temp_c))
                            .font(FontId::monospace(11.0))
                            .color(col),
                    )
                    .fill(chip_fill)
                    .stroke(Stroke::new(1.0_f32, self.theme.border))
                    .rounding(Rounding::same(6.0));
                    if ui.add(chip).clicked() {
                        if visible {
                            self.hidden_sensors.insert(s.id.clone());
                        } else {
                            self.hidden_sensors.remove(&s.id);
                        }
                    }
                }
            });
            ui.add_space(8.0);
            draw_temp_chart(ui, snap, history, &self.hidden_sensors, &self.theme, 260.0);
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
                            ui.add_sized([64.0, row_h], egui::Label::new(RichText::new(r.pid_label.as_str()).font(FontId::monospace(11.5)).color(self.theme.text_muted)));
                            ui.add_sized([220.0, row_h], egui::Label::new(RichText::new(r.name.as_str()).size(12.0).color(self.theme.text_primary)).truncate());
                            ui.add_sized([110.0, row_h], egui::Label::new(RichText::new(r.user.as_str()).size(11.5).color(self.theme.text_secondary)).truncate());
                            ui.add_sized([100.0, row_h], egui::Label::new(RichText::new(format_mem_kb(r.rss_kb)).font(FontId::monospace(11.5)).color(self.theme.accent)));
                            ui.add_sized([70.0, row_h], egui::Label::new(RichText::new(format!("{:.1}%", r.ram_percent)).font(FontId::monospace(11.5)).color(self.theme.text_secondary)));
                            ui.add_sized([95.0, row_h], egui::Label::new(RichText::new(format_mem_kb(r.swap_kb)).font(FontId::monospace(11.5)).color(self.theme.text_muted)));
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
                        self.theme = theme::by_id("carbon_graphite");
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
            if let Ok(mut guard) = self.shared.lock() {
                guard.theme = self.theme.clone();
            }
        }
    }
}

impl eframe::App for SuhuApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if let Ok(mut b) = self.bridge.lock() {
            self.tray_enabled = b.tray_enabled;
            self.paused = b.paused;
            if let Some(cmd) = b.pending_cmd.take() {
                match cmd {
                    TrayCommand::Show => {
                        self.set_window_visible(ctx, &mut b, true);
                    }
                    TrayCommand::Toggle => {
                        let next = !b.window_visible;
                        self.set_window_visible(ctx, &mut b, next);
                    }
                    TrayCommand::Quit => {
                        self.force_quit = true;
                        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                    }
                }
            }
        }

        if ctx.input(|i| i.viewport().close_requested())
            && !self.force_quit
            && self.tray_enabled
        {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            if let Ok(mut b) = self.bridge.lock() {
                self.set_window_visible(ctx, &mut b, false);
            }
        }

        let (snap_opt, procs, history, min_max, cpu_hist, gpu_hist) = {
            let guard = self.shared.lock().unwrap();
            let s = guard.snapshot.as_ref().map(clone_snap_light);
            (
                s,
                guard.processes.clone(),
                guard.history.clone(),
                guard.min_max.clone(),
                guard.cpu_hist.clone(),
                guard.gpu_hist.clone(),
            )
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
                            Page::Summary => self.draw_summary(
                                ui,
                                snap,
                                &procs,
                                &history,
                                &cpu_hist,
                                &gpu_hist,
                            ),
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

impl SuhuApp {
    fn set_window_visible(&self, ctx: &egui::Context, b: &mut TrayBridge, visible: bool) {
        b.window_visible = visible;
        if visible {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
            ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(false));
            ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
        } else if self.has_x11 {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        } else {
            ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(true));
        }
        if let Ok(slot) = self.tray_slot.lock() {
            if let Some(h) = slot.as_ref() {
                h.update(|t| t.window_visible = visible);
            }
        }
    }

    fn apply_tray_enabled(&mut self, snap: Option<&Snapshot>) {
        let enabled = self.tray_enabled;
        let win_vis = if let Ok(mut b) = self.bridge.lock() {
            b.tray_enabled = enabled;
            b.window_visible
        } else {
            true
        };
        let mut slot = self.tray_slot.lock().unwrap();
        if !enabled {
            if let Some(h) = slot.take() {
                h.shutdown();
            }
        } else if slot.is_none() {
            let col = snap
                .map(|s| self.theme.status_color(&s.overall_status))
                .unwrap_or(self.theme.status_normal);
            let rgba = render_temp_icon_rgba(snap.and_then(|s| s.cpu_temp), col);
            let handle = spawn_tray(Arc::clone(&self.bridge), &rgba, win_vis);
            if let Some(s) = snap {
                sync_tray_from_snap(
                    handle.as_ref(),
                    s,
                    &self.theme,
                    true,
                    self.paused,
                    win_vis,
                );
            }
            *slot = handle;
        }
    }
}

fn sync_tray_from_snap(
    tray_handle: Option<&Handle<SuhuTray>>,
    snap: &Snapshot,
    theme: &Theme,
    tray_enabled: bool,
    paused: bool,
    window_visible: bool,
) {
    let Some(handle) = tray_handle else { return };
    let status_col = theme.status_color(&snap.overall_status);
    let rgba = render_temp_icon_rgba(snap.cpu_temp, status_col);
    let argb = rgba_to_argb(&rgba);
    let cpu_c = snap.cpu_temp.unwrap_or(0.0);
    let gpu_c = snap.gpu_temp.unwrap_or(0.0);
    let tooltip = format!(
        "CPU {:.0}% ({cpu_c:.1}°C) · GPU {}% ({gpu_c:.1}°C) · {:.1} W · RAM {:.0}%",
        snap.cpu.percent, snap.gpu.busy_percent, snap.power.display_watts, snap.memory.percent
    );
    let status_label = match snap.overall_status.as_str() {
        "hot" => "PANAS",
        "warm" => "HANGAT",
        _ => "AMAN",
    }
    .to_string();
    let hot = snap.overall_status == "hot";

    handle.update(move |t| {
        t.icon_argb = argb;
        t.tooltip = tooltip;
        t.status_label = status_label;
        t.tray_enabled = tray_enabled;
        t.paused = paused;
        t.window_visible = window_visible;
        t.hot_alert = hot;
    });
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
    data.cpu_hist.push_back(snap.cpu.percent);
    while data.cpu_hist.len() > HISTORY_LEN {
        data.cpu_hist.pop_front();
    }
    data.gpu_hist.push_back(snap.gpu.busy_percent as f64);
    while data.gpu_hist.len() > HISTORY_LEN {
        data.gpu_hist.pop_front();
    }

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

fn setup_fonts(ctx: &egui::Context) {
    let mut fonts = FontDefinitions::default();
    let sans_candidates = [
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ];
    for p in sans_candidates {
        if let Ok(bytes) = fs::read(p) {
            fonts.font_data.insert("sys_sans".into(), FontData::from_owned(bytes));
            if let Some(fam) = fonts.families.get_mut(&FontFamily::Proportional) {
                fam.insert(0, "sys_sans".into());
            }
            break;
        }
    }

    let mono_candidates = [
        "/home/moonlight/.local/share/fonts/JetBrainsMono/JetBrainsMonoNLNerdFont-Regular.ttf",
        "/usr/share/fonts/truetype/hack/Hack-Regular.ttf",
    ];
    for p in mono_candidates {
        if let Ok(bytes) = fs::read(p) {
            fonts.font_data.insert("sys_mono".into(), FontData::from_owned(bytes));
            if let Some(fam) = fonts.families.get_mut(&FontFamily::Monospace) {
                fam.insert(0, "sys_mono".into());
            }
            break;
        }
    }
    ctx.set_fonts(fonts);
}

fn draw_toggle_switch(ui: &mut Ui, val: &mut bool, label: &str, t: &Theme) -> bool {
    let mut changed = false;
    ui.horizontal(|ui| {
        let (rect, resp) = ui.allocate_exact_size(Vec2::new(36.0, 20.0), Sense::click());
        if resp.clicked() {
            *val = !*val;
            changed = true;
        }
        let p = ui.painter();
        let track_col = if *val { t.accent } else { t.bg_elevated };
        p.rect_filled(rect, 10.0, track_col);
        p.rect_stroke(rect, 10.0, Stroke::new(1.0_f32, t.border));
        let knob_x = if *val { rect.right() - 10.0 } else { rect.left() + 10.0 };
        let knob_col = if *val { Color32::WHITE } else { t.text_muted };
        p.circle_filled(Pos2::new(knob_x, rect.center().y), 7.0, knob_col);

        ui.add_space(4.0);
        let lbl_resp = ui.add(
            egui::Label::new(RichText::new(label).size(12.0).color(t.text_primary))
                .sense(Sense::click()),
        );
        if lbl_resp.clicked() {
            *val = !*val;
            changed = true;
        }
    });
    changed
}

fn sidebar_kv(ui: &mut Ui, label: &str, value: &str, t: &Theme) {
    ui.horizontal(|ui| {
        ui.label(RichText::new(label).size(11.0).color(t.text_muted));
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            ui.label(
                RichText::new(value)
                    .font(FontId::monospace(11.0))
                    .color(t.text_secondary),
            );
        });
    });
    ui.add_space(2.0);
}

fn kv_row(ui: &mut Ui, label: &str, value: &str, val_col: Color32, t: &Theme) {
    kv_dot_row(ui, None, label, value, val_col, t);
}

fn kv_dot_row(
    ui: &mut Ui,
    dot_col: Option<Color32>,
    label: &str,
    value: &str,
    val_col: Color32,
    t: &Theme,
) {
    ui.horizontal(|ui| {
        if let Some(col) = dot_col {
            let (r, _) = ui.allocate_exact_size(Vec2::splat(7.0), Sense::hover());
            ui.painter().circle_filled(r.center(), 3.2, col);
        }
        ui.add(
            egui::Label::new(RichText::new(label).size(11.5).color(t.text_secondary)).truncate(),
        );
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            ui.label(
                RichText::new(value)
                    .font(FontId::monospace(11.5))
                    .color(val_col),
            );
        });
    });
    ui.add_space(4.0);
}

fn legend_dot(ui: &mut Ui, col: Color32, label: &str, t: &Theme) {
    let (r, _) = ui.allocate_exact_size(Vec2::splat(6.0), Sense::hover());
    ui.painter().circle_filled(r.center(), 2.8, col);
    ui.label(RichText::new(label).size(10.0).color(t.text_muted));
}

fn draw_stacked_bar(
    ui: &mut Ui,
    frac_a: f32,
    frac_b: f32,
    col_a: Color32,
    col_b: Color32,
    bg: Color32,
    height: f32,
) -> egui::Response {
    let w = ui.available_width();
    let (rect, resp) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter();
    p.rect_filled(rect, height / 2.0, bg);
    let w_a = (rect.width() * frac_a.clamp(0.0, 1.0)).max(0.0);
    let w_b = (rect.width() * frac_b.clamp(0.0, 1.0 - frac_a.clamp(0.0, 1.0))).max(0.0);
    if w_a > 0.5 {
        p.rect_filled(
            Rect::from_min_size(rect.min, Vec2::new(w_a, rect.height())),
            height / 2.0,
            col_a,
        );
    }
    if w_b > 0.5 {
        p.rect_filled(
            Rect::from_min_size(Pos2::new(rect.left() + w_a, rect.top()), Vec2::new(w_b, rect.height())),
            0.0,
            col_b,
        );
    }
    resp
}

fn draw_thread_equalizer(
    ui: &mut Ui,
    cores: &[suhu_core::cpu::CoreUtil],
    t: &Theme,
    height: f32,
) {
    if cores.is_empty() {
        return;
    }
    let w = ui.available_width();
    let (rect, resp) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter_at(rect);
    let n = cores.len();
    let gap = 5.0_f32;
    let col_w = ((rect.width() - gap * (n.saturating_sub(1) as f32)) / n as f32).max(6.0);
    let bar_top = rect.top() + 2.0;
    let bar_bottom = rect.bottom() - 14.0;
    let bar_h = (bar_bottom - bar_top).max(10.0);

    let mut hovered: Option<&suhu_core::cpu::CoreUtil> = None;
    let hover_pos = resp.hover_pos();

    for (i, core) in cores.iter().enumerate() {
        let x0 = rect.left() + i as f32 * (col_w + gap);
        let track = Rect::from_min_max(Pos2::new(x0, bar_top), Pos2::new(x0 + col_w, bar_bottom));
        p.rect_filled(track, 3.0, t.bg_elevated);

        let frac = (core.percent / 100.0).clamp(0.0, 1.0) as f32;
        let fh = (bar_h * frac).max(if core.percent > 0.5 { 2.0 } else { 0.0 });
        if fh > 0.5 {
            let fg = if core.percent >= 80.0 {
                t.status_hot
            } else if core.percent >= 45.0 {
                t.status_warm
            } else {
                t.accent
            };
            let fill = Rect::from_min_max(
                Pos2::new(x0, bar_bottom - fh),
                Pos2::new(x0 + col_w, bar_bottom),
            );
            p.rect_filled(fill, 3.0, fg);
        }

        p.text(
            Pos2::new(x0 + col_w * 0.5, rect.bottom() - 1.0),
            egui::Align2::CENTER_BOTTOM,
            format!("{}", core.id),
            FontId::monospace(9.5),
            t.text_muted,
        );

        if let Some(hp) = hover_pos {
            if hp.x >= x0 && hp.x <= x0 + col_w && hp.y >= rect.top() && hp.y <= rect.bottom() {
                hovered = Some(core);
            }
        }
    }

    if let Some(c) = hovered {
        let ghz = c
            .ghz
            .map(|g| format!("{g:.2} GHz"))
            .unwrap_or_else(|| "--".into());
        resp.on_hover_text(format!("Thread {:02}: {:.0}% · {ghz}", c.id, c.percent));
    }
}

fn paint_area_curve(
    p: &Painter,
    pts: &[Pos2],
    bottom_y: f32,
    col: Color32,
    stroke_w: f32,
    top_alpha: u8,
) {
    if pts.len() < 2 {
        return;
    }
    let top_col = Color32::from_rgba_unmultiplied(col.r(), col.g(), col.b(), top_alpha);
    let bot_col = Color32::from_rgba_unmultiplied(col.r(), col.g(), col.b(), 4);
    let mut mesh = Mesh::default();
    for (i, pt) in pts.iter().enumerate() {
        let idx = (i * 2) as u32;
        mesh.colored_vertex(*pt, top_col);
        mesh.colored_vertex(Pos2::new(pt.x, bottom_y), bot_col);
        if i > 0 {
            let p_idx = idx - 2;
            mesh.add_triangle(p_idx, p_idx + 1, idx);
            mesh.add_triangle(p_idx + 1, idx + 1, idx);
        }
    }
    p.add(egui::Shape::mesh(mesh));
    p.add(egui::Shape::line(pts.to_vec(), Stroke::new(stroke_w, col)));
}

fn draw_sparkline(
    ui: &mut Ui,
    vals: &VecDeque<f64>,
    max_val: f64,
    col: Color32,
    bg: Color32,
    height: f32,
) {
    let w = ui.available_width();
    let (rect, _) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter_at(rect);
    p.rect_filled(rect, 5.0, bg);
    if vals.len() < 2 {
        return;
    }
    let bottom_y = rect.bottom() - 2.0;
    let pts: Vec<Pos2> = vals
        .iter()
        .enumerate()
        .map(|(i, &v)| {
            let offset = 1.0 - ((vals.len() - 1) as f32 / (HISTORY_LEN - 1) as f32);
            let frac = i as f32 / (HISTORY_LEN - 1) as f32;
            let x = rect.left() + 2.0 + (offset + frac) * (rect.width() - 4.0);
            let yf = (v / max_val).clamp(0.0, 1.0) as f32;
            let y = bottom_y - yf * (rect.height() - 6.0);
            Pos2::new(x, y)
        })
        .collect();
    paint_area_curve(&p, &pts, bottom_y, col, 1.6_f32, 46);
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

fn draw_temp_chart(
    ui: &mut Ui,
    snap: &Snapshot,
    history: &BTreeMap<String, VecDeque<f64>>,
    hidden_sensors: &BTreeSet<String>,
    t: &Theme,
    height: f32,
) {
    let w = ui.available_width();
    let (rect, resp) = ui.allocate_exact_size(Vec2::new(w, height), Sense::hover());
    let p = ui.painter_at(rect);
    p.rect_filled(rect, 6.0, t.bg_elevated);

    let pad_l = 36.0;
    let pad_r = 10.0;
    let pad_t = 10.0;
    let pad_b = 14.0;
    let plot = Rect::from_min_max(
        Pos2::new(rect.left() + pad_l, rect.top() + pad_t),
        Pos2::new(rect.right() - pad_r, rect.bottom() - pad_b),
    );

    let min_t = 25.0f32;
    let max_t = 100.0f32;
    let grid_col = Color32::from_rgba_unmultiplied(t.border.r(), t.border.g(), t.border.b(), 65);
    for deg in [30.0f32, 50.0, 70.0, 90.0] {
        let y = plot.bottom() - ((deg - min_t) / (max_t - min_t)) * plot.height();
        p.line_segment(
            [Pos2::new(plot.left(), y), Pos2::new(plot.right(), y)],
            Stroke::new(1.0_f32, grid_col),
        );
        p.text(
            Pos2::new(rect.left() + 4.0, y),
            egui::Align2::LEFT_CENTER,
            format!("{deg:.0}°"),
            FontId::monospace(10.0),
            t.text_muted,
        );
    }

    for s in &snap.sensors {
        if hidden_sensors.contains(&s.id) {
            continue;
        }
        let Some(vals) = history.get(&s.id) else { continue };
        if vals.len() < 2 {
            continue;
        }
        let col = t.sensor_color(&s.id);
        let offset_start = 1.0 - ((vals.len() - 1) as f32 / (HISTORY_LEN - 1) as f32);
        let pts: Vec<Pos2> = vals
            .iter()
            .enumerate()
            .map(|(i, &val)| {
                let x_frac = i as f32 / (HISTORY_LEN - 1) as f32;
                let x = plot.left() + (offset_start + x_frac) * plot.width();
                let y_frac = ((val as f32 - min_t) / (max_t - min_t)).clamp(0.0, 1.0);
                let y = plot.bottom() - y_frac * plot.height();
                Pos2::new(x, y)
            })
            .collect();
        paint_area_curve(&p, &pts, plot.bottom(), col, 1.8_f32, 34);
    }

    if let Some(pos) = resp.hover_pos() {
        if plot.contains(pos) {
            let hx = pos.x.clamp(plot.left(), plot.right());
            p.line_segment(
                [Pos2::new(hx, plot.top()), Pos2::new(hx, plot.bottom())],
                Stroke::new(1.0_f32, t.text_muted),
            );
            let rel_x = ((hx - plot.left()) / plot.width().max(1.0)).clamp(0.0, 1.0);
            let slot_idx = (rel_x * (HISTORY_LEN - 1) as f32).round() as usize;
            let secs_ago = (HISTORY_LEN - 1).saturating_sub(slot_idx);
            let mut lines = vec![format!("-{secs_ago}s")];
            for s in &snap.sensors {
                if hidden_sensors.contains(&s.id) {
                    continue;
                }
                if let Some(vals) = history.get(&s.id) {
                    let empty_slots = HISTORY_LEN.saturating_sub(vals.len());
                    if slot_idx >= empty_slots {
                        if let Some(&v) = vals.get(slot_idx - empty_slots) {
                            lines.push(format!("{}: {:.1}°C", s.short_name, v));
                        }
                    }
                }
            }
            if lines.len() > 1 {
                let tip_text = lines.join("\n");
                let tip_w = 136.0;
                let tip_h = (lines.len() as f32) * 15.0 + 10.0;
                let tx = if hx + tip_w + 12.0 > plot.right() {
                    hx - tip_w - 8.0
                } else {
                    hx + 8.0
                };
                let ty = (plot.top() + 6.0).min(plot.bottom() - tip_h);
                let tip_rect = Rect::from_min_size(Pos2::new(tx, ty), Vec2::new(tip_w, tip_h));
                p.rect_filled(tip_rect, 6.0, t.bg_card);
                p.rect_stroke(tip_rect, 6.0, Stroke::new(1.0_f32, t.border));
                p.text(
                    Pos2::new(tx + 8.0, ty + 6.0),
                    egui::Align2::LEFT_TOP,
                    tip_text,
                    FontId::monospace(11.0),
                    t.text_primary,
                );
            }
        }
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
    let args: Vec<String> = env::args().collect();
    let smoke_test = args.iter().any(|a| a == "--smoke-test");
    let start_minimized = args.iter().any(|a| a == "--minimized");

    if smoke_test {
        let mut mon = SystemMonitor::new();
        let snap = mon.read_all();
        let procs = read_all_processes(snap.memory.total_kb);
        let theme = load_saved_theme();
        let rgba = render_temp_icon_rgba(
            snap.cpu_temp,
            theme.status_color(&snap.overall_status),
        );
        println!(
            "SMOKE_OK sensors={} procs={} theme={} tray_icon_bytes={}",
            snap.sensors.len(),
            procs.len(),
            theme.preset_id,
            rgba.len()
        );
        return Ok(());
    }

    if try_activate_existing_instance() {
        return Ok(());
    }

    // Use X11/XWayland when DISPLAY is available so hide/show via System Tray works reliably
    // (winit 0.30 Wayland Window::set_visible is a no-op).
    let has_x11 = env::var("DISPLAY").map(|d| !d.is_empty()).unwrap_or(false);
    if has_x11 && env::var_os("WINIT_UNIX_BACKEND").is_none() {
        env::remove_var("WAYLAND_DISPLAY");
        env::remove_var("WAYLAND_SOCKET");
    }

    let theme = load_saved_theme();
    let initial_icon = IconData {
        rgba: render_temp_icon_rgba(None, theme.status_normal),
        width: ICON_SIZE as u32,
        height: ICON_SIZE as u32,
    };

    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1160.0, 760.0])
            .with_min_inner_size([880.0, 580.0])
            .with_visible(!start_minimized)
            .with_icon(Arc::new(initial_icon))
            .with_app_id("suhu-monitor-rust"),
        ..Default::default()
    };

    eframe::run_native(
        "Pemantau Suhu (Rust)",
        opts,
        Box::new(move |cc| Ok(Box::new(SuhuApp::new(cc, start_minimized, has_x11)))),
    )
}
