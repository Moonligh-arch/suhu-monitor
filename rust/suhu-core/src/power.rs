//! AC power, APU wattage, and battery health / Wh / cycle metrics.

use crate::json::Json;
use crate::util::{list_prefixed_dirs, read_int, read_text, round_n};

#[derive(Clone, Debug)]
pub struct BatteryDetails {
    pub present: bool,
    pub name: String,
    pub manufacturer: String,
    pub technology: String,
    pub status: String,
    pub capacity_percent: Option<i64>,
    pub health_percent: Option<f64>,
    pub energy_now_wh: Option<f64>,
    pub energy_full_wh: Option<f64>,
    pub energy_design_wh: Option<f64>,
    pub charge_now_mah: Option<i64>,
    pub charge_full_mah: Option<i64>,
    pub charge_design_mah: Option<i64>,
    pub voltage_v: Option<f64>,
    pub design_voltage_v: Option<f64>,
    pub power_watts: f64,
    pub cycle_count: Option<i64>,
}

impl BatteryDetails {
    fn absent() -> Self {
        Self {
            present: false,
            name: String::new(),
            manufacturer: String::new(),
            technology: String::new(),
            status: String::new(),
            capacity_percent: None,
            health_percent: None,
            energy_now_wh: None,
            energy_full_wh: None,
            energy_design_wh: None,
            charge_now_mah: None,
            charge_full_mah: None,
            charge_design_mah: None,
            voltage_v: None,
            design_voltage_v: None,
            power_watts: 0.0,
            cycle_count: None,
        }
    }

    pub fn to_json(&self) -> Json {
        if !self.present {
            return Json::Object(vec![("present".into(), Json::Bool(false))]);
        }
        Json::Object(vec![
            ("present".into(), Json::Bool(true)),
            ("name".into(), Json::Str(self.name.clone())),
            ("manufacturer".into(), Json::Str(self.manufacturer.clone())),
            ("technology".into(), Json::Str(self.technology.clone())),
            ("status".into(), Json::Str(self.status.clone())),
            ("capacity_percent".into(), Json::opt_i64(self.capacity_percent)),
            ("health_percent".into(), Json::opt_f64(self.health_percent)),
            ("energy_now_wh".into(), Json::opt_f64(self.energy_now_wh)),
            ("energy_full_wh".into(), Json::opt_f64(self.energy_full_wh)),
            ("energy_design_wh".into(), Json::opt_f64(self.energy_design_wh)),
            ("charge_now_mah".into(), Json::opt_i64(self.charge_now_mah)),
            ("charge_full_mah".into(), Json::opt_i64(self.charge_full_mah)),
            ("charge_design_mah".into(), Json::opt_i64(self.charge_design_mah)),
            ("voltage_v".into(), Json::opt_f64(self.voltage_v)),
            ("design_voltage_v".into(), Json::opt_f64(self.design_voltage_v)),
            ("power_watts".into(), Json::Float(self.power_watts)),
            ("cycle_count".into(), Json::opt_i64(self.cycle_count)),
        ])
    }
}

#[derive(Clone, Debug)]
pub struct PowerMetrics {
    pub display_watts: f64,
    pub apu_watts: f64,
    pub battery_watts: f64,
    pub ac_online: bool,
    pub battery_status: String,
    pub battery_percent: Option<i64>,
    pub source_label: String,
    pub subtitle: String,
    pub battery: BatteryDetails,
}

impl PowerMetrics {
    pub fn to_json(&self) -> Json {
        Json::Object(vec![
            ("display_watts".into(), Json::Float(self.display_watts)),
            ("apu_watts".into(), Json::Float(self.apu_watts)),
            ("battery_watts".into(), Json::Float(self.battery_watts)),
            ("ac_online".into(), Json::Bool(self.ac_online)),
            ("battery_status".into(), Json::Str(self.battery_status.clone())),
            ("battery_percent".into(), Json::opt_i64(self.battery_percent)),
            ("source_label".into(), Json::Str(self.source_label.clone())),
            ("subtitle".into(), Json::Str(self.subtitle.clone())),
            ("battery".into(), self.battery.to_json()),
        ])
    }
}

pub fn read_power_metrics(apu_watts: Option<f64>) -> PowerMetrics {
    let mut ac_online = false;
    let mut bat_present = false;
    let mut bat_status = "Unknown".to_string();
    let mut bat_capacity = None;
    let mut bat_watts = 0.0;
    let mut bat_info = BatteryDetails::absent();

    for ps_dir in list_prefixed_dirs("/sys/class/power_supply", "") {
        let ps_type = read_text(ps_dir.join("type")).unwrap_or_default();
        if ps_type == "Mains" {
            if read_int(ps_dir.join("online")) == Some(1) {
                ac_online = true;
            }
        } else if ps_type == "Battery" && !bat_present {
            if read_int(ps_dir.join("present")) == Some(0) {
                continue;
            }
            bat_present = true;
            bat_status = read_text(ps_dir.join("status")).unwrap_or_else(|| "Unknown".into());
            bat_capacity = read_int(ps_dir.join("capacity"));

            let v_uv = read_int(ps_dir.join("voltage_now"));
            let v_design_uv = read_int(ps_dir.join("voltage_min_design"));
            let voltage_v = v_uv.filter(|&v| v != 0).map(|v| round_n(v as f64 / 1_000_000.0, 2));
            let design_v = v_design_uv
                .filter(|&v| v != 0)
                .map(|v| round_n(v as f64 / 1_000_000.0, 2))
                .or(voltage_v);

            if let Some(p_uw) = read_int(ps_dir.join("power_now")) {
                bat_watts = round_n((p_uw.abs() as f64) / 1_000_000.0, 2);
            } else if let (Some(c_ua), Some(v)) = (read_int(ps_dir.join("current_now")), v_uv) {
                bat_watts = round_n((c_ua.abs() as f64 * v.abs() as f64) / 1e12, 2);
            }

            let e_now = read_int(ps_dir.join("energy_now"));
            let e_full = read_int(ps_dir.join("energy_full"));
            let e_design = read_int(ps_dir.join("energy_full_design"));

            let c_now = read_int(ps_dir.join("charge_now"));
            let c_full = read_int(ps_dir.join("charge_full"));
            let c_design = read_int(ps_dir.join("charge_full_design"));

            let nom_v = design_v.or(voltage_v).unwrap_or(0.0);
            let (wh_now, wh_full, wh_design, health_pct) = match (e_full, e_design) {
                (Some(ef), Some(ed)) => (
                    e_now.map(|en| round_n(en as f64 / 1_000_000.0, 1)),
                    Some(round_n(ef as f64 / 1_000_000.0, 1)),
                    Some(round_n(ed as f64 / 1_000_000.0, 1)),
                    if ed > 0 { Some(round_n((ef as f64 / ed as f64) * 100.0, 1)) } else { None },
                ),
                _ => match (c_full, c_design) {
                    (Some(cf), Some(cd)) if nom_v > 0.0 => (
                        c_now.map(|cn| round_n((cn as f64 / 1_000_000.0) * nom_v, 1)),
                        Some(round_n((cf as f64 / 1_000_000.0) * nom_v, 1)),
                        Some(round_n((cd as f64 / 1_000_000.0) * nom_v, 1)),
                        if cd > 0 { Some(round_n((cf as f64 / cd as f64) * 100.0, 1)) } else { None },
                    ),
                    _ => (None, None, None, None),
                },
            };

            let ps_name = ps_dir.file_name().and_then(|s| s.to_str()).unwrap_or("BAT0").to_string();
            bat_info = BatteryDetails {
                present: true,
                name: read_text(ps_dir.join("model_name")).unwrap_or(ps_name),
                manufacturer: read_text(ps_dir.join("manufacturer")).unwrap_or_default(),
                technology: read_text(ps_dir.join("technology")).unwrap_or_else(|| "Li-ion".into()),
                status: bat_status.clone(),
                capacity_percent: bat_capacity,
                health_percent: health_pct,
                energy_now_wh: wh_now,
                energy_full_wh: wh_full,
                energy_design_wh: wh_design,
                charge_now_mah: c_now.map(|c| (c as f64 / 1000.0).round() as i64),
                charge_full_mah: c_full.map(|c| (c as f64 / 1000.0).round() as i64),
                charge_design_mah: c_design.map(|c| (c as f64 / 1000.0).round() as i64),
                voltage_v,
                design_voltage_v: design_v,
                power_watts: round_n(bat_watts, 1),
                cycle_count: read_int(ps_dir.join("cycle_count")),
            };
        }
    }

    let apu_w = apu_watts.map(|w| round_n(w, 1)).unwrap_or(0.0);
    let cap_str = bat_capacity
        .map(|c| format!("{c}%"))
        .unwrap_or_else(|| "--%".to_string());

    let (display_watts, source_label, subtitle) = if !bat_present {
        (
            apu_w,
            "Daya Paket (AC Desktop)".to_string(),
            "Sumber daya listrik langsung (tanpa baterai)".to_string(),
        )
    } else if bat_status == "Discharging" && !ac_online {
        let dw = if bat_watts > 0.0 { round_n(bat_watts, 1) } else { apu_w };
        (
            dw,
            "Total Laptop (Baterai)".to_string(),
            format!("Pakai Baterai ({cap_str}) · Paket {apu_w:.1} W"),
        )
    } else {
        let sub = if bat_status == "Charging" && bat_watts > 0.2 {
            format!("AC Aktif · Mengisi +{:.1} W ({cap_str})", bat_watts)
        } else {
            format!("AC Aktif · Baterai {cap_str}")
        };
        (apu_w, "Daya Paket (Charger AC)".to_string(), sub)
    };

    PowerMetrics {
        display_watts,
        apu_watts: apu_w,
        battery_watts: round_n(bat_watts, 1),
        ac_online,
        battery_status: bat_status,
        battery_percent: bat_capacity,
        source_label,
        subtitle,
        battery: bat_info,
    }
}
