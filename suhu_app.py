#!/usr/bin/env python3
"""
Aplikasi Desktop Pemantau Sistem Lengkap (PyQt6) untuk KDE Plasma:
1. Bagian Paling Atas: Utilitas CPU, Utilitas GPU, Daya Laptop (Watt), RAM, VRAM (+ GTT),
   Swap File (/swap.img), dan ZRAM (+ Rasio Kompresi & Fisik RAM)
2. Bagian Tengah: Kartu Suhu Hardware (CPU, GPU, 2x SSD NVMe, Wi-Fi) + Grafik Riwayat 60 Detik
3. Bagian Bawah: Tabel Pemakaian RAM & Swap untuk 100% seluruh proses sistem tanpa terkecuali
"""

from __future__ import annotations

import argparse
import collections
import sys
from typing import Any

from PyQt6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPointF,
    QRectF,
    Qt,
    QTimer,
)
from PyQt6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QSystemTrayIcon,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from sensor_reader import (
    format_mem_kb,
    read_all_processes_memory,
    read_all_sensors,
)

SINGLE_INSTANCE_KEY = "moonlight-suhu-monitor-ipc"

SENSOR_PALETTE: dict[str, str] = {
    "cpu": "#38bdf8",    # Sky Blue
    "gpu": "#a78bfa",    # Violet
    "nvme1": "#34d399",  # Emerald
    "nvme2": "#fbbf24",  # Amber
    "wifi": "#f472b6",   # Pink
}

STATUS_COLORS: dict[str, tuple[str, str]] = {
    "normal": ("#10b981", "AMAN"),
    "warm": ("#f59e0b", "HANGAT"),
    "hot": ("#ef4444", "PANAS"),
}


def make_temp_tray_icon(temp_c: float, status: str) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    bg_hex = STATUS_COLORS.get(status, STATUS_COLORS["normal"])[0]
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(bg_hex))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)

    painter.setPen(QColor("#0f172a"))
    font = QFont("Sans Serif", 22, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(QRectF(0, 2, 64, 42), Qt.AlignmentFlag.AlignCenter, f"{int(round(temp_c))}°")

    sub_font = QFont("Sans Serif", 10, QFont.Weight.Bold)
    painter.setFont(sub_font)
    painter.drawText(QRectF(0, 38, 64, 22), Qt.AlignmentFlag.AlignCenter, "CPU")

    painter.end()
    return QIcon(pix)


class MetricTile(QFrame):
    """Kartu ringkas untuk metrik bagian atas (CPU%, GPU%, Watt, RAM, VRAM, Swap File, ZRAM)."""

    def __init__(self, title: str, accent_hex: str) -> None:
        super().__init__()
        self.default_accent = accent_hex
        self.setObjectName("metricTile")
        self.setStyleSheet(
            """
            QFrame#metricTile {
                background-color: #1b2232;
                border: 1px solid #2a344a;
                border-radius: 10px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {accent_hex}; font-size: 11px;")
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: 600;")
        self.right_tag = QLabel("")
        self.right_tag.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")

        top_row.addWidget(self.dot)
        top_row.addWidget(self.title_lbl, 1)
        top_row.addWidget(self.right_tag)
        layout.addLayout(top_row)

        self.value_lbl = QLabel("--")
        self.value_lbl.setStyleSheet("color: #f8fafc; font-size: 19px; font-weight: 700;")
        layout.addWidget(self.value_lbl)

        self.sub_lbl = QLabel("")
        self.sub_lbl.setStyleSheet("color: #94a3b8; font-size: 10px;")
        layout.addWidget(self.sub_lbl)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(5)
        self.bar_bg.setStyleSheet("background-color: #0f172a; border-radius: 2px;")
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(5)
        self._ratio = 0.0
        self._bar_color = accent_hex
        layout.addWidget(self.bar_bg)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._update_bar()

    def _update_bar(self) -> None:
        w = max(5, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 5)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_color}; border-radius: 2px;")

    def update_metric(
        self,
        main_value: str,
        right_tag: str,
        subtitle: str,
        ratio: float,
        bar_color: str | None = None,
    ) -> None:
        self.value_lbl.setText(main_value)
        self.right_tag.setText(right_tag)
        self.sub_lbl.setText(subtitle)
        self._ratio = max(0.03, min(1.0, ratio))
        self._bar_color = bar_color or self.default_accent
        self.right_tag.setStyleSheet(f"color: {self._bar_color}; font-size: 11px; font-weight: 700;")
        self._update_bar()


class SystemOverviewPanel(QWidget):
    """Panel bagian paling atas (di atas pemantau suhu) untuk utilitas, memori, & daya laptop."""

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 2)
        layout.setSpacing(6)

        sec_lbl = QLabel("Utilitas, Daya & Memori Sistem")
        sec_lbl.setStyleSheet("color: #e2e8f0; font-size: 13px; font-weight: 700;")
        layout.addWidget(sec_lbl)

        # Baris 1: CPU Util, GPU Util, Daya Laptop (Watt), RAM Sistem
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.cpu_tile = MetricTile("Utility CPU", "#38bdf8")
        self.gpu_tile = MetricTile("Utility GPU", "#a78bfa")
        self.pwr_tile = MetricTile("Daya Laptop", "#34d399")
        self.ram_tile = MetricTile("RAM Sistem", "#60a5fa")
        for t in (self.cpu_tile, self.gpu_tile, self.pwr_tile, self.ram_tile):
            row1.addWidget(t, 1)
        layout.addLayout(row1)

        # Baris 2: VRAM GPU, Swap File, ZRAM
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.vram_tile = MetricTile("VRAM (Radeon 680M)", "#c084fc")
        self.swap_tile = MetricTile("Swap File (Disk)", "#fbbf24")
        self.zram_tile = MetricTile("ZRAM (Terkompresi)", "#2dd4bf")
        for t in (self.vram_tile, self.swap_tile, self.zram_tile):
            row2.addWidget(t, 1)
        layout.addLayout(row2)

    @staticmethod
    def _usage_color(pct: float, base_hex: str) -> str:
        if pct >= 90.0:
            return "#ef4444"
        if pct >= 75.0:
            return "#f59e0b"
        return base_hex

    def update_overview(self, data: dict[str, Any]) -> None:
        cpu = data.get("cpu", {})
        gpu = data.get("gpu", {})
        pwr = data.get("power", {})
        mem = data.get("memory", {})

        # 1. Utility CPU
        cpu_pct = float(cpu.get("percent", 0.0))
        avg_ghz = cpu.get("avg_ghz")
        max_ghz = cpu.get("max_ghz")
        ghz_info = f"{avg_ghz:.2f} GHz (Maks {max_ghz:.2f} GHz)" if avg_ghz else ""
        self.cpu_tile.update_metric(
            main_value=f"{cpu_pct:.1f}%",
            right_tag=f"{cpu.get('threads', 0)} Thread",
            subtitle=f"{cpu.get('model', 'CPU')} · {ghz_info}",
            ratio=cpu_pct / 100.0,
            bar_color=self._usage_color(cpu_pct, "#38bdf8"),
        )

        # 2. Utility GPU
        gpu_pct = float(gpu.get("busy_percent", 0))
        gpu_mhz = gpu.get("freq_mhz")
        mhz_str = f"{gpu_mhz} MHz" if gpu_mhz is not None else "-- MHz"
        self.gpu_tile.update_metric(
            main_value=f"{gpu_pct:.0f}%",
            right_tag=mhz_str,
            subtitle="AMD Radeon 680M Graphics",
            ratio=gpu_pct / 100.0,
            bar_color=self._usage_color(gpu_pct, "#a78bfa"),
        )

        # 3. Daya Laptop (Watt)
        watts = float(pwr.get("display_watts", 0.0))
        ac_tag = "AC Aktif" if pwr.get("ac_online") else "Baterai"
        # Skala bar 0 - 65 W (TDP puncak seri Ryzen H laptop)
        pwr_ratio = min(1.0, watts / 65.0)
        pwr_col = "#ef4444" if watts >= 50.0 else ("#f59e0b" if watts >= 32.0 else "#34d399")
        self.pwr_tile.title_lbl.setText(pwr.get("source_label", "Daya Laptop"))
        self.pwr_tile.update_metric(
            main_value=f"{watts:.1f} W",
            right_tag=ac_tag,
            subtitle=pwr.get("subtitle", ""),
            ratio=pwr_ratio,
            bar_color=pwr_col,
        )

        # 4. RAM Sistem
        ram_pct = float(mem.get("percent", 0.0))
        self.ram_tile.update_metric(
            main_value=f"{mem.get('used_gb', 0.0):.2f} / {mem.get('total_gb', 0.0):.2f} GB",
            right_tag=f"{ram_pct:.1f}%",
            subtitle=f"Tersedia {mem.get('available_gb', 0.0):.2f} GB untuk aplikasi",
            ratio=ram_pct / 100.0,
            bar_color=self._usage_color(ram_pct, "#60a5fa"),
        )

        # 5. VRAM GPU (+ GTT Shared)
        vram_pct = float(gpu.get("vram_percent", 0.0))
        self.vram_tile.update_metric(
            main_value=f"{gpu.get('vram_used_gb', 0.0):.2f} / {gpu.get('vram_total_gb', 0.0):.2f} GB",
            right_tag=f"{vram_pct:.1f}%",
            subtitle=f"GTT Shared: {gpu.get('gtt_used_gb', 0.0):.2f} / {gpu.get('gtt_total_gb', 0.0):.2f} GB ({gpu.get('gtt_percent', 0.0):.0f}%)",
            ratio=vram_pct / 100.0,
            bar_color=self._usage_color(vram_pct, "#c084fc"),
        )

        # 6. Swap File (Disk)
        if mem.get("swapfile_active"):
            sf_pct = float(mem.get("swapfile_percent", 0.0))
            self.swap_tile.update_metric(
                main_value=f"{mem.get('swapfile_used_gb', 0.0):.2f} / {mem.get('swapfile_total_gb', 0.0):.2f} GB",
                right_tag=f"{sf_pct:.1f}%",
                subtitle=f"Lokasi: {mem.get('swapfile_name', '/swap.img')}",
                ratio=sf_pct / 100.0,
                bar_color=self._usage_color(sf_pct, "#fbbf24"),
            )
        else:
            self.swap_tile.update_metric("Tidak Aktif", "0%", "Tidak ada swap file disk", 0.03, "#64748b")

        # 7. ZRAM
        if mem.get("zram_active"):
            zr_pct = float(mem.get("zram_percent", 0.0))
            phys_gb = mem.get("zram_phys_ram_gb", 0.0)
            ratio_x = mem.get("zram_ratio", 1.0)
            self.zram_tile.update_metric(
                main_value=f"{mem.get('zram_used_gb', 0.0):.2f} / {mem.get('zram_total_gb', 0.0):.2f} GB",
                right_tag=f"Rasio {ratio_x:.1f}x",
                subtitle=f"Hanya pakai RAM fisik {phys_gb:.2f} GB ({mem.get('zram_name', '/dev/zram0')})",
                ratio=zr_pct / 100.0,
                bar_color="#2dd4bf",
            )
        else:
            self.zram_tile.update_metric("Tidak Aktif", "0%", "Modul ZRAM tidak aktif", 0.03, "#64748b")


class SensorCard(QFrame):
    def __init__(self, accent_hex: str) -> None:
        super().__init__()
        self.accent_hex = accent_hex
        self.setObjectName("sensorCard")
        self.setStyleSheet(
            """
            QFrame#sensorCard {
                background-color: #1b2232;
                border: 1px solid #2a344a;
                border-radius: 10px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(5)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {accent_hex}; font-size: 11px;")
        self.title_lbl = QLabel("--")
        self.title_lbl.setStyleSheet("color: #f1f5f9; font-size: 12px; font-weight: 600;")

        self.badge_lbl = QLabel("AMAN")
        self.badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_lbl.setFixedHeight(18)

        top_row.addWidget(self.dot)
        top_row.addWidget(self.title_lbl, 1)
        top_row.addWidget(self.badge_lbl)
        layout.addLayout(top_row)

        mid_row = QHBoxLayout()
        self.temp_lbl = QLabel("--.-°C")
        self.temp_lbl.setStyleSheet("color: #f8fafc; font-size: 21px; font-weight: 700;")

        self.minmax_lbl = QLabel("Min --°\nMax --°")
        self.minmax_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.minmax_lbl.setStyleSheet("color: #94a3b8; font-size: 10px;")

        mid_row.addWidget(self.temp_lbl)
        mid_row.addStretch(1)
        mid_row.addWidget(self.minmax_lbl)
        layout.addLayout(mid_row)

        self.sub_lbl = QLabel("")
        self.sub_lbl.setStyleSheet("color: #94a3b8; font-size: 10px;")
        layout.addWidget(self.sub_lbl)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(5)
        self.bar_bg.setStyleSheet("background-color: #0f172a; border-radius: 2px;")
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(5)
        self._ratio = 0.0
        self._bar_color = "#10b981"
        layout.addWidget(self.bar_bg)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._update_bar_geometry()

    def _update_bar_geometry(self) -> None:
        w = max(5, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 5)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_color}; border-radius: 2px;")

    def update_sensor(self, sensor: dict[str, Any], min_c: float, max_c: float) -> None:
        temp_c = float(sensor["temp_c"])
        status = sensor.get("status", "normal")
        status_hex, status_text = STATUS_COLORS.get(status, STATUS_COLORS["normal"])

        self.title_lbl.setText(sensor["short_name"] if len(sensor["name"]) > 22 else sensor["name"])
        self.setToolTip(f"{sensor['name']}\n{sensor.get('subtitle', '')}")
        self.temp_lbl.setText(f"{temp_c:.1f}°C")
        self.sub_lbl.setText(sensor.get("subtitle", ""))
        self.minmax_lbl.setText(f"Min {min_c:.0f}°C\nMax {max_c:.0f}°C")

        self.badge_lbl.setText(f" {status_text} ")
        self.badge_lbl.setStyleSheet(
            f"""
            background-color: {status_hex}26;
            color: {status_hex};
            border: 1px solid {status_hex}66;
            border-radius: 4px;
            font-size: 9px;
            font-weight: 700;
            padding: 0 4px;
            """
        )

        self._ratio = max(0.05, min(1.0, temp_c / 100.0))
        self._bar_color = status_hex
        self._update_bar_geometry()


class HistoryChartWidget(QWidget):
    def __init__(self, max_points: int = 60) -> None:
        super().__init__()
        self.max_points = max_points
        self.series: dict[str, collections.deque[float]] = {}
        self.labels: dict[str, str] = {}
        self.colors: dict[str, str] = {}
        self.setMinimumHeight(135)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def push_sample(self, sensors: list[dict[str, Any]]) -> None:
        for idx, s in enumerate(sensors):
            sid = s["id"]
            if sid not in self.series:
                self.series[sid] = collections.deque(maxlen=self.max_points)
            self.series[sid].append(float(s["temp_c"]))
            self.labels[sid] = s["short_name"]
            fallback = ["#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#f472b6", "#fb7185"][idx % 6]
            self.colors[sid] = SENSOR_PALETTE.get(sid, fallback)
        self.update()

    def clear_history(self) -> None:
        for dq in self.series.values():
            dq.clear()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor("#2a344a"), 1))
        painter.setBrush(QColor("#1b2232"))
        painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

        painter.setPen(QColor("#f1f5f9"))
        title_font = QFont("Sans Serif", 10, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.drawText(
            QRectF(14, 8, 260, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Grafik Riwayat Suhu (60 detik)",
        )

        legend_font = QFont("Sans Serif", 9, QFont.Weight.Normal)
        painter.setFont(legend_font)
        lx = rect.width() - 14
        for sid in reversed(list(self.series.keys())):
            lbl = self.labels.get(sid, sid)
            col = QColor(self.colors.get(sid, "#38bdf8"))
            text_w = painter.fontMetrics().horizontalAdvance(lbl) + 22
            lx -= text_w
            if lx < 240:
                break
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(lx + 5, 17), 4.0, 4.0)
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(
                QRectF(lx + 13, 8, text_w, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )

        plot_left = 44.0
        plot_right = float(rect.width() - 16)
        plot_top = 32.0
        plot_bottom = float(rect.height() - 20)
        plot_w = max(10.0, plot_right - plot_left)
        plot_h = max(10.0, plot_bottom - plot_top)

        all_vals = [v for dq in self.series.values() for v in dq]
        y_min = 30.0
        y_max = 90.0
        if all_vals:
            y_min = max(0.0, float((int(min(all_vals)) // 10) * 10 - 5))
            y_max = max(y_min + 25.0, float(((int(max(all_vals)) // 10) + 2) * 10))

        grid_font = QFont("Sans Serif", 8)
        painter.setFont(grid_font)
        steps = 3
        for i in range(steps + 1):
            frac = i / steps
            val = y_max - frac * (y_max - y_min)
            y = plot_top + frac * plot_h
            pen = QPen(QColor("#293548"), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(plot_left, y), QPointF(plot_right, y))

            painter.setPen(QColor("#64748b"))
            painter.drawText(
                QRectF(4, y - 8, plot_left - 8, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{val:.0f}°C",
            )

        for sid, dq in self.series.items():
            pts = list(dq)
            if not pts:
                continue
            col = QColor(self.colors.get(sid, "#38bdf8"))
            path = QPainterPath()
            denom = max(1, self.max_points - 1)
            offset = self.max_points - len(pts)

            for idx, temp_val in enumerate(pts):
                x = plot_left + ((offset + idx) / denom) * plot_w
                norm = (temp_val - y_min) / max(1.0, (y_max - y_min))
                y = plot_bottom - max(0.0, min(1.0, norm)) * plot_h
                if idx == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)

            if len(pts) == 1:
                x = plot_right
                norm = (pts[0] - y_min) / max(1.0, (y_max - y_min))
                y = plot_bottom - max(0.0, min(1.0, norm)) * plot_h
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawEllipse(QPointF(x, y), 3.8, 3.8)
            else:
                painter.setPen(QPen(col, 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        painter.setPen(QColor("#64748b"))
        painter.drawText(QRectF(plot_left, plot_bottom + 2, 90, 15), Qt.AlignmentFlag.AlignLeft, "-60 dtk")
        painter.drawText(QRectF(plot_right - 90, plot_bottom + 2, 90, 15), Qt.AlignmentFlag.AlignRight, "Sekarang")
        painter.end()


class ProcessMemoryTableModel(QAbstractTableModel):
    COLUMNS = [
        "PID",
        "Aplikasi / Proses",
        "User / Pemilik",
        "RAM (RSS)",
        "% RAM",
        "Swap",
        "Total (RAM+Swap)",
        "Command / Lokasi Lengkap",
    ]

    def __init__(self) -> None:
        super().__init__()
        self._raw_processes: list[dict[str, Any]] = []
        self._rows: list[dict[str, Any]] = []
        self._filter_text: str = ""
        self._group_by_app: bool = False
        self._sort_col: int = 3
        self._sort_order: Qt.SortOrder = Qt.SortOrder.DescendingOrder
        self._total_ram_kb: int = 1

        self._bold_font = QFont("Sans Serif", 10, QFont.Weight.DemiBold)
        self._mono_font = QFont("Monospace", 9)

    @property
    def visible_count(self) -> int:
        return len(self._rows)

    @property
    def raw_count(self) -> int:
        return len(self._raw_processes)

    def set_filter_text(self, text: str) -> None:
        self._filter_text = text.strip().lower()
        self._rebuild_rows()

    def set_group_by_app(self, enabled: bool) -> None:
        self._group_by_app = enabled
        self._rebuild_rows()

    def update_processes(self, processes: list[dict[str, Any]], total_ram_kb: int) -> None:
        self._raw_processes = processes
        self._total_ram_kb = max(1, total_ram_kb)
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        if self._group_by_app:
            grouped: dict[str, dict[str, Any]] = {}
            for p in self._raw_processes:
                key = p["app_group"]
                if key not in grouped:
                    grouped[key] = {
                        "pid": 1,
                        "name": key,
                        "user_set": {p["user"]},
                        "rss_kb": p["rss_kb"],
                        "swap_kb": p["swap_kb"],
                        "total_mem_kb": p["total_mem_kb"],
                        "cmdline": p["cmdline"],
                        "is_kernel": p["is_kernel"],
                    }
                else:
                    g = grouped[key]
                    g["pid"] += 1
                    g["user_set"].add(p["user"])
                    g["rss_kb"] += p["rss_kb"]
                    g["swap_kb"] += p["swap_kb"]
                    g["total_mem_kb"] += p["total_mem_kb"]

            working: list[dict[str, Any]] = []
            for g in grouped.values():
                users = sorted(g["user_set"])
                user_str = ", ".join(users) if len(users) <= 2 else f"{users[0]} +{len(users)-1}"
                ram_pct = round((g["rss_kb"] / self._total_ram_kb) * 100.0, 2)
                working.append({
                    "pid": g["pid"],
                    "name": g["name"],
                    "user": user_str,
                    "rss_kb": g["rss_kb"],
                    "ram_percent": ram_pct,
                    "swap_kb": g["swap_kb"],
                    "total_mem_kb": g["total_mem_kb"],
                    "cmdline": g["cmdline"],
                    "is_kernel": g["is_kernel"],
                })
        else:
            working = list(self._raw_processes)

        if self._filter_text:
            q = self._filter_text
            working = [
                r
                for r in working
                if q in r["name"].lower()
                or q in r["user"].lower()
                or q in str(r["pid"])
                or q in r["cmdline"].lower()
            ]

        reverse = self._sort_order == Qt.SortOrder.DescendingOrder
        sort_keys = {
            0: lambda r: r["pid"],
            1: lambda r: r["name"].lower(),
            2: lambda r: r["user"].lower(),
            3: lambda r: (r["rss_kb"], r["swap_kb"]),
            4: lambda r: (r["rss_kb"], r["swap_kb"]),
            5: lambda r: (r["swap_kb"], r["rss_kb"]),
            6: lambda r: (r["total_mem_kb"], r["rss_kb"]),
            7: lambda r: r["cmdline"].lower(),
        }
        key_fn = sort_keys.get(self._sort_col, sort_keys[3])
        working.sort(key=key_fn, reverse=reverse)

        self.beginResetModel()
        self._rows = working
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]
        if parent.isValid():
            return 0
        return len(self.COLUMNS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if section == 0 and self._group_by_app:
                return "Jml PID"
            if 0 <= section < len(self.COLUMNS):
                return self.COLUMNS[section]
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.DescendingOrder) -> None:  # type: ignore[override]
        self._sort_col = column
        self._sort_order = order
        self._rebuild_rows()

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # type: ignore[override]
        if not index.isValid():
            return None
        row_idx = index.row()
        col_idx = index.column()
        if not (0 <= row_idx < len(self._rows)):
            return None

        row = self._rows[row_idx]

        if role == Qt.ItemDataRole.DisplayRole:
            if col_idx == 0:
                return f"{row['pid']}x" if self._group_by_app else str(row["pid"])
            if col_idx == 1:
                return row["name"]
            if col_idx == 2:
                return row["user"]
            if col_idx == 3:
                return format_mem_kb(row["rss_kb"])
            if col_idx == 4:
                return f"{row['ram_percent']:.2f}%"
            if col_idx == 5:
                return format_mem_kb(row["swap_kb"])
            if col_idx == 6:
                return format_mem_kb(row["total_mem_kb"])
            if col_idx == 7:
                return row["cmdline"]

        elif role == Qt.ItemDataRole.TextAlignmentRole:
            if col_idx in (0, 3, 4, 5, 6):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        elif role == Qt.ItemDataRole.ForegroundRole:
            rss_mb = row["rss_kb"] / 1024.0
            if col_idx in (3, 4):
                if rss_mb >= 500:
                    return QColor("#f87171")
                if rss_mb >= 150:
                    return QColor("#fbbf24")
                if rss_mb > 0:
                    return QColor("#38bdf8")
                return QColor("#64748b")
            if col_idx == 5:
                swap_mb = row["swap_kb"] / 1024.0
                if swap_mb >= 300:
                    return QColor("#c084fc")
                if swap_mb > 0:
                    return QColor("#cbd5e1")
                return QColor("#64748b")
            if row.get("is_kernel"):
                return QColor("#64748b")
            if col_idx == 2 and row["user"] == "root":
                return QColor("#fda4af")
            return QColor("#e2e8f0")

        elif role == Qt.ItemDataRole.FontRole:
            if col_idx in (1, 3) and row["rss_kb"] >= 100 * 1024:
                return self._bold_font
            if col_idx in (0, 7):
                return self._mono_font

        elif role == Qt.ItemDataRole.ToolTipRole:
            return (
                f"Aplikasi/Proses : {row['name']}\n"
                f"PID / Jumlah    : {row['pid']}\n"
                f"User            : {row['user']}\n"
                f"RAM (RSS)       : {format_mem_kb(row['rss_kb'])} ({row['ram_percent']:.2f}%)\n"
                f"Swap            : {format_mem_kb(row['swap_kb'])}\n"
                f"Command         : {row['cmdline']}"
            )

        return None


class MemoryProcessesPanel(QFrame):
    """Panel bagian bawah untuk memantau pemakaian RAM & Swap seluruh proses sistem."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("memoryPanel")
        self.setStyleSheet(
            """
            QFrame#memoryPanel {
                background-color: #1b2232;
                border: 1px solid #2a344a;
                border-radius: 10px;
            }
            QLineEdit {
                background-color: #0f172a;
                color: #f1f5f9;
                border: 1px solid #334155;
                border-radius: 7px;
                padding: 4px 10px;
                font-size: 12px;
            }
            QLineEdit:focus {
                border-color: #38bdf8;
            }
            QTableView {
                background-color: #131926;
                alternate-background-color: #171f2e;
                color: #e2e8f0;
                border: 1px solid #263147;
                border-radius: 8px;
                gridline-color: #1e293b;
                selection-background-color: #1d4ed8;
                selection-color: #ffffff;
                font-size: 12px;
            }
            QHeaderView::section {
                background-color: #1e293b;
                color: #cbd5e1;
                font-weight: 700;
                font-size: 11px;
                border: none;
                border-right: 1px solid #2a344a;
                border-bottom: 1px solid #2a344a;
                padding: 5px 8px;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        title_lbl = QLabel("Daftar Seluruh Aplikasi & Proses Pengguna RAM")
        title_lbl.setStyleSheet("color: #f8fafc; font-size: 13px; font-weight: 700;")
        top_row.addWidget(title_lbl)

        self.count_lbl = QLabel("0 proses")
        self.count_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        top_row.addWidget(self.count_lbl, 1)

        self.group_chk = QCheckBox("Gabungkan per nama aplikasi")
        self.group_chk.setToolTip(
            "Jika tidak dicentang (default), menampilkan 100% semua proses satu per satu (PID).\n"
            "Jika dicentang, menjumlahkan RAM dari proses-proses milik aplikasi yang sama."
        )
        top_row.addWidget(self.group_chk)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Cari aplikasi, servis, user, atau PID...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedWidth(250)
        top_row.addWidget(self.search_input)

        layout.addLayout(top_row)

        self.model = ProcessMemoryTableModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(25)

        hdr = self.table.horizontalHeader()
        hdr.setSortIndicator(3, Qt.SortOrder.DescendingOrder)
        hdr.setStretchLastSection(True)
        for c_idx in range(7):
            hdr.setSectionResizeMode(c_idx, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 74)
        self.table.setColumnWidth(1, 215)
        self.table.setColumnWidth(2, 105)
        self.table.setColumnWidth(3, 98)
        self.table.setColumnWidth(4, 72)
        self.table.setColumnWidth(5, 95)
        self.table.setColumnWidth(6, 118)

        layout.addWidget(self.table, 1)

        self.search_input.textChanged.connect(self._on_filter_changed)
        self.group_chk.toggled.connect(self._on_group_toggled)

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filter_text(text)
        self._update_count_label()

    def _on_group_toggled(self, checked: bool) -> None:
        self.model.set_group_by_app(checked)
        self._update_count_label()

    def _update_count_label(self) -> None:
        vis = self.model.visible_count
        raw = self.model.raw_count
        if self.group_chk.isChecked():
            self.count_lbl.setText(f"· {vis} grup aplikasi (dari {raw} total proses)")
        elif vis != raw:
            self.count_lbl.setText(f"· Menampilkan {vis} dari {raw} proses")
        else:
            self.count_lbl.setText(f"· Semua {raw} proses sistem ditampilkan tanpa terkecuali")

    def refresh_data(self, mem_summary: dict[str, Any], processes: list[dict[str, Any]]) -> None:
        v_scroll = self.table.verticalScrollBar().value()
        h_scroll = self.table.horizontalScrollBar().value()

        self.model.update_processes(processes, mem_summary.get("total_kb", 1))

        self.table.verticalScrollBar().setValue(v_scroll)
        self.table.horizontalScrollBar().setValue(h_scroll)
        self._update_count_label()


class SuhuMainWindow(QMainWindow):
    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("Pemantau Sistem: Utilitas, Daya, Memori & Suhu")
        self.resize(1080, 860)
        self._force_quit = False
        self._paused = False
        self._alert_sent = False
        self._tick_count = 0

        self.min_records: dict[str, float] = {}
        self.max_records: dict[str, float] = {}
        self.cards: dict[str, SensorCard] = {}

        self.setStyleSheet(
            """
            QMainWindow, QWidget#centralRoot {
                background-color: #111622;
                color: #f1f5f9;
            }
            QPushButton {
                background-color: #1e293b;
                color: #e2e8f0;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 5px 13px;
                font-weight: 600;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #283548;
                border-color: #475569;
            }
            QCheckBox {
                color: #cbd5e1;
                font-size: 12px;
            }
            QSplitter::handle {
                background-color: #1e293b;
                height: 6px;
                border-radius: 3px;
                margin: 2px 140px;
            }
            QSplitter::handle:hover {
                background-color: #38bdf8;
            }
            """
        )

        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(16, 12, 16, 12)
        root_layout.setSpacing(8)

        # Header Utama
        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("Pemantau Sistem, Suhu & Memori")
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #f8fafc;")
        self.subtitle_lbl = QLabel("Membaca telemetri hardware...")
        self.subtitle_lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        title_col.addWidget(title)
        title_col.addWidget(self.subtitle_lbl)
        header_row.addLayout(title_col, 1)

        self.tray_chk = QCheckBox("Tetap di System Tray saat ditutup")
        self.tray_chk.setChecked(True)
        header_row.addWidget(self.tray_chk)

        self.pause_btn = QPushButton("Jeda")
        self.pause_btn.clicked.connect(self.toggle_pause)
        header_row.addWidget(self.pause_btn)

        reset_btn = QPushButton("Reset Min/Max")
        reset_btn.clicked.connect(self.reset_stats)
        header_row.addWidget(reset_btn)

        root_layout.addLayout(header_row)

        # 1. BAGIAN ATAS: Utilitas CPU/GPU, Daya Laptop (Watt), RAM, VRAM, Swap File, ZRAM
        self.overview_panel = SystemOverviewPanel()
        root_layout.addWidget(self.overview_panel)

        # Splitter vertikal antara Bagian Tengah (Suhu + Grafik) dan Bagian Bawah (Tabel RAM Proses)
        splitter = QSplitter(Qt.Orientation.Vertical)

        # 2. BAGIAN TENGAH: Pemantau Suhu Hardware + Grafik
        thermal_container = QWidget()
        thermal_layout = QVBoxLayout(thermal_container)
        thermal_layout.setContentsMargins(0, 2, 0, 2)
        thermal_layout.setSpacing(6)

        temp_sec_lbl = QLabel("Pemantau Suhu Hardware")
        temp_sec_lbl.setStyleSheet("color: #e2e8f0; font-size: 13px; font-weight: 700;")
        thermal_layout.addWidget(temp_sec_lbl)

        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(8)
        thermal_layout.addLayout(self.cards_grid)

        self.chart = HistoryChartWidget(max_points=60)
        thermal_layout.addWidget(self.chart, 1)

        # 3. BAGIAN BAWAH: Daftar Seluruh Proses Pengguna RAM
        self.mem_panel = MemoryProcessesPanel()

        splitter.addWidget(thermal_container)
        splitter.addWidget(self.mem_panel)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 6)
        splitter.setSizes([285, 315])

        root_layout.addWidget(splitter, 1)

        # System Tray
        self.tray = QSystemTrayIcon(self)
        tray_menu = QMenu()
        show_act = QAction("Buka Pemantau Sistem", self)
        show_act.triggered.connect(self.bring_to_front)
        quit_act = QAction("Keluar Sepenuhnya", self)
        quit_act.triggered.connect(self.quit_app)
        tray_menu.addAction(show_act)
        tray_menu.addSeparator()
        tray_menu.addAction(quit_act)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.setIcon(make_temp_tray_icon(0.0, "normal"))
        self.tray.show()

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh_all)
        self.timer.start()

        self.refresh_all(force_processes=True)
        if not start_minimized:
            self.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.bring_to_front()

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def toggle_pause(self) -> None:
        self._paused = not self._paused
        self.pause_btn.setText("Lanjutkan" if self._paused else "Jeda")

    def reset_stats(self) -> None:
        self.min_records.clear()
        self.max_records.clear()
        self.chart.clear_history()
        self.refresh_all(force_processes=True)

    def refresh_all(self, force_processes: bool = False) -> None:
        if self._paused:
            return

        data = read_all_sensors()
        sensors = data.get("sensors", [])
        mem = data.get("memory", {})
        cpu_info = data.get("cpu", {})
        gpu_info = data.get("gpu", {})
        pwr_info = data.get("power", {})

        # Update Bagian Atas (Utilitas, Daya & Memori)
        self.overview_panel.update_overview(data)

        # Update Bagian Tengah (5 Kartu Suhu dalam 1 baris kompak jika <= 5 sensor)
        cols_per_row = 5 if len(sensors) <= 5 else 3
        for idx, s in enumerate(sensors):
            sid = s["id"]
            t_val = float(s["temp_c"])
            self.min_records[sid] = min(self.min_records.get(sid, t_val), t_val)
            self.max_records[sid] = max(self.max_records.get(sid, t_val), t_val)

            if sid not in self.cards:
                fallback = ["#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#f472b6"][idx % 5]
                card = SensorCard(SENSOR_PALETTE.get(sid, fallback))
                self.cards[sid] = card
                row = idx // cols_per_row
                col = idx % cols_per_row
                self.cards_grid.addWidget(card, row, col)

            self.cards[sid].update_sensor(s, self.min_records[sid], self.max_records[sid])

        self.chart.push_sample(sensors)

        # Update Bagian Bawah (Tabel Seluruh Proses RAM)
        if force_processes or (self._tick_count % 2 == 0):
            procs = read_all_processes_memory(mem.get("total_kb", 1))
            self.mem_panel.refresh_data(mem, procs)

        self._tick_count += 1

        cpu_c = data.get("cpu_temp") or 0.0
        gpu_c = data.get("gpu_temp") or 0.0
        cpu_pct = cpu_info.get("percent", 0.0)
        gpu_pct = gpu_info.get("busy_percent", 0)
        watts = pwr_info.get("display_watts", 0.0)
        ram_pct = mem.get("percent", 0.0)
        overall = data.get("overall_status", "normal")
        _, status_text = STATUS_COLORS.get(overall, STATUS_COLORS["normal"])

        self.subtitle_lbl.setText(
            f"Diperbarui {data['time_str']}  ·  CPU {cpu_pct:.0f}% ({cpu_c:.1f}°C)  ·  "
            f"GPU {gpu_pct}% ({gpu_c:.1f}°C)  ·  Daya {watts:.1f} W  ·  Status Suhu: {status_text}"
        )

        icon = make_temp_tray_icon(cpu_c, overall)
        self.tray.setIcon(icon)
        self.setWindowIcon(icon)
        self.tray.setToolTip(
            f"CPU {cpu_pct:.0f}% ({cpu_c:.1f}°C) · GPU {gpu_pct}% ({gpu_c:.1f}°C) · "
            f"{watts:.1f} W · RAM {ram_pct:.0f}%"
        )

        if overall == "hot" and not self._alert_sent:
            self._alert_sent = True
            self.tray.showMessage(
                "Peringatan Suhu Tinggi",
                f"Salah satu komponen mencapai {data['max_temp']:.1f}°C. Periksa ventilasi atau beban kerja.",
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )
        elif overall != "hot":
            self._alert_sent = False

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._force_quit and self.tray_chk.isChecked() and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
        else:
            self.tray.hide()
            event.accept()

    def quit_app(self) -> None:
        self._force_quit = True
        self.tray.hide()
        QApplication.quit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Aplikasi Desktop Pemantau Sistem, Suhu & RAM")
    parser.add_argument("--minimized", action="store_true", help="Jalankan langsung di System Tray")
    parser.add_argument("--smoke-test", action="store_true", help="Uji inisialisasi UI selama 1 detik lalu keluar")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("Pemantau Sistem, Suhu & Memori")
    app.setQuitOnLastWindowClosed(False)

    if not args.smoke_test:
        probe = QLocalSocket()
        probe.connectToServer(SINGLE_INSTANCE_KEY)
        if probe.waitForConnected(200):
            probe.write(b"SHOW")
            probe.waitForBytesWritten(200)
            probe.disconnectFromServer()
            return

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    ipc_server = QLocalServer()
    ipc_server.listen(SINGLE_INSTANCE_KEY)

    win = SuhuMainWindow(start_minimized=args.minimized)

    def _handle_new_conn() -> None:
        conn = ipc_server.nextPendingConnection()
        if conn is not None:
            conn.waitForReadyRead(100)
            conn.close()
        win.bring_to_front()

    ipc_server.newConnection.connect(_handle_new_conn)

    if args.smoke_test:
        QTimer.singleShot(800, win.quit_app)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
