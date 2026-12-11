# Nebula Monitor · 星云监控

轻量 Windows 系统监控与清理工具，支持 CPU、GPU、网络和蓝牙电量监控，并内置桌面与文件工具。

[下载 Windows x64 便携版](https://github.com/LE-m76/Nebula-Monitor/releases/latest)

![Python](https://img.shields.io/badge/Python-3.12%20CI-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-6.x-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-GPLv3-blue)

---

## 界面预览

以下为 v2.3.3 界面。设备、网络地址、测速结果和采样记录采用示例数据。

| 系统概览（浅色） | 系统概览（深色） |
| --- | --- |
| ![浅色概览](docs/screenshots/overview.png) | ![深色概览](docs/screenshots/overview-dark.png) |

| 网络监控 | 蓝牙设备 |
| --- | --- |
| ![网卡速率和流量](docs/screenshots/network.png) | ![设备列表和电量](docs/screenshots/devices.png) |

| 网络诊断、测速与 DNS 优选 | 蓝牙设备详情 |
| --- | --- |
| ![网络工具](docs/screenshots/network-tools.png) | ![蓝牙连接方式、地址和电量](docs/screenshots/device-detail.png) |

| 进程管理 | 历史记录 |
| --- | --- |
| ![进程列表](docs/screenshots/process.png) | ![性能趋势与历史数据](docs/screenshots/history.png) |

| 空间分析 | 启动项 |
| --- | --- |
| ![目录及大文件占用](docs/screenshots/storage.png) | ![开机启动项](docs/screenshots/startup.png) |

| 清理 | 系统优化 |
| --- | --- |
| ![清理](docs/screenshots/clean.png) | ![优化](docs/screenshots/optimize.png) |

| 实用工具 | 图片转换 |
| --- | --- |
| ![可搜索的分组工具卡片](docs/screenshots/tools.png) | ![图片转换及输出设置](docs/screenshots/image-convert.png) |

| 设置 | 检查更新 |
| --- | --- |
| ![设置](docs/screenshots/settings.png) | ![设置页的 GitHub 更新弹窗](docs/screenshots/update-dialog.png) |

**性能浮窗**

![桌面性能浮窗](docs/screenshots/floating.png)

---

## 功能

### v2.3.3

- **内存占用**：闲置页面回收时间从 5 分钟缩短到 90 秒，切页 2 秒后主动回收一次；鼠标静止 15 秒时把空闲工作集交还系统；位图缓存上限降到 512 KB；进程图标缓存改为 160 条 LRU。常驻内存明显下降。
- **界面细节**：切换页面时立即收起悬停气泡，折叠导航与概览卡片的提示不再在屏幕上闪一下。

### v2.3.2

- **版本更新**：查询结果缓存 15 分钟，反复点「检查更新」不再消耗 GitHub 配额；遇到 403 限流时自动改用发布页重定向判断版本，并提示手动下载，不再直接抛出原始错误。
- **更新包识别**：GitHub 会把上传文件名里的空格规范成点（`Nebula Monitor.exe` → `Nebula.Monitor.exe`），改用扩展名与来源校验后，CI 产出的包也能被正确识别并自动安装。

### v2.3.1

- **空间分析**：扫描不再切换到独立的「扫描页」——首次扫描也在结果视图内完成，顶部条显示实时进度、已扫文件数与停止按钮，扫描中随时可以离开或换目录；已有结果时再次扫描只刷新数据，面包屑、后退与上一级全程可用，扫描完成后停在原处，不再强制跳转。
- **系统优化**：任务卡、指标与工具网格按窗口宽度分级降档，窄窗口不再裁切内容，最小宽度由 1092 px 降到 896 px。
- **图片处理**：90° / 180° / 270° 改用无损转置（不再插值重采样），预览宽高与落盘尺寸一致。
- **网络测速**：下载与上传阶段实时刷新瞬时 Mbps 与进度条，测速结束保留最终结果。
- **网络诊断**：改为独立弹窗，四项检测按顺序播放转圈动画并逐项出结果，可重新检测。
- **磁盘清理**：清理项从 8 项扩展到 15 项（新增图标缓存、显卡着色器缓存、字体缓存、开发工具缓存、系统日志、预读取文件、旧版本 Windows 备份），按 安全 / 需注意 / 不可恢复 分级并决定默认勾选；扫描改为多线程并行（约 5.7 秒扫完 15 项），清理完成后在页面内保留释放量与跳过原因。

### v2.3.0

- **蓝牙设备**：卡片显示设备类别、连接方式和电量，点击查看地址、最近读取时间、制造商和型号。连接信息取决于 Windows 提供的数据。
- **网络**：实时流量、网卡和连接列表分开展示。网络工具支持网关、DNS 和互联网诊断、刷新 DNS 缓存、指定网卡续租 IPv4、Cloudflare 测速和公共 DNS 排名。
- **空间分析**：从磁盘或指定目录开始扫描，查看子目录占用、大文件和扫描进度。可停止扫描并查看已有结果。
- **系统优化**：集中显示系统状态、优化项目和电源方案。管理员可以禁用 Windows 自动更新，并恢复应用更改前的策略。
- **实用工具**：按图片与文件、桌面与系统分组，支持搜索和最近使用。图片处理可预览，批量重命名可撤销上一次操作。
- **性能浮窗**：支持紧凑与详细布局、透明度、位置锁定和鼠标穿透。可从标题栏、托盘或工具列表打开。
- **版本更新**：在设置页弹窗查询 GitHub Release。Windows x64 便携版可下载并校验更新包，再重启安装。

### 2.2 系列更新
- v2.2.1 修复高 DPI 下的默认窗口尺寸。图片转换在宽窗口并排显示，窄窗口改为上下排列。
- 独立网络页面：分网卡实时速率、会话累计流量、网络连接搜索，双击定位进程
- 设备页面：查询已连接的经典蓝牙 / 蓝牙 LE 设备，显示驱动可提供的电量
- 空间分析、性能历史与 CSV 导出、清理记录、注册表启动项禁用与恢复
- 性能悬浮窗、持续超标告警与通知冷却设置、进程详情
- 实用工具新增文件哈希校验、批量重命名、目录清单、屏幕取色、保持唤醒、窗口置顶、音频输出切换、倒计时、文件占用查询、图片处理及版本检查
- 概览网络卡片 / 曲线可点击进入网络详情；CPU、内存、磁盘、GPU 也有对应跳转
- 全新 N 字形应用图标，多尺寸 ICO 与 PNG，可由 `tools/build_icon.py` 重建

完整入口、兼容范围和验证说明见 [2.2 功能说明](docs/FEATURES_2_2.md)。

### 系统概览
- KPI 卡片：CPU、内存、系统盘、GPU、网络，每张带状态标签与迷你趋势线
- 处理器 / 显卡 / 内存详情卡：仪表 + 规格信息 + 带坐标轴的历史曲线（悬停查看数值）
- CPU 各核心：网格小卡片，每个逻辑核心显示实时占用与历史曲线，列数随窗口宽度自适应
- 网络上下行与磁盘读写速率曲线
- 磁盘分区容量条（占用越高越警示）+ 系统信息、开机时长

### 进程管理
- 进程总数、总 CPU、总内存汇总卡片
- 全部进程列表：程序图标、路径、内嵌占用条；按内存 / CPU / 名称排序，按名称或 PID 搜索
- CPU 按整机占比换算，读数与任务管理器一致
- 页面可见时每 2.5 秒自动刷新，保留选中项与滚动位置
- 右键菜单：结束进程、打开文件位置、复制 PID / 名称 / 路径；结束进程带确认，系统关键进程受保护

### 清理
- **内存释放**（参考 Mem Reduct 机制，不结束任何进程）
  - 裁剪进程工作集（`EmptyWorkingSet`）
  - 通过 `NtSetSystemInformation` 清理待机列表、修改页、合并列表与系统缓存
  - 清理系统文件缓存（`SetSystemFileCacheSize`）
  - 以管理员运行时自动启用所需特权；非管理员运行时自动降级并提示
- **磁盘清理**：用户/系统临时文件、缩略图、图标缓存、浏览器 Cache（Edge / Chrome 全部配置文件与 Firefox）、显卡着色器缓存、字体缓存、Windows 更新缓存、传递优化、开发工具缓存（npm / pip / Yarn / uv / pnpm）、系统日志、崩溃转储、预读取文件、旧版本 Windows 备份与回收站；按「安全 / 需注意 / 不可恢复」分级，不可逆项默认不勾选并单独警告
- 后台并行扫描与清理，逐项显示进度，清理后在页面内保留释放量与跳过原因，并自动重新扫描
- 右侧磁盘空间卡片实时显示各分区占用

### 系统优化
- 一键优化：释放内存、清理临时文件、刷新 DNS、切换高性能电源，可自由勾选，每步显示状态，日志可折叠
- 电源计划一键切换（平衡 / 高性能 / 节能）
- 当前状态：内存占用、系统盘可用、开机自启、系统版本、运行时长
- 快速打开 Windows 存储设置 / 启动应用设置

### 实用工具
- 图片格式批量转换：PNG / JPEG / WEBP / BMP / TIFF
- 支持拖入文件或整个文件夹、递归扫描、质量与长边限制、可选保留 EXIF
- 文件列表带缩略图与逐个转换状态，可随时停止
- 不覆盖原文件，重名自动追加序号

### 设置与托盘
- 主题（浅色 / 深色 / 跟随系统）、强调色、云母效果、窗口不透明度；左侧导航底部可一键切换深浅色
- 刷新间隔、历史点数、界面动画、窗口隐藏时暂停采集
- 资源告警：CPU / 内存 / 系统盘超过阈值时托盘提醒
- 开机自启、启动最小化到托盘、关闭窗口不退出
- 内存清理项与自动清理阈值、磁盘清理项默认勾选
- 单击托盘图标切换显示，右键菜单可显示窗口 / 立即释放内存 / 暂停监控 / 退出
- 单实例运行：重复启动会唤起已有窗口
- 所有改动即时生效并自动保存

---

## 性能设计

Windows 上逐个进程读取内存需要 `OpenProcess`，主线程做必然掉帧，所以：

- **采集线程分级采样**：CPU/内存每轮，GPU 每 2 轮，磁盘每 3 轮，系统信息每 10 轮
- **进程枚举与磁盘扫描都在后台线程**，结果回来再填表，界面不阻塞
- 概览页控件复用，磁盘行只在分区变化时重建；进度条、核心网格均为单控件自绘，不触发样式重算
- 内存释放、扫描、清理、优化、图片转换全部在后台线程执行
- 页面按需创建，只打开概览时不必付出全部构造成本
- **闲置页面自动回收**：5 分钟未打开的页面会被销毁；隐藏到托盘 45 秒后只保留概览，并把空闲内存交还系统（实测从约 150 MB 降到约 45 MB）。有任务在跑或有计时、保持唤醒等状态的页面不会被回收
- **后台低频采集**：主窗口和浮窗都不可见时，采集间隔拉长到至少 5 秒，跳过 GPU 与系统信息，只保留托盘提示、告警、自动清理和历史记录所需数据
- 内存数据一次 `GlobalMemoryStatusEx` 取齐（约 0.04 毫秒），避免 `psutil.swap_memory()` 首次调用卡顿 0.3 秒
- 各页面的定时刷新只在页面可见时运行
- 静态信息（CPU 型号、核心数、NVML 句柄）只读一次并缓存，CPU 频率每 5 秒刷新一次
- 仪表盘可关闭动画直接跳变，进一步降低 CPU 占用

---

## 快速开始

**直接运行**：从 [GitHub Releases](https://github.com/LE-m76/Nebula-Monitor/releases/latest) 下载 Windows x64 便携包，解压后打开 EXE。升级时先从托盘退出旧版。

**从源码运行**：在 Windows 上安装 Python。构建工作流使用 Python 3.12。

```powershell
git clone https://github.com/LE-m76/Nebula-Monitor.git
cd Nebula-Monitor

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

冒烟测试（离屏渲染全部页面的浅色 / 深色截图）：

```bash
.venv\Scripts\python.exe tools\smoke_test.py 输出目录
```

## 技术栈

| 用途 | 使用的技术 |
| --- | --- |
| 桌面界面 | Python、PySide6（Qt 6）、PySide6-Fluent-Widgets。仪表盘和趋势图由 Qt QPainter 绘制。 |
| 数据采集 | psutil 读取 CPU、内存、磁盘、进程和网络。nvidia-ml-py 通过 NVML 读取 NVIDIA GPU 数据。 |
| Windows 集成 | ctypes 调用 Win32 API，winreg 管理启动项和本机更新策略。蓝牙使用 PowerShell 查询 WinRT 和 PnP，音频切换使用 Pycaw 与 comtypes 访问 Windows Core Audio。 |
| 网络与空间分析 | socket 测量 DNS 查询往返时间，HTTPS 请求用于网络测速，os.scandir 用于可中止的目录扫描。 |
| 本地存储 | JSON 保存设置，SQLite 保存性能和清理记录，CSV 用于导出性能数据。 |
| 图片处理 | Pillow 负责转换、裁剪、旋转和水印。Qt QImageReader 读取缩略图。 |
| 构建与发布 | PyInstaller 打包为单文件 EXE，GitHub Actions 从版本标签构建 Windows 发布附件。 |

## 打包为单文件 exe

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe tools\build_icon.py
.venv\Scripts\python.exe -m PyInstaller --noconfirm nebula-monitor.spec
```

产物：`dist\Nebula Monitor.exe`，免安装。单文件每次启动需自解压，首次打开几秒属正常。

---

## 目录结构

```
nebula-monitor/
├── app.py                  # 入口：主题、单实例
├── run.py
├── nebula-monitor.spec     # PyInstaller 配置
├── core/
│   ├── config.py           # 设置持久化（%APPDATA%\NebulaMonitor\settings.json）
│   ├── sys_stats.py        # CPU / 内存 / 磁盘 / 系统信息
│   ├── gpu_stats.py        # NVML 显卡占用与显存
│   ├── network.py          # 网卡速度与连接列表
│   ├── network_tools.py    # 诊断、测速与 DNS 排名
│   ├── space_scan.py       # 目录树扫描与大文件排序
│   ├── windows_tools.py    # 蓝牙、启动项、文件占用与音频
│   ├── records.py          # SQLite 历史与 CSV 导出
│   ├── memory_cleaner.py   # 工作集 + 原生内存列表清理
│   ├── disk_cleaner.py     # 白名单扫描与清理
│   ├── optimizer.py        # DNS / 电源计划 / 自启 / 一键优化
│   ├── image_convert.py    # 图片批量转换
│   └── processes.py        # 进程枚举与排序
├── ui/
│   ├── main_window.py      # Fluent 窗口、侧边导航、标题栏状态区、托盘、告警
│   ├── common.py           # 页面骨架、卡片、后台任务、通知
│   ├── overview_page.py
│   ├── process_page.py
│   ├── network_page.py
│   ├── device_page.py
│   ├── storage_page.py
│   ├── history_page.py
│   ├── startup_page.py
│   ├── clean_page.py
│   ├── optimize_page.py
│   ├── utilities_page.py   # 实用工具入口
│   ├── tools/              # 工具详情页、组件与后台服务
│   ├── tools_page.py       # 图片转换
│   ├── settings_page.py
│   ├── theme.py            # 浅色 / 深色设计令牌
│   └── widgets/            # 仪表、历史曲线、环形图、核心网格等自绘控件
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
- 性能与清理记录存放在本机。手动运行网络测速会传输测试数据，DNS 优选会查询公共解析服务，检查更新会连接 GitHub。

## 已知限制

- GPU 占用与显存经 NVML 读取，仅支持 NVIDIA 显卡；AMD / Intel 核显只显示可用性
- CPU 温度依赖传感器暴露，部分机型读不到时显示为不可用
- Windows 驱动未提供的蓝牙电量显示为“电量未知”。WinRT 查询失败时，PnP 检测到的设备会标为“连接未确认”。
- 开机自启写入当前用户 `Run` 键，无需管理员权限；不做系统级服务

## License

[GPLv3](LICENSE)。界面框架 PySide6-Fluent-Widgets 采用 GPLv3 协议，因此本项目自 2.1 起由 MIT 改为 GPLv3。
