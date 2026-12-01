# Pemantau Sistem Lengkap: Utilitas, Daya, Memori & Suhu (KDE Plasma 6 + PyQt6)

Aplikasi desktop & widget panel untuk memantau seluruh metrik penting laptop AMD Ryzen + Radeon Graphics di KDE Plasma 6 secara *real-time*:

1. **Bagian Paling Atas — Utilitas, Daya & Memori Sistem:**
   - **Utility CPU:** Persentase beban CPU *real-time* + frekuensi rata-rata & puncak GHz (`AMD Ryzen 5 6600H`, 12 Thread).
   - **Utility GPU:** Persentase beban `amdgpu` (`gpu_busy_percent`) + clock MHz (`Radeon 680M`).
   - **Daya Laptop (Watt):** Otomatis menampilkan total konsumsi seluruh laptop dari sensor baterai saat *unplugged*, atau daya chip APU (`PPT`) beserta watt pengisian baterai saat colok *charger* AC.
   - **RAM Sistem:** Terpakai vs total & sisa RAM tersedia.
   - **VRAM GPU:** Pemakaian VRAM *dedicated* (`2.00 GB`) beserta memori *GTT Shared* (`6.44 GB`).
   - **Swap File (Disk):** Pemakaian `/swap.img` terpisah dari ZRAM.
   - **ZRAM (Terkompresi):** Pemakaian `/dev/zram0` lengkap dengan ukuran RAM fisik aktual yang terpakai dan rasio kompresinya (mis. `3.8x`).

2. **Bagian Tengah — Pemantau Suhu Hardware & Grafik 60 Detik:**
   - Kartu suhu CPU, GPU, kedua SSD NVMe, dan Wi-Fi + catatan **Min / Max** + grafik garis *real-time*.

3. **Bagian Bawah — Daftar Seluruh Proses Pengguna RAM & Swap:**
   - Menampilkan **100% seluruh proses aktif di `/proc`** tanpa pengecualian, lengkap dengan pencarian, klik judul kolom untuk mengurutkan, dan centang opsional **"Gabungkan per nama aplikasi"**.

## Cara Menjalankan

```bash
# Buka Aplikasi Desktop GUI
./suhu_app.py

# Cek ringkasan lengkap di Terminal
./sensor_reader.py

# Cek lengkap beserta tabel seluruh proses di Terminal
./sensor_reader.py --processes
```
