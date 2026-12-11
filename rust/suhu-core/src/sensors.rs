//! Hardware temperature & hwmon sensor scanner matching sensor_reader.py schema.

use crate::cpu::{detect_cpu_model_short, CpuMetrics, CpuReader};
use crate::gpu::{detect_gpu_name, read_gpu_metrics, read_nvidia_smi_fallback, GpuMetrics};
use crate::json::Json;
use crate::memory::{read_memory_and_swap, MemoryMetrics};
use crate::power::{read_power_metrics, PowerMetrics};
use crate::util::{list_prefixed_dirs, local_hms, read_int, read_text, round_n, status_for_temp, unix_timestamp_secs};

#[derive(Clone, Debug)]
pub struct SensorEntry {
    pub id: String,
    pub category: String,
    pub name: String,
    pub short_name: String,
    pub driver: String,
    pub temp_c: f64,
    pub warn_c: f64,
    pub crit_c: f64,
    pub status: String,
    pub subtitle: String,
    pub extra: Vec<(String, Json)>,
    pub priority: u32,
}

impl SensorEntry {
    pub fn to_json(&self) -> Json {
        Json::Object(vec![
            ("id".into(), Json::Str(self.id.clone())),
            ("category".into(), Json::Str(self.category.clone())),
            ("name".into(), Json::Str(self.name.clone())),
            ("short_name".into(), Json::Str(self.short_name.clone())),
            ("driver".into(), Json::Str(self.driver.clone())),
            ("temp_c".into(), Json::Float(self.temp_c)),
            ("warn_c".into(), Json::Float(self.warn_c)),
            ("crit_c".into(), Json::Float(self.crit_c)),
            ("status".into(), Json::Str(self.status.clone())),
            ("subtitle".into(), Json::Str(self.subtitle.clone())),
            ("extra".into(), Json::Object(self.extra.clone())),
            ("priority".into(), Json::UInt(self.priority as u64)),
        ])
    }
}

pub struct Snapshot {
    pub timestamp: f64,
    pub time_str: String,
    pub cpu_temp: Option<f64>,
    pub gpu_temp: Option<f64>,
    pub max_temp: f64,
    pub overall_status: String,
    pub cpu: CpuMetrics,
    pub gpu: GpuMetrics,
    pub power: PowerMetrics,
    pub memory: MemoryMetrics,
    pub sensors: Vec<SensorEntry>,
}

impl Snapshot {
    pub fn to_json(&self, processes: Option<&[crate::procs::ProcessEntry]>) -> Json {
        let mut fields = vec![
            ("timestamp".into(), Json::Float(self.timestamp)),
            ("time_str".into(), Json::Str(self.time_str.clone())),
            ("cpu_temp".into(), Json::opt_f64(self.cpu_temp)),
            ("gpu_temp".into(), Json::opt_f64(self.gpu_temp)),
            ("max_temp".into(), Json::Float(self.max_temp)),
            ("overall_status".into(), Json::Str(self.overall_status.clone())),
            ("cpu".into(), self.cpu.to_json()),
            ("gpu".into(), self.gpu.to_json()),
            ("power".into(), self.power.to_json()),
            ("memory".into(), self.memory.to_json()),
            (
                "sensors".into(),
                Json::Array(self.sensors.iter().map(SensorEntry::to_json).collect()),
            ),
        ];
        if let Some(procs) = processes {
            fields.push((
                "processes".into(),
                Json::Array(procs.iter().map(crate::procs::ProcessEntry::to_json).collect()),
            ));
        }
        Json::Object(fields)
    }
}

pub struct SystemMonitor {
    cpu_reader: CpuReader,
    cpu_model: String,
    gpu_name_cache: Option<String>,
}

impl SystemMonitor {
    pub fn new() -> Self {
        Self {
            cpu_reader: CpuReader::new(),
            cpu_model: detect_cpu_model_short(),
            gpu_name_cache: None,
        }
    }

    pub fn read_all(&mut self) -> Snapshot {
        let mut sensors: Vec<SensorEntry> = Vec::new();
        let hwmon_dirs = list_prefixed_dirs("/sys/class/hwmon", "hwmon");

        let mut nvme_index = 0u32;
        let mut apu_power_w = None;
        let mut gpu_power_w = None;
        let mut gpu_power_label = None;
        let mut gpu_freq_mhz = None;
        let mut gpu_driver = String::new();
        let mut gpu_slot: Option<String> = None;

        for hwdir in hwmon_dirs {
            let Some(driver) = read_text(hwdir.join("name")).filter(|s| !s.is_empty()) else {
                continue;
            };

            if matches!(driver.as_str(), "k10temp" | "zenpower" | "coretemp") {
                let Some(t_milli) = read_int(hwdir.join("temp1_input")) else { continue };
                let temp_c = round_n(t_milli as f64 / 1000.0, 1);
                let label = read_text(hwdir.join("temp1_label")).unwrap_or_else(|| "CPU".into());
                sensors.push(SensorEntry {
                    id: "cpu".into(),
                    category: "CPU".into(),
                    name: format!("CPU ({})", self.cpu_model),
                    short_name: "CPU".into(),
                    driver,
                    temp_c,
                    warn_c: 75.0,
                    crit_c: 90.0,
                    status: status_for_temp(temp_c, 75.0, 90.0).into(),
                    subtitle: format!("Sensor {label}"),
                    extra: vec![],
                    priority: 10,
                });
            } else if matches!(driver.as_str(), "amdgpu" | "nouveau") {
                let Some(t_milli) = read_int(hwdir.join("temp1_input")) else { continue };
                let temp_c = round_n(t_milli as f64 / 1000.0, 1);
                let power_uw = read_int(hwdir.join("power1_input"))
                    .or_else(|| read_int(hwdir.join("power1_average")));
                let p_lbl = read_text(hwdir.join("power1_label")).unwrap_or_else(|| "GPU".into());
                let freq_hz = read_int(hwdir.join("freq1_input"));

                if let Some(uevent) = read_text(hwdir.join("device/uevent")) {
                    for line in uevent.lines() {
                        if let Some(slot) = line.strip_prefix("PCI_SLOT_NAME=") {
                            gpu_slot = Some(slot.trim().to_string());
                        }
                    }
                }
                gpu_driver = driver.clone();

                gpu_power_w = power_uw.map(|p| round_n(p as f64 / 1_000_000.0, 1));
                gpu_power_label = Some(p_lbl.clone());
                apu_power_w = gpu_power_w;
                gpu_freq_mhz = freq_hz.map(|f| (f as f64 / 1_000_000.0).round() as u64);

                let gpu_name = detect_gpu_name(gpu_slot.as_deref(), &driver, &mut self.gpu_name_cache);
                let mut parts = vec![gpu_name.clone()];
                if let Some(pw) = gpu_power_w {
                    parts.push(format!("{pw} W ({p_lbl})"));
                }
                if let Some(fm) = gpu_freq_mhz {
                    parts.push(format!("{fm} MHz"));
                }

                sensors.push(SensorEntry {
                    id: "gpu".into(),
                    category: "GPU".into(),
                    name: format!("GPU ({gpu_name})"),
                    short_name: "GPU".into(),
                    driver,
                    temp_c,
                    warn_c: 75.0,
                    crit_c: 90.0,
                    status: status_for_temp(temp_c, 75.0, 90.0).into(),
                    subtitle: parts.join(" · "),
                    extra: vec![
                        ("power_w".into(), Json::opt_f64(gpu_power_w)),
                        ("power_label".into(), Json::Str(p_lbl)),
                        ("freq_mhz".into(), Json::opt_u64(gpu_freq_mhz)),
                    ],
                    priority: 20,
                });
            } else if driver == "nvme" {
                let Some(t_milli) = read_int(hwdir.join("temp1_input")) else { continue };
                nvme_index += 1;
                let temp_c = round_n(t_milli as f64 / 1000.0, 1);
                let model = read_text(hwdir.join("device/model"))
                    .unwrap_or_else(|| format!("NVMe {nvme_index}"));
                let model_clean = model.split_whitespace().collect::<Vec<_>>().join(" ");

                let max_milli = read_int(hwdir.join("temp1_max"));
                let crit_milli = read_int(hwdir.join("temp1_crit"));
                let warn_c = max_milli
                    .filter(|&m| m > 40_000 && m < 150_000)
                    .map(|m| round_n(m as f64 / 1000.0, 1))
                    .unwrap_or(70.0);
                let crit_c = crit_milli
                    .filter(|&m| m > 45_000 && m < 160_000)
                    .map(|m| round_n(m as f64 / 1000.0, 1))
                    .unwrap_or(85.0);
                let ui_warn_c = warn_c.min(65.0);
                let ui_crit_c = crit_c.min(80.0);

                let mut sub_temps = Vec::new();
                for idx in [2, 3, 4] {
                    if let Some(sub_val) = read_int(hwdir.join(format!("temp{idx}_input"))) {
                        let sub_lbl = read_text(hwdir.join(format!("temp{idx}_label")))
                            .unwrap_or_else(|| format!("S{idx}"));
                        sub_temps.push(format!("{sub_lbl}: {:.1}°C", sub_val as f64 / 1000.0));
                    }
                }
                let subtitle = if sub_temps.is_empty() {
                    format!("Composite (Batas {crit_c:.0}°C)")
                } else {
                    sub_temps.join(" · ")
                };

                let short_model = model_clean
                    .split_whitespace()
                    .next()
                    .map(|s| s.to_string())
                    .unwrap_or_else(|| format!("SSD {nvme_index}"));

                sensors.push(SensorEntry {
                    id: format!("nvme{nvme_index}"),
                    category: "SSD".into(),
                    name: format!("SSD {model_clean}"),
                    short_name: format!("SSD ({short_model})"),
                    driver,
                    temp_c,
                    warn_c: ui_warn_c,
                    crit_c: ui_crit_c,
                    status: status_for_temp(temp_c, ui_warn_c, ui_crit_c).into(),
                    subtitle,
                    extra: vec![
                        ("model".into(), Json::Str(model_clean)),
                        ("hw_crit_c".into(), Json::Float(crit_c)),
                    ],
                    priority: 30 + nvme_index,
                });
            } else if driver.starts_with("mt7921")
                || driver.contains("wifi")
                || driver.contains("iwlwifi")
                || driver.contains("ath")
            {
                let Some(t_milli) = read_int(hwdir.join("temp1_input")) else { continue };
                let temp_c = round_n(t_milli as f64 / 1000.0, 1);
                let chip = if driver.starts_with("mt7921") {
                    "MediaTek MT7921"
                } else {
                    &driver
                };
                sensors.push(SensorEntry {
                    id: "wifi".into(),
                    category: "Wi-Fi".into(),
                    name: format!("Wi-Fi ({chip})"),
                    short_name: "Wi-Fi".into(),
                    driver: driver.clone(),
                    temp_c,
                    warn_c: 65.0,
                    crit_c: 80.0,
                    status: status_for_temp(temp_c, 65.0, 80.0).into(),
                    subtitle: format!("Adapter {driver}"),
                    extra: vec![],
                    priority: 50,
                });
            } else {
                let Some(t_milli) = read_int(hwdir.join("temp1_input")) else { continue };
                let temp_c = round_n(t_milli as f64 / 1000.0, 1);
                sensors.push(SensorEntry {
                    id: format!("other_{driver}"),
                    category: "Lainnya".into(),
                    name: driver.to_ascii_uppercase(),
                    short_name: driver.clone(),
                    driver: driver.clone(),
                    temp_c,
                    warn_c: 70.0,
                    crit_c: 85.0,
                    status: status_for_temp(temp_c, 70.0, 85.0).into(),
                    subtitle: format!("Sensor {driver}"),
                    extra: vec![],
                    priority: 90,
                });
            }
        }

        if !sensors.iter().any(|s| s.id == "gpu") {
            if let Some(nv) = read_nvidia_smi_fallback() {
                if let Some(temp_c) = nv.temp_c {
                    let pw_str = nv.power_w.map(|w| format!("{w}")).unwrap_or_else(|| "--".into());
                    let fm_str = nv.freq_mhz.map(|f| format!("{f}")).unwrap_or_else(|| "--".into());
                    sensors.push(SensorEntry {
                        id: "gpu".into(),
                        category: "GPU".into(),
                        name: format!("GPU ({})", nv.name),
                        short_name: "GPU".into(),
                        driver: "nvidia".into(),
                        temp_c,
                        warn_c: 78.0,
                        crit_c: 90.0,
                        status: status_for_temp(temp_c, 78.0, 90.0).into(),
                        subtitle: format!("{} · {pw_str} W · {fm_str} MHz", nv.name),
                        extra: vec![
                            ("power_w".into(), Json::opt_f64(nv.power_w)),
                            ("freq_mhz".into(), Json::opt_u64(nv.freq_mhz)),
                        ],
                        priority: 20,
                    });
                }
            }
        }

        sensors.sort_by_key(|s| s.priority);

        let cpu_temp = sensors.iter().find(|s| s.id == "cpu").map(|s| s.temp_c);
        let gpu_temp = sensors.iter().find(|s| s.id == "gpu").map(|s| s.temp_c);
        let max_temp = sensors.iter().map(|s| s.temp_c).fold(0.0f64, f64::max);

        let overall_status = if sensors.iter().any(|s| s.status == "hot") {
            "hot"
        } else if sensors.iter().any(|s| s.status == "warm") {
            "warm"
        } else {
            "normal"
        }
        .to_string();

        let cpu = self.cpu_reader.read();
        let gpu = read_gpu_metrics(
            gpu_freq_mhz,
            gpu_power_w,
            gpu_power_label.as_deref(),
            &gpu_driver,
            gpu_slot.as_deref(),
            &mut self.gpu_name_cache,
        );
        let memory = read_memory_and_swap();
        let power = read_power_metrics(apu_power_w);

        Snapshot {
            timestamp: unix_timestamp_secs(),
            time_str: local_hms(),
            cpu_temp,
            gpu_temp,
            max_temp,
            overall_status,
            cpu,
            gpu,
            power,
            memory,
            sensors,
        }
    }
}
