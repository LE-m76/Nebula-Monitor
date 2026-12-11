# Nebula Monitor · 星云监控

**轻量、简洁的 Windows 性能监控与系统清理工具** — 实时看 CPU / GPU / 内存 / 磁盘，顺手释放内存、清缓存、做一次一键优化。

> 纯 Python + PySide6 实现，界面全部自绘（环形仪表、折线、核心条、开关、图标均无图片资源），常驻右下角托盘。

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-6.x-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

---

## 界面预览

| 系统概览 | 进程管理 |
| --- | --- |
| ![概览](docs/screenshots/overview.png) | ![进程](docs/screenshots/process.png) |

| 清理 | 系统优化 |
| --- | --- |
| ![清理](docs/screenshots/clean.png) | ![优化](docs/screenshots/optimize.png) |

| 实用工具 | 设置 |
| --- | --- |
| ![工具](docs/screenshots/tools.png) | ![设置](docs/screenshots/settings.png) |

---

## 功能

### 系统概览
- KPI 条：CPU 使用率、内存占用、系统盘、GPU 占用一屏可见
- CPU / GPU 环形仪表 + 实时折线，颜色随负载在绿 / 橙 / 红之间过渡
- 内存环形图：已用、可用、总量
- 每个逻辑核心独立占用条，悬停查看数值
- 磁盘分区容量条（占用越高越警示）+ 系统信息、开机时长

### 进程管理
- 按内存 / CPU 排序的 Top 进程，支持名称搜索
- CPU 按整机占比换算，读数与任务管理器一致
- 页面可见时每 2.5 秒自动刷新；结束进程带确认，系统关键进程受保护

### 清理
- **内存释放**（参考 Mem Reduct 机制，不结束任何进程）
  - 裁剪进程工作集（`EmptyWorkingSet`）
  - 通过 `NtSetSystemInformation` 清理待机列表、修改页、合并列表与系统缓存
  - 非管理员运行时自动降级并提示
- **磁盘清理**：用户/系统临时文件、缩略图、浏览器 Cache、Windows 更新缓存、传递优化、崩溃转储；回收站默认不勾选
- 右侧磁盘空间卡片实时显示各分区占用

### 系统优化
- 一键优化：释放内存、清理临时文件、刷新 DNS、切换高性能电源，可自由勾选，逐步输出日志
- 电源计划一键切换（平衡 / 高性能 / 节能）
- 当前状态：内存占用、系统盘可用、开机自启、系统版本

### 实用工具
- 图片格式批量转换：PNG / JPEG / WEBP / BMP / TIFF
- 支持拖入文件或整个文件夹、递归扫描、质量与长边限制
- 不覆盖原文件，重名自动追加序号

### 设置与托盘
- 刷新间隔、历史点数、界面动画、窗口隐藏时暂停采集
- 开机自启、启动最小化到托盘、关闭窗口不退出
- 内存清理项与自动清理阈值、磁盘清理项默认勾选
- 强调色、窗口不透明度、紧凑布局
- 单击托盘图标切换显示，右键菜单可显示窗口 / 立即清理内存 / 退出

---

## 性能设计

Windows 上逐个进程读取内存需要 `OpenProcess`，主线程做必然掉帧，所以：

- **采集线程分级采样**：CPU/内存每轮，GPU 每 2 轮，磁盘每 3 轮，系统信息每 10 轮
- **进程枚举与磁盘扫描都在后台线程**，结果回来再填表，界面不阻塞
- 概览页控件复用，磁盘行只在分区数量变化时重建；进度条为自绘 `MiniBar`，不触发样式重算
- 页面按需创建，只打开概览时不必付出全部构造成本
- 静态信息（CPU 型号、NVML 句柄）只读一次并缓存
- 仪表盘可关闭动画直接跳变，进一步降低 CPU 占用

---

## 快速开始

```bash
git clone https://github.com/LE-m76/Nebula-Monitor.git
cd Nebula-Monitor

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

依赖：`PySide6`、`psutil`、`pynvml`、`Pillow`。

## 打包为单文件 exe

```bash
.venv\Scripts\python.exe tools\build_icon.py
.venv\Scripts\python.exe -m PyInstaller --noconfirm nebula-monitor.spec
```

产物：`dist\Nebula Monitor.exe`，免安装。单文件每次启动需自解压，首次打开几秒属正常。

---

## 目录结构

```
nebula-monitor/
├── app.py                  # 入口：窗口、托盘、单实例
├── run.py
├── nebula-monitor.spec     # PyInstaller 配置
├── core/
│   ├── config.py           # 设置持久化（%APPDATA%\NebulaMonitor\settings.json）
│   ├── sys_stats.py        # CPU / 内存 / 磁盘 / 系统信息
│   ├── gpu_stats.py        # NVML 显卡占用与显存
│   ├── memory_cleaner.py   # 工作集 + 原生内存列表清理
│   ├── disk_cleaner.py     # 白名单扫描与清理
│   ├── optimizer.py        # DNS / 电源计划 / 自启 / 一键优化
│   ├── image_convert.py    # 图片批量转换
│   └── processes.py        # 进程枚举与排序
├── ui/
│   ├── main_window.py      # 图标导航、顶栏、托盘联动
│   ├── overview_page.py
│   ├── process_page.py
│   ├── clean_page.py
│   ├── optimize_page.py
│   ├── tools_page.py
│   ├── settings_page.py
│   ├── theme.py            # 设计令牌 + QSS
│   └── widgets/            # 仪表、折线、环形图、核心条、开关、复选框、图标
├── workers/poller.py       # 后台采集线程
├── tools/                  # 图标生成、冒烟测试、截图脚本
├── docs/screenshots/       # 界面截图
└── assets/app.ico          # 原创图标
```

---

## 安全说明

- 只清理可再生的临时 / 缓存文件，不碰个人目录、系统关键目录与程序文件
- 遵循「先扫描 → 勾选 → 确认」流程，占用中或无权限的文件自动跳过，不强删
- 回收站、`Windows.old`、系统还原点默认不清理
- 一键优化只做内存释放、临时文件清理、DNS 刷新、电源计划切换；不改注册表策略、不禁用服务、不结束关键进程
- 全部数据本机处理，不上传

## 已知限制

- GPU 占用与显存经 NVML 读取，仅支持 NVIDIA 显卡；AMD / Intel 核显只显示可用性
- CPU 温度依赖传感器暴露，部分机型读不到时显示为不可用
- 开机自启写入当前用户 `Run` 键，无需管理员权限；不做系统级服务

## License

MIT
