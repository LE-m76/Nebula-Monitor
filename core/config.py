"""应用设置：JSON 持久化（%APPDATA%\\NebulaMonitor\\settings.json）。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict


def _config_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "NebulaMonitor")
    os.makedirs(path, exist_ok=True)
    return path


CONFIG_PATH = os.path.join(_config_dir(), "settings.json")


@dataclass
class Settings:
    # 采集
    refresh_ms: int = 1500
    history_points: int = 60
    # 性能
    animations: bool = True
    compact: bool = False
    pause_when_hidden: bool = True
    # 启动与托盘
    autostart: bool = False
    start_minimized: bool = False
    tray_show: bool = True
    minimize_to_tray: bool = True
    close_to_tray: bool = True
    show_tray_notification: bool = True
    tray_click_toggle: bool = True
    # 内存清理
    clean_working_set: bool = True
    clean_standby_list: bool = True
    clean_modified_page: bool = True
    clean_combined_list: bool = False
    clean_system_cache: bool = True
    auto_clean_memory: bool = False
    auto_clean_threshold: int = 85
    auto_clean_notify: bool = True
    # 磁盘清理
    disk_user_temp: bool = True
    disk_windows_temp: bool = True
    disk_thumbnails: bool = True
    disk_browser_cache: bool = True
    disk_windows_update: bool = True
    disk_recycle_bin: bool = False
    disk_crash_dumps: bool = True
    disk_delivery_optimization: bool = True
    # 界面
    accent: str = "#2563EB"
    window_opacity: int = 100
    # 工具页记忆
    convert_format: str = "WEBP"
    convert_quality: int = 88
    convert_max_side: int = 0
    convert_dir: str = ""
    # 状态记忆
    last_page: int = 0

    def save(self) -> None:
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def clamp(self) -> None:
        self.refresh_ms = max(500, min(10000, int(self.refresh_ms)))
        self.history_points = max(20, min(180, int(self.history_points)))
        self.auto_clean_threshold = max(60, min(99, int(self.auto_clean_threshold)))
        self.window_opacity = max(85, min(100, int(self.window_opacity)))
        self.convert_quality = max(40, min(100, int(self.convert_quality)))
        self.convert_max_side = max(0, min(20000, int(self.convert_max_side)))
        self.last_page = max(0, min(5, int(self.last_page)))


_instance: "Settings | None" = None


def get_settings() -> Settings:
    global _instance
    if _instance is not None:
        return _instance
    data: dict = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}

    valid = set(Settings.__dataclass_fields__)  # type: ignore[attr-defined]
    _instance = Settings(**{k: v for k, v in data.items() if k in valid})
    _instance.clamp()
    return _instance


def reset_settings() -> Settings:
    global _instance
    _instance = Settings()
    _instance.save()
    return _instance
