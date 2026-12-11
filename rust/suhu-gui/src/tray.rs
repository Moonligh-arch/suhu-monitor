//! KDE/Freedesktop StatusNotifierItem system tray, 64x64 AA icon renderer, and single-instance IPC.

use std::env;
use std::fs;
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::process::Command;
use std::sync::{Arc, Mutex};
use std::thread;

use eframe::egui::{self, Color32};
use ksni::blocking::{Handle, TrayMethods};

pub const ICON_SIZE: usize = 64;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TrayCommand {
    Show,
    Toggle,
    Quit,
}

pub struct TrayBridge {
    pub pending_cmd: Option<TrayCommand>,
    pub tray_enabled: bool,
    pub paused: bool,
    pub window_visible: bool,
    pub reset_requested: bool,
    pub ctx: Option<egui::Context>,
}

impl TrayBridge {
    pub fn new(start_minimized: bool) -> Self {
        Self {
            pending_cmd: None,
            tray_enabled: true,
            paused: false,
            window_visible: !start_minimized,
            reset_requested: false,
            ctx: None,
        }
    }

    pub fn dispatch(&mut self, cmd: TrayCommand) {
        self.pending_cmd = Some(cmd);
        if let Some(ctx) = &self.ctx {
            if matches!(cmd, TrayCommand::Show | TrayCommand::Toggle | TrayCommand::Quit) {
                ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
                ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(false));
                ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
            }
            ctx.request_repaint();
        }
    }
}

pub struct SuhuTray {
    pub bridge: Arc<Mutex<TrayBridge>>,
    pub icon_argb: Vec<u8>,
    pub tooltip: String,
    pub status_label: String,
    pub tray_enabled: bool,
    pub paused: bool,
    pub window_visible: bool,
    pub hot_alert: bool,
}

impl ksni::Tray for SuhuTray {
    fn id(&self) -> String {
        "pemantau-suhu-rust".into()
    }

    fn category(&self) -> ksni::Category {
        ksni::Category::Hardware
    }

    fn title(&self) -> String {
        format!("Pemantau Suhu — {}", self.status_label)
    }

    fn status(&self) -> ksni::Status {
        if self.hot_alert {
            ksni::Status::NeedsAttention
        } else {
            ksni::Status::Active
        }
    }

    fn icon_pixmap(&self) -> Vec<ksni::Icon> {
        vec![ksni::Icon {
            width: ICON_SIZE as i32,
            height: ICON_SIZE as i32,
            data: self.icon_argb.clone(),
        }]
    }

    fn tool_tip(&self) -> ksni::ToolTip {
        ksni::ToolTip {
            title: "Pemantau Suhu".into(),
            description: self.tooltip.clone(),
            ..Default::default()
        }
    }

    fn activate(&mut self, _x: i32, _y: i32) {
        if let Ok(mut b) = self.bridge.lock() {
            b.dispatch(TrayCommand::Toggle);
        }
    }

    fn menu(&self) -> Vec<ksni::MenuItem<Self>> {
        use ksni::menu::*;
        let toggle_label = if self.window_visible {
            "Sembunyikan ke Tray"
        } else {
            "Buka Pemantau Suhu"
        };
        let bridge_show = Arc::clone(&self.bridge);
        let bridge_pause = Arc::clone(&self.bridge);
        let bridge_quit = Arc::clone(&self.bridge);

        vec![
            StandardItem {
                label: toggle_label.into(),
                icon_name: if self.window_visible {
                    "window-minimize".into()
                } else {
                    "view-restore".into()
                },
                activate: Box::new(move |_| {
                    if let Ok(mut b) = bridge_show.lock() {
                        b.dispatch(TrayCommand::Toggle);
                    }
                }),
                ..Default::default()
            }
            .into(),
            MenuItem::Separator,
            CheckmarkItem {
                label: "Jeda Pemantauan".into(),
                checked: self.paused,
                activate: Box::new(move |this: &mut Self| {
                    this.paused = !this.paused;
                    if let Ok(mut b) = bridge_pause.lock() {
                        b.paused = this.paused;
                        if let Some(ctx) = &b.ctx {
                            ctx.request_repaint();
                        }
                    }
                }),
                ..Default::default()
            }
            .into(),
            MenuItem::Separator,
            StandardItem {
                label: "Keluar Sepenuhnya".into(),
                icon_name: "application-exit".into(),
                activate: Box::new(move |_| {
                    if let Ok(mut b) = bridge_quit.lock() {
                        b.dispatch(TrayCommand::Quit);
                    }
                }),
                ..Default::default()
            }
            .into(),
        ]
    }
}

pub fn spawn_tray(
    bridge: Arc<Mutex<TrayBridge>>,
    initial_rgba: &[u8],
    window_visible: bool,
) -> Option<Handle<SuhuTray>> {
    let tray = SuhuTray {
        bridge,
        icon_argb: rgba_to_argb(initial_rgba),
        tooltip: "Memulai Pemantau Suhu...".into(),
        status_label: "AMAN".into(),
        tray_enabled: true,
        paused: false,
        window_visible,
        hot_alert: false,
    };
    tray.assume_sni_available(true).spawn().ok()
}

pub fn send_hot_notification(max_temp: f64) {
    let body = format!(
        "Salah satu komponen mencapai {max_temp:.1}°C. Periksa ventilasi atau beban kerja."
    );
    let _ = Command::new("notify-send")
        .args([
            "-u",
            "normal",
            "-a",
            "Pemantau Suhu",
            "Peringatan Suhu Tinggi",
            &body,
        ])
        .spawn();
}

fn ipc_socket_path() -> PathBuf {
    if let Ok(rt) = env::var("XDG_RUNTIME_DIR") {
        if !rt.is_empty() {
            return PathBuf::from(rt).join("pemantau-suhu-rust.sock");
        }
    }
    let uid = env::var("UID").unwrap_or_else(|_| "1000".into());
    PathBuf::from(format!("/tmp/pemantau-suhu-rust-{uid}.sock"))
}

/// If another instance is already running, send SHOW to it and return true.
pub fn try_activate_existing_instance() -> bool {
    let path = ipc_socket_path();
    if let Ok(mut stream) = UnixStream::connect(&path) {
        let _ = stream.write_all(b"SHOW\n");
        let _ = stream.flush();
        return true;
    }
    false
}

/// Listen on single-instance UNIX socket and wake the GUI when another launch connects.
pub fn start_single_instance_listener(bridge: Arc<Mutex<TrayBridge>>) {
    let path = ipc_socket_path();
    let _ = fs::remove_file(&path);
    let Ok(listener) = UnixListener::bind(&path) else {
        return;
    };
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let mut s = stream;
            let mut buf = [0u8; 32];
            let _ = s.read(&mut buf);
            if let Ok(mut b) = bridge.lock() {
                b.dispatch(TrayCommand::Show);
            }
        }
    });
}

/// Render a 64x64 anti-aliased status badge matching Python's `make_temp_tray_icon`:
/// solid status-colored rounded square, dark `#0d1117` proportional temp `XX°`, and `CPU` caption.
pub fn render_temp_icon_rgba(temp_c: Option<f64>, fill_col: Color32) -> Vec<u8> {
    let mut rgba = vec![0u8; ICON_SIZE * ICON_SIZE * 4];
    let min_c = 2.0_f32;
    let max_c = (ICON_SIZE as f32) - 3.0;
    let radius = 14.0_f32;

    for y in 0..ICON_SIZE {
        for x in 0..ICON_SIZE {
            let d = rounded_rect_sdf(x as f32 + 0.5, y as f32 + 0.5, min_c, min_c, max_c, max_c, radius);
            let cov = (0.5 - d).clamp(0.0, 1.0);
            if cov > 0.0 {
                let idx = (y * ICON_SIZE + x) * 4;
                rgba[idx] = fill_col.r();
                rgba[idx + 1] = fill_col.g();
                rgba[idx + 2] = fill_col.b();
                rgba[idx + 3] = (cov * 255.0).round() as u8;
            }
        }
    }

    let ink = Color32::from_rgb(13, 17, 23);
    let label = match temp_c {
        Some(t) if t > 0.0 => format!("{}°", t.round() as i32),
        _ => "--°".into(),
    };

    // Proportional top temp (height ~21px on 64px canvas) + tiny "CPU" caption below
    let scale = if label.chars().count() >= 4 { 2 } else { 3 };
    draw_centered_text(&mut rgba, &label, 12, scale, ink);
    draw_centered_text(&mut rgba, "CPU", 44, 1, ink);

    rgba
}

pub fn rgba_to_argb(rgba: &[u8]) -> Vec<u8> {
    let mut argb = Vec::with_capacity(rgba.len());
    for px in rgba.chunks_exact(4) {
        argb.push(px[3]);
        argb.push(px[0]);
        argb.push(px[1]);
        argb.push(px[2]);
    }
    argb
}

fn rounded_rect_sdf(px: f32, py: f32, x0: f32, y0: f32, x1: f32, y1: f32, r: f32) -> f32 {
    let cx = (x0 + x1) * 0.5;
    let cy = (y0 + y1) * 0.5;
    let hx = (x1 - x0) * 0.5 - r;
    let hy = (y1 - y0) * 0.5 - r;
    let dx = (px - cx).abs() - hx;
    let dy = (py - cy).abs() - hy;
    let ox = dx.max(0.0);
    let oy = dy.max(0.0);
    (ox * ox + oy * oy).sqrt() + dx.max(dy).min(0.0) - r
}

fn glyph_5x7(ch: char) -> (usize, [u8; 7]) {
    match ch {
        '0' => (5, [0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110]),
        '1' => (5, [0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110]),
        '2' => (5, [0b01110, 0b10001, 0b00001, 0b00110, 0b01000, 0b10000, 0b11111]),
        '3' => (5, [0b11110, 0b00001, 0b00001, 0b01110, 0b00001, 0b00001, 0b11110]),
        '4' => (5, [0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010]),
        '5' => (5, [0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110]),
        '6' => (5, [0b01110, 0b10000, 0b11110, 0b10001, 0b10001, 0b10001, 0b01110]),
        '7' => (5, [0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000]),
        '8' => (5, [0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110]),
        '9' => (5, [0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00001, 0b01110]),
        '-' => (5, [0b00000, 0b00000, 0b00000, 0b11111, 0b00000, 0b00000, 0b00000]),
        '°' => (3, [0b01000, 0b10100, 0b01000, 0b00000, 0b00000, 0b00000, 0b00000]),
        'C' => (5, [0b01110, 0b10001, 0b10000, 0b10000, 0b10000, 0b10001, 0b01110]),
        'P' => (5, [0b11110, 0b10001, 0b10001, 0b11110, 0b10000, 0b10000, 0b10000]),
        'U' => (5, [0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b01110]),
        _ => (4, [0; 7]),
    }
}

fn draw_centered_text(rgba: &mut [u8], text: &str, top_y: usize, scale: usize, color: Color32) {
    let chars: Vec<(usize, [u8; 7])> = text.chars().map(glyph_5x7).collect();
    if chars.is_empty() {
        return;
    }
    let gap = scale.max(2);
    let total_w: usize = chars.iter().map(|(w, _)| w * scale).sum::<usize>()
        + (chars.len().saturating_sub(1)) * gap;
    let mut cursor_x = (ICON_SIZE.saturating_sub(total_w)) / 2;

    for (w, rows) in chars {
        for (ry, row_bits) in rows.iter().enumerate() {
            for rx in 0..w {
                if (row_bits >> (4 - rx)) & 1 == 1 {
                    for sy in 0..scale {
                        for sx in 0..scale {
                            let px = cursor_x + rx * scale + sx;
                            let py = top_y + ry * scale + sy;
                            if px < ICON_SIZE && py < ICON_SIZE {
                                let idx = (py * ICON_SIZE + px) * 4;
                                rgba[idx] = color.r();
                                rgba[idx + 1] = color.g();
                                rgba[idx + 2] = color.b();
                                rgba[idx + 3] = 255;
                            }
                        }
                    }
                }
            }
        }
        cursor_x += w * scale + gap;
    }
}
