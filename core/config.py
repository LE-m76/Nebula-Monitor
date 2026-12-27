"""应用设置：JSON 持久化（%APPDATA%\\NebulaMonitor\\settings.json）。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict, field

FLOAT_METRICS = {"cpu": "CPU", "mem": "内存", "gpu": "GPU", "net": "网络上下行", "disk": "磁盘读写"}
DEFAULT_METRICS = ("cpu", "mem", "gpu", "net")


def valid_metrics(items) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return list(DEFAULT_METRICS)
    return list(dict.fromkeys(k for k in items if isinstance(k, str) and k in FLOAT_METRICS)) or list(DEFAULT_METRICS)


def _config_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "NebulaMonitor")
    os.makedirs(path, exist_ok=True)
    return path


CONFIG_PATH = os.path.join(_config_dir(), "settings.json")


def _default_engine():
    from core.offline_translation import installed
    return "offline" if installed("en_zh") and installed("zh_en") else "mymemory"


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
    disk_windows_update: bool = False
    disk_recycle_bin: bool = False
    disk_crash_dumps: bool = False
    disk_delivery_optimization: bool = False
    # 界面
    accent: str = "#2563EB"
    theme_mode: str = "auto"          # auto / light / dark
    mica_effect: bool = True          # Win11 云母背景
    window_opacity: int = 100
    # 告警
    alert_enabled: bool = False
    alert_cpu: int = 90
    alert_mem: int = 90
    alert_disk: int = 95
    alert_duration: int = 15
    alert_cooldown: int = 300
    bluetooth_alerts: bool = False
    bluetooth_threshold: int = 20
    capture_hotkey: bool = False
    # 工具页记忆
    convert_format: str = "WEBP"
    convert_quality: int = 88
    convert_max_side: int = 0
    convert_dir: str = ""
    convert_recursive: bool = True
    convert_keep_exif: bool = False
    recent_colors: list[str] = field(default_factory=list)
    recent_tools: list[str] = field(default_factory=list)
    favorite_tools: list[str] = field(default_factory=list)
    translation_engine: str = field(default_factory=_default_engine)
    translation_source: str = "auto"
    translation_target: str = "zh-CN"
    libretranslate_url: str = "http://127.0.0.1:5000"
    # 状态记忆
    last_page: int = 0
    last_route: str = ""
    # 性能浮窗
    floating_layout: str = "compact"      # compact / detail
    floating_metrics: list[str] = field(default_factory=lambda: list(DEFAULT_METRICS))
    floating_opacity: int = 90
    floating_locked: bool = False
    floating_pos: list = field(default_factory=list)

    def save(self) -> None:
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def clamp(self) -> None:
        if not isinstance(self.favorite_tools, list):
            self.favorite_tools = []
        if self.translation_engine not in ("mymemory", "offline", "libre"):
            self.translation_engine = "mymemory"
        if not isinstance(self.libretranslate_url, str):
            self.libretranslate_url = ""
        self.refresh_ms = max(500, min(10000, int(self.refresh_ms)))
        self.history_points = max(20, min(180, int(self.history_points)))
        self.auto_clean_threshold = max(60, min(99, int(self.auto_clean_threshold)))
        self.window_opacity = max(85, min(100, int(self.window_opacity)))
        self.convert_quality = max(40, min(100, int(self.convert_quality)))
        self.convert_max_side = max(0, min(20000, int(self.convert_max_side)))
        self.last_page = max(0, min(12, int(self.last_page)))
        self.floating_metrics = valid_metrics(self.floating_metrics)
        self.bluetooth_threshold = max(5, min(50, int(self.bluetooth_threshold)))
        self.alert_duration = max(0,min(300,int(self.alert_duration)))
        self.alert_cooldown = max(30,min(3600,int(self.alert_cooldown)))
        if self.floating_layout not in ("compact", "detail"):
            self.floating_layout = "compact"
        self.floating_opacity = max(40, min(100, int(self.floating_opacity)))
        if not (isinstance(self.floating_pos, list) and len(self.floating_pos) == 2):
            self.floating_pos = []
        if self.theme_mode not in ("auto", "light", "dark"):
            self.theme_mode = "auto"
        for name in ("alert_cpu", "alert_mem", "alert_disk"):
            setattr(self, name, max(50, min(100, int(getattr(self, name)))))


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
