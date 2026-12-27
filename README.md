# Nebula Monitor · 星云监控

星云监控 · Windows 10/11 系统监控与桌面工具。实时查看 CPU、GPU、内存、进程网速和蓝牙电量，分析磁盘空间并按预览清理缓存。内置性能浮窗、截图 OCR、中英离线翻译、剪贴板管理和批量图片处理。

![Python](https://img.shields.io/badge/Python-3.12%20CI-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-6.x-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/License-GPLv3-blue)

**[下载 v2.7.0 便携版（Windows x64 ZIP）](https://github.com/LE-m76/Nebula-Monitor/releases/download/v2.7.0/Nebula-Monitor-2.7.0-windows-x64.zip)** · [直接下载启动程序 EXE](https://github.com/LE-m76/Nebula-Monitor/releases/download/v2.7.0/Nebula.Monitor.exe) · [最新发布](https://github.com/LE-m76/Nebula-Monitor/releases/latest) · [界面预览](#界面预览) · [从源码运行](#从源码运行)

| 系统概览（浅色） | 系统概览（深色） |
| --- | --- |
| ![浅色概览](docs/screenshots/overview.png) | ![深色概览](docs/screenshots/overview-dark.png) |

## 下载与升级

- **首次使用**　解压便携包，双击 `Nebula-Monitor-2.7.0.exe`。也可以从发布页直接下载 `Nebula.Monitor.exe`。两种方式任选其一，无需安装 Python。
- **升级旧版**　在「设置 → 检查更新」查看版本说明，选择「下载并安装」。若手动升级，请先右键托盘图标选择「退出」，再运行新版。程序只允许一个实例运行。
- **校验便携包**　在下载目录运行下面的 PowerShell 命令，将结果与 [SHA256SUMS-2.7.0.txt](https://github.com/LE-m76/Nebula-Monitor/releases/download/v2.7.0/SHA256SUMS-2.7.0.txt) 中的 ZIP 校验值对照。

```powershell
Get-FileHash .\Nebula-Monitor-2.7.0-windows-x64.zip -Algorithm SHA256
```

## v2.7.0 更新

本次更新覆盖 13 个页面与 14 个工具面板。蓝牙设备更容易查找，空间分析可在当前目录重新统计，磁盘清理支持先查看候选文件再决定是否删除。[查看发布说明和下载附件](https://github.com/LE-m76/Nebula-Monitor/releases/tag/v2.7.0)

| 设备页 · 浅色 | 设备页 · 深色 |
| --- | --- |
| ![按型号查找蓝牙设备](docs/screenshots/devices.png) | ![蓝牙连接状态与电量](docs/screenshots/devices-dark.png) |

- **页面导航**　按 `Ctrl+K` 在全部、页面、工具、收藏之间筛选。按 `Ctrl+,` 打开设置，按 `F5` 刷新当前监控数据。在长页面中向下滚动后可一键回到顶部。双击浮窗中的网络、CPU、内存、GPU 或磁盘读数可进入相应页面。
- **监控**　概览与电池支持重置本次趋势。进程支持 `pid:123` 精确搜索，网络连接可多关键词筛选，硬件页可按 `Ctrl+F` 查找。历史曲线支持左右键和 `Home` / `End` 查看读数，选中表格行后按 `Ctrl+C` 复制。
- **蓝牙**　并行查询经典蓝牙和低功耗蓝牙端点，按容器、设备标识或地址合并。可按名称、型号和类别搜索，筛选低电量和电量未知的设备。点击「设备 → 下载图库」可从厂商下载 22 款 VGN 和 12 款 Logitech 设备的参考图，约 1.2 MB。未下载或型号不匹配时使用分类图标。见[型号、图片来源及替换方法](docs/DEVICE_PHOTOS.md)。
- **工具**　详情页右上角可收藏或直接切换工具。正在运行的任务会在工具目录显示状态。文字提取结果可送至翻译页校对，文件校验和目录清单支持停止，图片批量导入分批显示。
- **空间分析**　扫描只读，可查看当前路径、扫描速率和跳过项。结果可切换全部、文件夹或大文件。进入子目录后，点击「单独统计此目录」可重算该目录的大文件排名。首次扫描中断时显示部分结果，刷新中断时保留原结果。
- **磁盘清理**　扫描后按大小排列，可查看位置和最大的 8 个候选文件。建议先点「只选安全项」。临时目录保留最近 7 天的文件，网页和显卡缓存保留最近 1 天，诊断和更新文件保留最近 14 天。旧配置中的已保存选项仍有效，请确认勾选内容。
- **性能**　精简隐藏到托盘后的采样，缓存历史曲线，复用进程、网络和启动项列表。图片转换分批导入并限制缩略图数量，闲置工具可释放内存。

### 清理前请确认

空间分析使用文件逻辑大小，跳过链接和重解析点。清理引擎会在内存中分块压缩保存候选文件清单，执行时再次核对文件路径、大小、创建与修改时间。跳过占用、硬链接及已变化的文件。已执行的删除不能通过停止操作撤销，文件大小合计与磁盘实际可用空间增量可能不同。清空回收站需再次确认，影响全部驱动器。旧版 Windows 备份仅显示统计，移除请使用 Windows 存储设置。

## 翻译与语言包

下载语言包时会显示百分比，连接中断后最多自动重试两次，并在服务器支持时续传。

### 选择翻译引擎

在「实用工具 → 翻译」选择引擎。文字、图片和截图翻译共用该选择，应用会记住上次使用的引擎与语言。切换引擎会保留原文并清空旧译文。

| 引擎 | 使用方式 | 原文处理位置 |
| --- | --- | --- |
| 星云离线 | 打开「语言包」下载或导入英译中、中译英两个方向的官方 1.9 语言包。选「自动检测」时根据文字切换中英方向。 | 在本机 CPU 上执行，结束或取消时释放模型。 |
| LibreTranslate | 在「服务设置」中填写自建服务地址，例如 `http://127.0.0.1:5000` 或远程 HTTPS 地址。密钥仅在当前会话有效。 | 发送至指定服务，可用语言取决于服务端。 |
| MyMemory | 选择语言即可使用，支持原有的 14 种语言。 | 发送至 MyMemory 在线服务。 |

首次使用时，若两份本机语言包均已安装，默认启用星云离线。其他情况下默认使用 MyMemory。语言包位于 `%LOCALAPPDATA%\NebulaMonitor\models`，每个方向下载约 70 MB，安装时校验 SHA-256。离线翻译失败时可手动切换引擎。

离线引擎适配了 [Argos Translate](https://github.com/argosopentech/argos-translate) 的分词和译文解码方式，使用 [CTranslate2](https://github.com/OpenNMT/CTranslate2) 和 [SentencePiece](https://github.com/google/sentencepiece)。[官方语言包索引](https://github.com/argosopentech/argospm-index) 中的中英模型源于 Jörg Tiedemann 和 Santhosh Thottingal 的 OPUS-MT，原模型采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，各包内附作者说明。[LibreTranslate](https://github.com/LibreTranslate/LibreTranslate) 通过独立服务接入。

<details>
<summary>查看 v2.5.0 至 v2.6.1 的更新记录</summary>

### v2.6.1

- 修复离线语言包下载时的 HTTP 403 错误。支持断点续传、自动重试和导入本地语言包。
- 新增全局搜索、工具收藏与紧凑布局。在设置页按 `Ctrl+F` 搜索选项。

- 在系统概览、电池管理、硬件信息页复制数据。网络连接可按 PID 定位进程，进程表和网络表支持 `Ctrl+C`。
- 历史记录支持导出清理记录。空间分析可以筛选子目录和大文件，启动项可筛选文件缺失的条目。
- 清理页支持停止扫描和只选安全项，系统优化可重新评估并复制执行日志。
- 实用工具支持键盘操作、返回定位和剪贴板快捷键，改进图片转换、文件校验与重命名的任务状态。

## v2.5.1 界面优化

本版只调整界面与交互，功能和数据处理方式不变。

- **侧栏分组**：分为「监控」「设备与硬件」「系统维护」「工具」四组，折叠时以分隔线区分。各页面去掉重复的「返回概览」按钮，页面说明文字统一弱化显示。
- **系统概览**：没有 NVIDIA 显卡时收起空白的显卡卡片，改为一行显示集成显卡名称，处理器和内存各占半宽；顶部的 GPU 指标换成磁盘读取速率。历史曲线按峰值自动缩放刻度，各核心小图不再被圆角裁切。
- **网络 / 进程**：首次采样前显示占位数值和简短提示；「进程网速」有独立标题和「← 返回进程列表」；占用接近 0 的进程不再显示空进度条。
- **电池管理 / 硬件信息**：加载时显示与最终布局一致的骨架占位。电池页显示电池图形、预计续航和本次查看期间的电量曲线，无电池设备显示说明；硬件卡片按内容高度排列，顶部汇总型号与关键规格。
- **启动项**：改为列表，显示程序图标、命令、范围和开关，可搜索、按状态筛选，右键打开文件位置或复制命令。
- **历史记录**：新增所选时段的平均值、峰值与累计流量；曲线带时间刻度、可点击图例和悬停读数；数据不足和无记录时给出提示。
- **翻译 / 文字提取 / 剪贴板**：图片以附件形式显示在原文卡片内，字数接近上限时变色，翻译中显示占位；文字提取在宽窗口左图右文，空白时为拖放区；剪贴板记录显示类型图标、相对时间和悬停操作，深色主题下图标正常显示。
- **表格**：表头与单元格文字左对齐，数值列右对齐。

## v2.5.0 新功能

自上一正式版 [v2.3.3](https://github.com/LE-m76/Nebula-Monitor/releases/tag/v2.3.3) 以来，新增以下功能。

| 功能 | 在哪里使用 |
| --- | --- |
| 文字与图片翻译 | 在「实用工具 → 翻译」输入原文，或打开、拖入、粘贴一张图片。校对文字后按 `Ctrl+Enter` 翻译，可选择 14 种语言，支持交换语言、复制译文和取消任务。 |
| 截图翻译 | 在主窗口按 `Ctrl+Alt+Q`，或从托盘菜单选择「截图翻译」。拖动框选后按 Enter 确认，Esc 或右键取消。在「设置 → 监控」开启全局快捷键后，也可从其他应用调用。 |
| 文字提取 | 在「实用工具 → 文字提取」框选屏幕、打开或拖入图片，或按 `Ctrl+V` 粘贴。Windows 在本机识别，可直接编辑和复制结果。 |
| 剪贴板管理 | 在「实用工具 → 剪贴板管理」手动记录当前内容，或开启自动记录。支持搜索、筛选、收藏、双击复制，文字可转到翻译，图片可转到文字提取。 |
| 电池管理 | 在侧栏或概览进入。显示电量、充放电功率、预计续航或充满时间、循环次数、设计容量和健康度。 |
| 硬件信息 | 在侧栏进入，或点击概览底部的「系统信息」。可复制主板、CPU、显卡、内存、硬盘和显示器配置摘要。 |
| 进程网速 | 在「网络」或「进程管理」点击「进程网速」。按实时网速、下载、上传或累计流量排行，每 2 秒更新。离开进程页即结束统计。 |
| 蓝牙低电量提醒 | 在「设备」开启提醒，在「设置 → 告警」调整阈值。默认 20%，仅提醒确认已连接且有电量数据的设备。后台每 5 分钟检查一次，打开设备页时每 30 秒刷新。 |
| 浮窗布局 | 右键性能浮窗选择「自定义指标与顺序」，或在「设置 → 监控」自定义。支持紧凑横条和详细曲线，可调整 CPU、内存、GPU、网络和磁盘的显示顺序。 |

本版还修复了首次切换页面时提示框闪现、进程排序异常，以及图片格式、旋转角度和文件哈希算法切换不生效的问题。进程表只绘制可见行，网络连接和工具按需加载。手动暂停监控后，系统采样和历史写入一并暂停。

</details>

## 界面预览

设备页和工具目录来自 v2.7.0，翻译页来自 v2.6.0，其余预览来自 v2.5.0。截图使用示例数据。点击图片可查看大图。

| 实用工具 | 图片识别与翻译 |
| --- | --- |
| ![分组工具卡片](docs/screenshots/tools.png) | ![中英离线翻译](docs/screenshots/translate.png) |

| 本地文字提取 | 剪贴板管理 |
| --- | --- |
| ![从图片提取可编辑文字](docs/screenshots/ocr.png) | ![搜索、收藏、复制和转到翻译](docs/screenshots/clipboard.png) |

| 电池管理 | 硬件信息 |
| --- | --- |
| ![充放电功率、容量和健康度](docs/screenshots/battery.png) | ![电脑型号和各部件配置](docs/screenshots/hardware.png) |

| 进程网速 | 浮窗布局 |
| --- | --- |
| ![按进程查看网络流量](docs/screenshots/traffic.png) | ![选择浮窗指标并调整顺序](docs/screenshots/floating-layout.png) |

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

| 图片转换 | 性能浮窗 |
| --- | --- |
| ![图片转换及输出设置](docs/screenshots/image-convert.png) | ![桌面性能浮窗](docs/screenshots/floating.png) |

| 设置 | 检查更新 |
| --- | --- |
| ![设置](docs/screenshots/settings.png) | ![设置页的 GitHub 更新弹窗](docs/screenshots/update-dialog.png) |

## 日常使用

| 想做什么 | 操作 |
| --- | --- |
| 查看系统负载 | 在概览查看 CPU 各核心、显存、内存、磁盘读写和网络曲线。点击卡片进入相应详情，或在标题栏打开性能浮窗。 |
| 找出占用资源的进程 | 在进程管理页按 `Ctrl+F`，输入名称、路径或 PID。可按 CPU 或内存排序，右键查看文件位置。 |
| 排查网络 | 在「网络 → 网络连接」双击连接定位进程。打开「网络工具」可运行诊断、测速、刷新 DNS 缓存、续租 IPv4 地址或比较公共 DNS 响应时间。 |
| 管理设备 | 点击蓝牙设备卡片，查看连接方式、地址、电量和最近读取时间。部分设备还会提供制造商与型号。 |
| 找出大文件 | 在「空间分析」选择磁盘或文件夹，查看目录占比和大文件。扫描可以中止，已有结果仍可浏览。 |
| 回看性能变化 | 在「历史记录」选择时间范围，查看趋势和清理记录，或将采样数据导出为 CSV。 |
| 清理与优化 | 在「清理」查看内存状态、扫描并选择磁盘缓存。在「系统优化」按需选择释放内存、清理临时文件、刷新 DNS 或切换电源计划。 |
| 管理启动项 | 在「启动项」查看、禁用或恢复开机启动的程序。在「设置」中可单独调整星云监控的自启、托盘和资源告警。 |
| 处理文件与图片 | 在「实用工具」搜索图片转换、图片处理、文件校验、批量重命名、目录清单或文件占用。批量转换支持 PNG、JPEG、WebP、BMP、TIFF，可调整质量与长边。 |
| 使用桌面工具 | 从「实用工具」打开屏幕取色、保持唤醒、窗口置顶、音频输出切换或计时提醒。 |

## 隐私与使用范围

- Windows 在本机识别图片，缺少识别语言时可在 Windows「时间和语言」中安装相应的文字识别组件。只需提取文字时，使用「文字提取」即可离线完成。
- 每次翻译最多输入 5,000 字符。图片留在本机，确认截图选区后会立即使用当前引擎翻译。发送敏感文字前请检查引擎和服务地址。[MyMemory](https://mymemory.translated.net/doc/spec.php) 的匿名请求受[服务额度](https://mymemory.translated.net/doc/usagelimits.php)限制。
- 剪贴板自动记录默认关闭，仅记录开启后复制的内容。历史和收藏合计最多 50 条、48 MB，退出程序时清空。复制敏感内容前请暂停记录。清理历史不会改变 Windows 系统剪贴板。
- 进程统计包含 TCP 和 UDP 的本机回环流量。榜单仅列正在运行的进程，本次会话总量包含已退出进程的流量。Windows 拒绝读取网络事件时会提示原因，并尝试显示已建立的 TCP 连接数。
- 蓝牙型号匹配在本机完成。只有点击「下载图库」并确认后，程序才会向厂商请求固定清单中缺少的图片。不会上传设备名称或蓝牙地址。
- 部分电池和硬件指标取决于驱动上报。电池健康度为充满容量与设计容量之比，续航和充满时间会随功耗变化。无电池的设备会显示说明。
- 截图每次可在一块显示器上框选一个区域。打开图片支持 PNG、JPEG、BMP、WebP、GIF 和 TIFF，单张上限 32 MB、4,000 万像素。
- 设置、性能记录和清理记录保存在本机。手动测速会传输测试数据，DNS 优选会查询公共解析服务，检查更新会连接 GitHub。
- 清理前请核对勾选项目，尤其是回收站和系统诊断文件。更改 Windows 自动更新策略需管理员权限，可在「系统优化」恢复之前的策略。此操作独立于一键优化。

<details>
<summary>查看 v2.3.3 及更早版本的更新记录</summary>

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

</details>

## 从源码运行

在 Windows 上安装 Git 和 Python。GitHub Actions 使用 Python 3.12 构建。

```powershell
git clone https://github.com/LE-m76/Nebula-Monitor.git
cd Nebula-Monitor

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

### 测试

在项目根目录运行页面交互测试和离屏截图测试。后者会使用当前电脑的监控数据，请在分享截图前检查内容。

```powershell
.venv\Scripts\python.exe tools\test_feature_ui.py
.venv\Scripts\python.exe tools\smoke_test.py .\build\smoke
```

### 打包单文件 EXE

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe tools\build_icon.py
.venv\Scripts\python.exe -m PyInstaller --noconfirm nebula-monitor.spec
```

生成的 `dist\Nebula Monitor.exe` 可以直接运行。单文件程序启动时会解压运行所需的组件。

## 技术栈

| 用途 | 使用的技术 |
| --- | --- |
| 桌面界面 | Python、PySide6（Qt 6）、PySide6-Fluent-Widgets。仪表盘和趋势图由 Qt QPainter 绘制。 |
| 数据采集 | psutil 读取 CPU、内存、磁盘、进程和网络。nvidia-ml-py 通过 NVML 读取 NVIDIA GPU 数据。 |
| Windows 集成 | ctypes 调用 Win32 API，winreg 管理启动项和本机更新策略。蓝牙使用 PowerShell 查询 WinRT 和 PnP，音频切换使用 Pycaw 与 comtypes 访问 Windows Core Audio。 |
| 网络与空间分析 | socket 测量 DNS 查询往返时间，HTTPS 请求用于网络测速，os.scandir 用于可中止的目录扫描，zlib 压缩清理清单，Win32 文件句柄用于删除前复核。 |
| 进程网速 | 按需开启独立的 Windows ETW 实时会话，按进程 ID 汇总收发字节，不保存数据包内容。 |
| 硬件与电池 | Windows CIM、WinRT BatteryReport 和系统电源 API 提供配置与电池状态。 |
| 截图与剪贴板 | Qt QScreen 读取单屏图像，QClipboard 管理会话记录，RegisterHotKey 按用户设置注册快捷键。 |
| 本地存储 | JSON 保存设置，SQLite 保存性能和清理记录，CSV 用于导出性能数据。 |
| 图片处理 | Pillow 负责转换、裁剪、旋转和水印。Qt QImageReader 读取缩略图。 |
| 翻译 | Windows.Media.Ocr 本机识别，CTranslate2 与 SentencePiece 执行本机翻译，urllib 接入 LibreTranslate 和 MyMemory。 |
| 构建与发布 | PyInstaller 打包为单文件 EXE，GitHub Actions 从版本标签构建 Windows 发布附件。 |

## 性能设计

- 前台每轮采集 CPU 和内存，每 2 轮采集 GPU，每 3 轮采集磁盘，每 10 轮采集系统信息。
- **进程枚举与磁盘扫描都在后台线程**，完成后更新界面
- 概览页控件复用，磁盘行只在分区变化时重建；进度条、核心网格均为单控件自绘，不触发样式重算
- 内存释放、扫描、清理、优化、图片转换全部在后台线程执行
- 页面按需创建，只打开概览时不必付出全部构造成本
- 每分钟检查一次，回收闲置超过 90 秒的页面。主窗口和浮窗都隐藏 45 秒后，提前回收可释放的页面。保留概览、后台任务、计时提醒、保持唤醒和未清空的翻译草稿
- 概览离开前台后只更新曲线数据，返回时刷新最新读数。缓存分区和网卡信息，概览与网络页复用同一轮流量计数
- 主窗口和浮窗都不可见时，采集间隔拉长到至少 5 秒。默认跳过每核 CPU、频率、GPU 与系统信息，保留托盘提示、告警、自动清理和历史记录所需数据。关闭「窗口隐藏时暂停页面刷新」可继续收集详细数据。
- 内存数据一次 `GlobalMemoryStatusEx` 取齐（约 0.04 毫秒），避免 `psutil.swap_memory()` 首次调用卡顿 0.3 秒
- 各页面的定时刷新只在页面可见时运行
- 静态信息（CPU 型号、核心数、NVML 句柄）只读一次并缓存，CPU 频率每 5 秒刷新一次
- 仪表盘可关闭动画直接跳变，进一步降低 CPU 占用

<details>
<summary>查看项目目录结构</summary>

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
│   ├── process_traffic.py  # 按进程统计 TCP / UDP 收发量
│   ├── hardware.py         # 只读硬件查询
│   ├── battery.py          # 电池信息与时间估算
│   ├── space_scan.py       # 目录树扫描与大文件排序
│   ├── windows_tools.py    # 蓝牙、启动项、文件占用与音频
│   ├── records.py          # SQLite 历史与 CSV 导出
│   ├── memory_cleaner.py   # 工作集 + 原生内存列表清理
│   ├── disk_cleaner.py     # 白名单扫描和压缩快照
│   ├── safe_delete.py      # Windows 文件句柄核对与删除
│   ├── device_catalog.py   # 可选设备图库的下载地址与 SHA-256 校验值
│   ├── device_photos.py    # 蓝牙型号匹配和本地图片路径
│   ├── optimizer.py        # DNS / 电源计划 / 自启 / 一键优化
│   ├── image_convert.py    # 图片批量转换
│   ├── ocr.py              # Windows 本机文字识别
│   ├── updates.py          # GitHub 版本检查、下载与校验
│   ├── translation.py      # 翻译请求、分段与响应处理
│   └── processes.py        # 进程枚举与排序
├── ui/
│   ├── main_window.py      # Fluent 窗口、侧边导航、标题栏状态区、托盘、告警
│   ├── common.py           # 页面骨架、卡片、后台任务、通知
│   ├── overview_page.py
│   ├── process_page.py
│   ├── network_page.py
│   ├── device_page.py
│   ├── bluetooth_monitor.py
│   ├── battery_page.py
│   ├── hardware_page.py
│   ├── screen_capture.py
│   ├── capture_key.py
│   ├── floating_layout.py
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

</details>

## 已知限制

- GPU 占用与显存经 NVML 读取，仅支持 NVIDIA 显卡；AMD / Intel 核显只显示可用性
- CPU 温度依赖传感器暴露，部分机型读不到时显示为不可用
- Windows 驱动未提供的蓝牙电量显示为“电量未知”。WinRT 查询失败时，PnP 检测到的设备会标为“连接未确认”。
- 开机自启写入当前用户 `Run` 键，无需管理员权限；不做系统级服务

## License

[GPLv3](LICENSE)。厂商图片由用户按需下载，来源与使用说明见[设备图库说明](docs/DEVICE_PHOTOS.md)。界面框架 PySide6-Fluent-Widgets 采用 GPLv3 协议，因此本项目自 2.1 起由 MIT 改为 GPLv3。
