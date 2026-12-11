"""设计系统：深色图标导航栏 + 浅色内容区的现代仪表盘风格。

令牌集中管理，QSS 只构建一次，避免运行时反复解析样式。
"""
from __future__ import annotations

from PySide6.QtGui import QColor

# ---- 表面 ----
BG = "#F4F6F9"
CARD = "#FFFFFF"
CARD_ALT = "#FAFBFC"
BORDER = "#E9ECF1"
BORDER_STRONG = "#D6DBE3"
RAIL = "#101827"
RAIL_HOVER = "#1B2434"
RAIL_TEXT = "#93A0B5"
RAIL_ACTIVE = "#FFFFFF"

# ---- 文本 ----
TEXT = "#0F172A"
TEXT_SUB = "#64748B"
TEXT_FAINT = "#94A3B8"

# ---- 品牌与状态 ----
PRIMARY = "#2563EB"
PRIMARY_HOVER = "#1D4ED8"
PRIMARY_SOFT = "#EFF4FF"
GREEN = "#16A34A"
GREEN_SOFT = "#E7F8EE"
AMBER = "#D97706"
AMBER_SOFT = "#FEF4E6"
RED = "#DC2626"
RED_SOFT = "#FDECEC"
PURPLE = "#7C3AED"
CYAN = "#0891B2"

# ---- 图表 ----
CHART_CPU = "#2563EB"
CHART_MEM = "#7C3AED"
CHART_GPU = "#0EA5A4"
CHART_DISK = "#D97706"
TRACK = "#EDF0F5"

FONT_FAMILY = "Microsoft YaHei UI, Segoe UI, Inter, system-ui, sans-serif"
RADIUS_CARD = 14
RADIUS_CTL = 9


def build_qss(accent: str = PRIMARY, compact: bool = False) -> str:
    fs = 12.5 if compact else 13
    btn_pad = "7px 14px" if compact else "8px 16px"
    card_r = 12 if compact else RADIUS_CARD
    return f"""
* {{ font-family: {FONT_FAMILY}; outline: none; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: {fs}px; }}

/* ---------- 导航栏 ---------- */
QWidget#Rail {{ background: {RAIL}; }}
QToolButton#RailItem {{
    background: transparent;
    border: none;
    border-radius: 10px;
    color: {RAIL_TEXT};
    font-size: 10.5px;
    padding: 8px 2px 6px;
}}
QToolButton#RailItem:hover {{ background: {RAIL_HOVER}; color: #E2E8F0; }}
QToolButton#RailItem:checked {{
    background: rgba(255,255,255,0.10);
    color: {RAIL_ACTIVE};
    font-weight: 700;
}}

/* ---------- 卡片 ---------- */
QFrame#Card {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: {card_r}px;
}}
QFrame#CardFlat {{
    background: {CARD_ALT};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#HLine {{ background: {BORDER}; max-height: 1px; border: none; }}

/* ---------- 文本 ---------- */
QLabel#PageTitle {{ font-size: 21px; font-weight: 800; color: {TEXT}; }}
QLabel#PageSub {{ font-size: 12px; color: {TEXT_SUB}; }}
QLabel#CardTitle {{ font-size: 13.5px; font-weight: 700; color: {TEXT}; }}
QLabel#CardHint {{ font-size: 11.5px; color: {TEXT_FAINT}; }}
QLabel#KpiValue {{ font-size: 26px; font-weight: 800; color: {TEXT}; }}
QLabel#KpiLabel {{ font-size: 11.5px; color: {TEXT_SUB}; }}
QLabel#Muted {{ color: {TEXT_SUB}; }}
QLabel#Faint {{ color: {TEXT_FAINT}; font-size: 11.5px; }}

/* ---------- 按钮 ---------- */
QPushButton {{
    background: {CARD};
    border: 1px solid {BORDER_STRONG};
    border-radius: {RADIUS_CTL}px;
    padding: {btn_pad};
    color: {TEXT};
}}
QPushButton:hover {{ border-color: {accent}; color: {accent}; }}
QPushButton:pressed {{ background: {CARD_ALT}; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; border-color: {BORDER}; background: {CARD_ALT}; }}
QPushButton#Primary {{
    background: {accent}; color: #FFFFFF; border: 1px solid {accent};
    font-weight: 700; padding: 9px 20px;
}}
QPushButton#Primary:hover {{ background: {PRIMARY_HOVER}; border-color: {PRIMARY_HOVER}; color: #FFFFFF; }}
QPushButton#Primary:disabled {{ background: #C7D2FE; border-color: #C7D2FE; color: #FFFFFF; }}
QPushButton#Ghost {{ background: transparent; border: none; color: {TEXT_SUB}; padding: 6px 10px; }}
QPushButton#Ghost:hover {{ background: {CARD_ALT}; color: {accent}; }}
QPushButton#Danger {{ color: {RED}; border-color: #F3C7C7; }}
QPushButton#Danger:hover {{ background: {RED_SOFT}; border-color: {RED}; color: {RED}; }}

/* ---------- 输入 ---------- */
QComboBox, QSpinBox, QLineEdit {{
    background: {CARD};
    border: 1px solid {BORDER_STRONG};
    border-radius: {RADIUS_CTL}px;
    padding: 7px 10px;
    selection-background-color: {PRIMARY_SOFT};
    selection-color: {TEXT};
}}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{ border-color: {accent}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: {CARD}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 4px; outline: none;
    selection-background-color: {PRIMARY_SOFT}; selection-color: {TEXT};
}}

/* ---------- 开关 / 勾选 ---------- */
QCheckBox {{ spacing: 9px; color: {TEXT}; background: transparent; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px;
    border: 1.5px solid {BORDER_STRONG}; background: {CARD};
}}
QCheckBox::indicator:hover {{ border-color: {accent}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QCheckBox::indicator:disabled {{ background: {TRACK}; border-color: {BORDER}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0px; border: none; }}

/* ---------- 滑块 ---------- */
QSlider::groove:horizontal {{ height: 5px; border-radius: 3px; background: {TRACK}; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 3px; }}
QSlider::handle:horizontal {{
    background: #FFFFFF; width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; border: 2px solid {accent};
}}

/* ---------- 表格 ---------- */
QTableWidget {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px;
    gridline-color: transparent; outline: none;
    alternate-background-color: {CARD_ALT};
}}
QTableWidget::item {{ padding: 7px 10px; border-bottom: 1px solid {BORDER}; }}
QTableWidget::item:selected {{ background: {PRIMARY_SOFT}; color: {TEXT}; }}
QHeaderView::section {{
    background: {CARD}; border: none; border-bottom: 1px solid {BORDER};
    padding: 9px 10px; color: {TEXT_FAINT}; font-weight: 700; font-size: 11.5px;
}}
QTableCornerButton::section {{ background: {CARD}; border: none; }}

/* ---------- 滚动条 ---------- */
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #CBD3DD; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_FAINT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #CBD3DD; border-radius: 4px; min-width: 32px; }}

/* ---------- 菜单 / 提示 ---------- */
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 8px 20px 8px 14px; border-radius: 7px; }}
QMenu::item:selected {{ background: {PRIMARY_SOFT}; color: {accent}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}
QToolTip {{ background: {TEXT}; color: #FFFFFF; border: none; padding: 6px 9px; border-radius: 6px; }}

/* ---------- 日志 ---------- */
QPlainTextEdit {{
    background: {CARD_ALT}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px; color: {TEXT_SUB};
    font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px;
}}
"""


def status_color(percent: float) -> str:
    if percent >= 85:
        return RED
    if percent >= 65:
        return AMBER
    return GREEN


def with_alpha(hex_color: str, alpha: int) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c
