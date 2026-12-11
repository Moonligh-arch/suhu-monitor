# Pemantau Suhu & Sistem Universal (Versi Python & Versi Rust)

Aplikasi desktop *real-time* (beserta CLI dan widget panel KDE Plasma 6) untuk memantau beban CPU per-thread, utilitas & daya GPU, kesehatan baterai, memori, suhu hardware, dan seluruh proses aktif di Linux secara universal.

Tersedia dalam **dua implementasi**:
- **Versi Python (`suhu_app.py` + `sensor_reader.py`)** — GUI PyQt6 + System Tray + widget `plasmoid/` KDE Plasma 6.
- **Versi Rust (`rust/`)** — Binary native hemat RAM (`suhu-core` / `suhu-sensor` CLI `~2.5 MB` RAM & `suhu-gui` desktop via `eframe`/`egui`), tanpa runtime Python.

## Fitur Utama (4 Halaman Slide Sidebar)

1. **Ringkasan *(Command Center)*:**
  - **Hero Gauge CPU & GPU:** Beban `%`, suhu `°C`, frekuensi (`GHz` / `MHz`), jumlah core fisik & thread aktif, nama GPU terdeteksi otomatis, **daya GPU/APU (`Watt`)**, serta pemakaian VRAM.
  - **Beban & Frekuensi Per-Thread CPU:** Grid langsung seluruh thread (`T0`..`Tn`) beserta `%` dan `GHz` masing-masing.
  - **Daya & Kesehatan Baterai:** Konsumsi daya (`Watt`), status AC/baterai, **persentase kesehatan baterai**, kapasitas energi **`Wh` (saat ini / penuh / desain)**, `mAh`, voltase (`V`), siklus pengisian, serta mode AC otomatis jika sistem tidak memiliki baterai.
  - **Ringkasan Memori & Thermal:** Status cepat RAM, VRAM + GTT, Swap Disk, ZRAM, dan suhu semua sensor.

2. **Thermal & Grafik:**
- Kartu suhu hardware lengkap (CPU, GPU, SSD NVMe, Wi-Fi, dan sensor lain yang terdeteksi) dengan catatan **Min / Max** serta status **AMAN / HANGAT / PANAS**.
  - Grafik riwayat suhu **60 detik** penuh area.

3. **Memori & Proses:**
- Rincian **RAM Sistem**, **VRAM + GTT Shared**, **Swap File**, dan **ZRAM** (termasuk pemakaian RAM fisik aktual & rasio kompresi).
  - Tabel **100% proses aktif di `/proc`** lengkap dengan pencarian, pengurutan per kolom, dan opsi **"Gabungkan per nama aplikasi"**.

4. **Tema & Warna:**
- **5 Preset Bawaan:** *Steel Storm Blue* (default), *Deep Midnight Blue*, *Nord Frost*, *KDE Breeze Dark*, dan *Carbon Graphite Pro*.
  - **Kustomisasi Warna:** Ubah warna tiap komponen UI maupun garis grafik secara langsung (tersimpan otomatis ke `~/.config/suhu-monitor/theme.json`).

## Kebutuhan Sistem

- Linux dengan `/proc` dan `/sys/class/hwmon`
- **Versi Python:** Python 3 + `PyQt6` (untuk GUI desktop)
- **Versi Rust:** `cargo` / `rustc` (hanya saat compile; binary release berjalan mandiri tanpa runtime tambahan)
- Opsional: `pciutils` (`lspci`) untuk deteksi nama GPU via PCI dan `nvidia-smi` untuk kartu grafis NVIDIA

## Cara Menjalankan

### Versi Python (PyQt6)
```bash
# Buka Aplikasi Desktop GUI
./suhu_app.py

# Jalankan langsung di System Tray
./suhu_app.py --minimized

# Uji inisialisasi UI cepat (smoke test)
./suhu_app.py --smoke-test

# Cek ringkasan lengkap di Terminal
./sensor_reader.py

# Cek lengkap beserta tabel seluruh proses di Terminal
./sensor_reader.py --processes

# Keluaran format JSON (dipakai juga oleh widget panel di folder plasmoid/)
./sensor_reader.py --json
```

### Versi Rust Native (`rust/`)
```bash
cd rust
cargo build --release --workspace

# Buka Aplikasi Desktop GUI (Pemantau Suhu Rust)
./target/release/suhu-gui

# CLI cepat (~2.5 MB peak RAM) & kompatibel JSON dengan sensor_reader.py
./target/release/suhu-sensor
./target/release/suhu-sensor --watch
./target/release/suhu-sensor --json --processes
```
