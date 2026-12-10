#!/usr/bin/env python3
"""
Aplikasi Desktop Pemantau Sistem & Hardware Universal (PyQt6) untuk KDE Plasma:
- Halaman Ringkasan: Hero Gauge CPU & GPU (termasuk Daya GPU), Beban Per-Core/Thread Live,
  Daya & Kesehatan Baterai (Wh/mAh/Health/Voltase), Ringkasan Memori, & Ringkasan Thermal
- Halaman Thermal & Grafik: Kartu suhu detail + Grafik riwayat 60 detik
- Halaman Memori & Proses: Detail RAM, VRAM+GTT, Swap, ZRAM + Tabel 100% proses sistem
- Halaman Tema & Warna: 5 Preset biru/gelap profesional + Custom Color Picker tersimpan
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import (
    QAbstractTableModel,
    QEasingCurve,
    QModelIndex,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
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
    QColorDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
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
THEME_CONFIG_PATH = Path.home() / ".config" / "suhu-monitor" / "theme.json"
DEFAULT_PRESET_ID = "steel_storm_blue"

THEME_PRESETS: dict[str, dict[str, Any]] = {
    "steel_storm_blue": {
        "name": "Steel Storm Blue",
        "desc": "Biru slate tenang dengan saturasi rendah (Tokyo Storm x GitHub Dimmed)",
        "bg_root": "#161925",
        "bg_sidebar": "#121520",
        "bg_card": "#1d2232",
        "bg_elevated": "#262d42",
        "border": "#323b57",
        "text_primary": "#d2dcf7",
        "text_secondary": "#96a3c7",
        "text_muted": "#626e91",
        "accent": "#539bf5",
        "accent_soft": "#243b61",
        "status_normal": "#489b82",
        "status_warm": "#d9a75a",
        "status_hot": "#df6b7d",
        "sensor_colors": {
            "cpu": "#539bf5",
            "gpu": "#7b8fe8",
            "nvme1": "#58a69a",
            "nvme2": "#c9a66b",
            "wifi": "#8b98b8",
        },
    },
    "deep_midnight_blue": {
        "name": "Deep Midnight Blue",
        "desc": "Biru navy gelap berkarakter tenang dan kontras rapi",
        "bg_root": "#0d121d",
        "bg_sidebar": "#0a0e17",
        "bg_card": "#141c2b",
        "bg_elevated": "#1c273b",
        "border": "#283650",
        "text_primary": "#e2e8f4",
        "text_secondary": "#90a2bd",
        "text_muted": "#5a6b87",
        "accent": "#4b83d8",
        "accent_soft": "#1b3154",
        "status_normal": "#469d85",
        "status_warm": "#d99b43",
        "status_hot": "#de6474",
        "sensor_colors": {
            "cpu": "#4b83d8",
            "gpu": "#6da7d9",
            "nvme1": "#539e8d",
            "nvme2": "#c89e5d",
            "wifi": "#7d8fb3",
        },
    },
    "nord_frost": {
        "name": "Nord Frost",
        "desc": "Palet matte biru es Polar Night yang lembut di mata",
        "bg_root": "#242933",
        "bg_sidebar": "#1f242d",
        "bg_card": "#2e3440",
        "bg_elevated": "#3b4252",
        "border": "#434c5e",
        "text_primary": "#eceff4",
        "text_secondary": "#b8c2d1",
        "text_muted": "#7b88a1",
        "accent": "#81a1c1",
        "accent_soft": "#384b63",
        "status_normal": "#8fbc8f",
        "status_warm": "#d9b46c",
        "status_hot": "#bf616a",
        "sensor_colors": {
            "cpu": "#88c0d0",
            "gpu": "#81a1c1",
            "nvme1": "#8fbcbb",
            "nvme2": "#d0b37a",
            "wifi": "#b48ead",
        },
    },
    "kde_breeze_dark": {
        "name": "KDE Breeze Dark",
        "desc": "Selaras langsung dengan tema bawaan KDE Plasma 6",
        "bg_root": "#16181b",
        "bg_sidebar": "#121417",
        "bg_card": "#202326",
        "bg_elevated": "#292c30",
        "border": "#383c42",
        "text_primary": "#fcfcfc",
        "text_secondary": "#a1a9b1",
        "text_muted": "#6e757d",
        "accent": "#3daee9",
        "accent_soft": "#1f455c",
        "status_normal": "#27ae60",
        "status_warm": "#e68a2e",
        "status_hot": "#da4453",
        "sensor_colors": {
            "cpu": "#3daee9",
            "gpu": "#6495ed",
            "nvme1": "#48a885",
            "nvme2": "#d9a04e",
            "wifi": "#8d99ae",
        },
    },
    "carbon_graphite": {
        "name": "Carbon Graphite Pro",
        "desc": "Abu-abu arang netral ala workstation dengan aksen steel blue",
        "bg_root": "#111214",
        "bg_sidebar": "#0d0e10",
        "bg_card": "#181a1d",
        "bg_elevated": "#22252a",
        "border": "#2d3138",
        "text_primary": "#ededef",
        "text_secondary": "#959ca8",
        "text_muted": "#616875",
        "accent": "#5b9bd5",
        "accent_soft": "#24394f",
        "status_normal": "#4aa37e",
        "status_warm": "#d4983b",
        "status_hot": "#d95b66",
        "sensor_colors": {
            "cpu": "#5b9bd5",
            "gpu": "#7c8ea6",
            "nvme1": "#58a187",
            "nvme2": "#c99a54",
            "wifi": "#8f98a6",
        },
    },
}

STATUS_LABELS: dict[str, str] = {
    "normal": "AMAN",
    "warm": "HANGAT",
    "hot": "PANAS",
}


def clone_theme(preset_id: str) -> dict[str, Any]:
    src = THEME_PRESETS.get(preset_id, THEME_PRESETS[DEFAULT_PRESET_ID])
    copy = dict(src)
    copy["sensor_colors"] = dict(src["sensor_colors"])
    return copy


def load_saved_theme() -> tuple[str, dict[str, Any]]:
    preset_id = DEFAULT_PRESET_ID
    theme = clone_theme(preset_id)
    if THEME_CONFIG_PATH.exists():
        try:
            raw = json.loads(THEME_CONFIG_PATH.read_text(encoding="utf-8"))
            pid = raw.get("preset_id")
            if isinstance(pid, str) and pid in THEME_PRESETS:
                preset_id = pid
                theme = clone_theme(pid)
            overrides = raw.get("overrides")
            if isinstance(overrides, dict):
                for key in (
                    "bg_root",
                    "bg_sidebar",
                    "bg_card",
                    "bg_elevated",
                    "border",
                    "text_primary",
                    "text_secondary",
                    "text_muted",
                    "accent",
                    "accent_soft",
                    "status_normal",
                    "status_warm",
                    "status_hot",
                ):
                    val = overrides.get(key)
                    if isinstance(val, str) and QColor(val).isValid():
                        theme[key] = val
                sc = overrides.get("sensor_colors")
                if isinstance(sc, dict):
                    for sid, val in sc.items():
                        if isinstance(val, str) and QColor(val).isValid():
                            theme["sensor_colors"][sid] = val
        except (OSError, json.JSONDecodeError):
            pass
    return preset_id, theme


def save_theme_config(preset_id: str, theme: dict[str, Any]) -> None:
    try:
        THEME_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        base = clone_theme(preset_id)
        overrides: dict[str, Any] = {}
        for key in (
            "bg_root",
            "bg_sidebar",
            "bg_card",
            "bg_elevated",
            "border",
            "text_primary",
            "text_secondary",
            "text_muted",
            "accent",
            "accent_soft",
            "status_normal",
            "status_warm",
            "status_hot",
        ):
            if theme.get(key) != base.get(key):
                overrides[key] = theme[key]
        sc_ovr = {
            k: v
            for k, v in theme.get("sensor_colors", {}).items()
            if base["sensor_colors"].get(k) != v
        }
        if sc_ovr:
            overrides["sensor_colors"] = sc_ovr
        payload = {"preset_id": preset_id, "overrides": overrides}
        tmp = THEME_CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, THEME_CONFIG_PATH)
    except OSError:
        pass


def status_hex_for(theme: dict[str, Any], status: str) -> tuple[str, str]:
    key = {
        "normal": "status_normal",
        "warm": "status_warm",
        "hot": "status_hot",
    }.get(status, "status_normal")
    return theme.get(key, "#489b82"), STATUS_LABELS.get(status, "AMAN")


def usage_color_for(theme: dict[str, Any], pct: float) -> str:
    if pct >= 90.0:
        return theme["status_hot"]
    if pct >= 75.0:
        return theme["status_warm"]
    return theme["accent"]


def make_temp_tray_icon(temp_c: float, status: str, theme: dict[str, Any]) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    bg_hex, _ = status_hex_for(theme, status)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(bg_hex))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)

    painter.setPen(QColor("#0d1117"))
    painter.setFont(QFont("Sans Serif", 22, QFont.Weight.Bold))
    painter.drawText(QRectF(0, 2, 64, 42), Qt.AlignmentFlag.AlignCenter, f"{int(round(temp_c))}°")

    painter.setFont(QFont("Sans Serif", 10, QFont.Weight.Bold))
    painter.drawText(QRectF(0, 38, 64, 22), Qt.AlignmentFlag.AlignCenter, "CPU")

    painter.end()
    return QIcon(pix)


class SlidingStackedWidget(QStackedWidget):
    """QStackedWidget dengan animasi geser halus saat berpindah halaman/slide."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._animating = False
        self._anim_group: QParallelAnimationGroup | None = None

    def slide_to_index(self, target_idx: int) -> None:
        if target_idx == self.currentIndex() or target_idx < 0 or target_idx >= self.count():
            return
        if self._animating or self.width() <= 0 or self.height() <= 0:
            self.setCurrentIndex(target_idx)
            return

        cur_idx = self.currentIndex()
        cur_w = self.widget(cur_idx)
        next_w = self.widget(target_idx)
        if cur_w is None or next_w is None:
            self.setCurrentIndex(target_idx)
            return

        direction = 1 if target_idx > cur_idx else -1
        h = self.height()
        w = self.width()

        next_w.setGeometry(0, 0, w, h)
        offset = int(min(90, h * 0.16)) * direction
        next_w.move(0, offset)
        next_w.show()
        next_w.raise_()

        anim_cur = QPropertyAnimation(cur_w, b"pos")
        anim_cur.setDuration(190)
        anim_cur.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim_cur.setStartValue(QPoint(0, 0))
        anim_cur.setEndValue(QPoint(0, -offset))

        anim_next = QPropertyAnimation(next_w, b"pos")
        anim_next.setDuration(190)
        anim_next.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim_next.setStartValue(QPoint(0, offset))
        anim_next.setEndValue(QPoint(0, 0))

        group = QParallelAnimationGroup(self)
        group.addAnimation(anim_cur)
        group.addAnimation(anim_next)

        def _finish() -> None:
            self.setCurrentIndex(target_idx)
            cur_w.move(0, 0)
            next_w.move(0, 0)
            self._animating = False
            self._anim_group = None

        group.finished.connect(_finish)
        self._animating = True
        self._anim_group = group
        group.start()


class RadialGaugeWidget(QWidget):
    """Gauge melingkar 240 derajat ala panel dashboard hardware modern."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ratio = 0.0
        self._main_text = "0%"
        self._sub_text = "BEBAN"
        self._track_color = "#262d42"
        self._arc_color = "#539bf5"
        self._text_color = "#d2dcf7"
        self._muted_color = "#96a3c7"
        self.setFixedSize(128, 118)

    def set_data(self, ratio: float, main_text: str, sub_text: str, arc_color: str) -> None:
        self._ratio = max(0.0, min(1.0, ratio))
        self._main_text = main_text
        self._sub_text = sub_text
        self._arc_color = arc_color
        self.update()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._track_color = theme["bg_elevated"]
        self._text_color = theme["text_primary"]
        self._muted_color = theme["text_secondary"]
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        margin = 12.0
        size = float(min(self.width(), self.height())) - 2 * margin
        rect = QRectF((self.width() - size) / 2.0, 9.0, size, size)

        start_deg = 210 * 16
        span_total = -240 * 16

        track_pen = QPen(QColor(self._track_color), 9.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawArc(rect, start_deg, span_total)

        if self._ratio > 0.005:
            arc_pen = QPen(QColor(self._arc_color), 9.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(arc_pen)
            painter.drawArc(rect, start_deg, int(span_total * self._ratio))

        painter.setPen(QColor(self._text_color))
        painter.setFont(QFont("Sans Serif", 18, QFont.Weight.Bold))
        painter.drawText(rect.adjusted(0, 3, 0, -10), Qt.AlignmentFlag.AlignCenter, self._main_text)

        painter.setPen(QColor(self._muted_color))
        painter.setFont(QFont("Sans Serif", 8, QFont.Weight.DemiBold))
        painter.drawText(rect.adjusted(0, 34, 0, 0), Qt.AlignmentFlag.AlignCenter, self._sub_text)
        painter.end()


class HeroProcessorCard(QFrame):
    """Kartu Hero CPU / GPU di Dashboard (Gauge + Metrik Utama)."""

    def __init__(self, role_label: str) -> None:
        super().__init__()
        self.setObjectName("heroCard")

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 13, 16, 13)
        root.setSpacing(14)

        self.gauge = RadialGaugeWidget()
        root.addWidget(self.gauge)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)

        top_row = QHBoxLayout()
        self.role_lbl = QLabel(role_label)
        self.role_lbl.setObjectName("cardRole")
        self.badge_lbl = QLabel("AMAN")
        self.badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_lbl.setFixedHeight(19)
        top_row.addWidget(self.role_lbl)
        top_row.addStretch(1)
        top_row.addWidget(self.badge_lbl)
        info_col.addLayout(top_row)

        self.name_lbl = QLabel("--")
        self.name_lbl.setObjectName("heroDeviceName")
        info_col.addWidget(self.name_lbl)

        stats_grid = QGridLayout()
        stats_grid.setHorizontalSpacing(14)
        stats_grid.setVerticalSpacing(3)

        self.key_lbls: list[QLabel] = []
        self.val_lbls: list[QLabel] = []
        for idx in range(4):
            kl = QLabel("-")
            kl.setObjectName("statKey")
            vl = QLabel("--")
            vl.setObjectName("statVal")
            self.key_lbls.append(kl)
            self.val_lbls.append(vl)
            stats_grid.addWidget(kl, idx, 0)
            stats_grid.addWidget(vl, idx, 1)
        stats_grid.setColumnStretch(1, 1)

        info_col.addLayout(stats_grid)
        info_col.addStretch(1)
        root.addLayout(info_col, 1)

    def set_keys(self, k1: str, k2: str, k3: str, k4: str) -> None:
        for lbl, txt in zip(self.key_lbls, (k1, k2, k3, k4)):
            lbl.setText(txt)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self.setStyleSheet(
            f"""
            QFrame#heroCard {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 12px;
            }}
            QLabel#cardRole {{
                color: {theme['accent']};
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.6px;
            }}
            QLabel#heroDeviceName {{
                color: {theme['text_primary']};
                font-size: 15px;
                font-weight: 700;
            }}
            QLabel#statKey {{
                color: {theme['text_secondary']};
                font-size: 11px;
            }}
            QLabel#statVal {{
                color: {theme['text_primary']};
                font-size: 12px;
                font-weight: 700;
            }}
            """
        )
        self.gauge.apply_theme(theme)

    def update_values(
        self,
        theme: dict[str, Any],
        device_name: str,
        load_pct: float,
        temp_c: float | None,
        temp_status: str,
        v2: str,
        v3: str,
        v4: str,
    ) -> None:
        self.name_lbl.setText(device_name)
        arc_col = usage_color_for(theme, load_pct)
        self.gauge.set_data(load_pct / 100.0, f"{load_pct:.0f}%", "BEBAN", arc_col)

        self.val_lbls[0].setText(f"{temp_c:.1f}°C" if temp_c is not None else "--.-°C")
        self.val_lbls[1].setText(v2)
        self.val_lbls[2].setText(v3)
        self.val_lbls[3].setText(v4)

        st_hex, st_txt = status_hex_for(theme, temp_status)
        self.badge_lbl.setText(f" {st_txt} ")
        self.badge_lbl.setStyleSheet(
            f"""
            background-color: {st_hex}24;
            color: {st_hex};
            border: 1px solid {st_hex}66;
            border-radius: 5px;
            font-size: 10px;
            font-weight: 700;
            padding: 0 6px;
            """
        )


class CoreLoadCell(QFrame):
    """Satu kotak thread/core CPU pada strip beban per-core."""

    def __init__(self, core_id: int) -> None:
        super().__init__()
        self.core_id = core_id
        self.setObjectName("coreCell")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(4)
        self.id_lbl = QLabel(f"T{core_id}")
        self.pct_lbl = QLabel("0%")
        self.pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.id_lbl)
        top.addStretch(1)
        top.addWidget(self.pct_lbl)
        lay.addLayout(top)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(5)
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(5)
        self._ratio = 0.0
        self._bar_col = "#539bf5"
        lay.addWidget(self.bar_bg)

        self.ghz_lbl = QLabel("-- GHz")
        lay.addWidget(self.ghz_lbl)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._sync_bar()

    def _sync_bar(self) -> None:
        w = max(3, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 5)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_col}; border-radius: 2px;")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self.setStyleSheet(
            f"""
            QFrame#coreCell {{
                background-color: {theme['bg_root']};
                border: 1px solid {theme['border']};
                border-radius: 7px;
            }}
            """
        )
        self.id_lbl.setStyleSheet(f"color: {theme['text_muted']}; font-size: 10px; font-weight: 700;")
        self.pct_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 11px; font-weight: 700;")
        self.ghz_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 9px;")
        self.bar_bg.setStyleSheet(f"background-color: {theme['bg_elevated']}; border-radius: 2px;")
        self._sync_bar()

    def update_core(self, pct: float, ghz: float | None, theme: dict[str, Any]) -> None:
        self.pct_lbl.setText(f"{pct:.0f}%")
        self.ghz_lbl.setText(f"{ghz:.2f} GHz" if ghz is not None else "--")
        self._ratio = max(0.03, min(1.0, pct / 100.0))
        self._bar_col = usage_color_for(theme, pct)
        self._sync_bar()


class CoreLoadPanel(QFrame):
    """Panel khusus beban & frekuensi seluruh Core/Thread CPU secara langsung."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("corePanel")
        self._theme = clone_theme(DEFAULT_PRESET_ID)
        self._cells: dict[int, CoreLoadCell] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 11, 16, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        self.title_lbl = QLabel("BEBAN & FREKUENSI PER-THREAD CPU")
        self.title_lbl.setObjectName("panelSectionTitle")
        self.summary_lbl = QLabel("Membaca core...")
        self.summary_lbl.setObjectName("mutedSub")
        self.summary_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.title_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.summary_lbl)
        lay.addLayout(hdr)

        self.grid = QGridLayout()
        self.grid.setSpacing(6)
        lay.addLayout(self.grid)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.setStyleSheet(
            f"""
            QFrame#corePanel {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 12px;
            }}
            QLabel#panelSectionTitle {{
                color: {theme['accent']};
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.6px;
            }}
            QLabel#mutedSub {{
                color: {theme['text_secondary']};
                font-size: 11px;
                font-weight: 600;
            }}
            """
        )
        for cell in self._cells.values():
            cell.apply_theme(theme)

    def update_cores(self, cpu: dict[str, Any]) -> None:
        per_core = cpu.get("per_core", [])
        phys = cpu.get("physical_cores", 0)
        threads = cpu.get("threads", len(per_core))
        active = cpu.get("active_threads", 0)
        self.summary_lbl.setText(
            f"{phys} Core Fisik · {threads} Thread · {active} Thread Aktif (>=15%)"
        )

        if not per_core:
            return

        cols = 6 if len(per_core) <= 12 else 8
        for idx, item in enumerate(per_core):
            cid = int(item["id"])
            if cid not in self._cells:
                cell = CoreLoadCell(cid)
                cell.apply_theme(self._theme)
                self._cells[cid] = cell
                self.grid.addWidget(cell, idx // cols, idx % cols)
            self._cells[cid].update_core(float(item["percent"]), item.get("ghz"), self._theme)


class CompactBarRow(QWidget):
    """Baris ringkas label + nilai + progress bar seragam untuk ringkasan memori & baterai."""

    def __init__(self, label: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        top = QHBoxLayout()
        self.name_lbl = QLabel(label)
        self.val_lbl = QLabel("--")
        self.val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        top.addWidget(self.name_lbl)
        top.addStretch(1)
        top.addWidget(self.val_lbl)
        lay.addLayout(top)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(6)
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(6)
        self._ratio = 0.0
        self._bar_col = "#539bf5"
        lay.addWidget(self.bar_bg)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._sync_bar()

    def _sync_bar(self) -> None:
        w = max(4, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 6)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_col}; border-radius: 3px;")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self.name_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 11px;")
        self.val_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 11px; font-weight: 700;")
        self.bar_bg.setStyleSheet(f"background-color: {theme['bg_elevated']}; border-radius: 3px;")
        self._sync_bar()

    def set_value(self, text: str, ratio: float, color: str) -> None:
        self.val_lbl.setText(text)
        self._ratio = max(0.02, min(1.0, ratio))
        self._bar_col = color
        self._sync_bar()


class DashboardOverviewPage(QWidget):
    """Slide 1: Command Center Universal (Hero CPU & GPU, Per-Core Live, Daya & Baterai, Memori, Thermal)."""

    def __init__(self, on_open_page_callback) -> None:
        super().__init__()
        self._on_open_page = on_open_page_callback
        self._theme = clone_theme(DEFAULT_PRESET_ID)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # Baris 1: 2 Hero Processor Cards (CPU & GPU)
        hero_row = QHBoxLayout()
        hero_row.setSpacing(10)

        self.cpu_card = HeroProcessorCard("PROSESOR UTAMA")
        self.cpu_card.set_keys("Suhu Paket", "Kecepatan", "Konfigurasi", "Aktivitas")

        self.gpu_card = HeroProcessorCard("UNIT GRAFIS")
        self.gpu_card.set_keys("Suhu GPU", "Clock", "Daya GPU", "VRAM Aktif")

        hero_row.addWidget(self.cpu_card, 1)
        hero_row.addWidget(self.gpu_card, 1)
        root.addLayout(hero_row)

        # Baris 2: Strip Beban & Frekuensi Per-Core/Thread CPU
        self.core_panel = CoreLoadPanel()
        root.addWidget(self.core_panel)

        # Baris 3: 3 Panel Detail Bawah (Daya & Kesehatan Baterai, Ringkasan Memori, Ringkasan Thermal)
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        # Panel 3A: Daya & Kesehatan Baterai
        self.power_frame = QFrame()
        self.power_frame.setObjectName("panelCard")
        p_lay = QVBoxLayout(self.power_frame)
        p_lay.setContentsMargins(15, 12, 15, 12)
        p_lay.setSpacing(7)

        p_hdr_row = QHBoxLayout()
        self.pwr_hdr = QLabel("DAYA & KESEHATAN BATERAI")
        self.pwr_hdr.setObjectName("panelSectionTitle")
        self.pwr_status_tag = QLabel("AC")
        self.pwr_status_tag.setObjectName("mutedSub")
        p_hdr_row.addWidget(self.pwr_hdr)
        p_hdr_row.addStretch(1)
        p_hdr_row.addWidget(self.pwr_status_tag)
        p_lay.addLayout(p_hdr_row)

        pwr_top = QHBoxLayout()
        self.pwr_watt_lbl = QLabel("--.- W")
        self.pwr_watt_lbl.setObjectName("bigNumber")
        self.bat_pct_lbl = QLabel("--%")
        self.bat_pct_lbl.setObjectName("bigSub")
        self.bat_pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        pwr_top.addWidget(self.pwr_watt_lbl)
        pwr_top.addStretch(1)
        pwr_top.addWidget(self.bat_pct_lbl)
        p_lay.addLayout(pwr_top)

        self.pwr_sub_lbl = QLabel("Membaca daya...")
        self.pwr_sub_lbl.setObjectName("mutedSub")
        p_lay.addWidget(self.pwr_sub_lbl)

        self.bar_health = CompactBarRow("Kesehatan Baterai")
        self.bar_wh = CompactBarRow("Energi (Wh)")
        p_lay.addWidget(self.bar_health)
        p_lay.addWidget(self.bar_wh)

        self.bat_meta_lbl = QLabel("--")
        self.bat_meta_lbl.setObjectName("tinyMeta")
        self.bat_meta_lbl.setWordWrap(True)
        p_lay.addWidget(self.bat_meta_lbl)
        p_lay.addStretch(1)

        # Panel 3B: Ringkasan Memori
        self.mem_frame = QFrame()
        self.mem_frame.setObjectName("panelCard")
        m_lay = QVBoxLayout(self.mem_frame)
        m_lay.setContentsMargins(15, 12, 15, 12)
        m_lay.setSpacing(8)

        m_hdr_row = QHBoxLayout()
        self.mem_hdr = QLabel("RINGKASAN MEMORI")
        self.mem_hdr.setObjectName("panelSectionTitle")
        self.btn_detail_mem = QPushButton("Lihat Proses")
        self.btn_detail_mem.setObjectName("linkBtn")
        self.btn_detail_mem.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_detail_mem.clicked.connect(lambda: self._on_open_page(2))
        m_hdr_row.addWidget(self.mem_hdr)
        m_hdr_row.addStretch(1)
        m_hdr_row.addWidget(self.btn_detail_mem)
        m_lay.addLayout(m_hdr_row)

        self.bar_ram = CompactBarRow("RAM Sistem")
        self.bar_vram = CompactBarRow("VRAM + GTT")
        self.bar_swap = CompactBarRow("Swap Disk")
        self.bar_zram = CompactBarRow("ZRAM")
        for b in (self.bar_ram, self.bar_vram, self.bar_swap, self.bar_zram):
            m_lay.addWidget(b)
        m_lay.addStretch(1)

        # Panel 3C: Ringkasan Suhu Perangkat
        self.therm_frame = QFrame()
        self.therm_frame.setObjectName("panelCard")
        t_lay = QVBoxLayout(self.therm_frame)
        t_lay.setContentsMargins(15, 12, 15, 12)
        t_lay.setSpacing(8)

        t_hdr_row = QHBoxLayout()
        self.therm_hdr = QLabel("RINGKASAN THERMAL")
        self.therm_hdr.setObjectName("panelSectionTitle")
        self.btn_detail_therm = QPushButton("Buka Grafik")
        self.btn_detail_therm.setObjectName("linkBtn")
        self.btn_detail_therm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_detail_therm.clicked.connect(lambda: self._on_open_page(1))
        t_hdr_row.addWidget(self.therm_hdr)
        t_hdr_row.addStretch(1)
        t_hdr_row.addWidget(self.btn_detail_therm)
        t_lay.addLayout(t_hdr_row)

        self.therm_rows_layout = QVBoxLayout()
        self.therm_rows_layout.setSpacing(6)
        t_lay.addLayout(self.therm_rows_layout)
        t_lay.addStretch(1)

        self._therm_labels: dict[str, tuple[QLabel, QLabel, QLabel]] = {}

        bottom_row.addWidget(self.power_frame, 1)
        bottom_row.addWidget(self.mem_frame, 1)
        bottom_row.addWidget(self.therm_frame, 1)
        root.addLayout(bottom_row, 1)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.cpu_card.apply_theme(theme)
        self.gpu_card.apply_theme(theme)
        self.core_panel.apply_theme(theme)
        for b in (self.bar_health, self.bar_wh, self.bar_ram, self.bar_vram, self.bar_swap, self.bar_zram):
            b.apply_theme(theme)

        panel_css = f"""
            QFrame#panelCard {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 12px;
            }}
            QLabel#panelSectionTitle {{
                color: {theme['accent']};
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 0.6px;
            }}
            QLabel#bigNumber {{
                color: {theme['text_primary']};
                font-size: 22px;
                font-weight: 700;
            }}
            QLabel#bigSub {{
                color: {theme['accent']};
                font-size: 16px;
                font-weight: 700;
            }}
            QLabel#mutedSub {{
                color: {theme['text_secondary']};
                font-size: 11px;
            }}
            QLabel#tinyMeta {{
                color: {theme['text_muted']};
                font-size: 10px;
            }}
            QPushButton#linkBtn {{
                background-color: transparent;
                color: {theme['accent']};
                border: none;
                font-size: 11px;
                font-weight: 700;
                padding: 2px 4px;
            }}
            QPushButton#linkBtn:hover {{
                text-decoration: underline;
            }}
        """
        self.power_frame.setStyleSheet(panel_css)
        self.mem_frame.setStyleSheet(panel_css)
        self.therm_frame.setStyleSheet(panel_css)

    def update_data(self, data: dict[str, Any]) -> None:
        t = self._theme
        cpu = data.get("cpu", {})
        gpu = data.get("gpu", {})
        pwr = data.get("power", {})
        bat = pwr.get("battery", {})
        mem = data.get("memory", {})
        sensors = data.get("sensors", [])

        # Hero CPU
        cpu_temp = data.get("cpu_temp")
        cpu_st = next((s["status"] for s in sensors if s["id"] == "cpu"), "normal")
        avg_ghz = cpu.get("avg_ghz")
        ghz_txt = f"{avg_ghz:.2f} GHz (Maks {cpu.get('max_ghz', 0):.2f})" if avg_ghz else "--"
        phys = cpu.get("physical_cores", 0)
        thr = cpu.get("threads", 0)
        act_thr = cpu.get("active_threads", 0)
        self.cpu_card.update_values(
            t,
            cpu.get("model", "CPU"),
            float(cpu.get("percent", 0.0)),
            cpu_temp,
            cpu_st,
            ghz_txt,
            f"{phys} Core / {thr} Thread",
            f"{act_thr} dari {thr} thread aktif",
        )

        # Hero GPU
        gpu_temp = data.get("gpu_temp")
        gpu_st = next((s["status"] for s in sensors if s["id"] == "gpu"), "normal")
        gpu_mhz = gpu.get("freq_mhz")
        gpu_pw = gpu.get("power_w")
        gpu_plbl = gpu.get("power_label", "GPU")
        gpu_pw_txt = f"{gpu_pw:.1f} W ({gpu_plbl})" if gpu_pw is not None else "Tidak tersedia"
        self.gpu_card.update_values(
            t,
            gpu.get("name", "GPU Sistem"),
            float(gpu.get("busy_percent", 0)),
            gpu_temp,
            gpu_st,
            f"{gpu_mhz} MHz" if gpu_mhz is not None else "-- MHz",
            gpu_pw_txt,
            f"{gpu.get('vram_used_gb', 0.0):.2f} / {gpu.get('vram_total_gb', 0.0):.2f} GB",
        )

        # Grid Per-Core CPU
        self.core_panel.update_cores(cpu)

        # Daya & Kesehatan Baterai
        watts = float(pwr.get("display_watts", 0.0))
        self.pwr_watt_lbl.setText(f"{watts:.1f} W")
        self.pwr_sub_lbl.setText(pwr.get("subtitle", ""))
        self.pwr_status_tag.setText("AC Terhubung" if pwr.get("ac_online") else "Pakai Baterai")

        if bat.get("present"):
            cap = bat.get("capacity_percent")
            self.bat_pct_lbl.setText(f"{cap}%" if cap is not None else "--%")

            hp = bat.get("health_percent")
            if hp is not None:
                h_col = t["status_normal"] if hp >= 80.0 else (t["status_warm"] if hp >= 60.0 else t["status_hot"])
                self.bar_health.set_value(f"{hp:.1f}%", hp / 100.0, h_col)
            else:
                self.bar_health.set_value("Tidak terbaca", 0.02, t["text_muted"])

            e_now = bat.get("energy_now_wh")
            e_full = bat.get("energy_full_wh")
            e_des = bat.get("energy_design_wh")
            if e_full is not None and e_des is not None:
                e_show = e_now if e_now is not None else e_full
                ratio_wh = (e_show / e_full) if e_full > 0 else 0.0
                self.bar_wh.set_value(f"{e_show:.1f} / {e_full:.1f} Wh (Desain {e_des:.1f} Wh)", ratio_wh, t["accent"])
            else:
                self.bar_wh.set_value("Tidak tersedia", 0.02, t["text_muted"])

            meta_parts: list[str] = []
            if bat.get("charge_full_mah") and bat.get("charge_design_mah"):
                meta_parts.append(f"{bat['charge_now_mah'] or bat['charge_full_mah']}/{bat['charge_design_mah']} mAh")
            if bat.get("voltage_v"):
                meta_parts.append(f"{bat['voltage_v']:.2f} V")
            if bat.get("cycle_count") is not None:
                meta_parts.append(f"Siklus: {bat['cycle_count']}")
            if bat.get("technology"):
                meta_parts.append(bat["technology"])
            if bat.get("name"):
                meta_parts.append(bat["name"])
            self.bat_meta_lbl.setText(" · ".join(meta_parts))
        else:
            self.bat_pct_lbl.setText("AC")
            self.bar_health.set_value("Tanpa Baterai", 0.02, t["text_muted"])
            self.bar_wh.set_value("Mode Desktop AC", 0.02, t["text_muted"])
            self.bat_meta_lbl.setText("Tidak ada modul baterai terdeteksi pada sistem ini.")

        # Memori Ringkas
        ram_pct = float(mem.get("percent", 0.0))
        self.bar_ram.set_value(
            f"{mem.get('used_gb', 0.0):.1f}/{mem.get('total_gb', 0.0):.0f} GB ({ram_pct:.0f}%)",
            ram_pct / 100.0,
            usage_color_for(t, ram_pct),
        )
        vram_pct = float(gpu.get("vram_percent", 0.0))
        self.bar_vram.set_value(
            f"{gpu.get('vram_used_gb', 0.0):.2f}/{gpu.get('vram_total_gb', 0.0):.1f} GB",
            vram_pct / 100.0,
            usage_color_for(t, vram_pct),
        )
        if mem.get("swapfile_active"):
            sf_pct = float(mem.get("swapfile_percent", 0.0))
            self.bar_swap.set_value(
                f"{mem.get('swapfile_used_gb', 0.0):.2f}/{mem.get('swapfile_total_gb', 0.0):.1f} GB",
                sf_pct / 100.0,
                usage_color_for(t, sf_pct),
            )
        else:
            self.bar_swap.set_value("Tidak aktif", 0.02, t["text_muted"])

        if mem.get("zram_active"):
            zr_pct = float(mem.get("zram_percent", 0.0))
            self.bar_zram.set_value(
                f"{mem.get('zram_used_gb', 0.0):.2f} GB ({mem.get('zram_ratio', 1.0):.1f}x)",
                zr_pct / 100.0,
                usage_color_for(t, zr_pct),
            )
        else:
            self.bar_zram.set_value("Tidak aktif", 0.02, t["text_muted"])

        # Thermal Ringkas
        for s in sensors:
            sid = s["id"]
            if sid not in self._therm_labels:
                row_w = QHBoxLayout()
                name_l = QLabel(s["short_name"])
                val_l = QLabel("--")
                val_l.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                st_l = QLabel("AMAN")
                st_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
                st_l.setFixedWidth(56)
                row_w.addWidget(name_l, 1)
                row_w.addWidget(val_l)
                row_w.addWidget(st_l)
                self.therm_rows_layout.addLayout(row_w)
                self._therm_labels[sid] = (name_l, val_l, st_l)

            name_l, val_l, st_l = self._therm_labels[sid]
            st_hex, st_txt = status_hex_for(t, s.get("status", "normal"))
            name_l.setText(s["short_name"])
            name_l.setStyleSheet(f"color: {t['text_secondary']}; font-size: 11px;")
            val_l.setText(f"{float(s['temp_c']):.1f}°C")
            val_l.setStyleSheet(f"color: {t['text_primary']}; font-size: 12px; font-weight: 700;")
            st_l.setText(st_txt)
            st_l.setStyleSheet(
                f"""
                background-color: {st_hex}22;
                color: {st_hex};
                border: 1px solid {st_hex}55;
                border-radius: 4px;
                font-size: 9px;
                font-weight: 700;
                padding: 1px 4px;
                """
            )


class MetricTile(QFrame):
    """Kartu metrik detail untuk halaman Memori & Proses."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("metricTile")
        self._theme = clone_theme(DEFAULT_PRESET_ID)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 10)
        layout.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.title_lbl = QLabel(title)
        self.right_tag = QLabel("")
        top_row.addWidget(self.title_lbl, 1)
        top_row.addWidget(self.right_tag)
        layout.addLayout(top_row)

        self.value_lbl = QLabel("--")
        layout.addWidget(self.value_lbl)

        self.sub_lbl = QLabel("")
        layout.addWidget(self.sub_lbl)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(5)
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(5)
        self._ratio = 0.0
        self._bar_color = "#539bf5"
        layout.addWidget(self.bar_bg)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._update_bar()

    def _update_bar(self) -> None:
        w = max(5, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 5)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_color}; border-radius: 2px;")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.setStyleSheet(
            f"""
            QFrame#metricTile {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 10px;
            }}
            """
        )
        self.title_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 12px; font-weight: 600;")
        self.value_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 18px; font-weight: 700;")
        self.sub_lbl.setStyleSheet(f"color: {theme['text_muted']}; font-size: 10px;")
        self.bar_bg.setStyleSheet(f"background-color: {theme['bg_elevated']}; border-radius: 2px;")
        self._update_bar()

    def update_metric(
        self,
        main_value: str,
        right_tag: str,
        subtitle: str,
        ratio: float,
        bar_color: str,
    ) -> None:
        self.value_lbl.setText(main_value)
        self.right_tag.setText(right_tag)
        self.sub_lbl.setText(subtitle)
        self._ratio = max(0.03, min(1.0, ratio))
        self._bar_color = bar_color
        self.right_tag.setStyleSheet(f"color: {bar_color}; font-size: 11px; font-weight: 700;")
        self._update_bar()


class SensorCard(QFrame):
    """Kartu suhu detail pada slide Thermal & Grafik."""

    def __init__(self, sensor_id: str) -> None:
        super().__init__()
        self.sensor_id = sensor_id
        self._theme = clone_theme(DEFAULT_PRESET_ID)
        self.setObjectName("sensorCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 10)
        layout.setSpacing(5)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.swatch = QFrame()
        self.swatch.setFixedSize(8, 8)
        self.title_lbl = QLabel("--")
        self.badge_lbl = QLabel("AMAN")
        self.badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_lbl.setFixedHeight(19)

        top_row.addWidget(self.swatch)
        top_row.addWidget(self.title_lbl, 1)
        top_row.addWidget(self.badge_lbl)
        layout.addLayout(top_row)

        mid_row = QHBoxLayout()
        self.temp_lbl = QLabel("--.-°C")
        self.minmax_lbl = QLabel("Min --°\nMax --°")
        self.minmax_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        mid_row.addWidget(self.temp_lbl)
        mid_row.addStretch(1)
        mid_row.addWidget(self.minmax_lbl)
        layout.addLayout(mid_row)

        self.sub_lbl = QLabel("")
        layout.addWidget(self.sub_lbl)

        self.bar_bg = QFrame()
        self.bar_bg.setFixedHeight(5)
        self.bar_fill = QFrame(self.bar_bg)
        self.bar_fill.setFixedHeight(5)
        self._ratio = 0.0
        self._bar_color = "#489b82"
        layout.addWidget(self.bar_bg)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._update_bar_geometry()

    def _update_bar_geometry(self) -> None:
        w = max(5, int(self.bar_bg.width() * self._ratio))
        self.bar_fill.setGeometry(0, 0, w, 5)
        self.bar_fill.setStyleSheet(f"background-color: {self._bar_color}; border-radius: 2px;")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        line_col = theme["sensor_colors"].get(self.sensor_id, theme["accent"])
        self.swatch.setStyleSheet(f"background-color: {line_col}; border-radius: 4px;")
        self.setStyleSheet(
            f"""
            QFrame#sensorCard {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 10px;
            }}
            """
        )
        self.title_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 12px; font-weight: 700;")
        self.temp_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 22px; font-weight: 700;")
        self.minmax_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 10px;")
        self.sub_lbl.setStyleSheet(f"color: {theme['text_muted']}; font-size: 10px;")
        self.bar_bg.setStyleSheet(f"background-color: {theme['bg_elevated']}; border-radius: 2px;")

    def update_sensor(self, sensor: dict[str, Any], min_c: float, max_c: float) -> None:
        temp_c = float(sensor["temp_c"])
        status = sensor.get("status", "normal")
        status_hex, status_text = status_hex_for(self._theme, status)

        self.title_lbl.setText(sensor["short_name"] if len(sensor["name"]) > 22 else sensor["name"])
        self.setToolTip(f"{sensor['name']}\n{sensor.get('subtitle', '')}")
        self.temp_lbl.setText(f"{temp_c:.1f}°C")
        self.sub_lbl.setText(sensor.get("subtitle", ""))
        self.minmax_lbl.setText(f"Min {min_c:.0f}°C\nMax {max_c:.0f}°C")

        self.badge_lbl.setText(f" {status_text} ")
        self.badge_lbl.setStyleSheet(
            f"""
            background-color: {status_hex}24;
            color: {status_hex};
            border: 1px solid {status_hex}66;
            border-radius: 4px;
            font-size: 9px;
            font-weight: 700;
            padding: 0 5px;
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
        self._theme = clone_theme(DEFAULT_PRESET_ID)
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.update()

    def push_sample(self, sensors: list[dict[str, Any]]) -> None:
        for s in sensors:
            sid = s["id"]
            if sid not in self.series:
                self.series[sid] = collections.deque(maxlen=self.max_points)
            self.series[sid].append(float(s["temp_c"]))
            self.labels[sid] = s["short_name"]
        self.update()

    def clear_history(self) -> None:
        for dq in self.series.values():
            dq.clear()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = self._theme
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        rect = self.rect()
        painter.setPen(QPen(QColor(t["border"]), 1))
        painter.setBrush(QColor(t["bg_card"]))
        painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

        painter.setPen(QColor(t["text_primary"]))
        painter.setFont(QFont("Sans Serif", 11, QFont.Weight.DemiBold))
        painter.drawText(
            QRectF(16, 10, 280, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Grafik Riwayat Suhu (60 Detik Terakhir)",
        )

        painter.setFont(QFont("Sans Serif", 9))
        lx = rect.width() - 16
        sensor_cols = t.get("sensor_colors", {})
        for sid in reversed(list(self.series.keys())):
            lbl = self.labels.get(sid, sid)
            col = QColor(sensor_cols.get(sid, t["accent"]))
            text_w = painter.fontMetrics().horizontalAdvance(lbl) + 22
            lx -= text_w
            if lx < 260:
                break
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(lx + 5, 20), 4.0, 4.0)
            painter.setPen(QColor(t["text_secondary"]))
            painter.drawText(
                QRectF(lx + 13, 10, text_w, 20),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )

        plot_left = 48.0
        plot_right = float(rect.width() - 18)
        plot_top = 40.0
        plot_bottom = float(rect.height() - 24)
        plot_w = max(10.0, plot_right - plot_left)
        plot_h = max(10.0, plot_bottom - plot_top)

        all_vals = [v for dq in self.series.values() for v in dq]
        y_min = 30.0
        y_max = 90.0
        if all_vals:
            y_min = max(0.0, float((int(min(all_vals)) // 10) * 10 - 5))
            y_max = max(y_min + 25.0, float(((int(max(all_vals)) // 10) + 2) * 10))

        painter.setFont(QFont("Sans Serif", 8))
        steps = 4
        for i in range(steps + 1):
            frac = i / steps
            val = y_max - frac * (y_max - y_min)
            y = plot_top + frac * plot_h
            painter.setPen(QPen(QColor(t["bg_elevated"]), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot_left, y), QPointF(plot_right, y))

            painter.setPen(QColor(t["text_muted"]))
            painter.drawText(
                QRectF(4, y - 8, plot_left - 10, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{val:.0f}°C",
            )

        for sid, dq in self.series.items():
            pts = list(dq)
            if not pts:
                continue
            col = QColor(sensor_cols.get(sid, t["accent"]))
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
                painter.setPen(QPen(col, 2.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        painter.setPen(QColor(t["text_muted"]))
        painter.drawText(QRectF(plot_left, plot_bottom + 4, 90, 15), Qt.AlignmentFlag.AlignLeft, "-60 detik")
        painter.drawText(QRectF(plot_right - 90, plot_bottom + 4, 90, 15), Qt.AlignmentFlag.AlignRight, "Sekarang")
        painter.end()


class ThermalPage(QWidget):
    """Slide 2: Kartu suhu lengkap dan grafik 60 detik lega."""

    def __init__(self) -> None:
        super().__init__()
        self._theme = clone_theme(DEFAULT_PRESET_ID)
        self.min_records: dict[str, float] = {}
        self.max_records: dict[str, float] = {}
        self.cards: dict[str, SensorCard] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.hdr_lbl = QLabel("Detail Sensor Thermal Hardware")
        layout.addWidget(self.hdr_lbl)

        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(10)
        layout.addLayout(self.cards_grid)

        self.chart = HistoryChartWidget(max_points=60)
        layout.addWidget(self.chart, 1)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self.hdr_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 14px; font-weight: 700;")
        for card in self.cards.values():
            card.apply_theme(theme)
        self.chart.apply_theme(theme)

    def reset_history(self) -> None:
        self.min_records.clear()
        self.max_records.clear()
        self.chart.clear_history()

    def update_sensors(self, sensors: list[dict[str, Any]]) -> None:
        cols_per_row = 5 if len(sensors) <= 5 else 3
        for idx, s in enumerate(sensors):
            sid = s["id"]
            t_val = float(s["temp_c"])
            self.min_records[sid] = min(self.min_records.get(sid, t_val), t_val)
            self.max_records[sid] = max(self.max_records.get(sid, t_val), t_val)

            if sid not in self.cards:
                card = SensorCard(sid)
                card.apply_theme(self._theme)
                self.cards[sid] = card
                self.cards_grid.addWidget(card, idx // cols_per_row, idx % cols_per_row)

            self.cards[sid].update_sensor(s, self.min_records[sid], self.max_records[sid])

        self.chart.push_sample(sensors)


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
        self._theme = clone_theme(DEFAULT_PRESET_ID)

        self._bold_font = QFont("Sans Serif", 10, QFont.Weight.DemiBold)
        self._mono_font = QFont("Monospace", 9)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, len(self.COLUMNS) - 1),
            )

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
        t = self._theme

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
                    return QColor(t["status_hot"])
                if rss_mb >= 150:
                    return QColor(t["status_warm"])
                if rss_mb > 0:
                    return QColor(t["accent"])
                return QColor(t["text_muted"])
            if col_idx == 5:
                swap_mb = row["swap_kb"] / 1024.0
                if swap_mb >= 300:
                    return QColor(t["status_warm"])
                if swap_mb > 0:
                    return QColor(t["text_secondary"])
                return QColor(t["text_muted"])
            if row.get("is_kernel"):
                return QColor(t["text_muted"])
            if col_idx == 2 and row["user"] == "root":
                return QColor(t["text_secondary"])
            return QColor(t["text_primary"])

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


class MemoryAndProcessesPage(QWidget):
    """Slide 3: Detail Memori (RAM, VRAM+GTT, Swap, ZRAM) + Tabel seluruh proses."""

    def __init__(self) -> None:
        super().__init__()
        self._theme = clone_theme(DEFAULT_PRESET_ID)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(10)
        self.ram_tile = MetricTile("RAM Sistem")
        self.vram_tile = MetricTile("VRAM + GTT GPU")
        self.swap_tile = MetricTile("Swap File (Disk)")
        self.zram_tile = MetricTile("ZRAM (Terkompresi)")
        for tile in (self.ram_tile, self.vram_tile, self.swap_tile, self.zram_tile):
            tiles_row.addWidget(tile, 1)
        root.addLayout(tiles_row)

        self.panel = QFrame()
        self.panel.setObjectName("memoryPanel")
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.title_lbl = QLabel("Daftar Seluruh Aplikasi & Proses Sistem")
        top_row.addWidget(self.title_lbl)

        self.count_lbl = QLabel("0 proses")
        top_row.addWidget(self.count_lbl, 1)

        self.group_chk = QCheckBox("Gabungkan per nama aplikasi")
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
        root.addWidget(self.panel, 1)

        self.search_input.textChanged.connect(self._on_filter_changed)
        self.group_chk.toggled.connect(self._on_group_toggled)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        for tile in (self.ram_tile, self.vram_tile, self.swap_tile, self.zram_tile):
            tile.apply_theme(theme)

        self.title_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 13px; font-weight: 700;")
        self.count_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 11px; font-weight: 600;")
        self.panel.setStyleSheet(
            f"""
            QFrame#memoryPanel {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 12px;
            }}
            QLineEdit {{
                background-color: {theme['bg_root']};
                color: {theme['text_primary']};
                border: 1px solid {theme['border']};
                border-radius: 7px;
                padding: 5px 10px;
                font-size: 12px;
            }}
            QLineEdit:focus {{
                border-color: {theme['accent']};
            }}
            QTableView {{
                background-color: {theme['bg_root']};
                alternate-background-color: {theme['bg_sidebar']};
                color: {theme['text_primary']};
                border: 1px solid {theme['border']};
                border-radius: 8px;
                gridline-color: {theme['bg_elevated']};
                selection-background-color: {theme['accent_soft']};
                selection-color: {theme['text_primary']};
                font-size: 12px;
            }}
            QHeaderView::section {{
                background-color: {theme['bg_elevated']};
                color: {theme['text_secondary']};
                font-weight: 700;
                font-size: 11px;
                border: none;
                border-right: 1px solid {theme['border']};
                border-bottom: 1px solid {theme['border']};
                padding: 6px 8px;
            }}
            """
        )
        self.model.apply_theme(theme)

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
            self.count_lbl.setText(f"· Semua {raw} proses aktif ditampilkan")

    def refresh_data(self, data: dict[str, Any], processes: list[dict[str, Any]] | None) -> None:
        t = self._theme
        mem = data.get("memory", {})
        gpu = data.get("gpu", {})

        ram_pct = float(mem.get("percent", 0.0))
        self.ram_tile.update_metric(
            f"{mem.get('used_gb', 0.0):.2f} / {mem.get('total_gb', 0.0):.2f} GB",
            f"{ram_pct:.1f}%",
            f"Tersedia {mem.get('available_gb', 0.0):.2f} GB",
            ram_pct / 100.0,
            usage_color_for(t, ram_pct),
        )

        vram_pct = float(gpu.get("vram_percent", 0.0))
        self.vram_tile.update_metric(
            f"{gpu.get('vram_used_gb', 0.0):.2f} / {gpu.get('vram_total_gb', 0.0):.2f} GB",
            f"{vram_pct:.1f}%",
            f"GTT Shared: {gpu.get('gtt_used_gb', 0.0):.2f} / {gpu.get('gtt_total_gb', 0.0):.2f} GB",
            vram_pct / 100.0,
            usage_color_for(t, vram_pct),
        )

        if mem.get("swapfile_active"):
            sf_pct = float(mem.get("swapfile_percent", 0.0))
            self.swap_tile.update_metric(
                f"{mem.get('swapfile_used_gb', 0.0):.2f} / {mem.get('swapfile_total_gb', 0.0):.2f} GB",
                f"{sf_pct:.1f}%",
                f"Lokasi: {mem.get('swapfile_name', '/swap.img')}",
                sf_pct / 100.0,
                usage_color_for(t, sf_pct),
            )
        else:
            self.swap_tile.update_metric("Tidak Aktif", "0%", "Tidak ada swap file disk", 0.03, t["text_muted"])

        if mem.get("zram_active"):
            zr_pct = float(mem.get("zram_percent", 0.0))
            self.zram_tile.update_metric(
                f"{mem.get('zram_used_gb', 0.0):.2f} / {mem.get('zram_total_gb', 0.0):.2f} GB",
                f"Rasio {mem.get('zram_ratio', 1.0):.1f}x",
                f"RAM fisik {mem.get('zram_phys_ram_gb', 0.0):.2f} GB ({mem.get('zram_name', '/dev/zram0')})",
                zr_pct / 100.0,
                usage_color_for(t, zr_pct),
            )
        else:
            self.zram_tile.update_metric("Tidak Aktif", "0%", "Modul ZRAM tidak aktif", 0.03, t["text_muted"])

        if processes is not None:
            v_scroll = self.table.verticalScrollBar().value()
            h_scroll = self.table.horizontalScrollBar().value()
            self.model.update_processes(processes, mem.get("total_kb", 1))
            self.table.verticalScrollBar().setValue(v_scroll)
            self.table.horizontalScrollBar().setValue(h_scroll)
            self._update_count_label()


class ThemeStudioPage(QWidget):
    """Slide 4: Pemilihan Preset Tema & Custom Color Picker tersimpan."""

    theme_changed = pyqtSignal(str, dict)

    def __init__(self, preset_id: str, theme: dict[str, Any]) -> None:
        super().__init__()
        self._preset_id = preset_id
        self._theme = theme
        self._preset_cards: dict[str, QPushButton] = {}
        self._swatch_btns: dict[str, QPushButton] = {}

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 6, 0)
        body_lay.setSpacing(14)

        self.hdr_lbl = QLabel("Preset Warna & Kustomisasi Tampilan")
        self.sub_lbl = QLabel(
            "Pilih preset bawaan atau ubah komponen warna secara langsung. "
            "Pengaturan tersimpan otomatis ke ~/.config/suhu-monitor/theme.json."
        )
        self.sub_lbl.setWordWrap(True)
        body_lay.addWidget(self.hdr_lbl)
        body_lay.addWidget(self.sub_lbl)

        presets_grid = QGridLayout()
        presets_grid.setSpacing(10)
        for idx, (pid, pdata) in enumerate(THEME_PRESETS.items()):
            btn = QPushButton()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(74)
            btn.setText(f"{pdata['name']}\n{pdata['desc']}")
            btn.clicked.connect(lambda _c=False, p=pid: self._pick_preset(p))
            self._preset_cards[pid] = btn
            presets_grid.addWidget(btn, idx // 2, idx % 2)
        body_lay.addLayout(presets_grid)

        self.custom_box = QFrame()
        self.custom_box.setObjectName("customBox")
        c_lay = QVBoxLayout(self.custom_box)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        c_top = QHBoxLayout()
        self.custom_hdr = QLabel("Kustomisasi Warna Komponen")
        self.reset_btn = QPushButton("Reset ke Bawaan Preset")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_current_preset)
        c_top.addWidget(self.custom_hdr)
        c_top.addStretch(1)
        c_top.addWidget(self.reset_btn)
        c_lay.addLayout(c_top)

        swatch_grid = QGridLayout()
        swatch_grid.setSpacing(8)
        items = [
            ("bg_root", "Latar Belakang"),
            ("bg_sidebar", "Panel Sidebar"),
            ("bg_card", "Kartu / Panel"),
            ("border", "Garis Batas"),
            ("accent", "Aksen Utama (Biru)"),
            ("text_primary", "Teks Utama"),
            ("status_normal", "Status Aman"),
            ("status_warm", "Status Hangat"),
            ("status_hot", "Status Panas"),
            ("sensor:cpu", "Grafik CPU"),
            ("sensor:gpu", "Grafik GPU"),
            ("sensor:nvme1", "Grafik NVMe 1"),
            ("sensor:nvme2", "Grafik NVMe 2"),
            ("sensor:wifi", "Grafik Wi-Fi"),
        ]
        for idx, (key, label) in enumerate(items):
            cell = QHBoxLayout()
            cell.setSpacing(8)
            lbl = QLabel(label)
            btn = QPushButton("")
            btn.setFixedSize(78, 26)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key, title=label: self._pick_color(k, title))
            self._swatch_btns[key] = btn
            cell.addWidget(lbl, 1)
            cell.addWidget(btn)
            wrap = QWidget()
            wrap.setLayout(cell)
            swatch_grid.addWidget(wrap, idx // 2, idx % 2)
        c_lay.addLayout(swatch_grid)

        body_lay.addWidget(self.custom_box)
        body_lay.addStretch(1)

        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.apply_theme(theme, preset_id)

    def _pick_preset(self, preset_id: str) -> None:
        self._preset_id = preset_id
        self._theme = clone_theme(preset_id)
        save_theme_config(self._preset_id, self._theme)
        self.theme_changed.emit(self._preset_id, self._theme)

    def _reset_current_preset(self) -> None:
        self._theme = clone_theme(self._preset_id)
        save_theme_config(self._preset_id, self._theme)
        self.theme_changed.emit(self._preset_id, self._theme)

    def _pick_color(self, key: str, label: str) -> None:
        if key.startswith("sensor:"):
            sid = key.split(":", 1)[1]
            cur_hex = self._theme["sensor_colors"].get(sid, self._theme["accent"])
        else:
            cur_hex = self._theme.get(key, self._theme["accent"])

        chosen = QColorDialog.getColor(QColor(cur_hex), self, f"Pilih Warna — {label}")
        if not chosen.isValid():
            return
        hex_val = chosen.name()
        if key.startswith("sensor:"):
            sid = key.split(":", 1)[1]
            self._theme["sensor_colors"][sid] = hex_val
        else:
            self._theme[key] = hex_val
            if key == "accent":
                c = QColor(hex_val)
                dark = QColor(
                    max(12, int(c.red() * 0.35)),
                    max(12, int(c.green() * 0.35)),
                    max(18, int(c.blue() * 0.42)),
                )
                self._theme["accent_soft"] = dark.name()

        save_theme_config(self._preset_id, self._theme)
        self.theme_changed.emit(self._preset_id, self._theme)

    def apply_theme(self, theme: dict[str, Any], preset_id: str | None = None) -> None:
        if preset_id is not None:
            self._preset_id = preset_id
        self._theme = theme

        self.hdr_lbl.setStyleSheet(f"color: {theme['text_primary']}; font-size: 14px; font-weight: 700;")
        self.sub_lbl.setStyleSheet(f"color: {theme['text_secondary']}; font-size: 12px;")
        self.custom_hdr.setStyleSheet(f"color: {theme['text_primary']}; font-size: 13px; font-weight: 700;")
        self.custom_box.setStyleSheet(
            f"""
            QFrame#customBox {{
                background-color: {theme['bg_card']};
                border: 1px solid {theme['border']};
                border-radius: 12px;
            }}
            QLabel {{
                color: {theme['text_secondary']};
                font-size: 12px;
            }}
            """
        )

        for pid, btn in self._preset_cards.items():
            active = pid == self._preset_id
            pdata = THEME_PRESETS[pid]
            if active:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: {theme['accent_soft']};
                        color: {theme['text_primary']};
                        border: 2px solid {theme['accent']};
                        border-radius: 10px;
                        padding: 10px 14px;
                        text-align: left;
                        font-size: 12px;
                        font-weight: 700;
                    }}
                    """
                )
            else:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: {theme['bg_card']};
                        color: {theme['text_secondary']};
                        border: 1px solid {theme['border']};
                        border-left: 4px solid {pdata['accent']};
                        border-radius: 10px;
                        padding: 10px 14px;
                        text-align: left;
                        font-size: 12px;
                        font-weight: 600;
                    }}
                    QPushButton:hover {{
                        background-color: {theme['bg_elevated']};
                        color: {theme['text_primary']};
                    }}
                    """
                )

        for key, btn in self._swatch_btns.items():
            if key.startswith("sensor:"):
                hex_val = theme["sensor_colors"].get(key.split(":", 1)[1], theme["accent"])
            else:
                hex_val = theme.get(key, theme["accent"])
            c = QColor(hex_val)
            lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            fg = "#0d1117" if lum > 140 else "#f1f5f9"
            btn.setText(hex_val.upper())
            btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: {hex_val};
                    color: {fg};
                    border: 1px solid {theme['border']};
                    border-radius: 6px;
                    font-family: Monospace;
                    font-size: 11px;
                    font-weight: 700;
                }}
                """
            )


class SuhuMainWindow(QMainWindow):
    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("Pemantau Sistem & Hardware")
        self.resize(1160, 790)
        self._force_quit = False
        self._paused = False
        self._alert_sent = False
        self._tick_count = 0

        self._preset_id, self._theme = load_saved_theme()

        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)

        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Sidebar Kiri (Navigasi antar slide)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(208)
        sb_lay = QVBoxLayout(self.sidebar)
        sb_lay.setContentsMargins(12, 16, 12, 14)
        sb_lay.setSpacing(6)

        self.app_brand = QLabel("SYSTEM MONITOR")
        self.app_brand.setObjectName("brandTitle")
        self.app_model = QLabel("Hardware Telemetry")
        self.app_model.setObjectName("brandSub")
        sb_lay.addWidget(self.app_brand)
        sb_lay.addWidget(self.app_model)
        sb_lay.addSpacing(12)

        self.nav_buttons: list[QPushButton] = []
        for idx, title in enumerate(
            ("Ringkasan", "Thermal & Grafik", "Memori & Proses", "Tema & Warna")
        ):
            btn = QPushButton(title)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self.switch_page(i))
            self.nav_buttons.append(btn)
            sb_lay.addWidget(btn)

        sb_lay.addStretch(1)

        self.tray_chk = QCheckBox("Tutup ke System Tray")
        self.tray_chk.setChecked(True)
        sb_lay.addWidget(self.tray_chk)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self.pause_btn = QPushButton("Jeda")
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self.reset_stats)
        ctrl_row.addWidget(self.pause_btn, 1)
        ctrl_row.addWidget(self.reset_btn, 1)
        sb_lay.addLayout(ctrl_row)

        shell.addWidget(self.sidebar)

        # Area Konten Kanan (Header singkat + Sliding Stack)
        content_wrap = QWidget()
        content_lay = QVBoxLayout(content_wrap)
        content_lay.setContentsMargins(18, 14, 18, 14)
        content_lay.setSpacing(10)

        hdr = QHBoxLayout()
        self.page_title_lbl = QLabel("Ringkasan Sistem")
        self.page_title_lbl.setObjectName("pageHeader")
        self.status_bar_lbl = QLabel("Membaca sensor...")
        self.status_bar_lbl.setObjectName("pageStatus")
        self.status_bar_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hdr.addWidget(self.page_title_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.status_bar_lbl)
        content_lay.addLayout(hdr)

        self.stack = SlidingStackedWidget()
        self.overview_page = DashboardOverviewPage(self.switch_page)
        self.thermal_page = ThermalPage()
        self.memory_page = MemoryAndProcessesPage()
        self.theme_page = ThemeStudioPage(self._preset_id, self._theme)
        self.theme_page.theme_changed.connect(self._on_theme_changed)

        self.stack.addWidget(self.overview_page)
        self.stack.addWidget(self.thermal_page)
        self.stack.addWidget(self.memory_page)
        self.stack.addWidget(self.theme_page)
        content_lay.addWidget(self.stack, 1)

        shell.addWidget(content_wrap, 1)

        self._page_titles = [
            "Ringkasan Sistem",
            "Thermal & Grafik Riwayat",
            "Memori & Daftar Proses",
            "Tema & Kustomisasi Warna",
        ]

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
        self.tray.setIcon(make_temp_tray_icon(0.0, "normal", self._theme))
        self.tray.show()

        self._apply_theme_all()
        self._update_nav_styles(0)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh_all)
        self.timer.start()

        self.refresh_all(force_processes=True)
        if not start_minimized:
            self.show()

    def _on_theme_changed(self, preset_id: str, theme: dict[str, Any]) -> None:
        self._preset_id = preset_id
        self._theme = theme
        self._apply_theme_all()

    def _apply_theme_all(self) -> None:
        t = self._theme
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget#centralRoot {{
                background-color: {t['bg_root']};
                color: {t['text_primary']};
            }}
            QFrame#sidebar {{
                background-color: {t['bg_sidebar']};
                border-right: 1px solid {t['border']};
            }}
            QLabel#brandTitle {{
                color: {t['accent']};
                font-size: 12px;
                font-weight: 800;
                letter-spacing: 0.9px;
            }}
            QLabel#brandSub {{
                color: {t['text_muted']};
                font-size: 11px;
            }}
            QLabel#pageHeader {{
                color: {t['text_primary']};
                font-size: 17px;
                font-weight: 700;
            }}
            QLabel#pageStatus {{
                color: {t['text_secondary']};
                font-size: 11px;
            }}
            QPushButton {{
                background-color: {t['bg_elevated']};
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                border-color: {t['accent']};
            }}
            QCheckBox {{
                color: {t['text_secondary']};
                font-size: 11px;
            }}
            """
        )
        self._update_nav_styles(self.stack.currentIndex())
        self.overview_page.apply_theme(t)
        self.thermal_page.apply_theme(t)
        self.memory_page.apply_theme(t)
        self.theme_page.apply_theme(t, self._preset_id)

    def _update_nav_styles(self, active_idx: int) -> None:
        t = self._theme
        for idx, btn in enumerate(self.nav_buttons):
            if idx == active_idx:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: {t['accent_soft']};
                        color: {t['text_primary']};
                        border: 1px solid {t['border']};
                        border-left: 4px solid {t['accent']};
                        border-radius: 8px;
                        padding: 9px 12px;
                        text-align: left;
                        font-size: 12px;
                        font-weight: 700;
                    }}
                    """
                )
            else:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background-color: transparent;
                        color: {t['text_secondary']};
                        border: 1px solid transparent;
                        border-radius: 8px;
                        padding: 9px 12px;
                        text-align: left;
                        font-size: 12px;
                        font-weight: 600;
                    }}
                    QPushButton:hover {{
                        background-color: {t['bg_elevated']};
                        color: {t['text_primary']};
                    }}
                    """
                )

    def switch_page(self, idx: int) -> None:
        if not (0 <= idx < len(self._page_titles)):
            return
        self.page_title_lbl.setText(self._page_titles[idx])
        self._update_nav_styles(idx)
        self.stack.slide_to_index(idx)
        if idx == 2:
            data = read_all_sensors()
            procs = read_all_processes_memory(data.get("memory", {}).get("total_kb", 1))
            self.memory_page.refresh_data(data, procs)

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
        self.pause_btn.setText("Lanjut" if self._paused else "Jeda")

    def reset_stats(self) -> None:
        self.thermal_page.reset_history()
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

        self.app_model.setText(cpu_info.get("model", "Hardware Telemetry"))
        self.overview_page.update_data(data)
        self.thermal_page.update_sensors(sensors)

        procs: list[dict[str, Any]] | None = None
        if force_processes or (self._tick_count % 2 == 0 and self.stack.currentIndex() == 2):
            procs = read_all_processes_memory(mem.get("total_kb", 1))
        self.memory_page.refresh_data(data, procs)

        self._tick_count += 1

        cpu_c = data.get("cpu_temp") or 0.0
        gpu_c = data.get("gpu_temp") or 0.0
        cpu_pct = cpu_info.get("percent", 0.0)
        gpu_pct = gpu_info.get("busy_percent", 0)
        watts = pwr_info.get("display_watts", 0.0)
        ram_pct = mem.get("percent", 0.0)
        overall = data.get("overall_status", "normal")
        _, status_text = status_hex_for(self._theme, overall)

        self.status_bar_lbl.setText(
            f"{data['time_str']}  |  CPU {cpu_pct:.0f}% ({cpu_c:.1f}°C)  |  "
            f"GPU {gpu_pct}% ({gpu_c:.1f}°C)  |  {watts:.1f} W  |  Status: {status_text}"
        )

        icon = make_temp_tray_icon(cpu_c, overall, self._theme)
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
    app.setApplicationName("Pemantau Sistem & Hardware")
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
