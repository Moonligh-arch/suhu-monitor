//! Theme presets, hex conversions, and `~/.config/suhu-monitor/theme.json` persistence.

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::PathBuf;

use eframe::egui::Color32;

#[derive(Clone, Debug)]
pub struct Theme {
    pub preset_id: String,
    pub name: String,
    pub desc: String,
    pub bg_root: Color32,
    pub bg_sidebar: Color32,
    pub bg_card: Color32,
    pub bg_elevated: Color32,
    pub border: Color32,
    pub text_primary: Color32,
    pub text_secondary: Color32,
    pub text_muted: Color32,
    pub accent: Color32,
    pub accent_soft: Color32,
    pub status_normal: Color32,
    pub status_warm: Color32,
    pub status_hot: Color32,
    pub sensor_colors: BTreeMap<String, Color32>,
}

pub fn hex_to_color(hex: &str) -> Option<Color32> {
    let h = hex.trim().trim_start_matches('#');
    if h.len() != 6 {
        return None;
    }
    let r = u8::from_str_radix(&h[0..2], 16).ok()?;
    let g = u8::from_str_radix(&h[2..4], 16).ok()?;
    let b = u8::from_str_radix(&h[4..6], 16).ok()?;
    Some(Color32::from_rgb(r, g, b))
}

pub fn color_to_hex(c: Color32) -> String {
    format!("#{:02x}{:02x}{:02x}", c.r(), c.g(), c.b())
}

fn c(hex: &str) -> Color32 {
    hex_to_color(hex).unwrap_or(Color32::GRAY)
}

pub fn presets() -> Vec<Theme> {
    vec![
        Theme {
            preset_id: "steel_storm_blue".into(),
            name: "Steel Storm Blue".into(),
            desc: "Biru slate tenang dengan saturasi rendah (Tokyo Storm x GitHub Dimmed)".into(),
            bg_root: c("#161925"),
            bg_sidebar: c("#121520"),
            bg_card: c("#1d2232"),
            bg_elevated: c("#262d42"),
            border: c("#323b57"),
            text_primary: c("#d2dcf7"),
            text_secondary: c("#96a3c7"),
            text_muted: c("#626e91"),
            accent: c("#539bf5"),
            accent_soft: c("#243b61"),
            status_normal: c("#489b82"),
            status_warm: c("#d9a75a"),
            status_hot: c("#df6b7d"),
            sensor_colors: BTreeMap::from([
                ("cpu".into(), c("#539bf5")),
                ("gpu".into(), c("#7b8fe8")),
                ("nvme1".into(), c("#58a69a")),
                ("nvme2".into(), c("#c9a66b")),
                ("wifi".into(), c("#8b98b8")),
            ]),
        },
        Theme {
            preset_id: "deep_midnight_blue".into(),
            name: "Deep Midnight Blue".into(),
            desc: "Biru navy gelap berkarakter tenang dan kontras rapi".into(),
            bg_root: c("#0d121d"),
            bg_sidebar: c("#0a0e17"),
            bg_card: c("#141c2b"),
            bg_elevated: c("#1c273b"),
            border: c("#283650"),
            text_primary: c("#e2e8f4"),
            text_secondary: c("#90a2bd"),
            text_muted: c("#5a6b87"),
            accent: c("#4b83d8"),
            accent_soft: c("#1b3154"),
            status_normal: c("#469d85"),
            status_warm: c("#d99b43"),
            status_hot: c("#de6474"),
            sensor_colors: BTreeMap::from([
                ("cpu".into(), c("#4b83d8")),
                ("gpu".into(), c("#6da7d9")),
                ("nvme1".into(), c("#539e8d")),
                ("nvme2".into(), c("#c89e5d")),
                ("wifi".into(), c("#7d8fb3")),
            ]),
        },
        Theme {
            preset_id: "nord_frost".into(),
            name: "Nord Frost".into(),
            desc: "Palet matte biru es Polar Night yang lembut di mata".into(),
            bg_root: c("#242933"),
            bg_sidebar: c("#1f242d"),
            bg_card: c("#2e3440"),
            bg_elevated: c("#3b4252"),
            border: c("#434c5e"),
            text_primary: c("#eceff4"),
            text_secondary: c("#b8c2d1"),
            text_muted: c("#7b88a1"),
            accent: c("#81a1c1"),
            accent_soft: c("#384b63"),
            status_normal: c("#8fbc8f"),
            status_warm: c("#d9b46c"),
            status_hot: c("#bf616a"),
            sensor_colors: BTreeMap::from([
                ("cpu".into(), c("#88c0d0")),
                ("gpu".into(), c("#81a1c1")),
                ("nvme1".into(), c("#8fbcbb")),
                ("nvme2".into(), c("#d0b37a")),
                ("wifi".into(), c("#b48ead")),
            ]),
        },
        Theme {
            preset_id: "kde_breeze_dark".into(),
            name: "KDE Breeze Dark".into(),
            desc: "Selaras langsung dengan tema bawaan KDE Plasma 6".into(),
            bg_root: c("#16181b"),
            bg_sidebar: c("#121417"),
            bg_card: c("#202326"),
            bg_elevated: c("#292c30"),
            border: c("#383c42"),
            text_primary: c("#fcfcfc"),
            text_secondary: c("#a1a9b1"),
            text_muted: c("#6e757d"),
            accent: c("#3daee9"),
            accent_soft: c("#1f455c"),
            status_normal: c("#27ae60"),
            status_warm: c("#e68a2e"),
            status_hot: c("#da4453"),
            sensor_colors: BTreeMap::from([
                ("cpu".into(), c("#3daee9")),
                ("gpu".into(), c("#6495ed")),
                ("nvme1".into(), c("#48a885")),
                ("nvme2".into(), c("#d9a04e")),
                ("wifi".into(), c("#8d99ae")),
            ]),
        },
        Theme {
            preset_id: "carbon_graphite".into(),
            name: "Carbon Graphite Pro".into(),
            desc: "Abu-abu arang netral ala workstation dengan aksen steel blue".into(),
            bg_root: c("#111214"),
            bg_sidebar: c("#0d0e10"),
            bg_card: c("#181a1d"),
            bg_elevated: c("#22252a"),
            border: c("#2d3138"),
            text_primary: c("#ededef"),
            text_secondary: c("#959ca8"),
            text_muted: c("#616875"),
            accent: c("#5b9bd5"),
            accent_soft: c("#24394f"),
            status_normal: c("#4aa37e"),
            status_warm: c("#d4983b"),
            status_hot: c("#d95b66"),
            sensor_colors: BTreeMap::from([
                ("cpu".into(), c("#5b9bd5")),
                ("gpu".into(), c("#7c8ea6")),
                ("nvme1".into(), c("#58a187")),
                ("nvme2".into(), c("#c99a54")),
                ("wifi".into(), c("#8f98a6")),
            ]),
        },
    ]
}

pub fn by_id(preset_id: &str) -> Theme {
    let all = presets();
    all.into_iter()
        .find(|t| t.preset_id == preset_id)
        .unwrap_or_else(|| presets().remove(0))
}

fn config_path() -> Option<PathBuf> {
    let home = env::var_os("HOME")?;
    Some(PathBuf::from(home).join(".config/suhu-monitor/theme.json"))
}

pub fn load_saved_theme() -> Theme {
    let Some(path) = config_path() else {
        return presets().remove(0);
    };
    let Ok(raw) = fs::read_to_string(&path) else {
        return presets().remove(0);
    };

    let mut theme = presets().remove(0);
    if let Some(pid) = extract_json_str(&raw, "preset_id") {
        theme = by_id(&pid);
    }

    let apply_color = |key: &str, target: &mut Color32| {
        if let Some(hex) = extract_json_str(&raw, key) {
            if let Some(col) = hex_to_color(&hex) {
                *target = col;
            }
        }
    };
    apply_color("bg_root", &mut theme.bg_root);
    apply_color("bg_sidebar", &mut theme.bg_sidebar);
    apply_color("bg_card", &mut theme.bg_card);
    apply_color("bg_elevated", &mut theme.bg_elevated);
    apply_color("border", &mut theme.border);
    apply_color("text_primary", &mut theme.text_primary);
    apply_color("text_secondary", &mut theme.text_secondary);
    apply_color("text_muted", &mut theme.text_muted);
    apply_color("accent", &mut theme.accent);
    apply_color("accent_soft", &mut theme.accent_soft);
    apply_color("status_normal", &mut theme.status_normal);
    apply_color("status_warm", &mut theme.status_warm);
    apply_color("status_hot", &mut theme.status_hot);

    for key in ["cpu", "gpu", "nvme1", "nvme2", "wifi"] {
        if let Some(hex) = extract_json_str(&raw, key) {
            if let Some(col) = hex_to_color(&hex) {
                theme.sensor_colors.insert(key.into(), col);
            }
        }
    }
    theme
}

pub fn save_theme(theme: &Theme) {
    let Some(path) = config_path() else { return };
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let sc = &theme.sensor_colors;
    let sensor_json: Vec<String> = sc
        .iter()
        .map(|(k, v)| format!("    \"{k}\": \"{}\"", color_to_hex(*v)))
        .collect();

    let json = format!(
        "{{\n  \"preset_id\": \"{}\",\n  \"bg_root\": \"{}\",\n  \"bg_sidebar\": \"{}\",\n  \"bg_card\": \"{}\",\n  \"bg_elevated\": \"{}\",\n  \"border\": \"{}\",\n  \"text_primary\": \"{}\",\n  \"text_secondary\": \"{}\",\n  \"text_muted\": \"{}\",\n  \"accent\": \"{}\",\n  \"accent_soft\": \"{}\",\n  \"status_normal\": \"{}\",\n  \"status_warm\": \"{}\",\n  \"status_hot\": \"{}\",\n  \"sensor_colors\": {{\n{}\n  }}\n}}\n",
        theme.preset_id,
        color_to_hex(theme.bg_root),
        color_to_hex(theme.bg_sidebar),
        color_to_hex(theme.bg_card),
        color_to_hex(theme.bg_elevated),
        color_to_hex(theme.border),
        color_to_hex(theme.text_primary),
        color_to_hex(theme.text_secondary),
        color_to_hex(theme.text_muted),
        color_to_hex(theme.accent),
        color_to_hex(theme.accent_soft),
        color_to_hex(theme.status_normal),
        color_to_hex(theme.status_warm),
        color_to_hex(theme.status_hot),
        sensor_json.join(",\n")
    );
    let _ = fs::write(path, json);
}

fn extract_json_str(raw: &str, key: &str) -> Option<String> {
    let needle = format!("\"{key}\"");
    let pos = raw.find(&needle)?;
    let after = &raw[pos + needle.len()..];
    let colon = after.find(':')?;
    let val_part = after[colon + 1..].trim_start();
    if !val_part.starts_with('"') {
        return None;
    }
    let rest = &val_part[1..];
    let end = rest.find('"')?;
    Some(rest[..end].to_string())
}

impl Theme {
    pub fn sensor_color(&self, id: &str) -> Color32 {
        self.sensor_colors.get(id).copied().unwrap_or(self.accent)
    }

    pub fn status_color(&self, status: &str) -> Color32 {
        match status {
            "hot" => self.status_hot,
            "warm" => self.status_warm,
            _ => self.status_normal,
        }
    }
}
