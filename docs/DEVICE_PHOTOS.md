# 蓝牙设备型号图

设备页通过 Windows 提供的型号、名称和厂商信息辨认设备，所有匹配均在本地完成。没有本地图片时使用分类图标。

打开「设备 → 下载图库」并确认，程序会从 VGN 和罗技的图片服务下载 34 款产品的参考图，共约 1.2 MB。下载使用[固定清单](../core/device_catalog.py)，无需连接蓝牙设备，也不会发送设备名称、蓝牙地址或配对信息。程序核对每张图片的 SHA-256 后保存到本机，之后可离线显示。

如果网络中断或校验失败，可再次点击「下载图库」补齐缺少的图片。已有图片不会被覆盖。厂商更换图片后，原有校验值可能不再适用，可按下表自行保存 PNG。示例配色、键帽及地区版本可能与实物不同。

## 匹配与替换

- 名称忽略大小写、全角字符、空格及常见分隔符，保留代次、Pro 和 Mini 等型号标记。[VGN V98 Pro V3 的配对名](https://vgnlab.com/blogs/guides/user-manual-for-vgn-v98-pro-v3-wireless-mechanical-keyboard)和 [V87 V2 的配对名](https://vgnlab.com/blogs/guides/user-manual-for-vgn-v87-v2-wireless-mechanical-keyboard)末尾可带 BT1、BT2、BT3。[V98 Pro V4](https://vgnlab.com/blogs/guides/user-manual-for-vgn-v98-pro-v4-wireless-mechanical-keyboard)还支持 8K 后缀。
- VGN 系列和 M650 一类短型号需要能识别厂商。MX Master 3S 等完整商品名可独立匹配。通用名称、未知版本和缺少可用图片的设备使用原来的分类图标。
- 可将个人 PNG 放在 `%LOCALAPPDATA%\NebulaMonitor\device_photos\` 下，以表格中的文件名保存。替换同名图片后重启程序即可显示。要恢复厂商图片，请先移走该文件，再点击「下载图库」。
- 增加新型号时，在 [型号表](../core/device_photos.py) 登记完整名称，在[下载清单](../core/device_catalog.py) 中填写厂商缩略图网址和 SHA-256，再运行 `python tools/test_device_photos.py` 检查图片和匹配结果。

## 图片来源

产品名、商标及图片权利属于相应权利人。下表链接指向原厂公开展示的商品图和产品页。仓库和发布包只包含型号、下载地址与校验值。项目的 GPL 许可不涵盖厂商图片。

### VGN

图片来自 [VGN 中国官网](https://www.vgnlab.com.cn/) 的产品导航和商品展示，由厂商图片服务提供 384 像素宽的缩略图。参见 [VGN 机械键盘产品目录](https://vgnlab.com/collections/mechanical)。

| 型号 | 本地文件 | 来源 |
| --- | --- | --- |
| VGN V98 Pro | `vgn-v98-pro.png` | [厂商图](https://static.vgnclub.com/vgn/web/V98PRO@2x.png?x-oss-process=image/resize,w_384) |
| VGN V98 Pro V2 | `vgn-v98-pro-v2.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/V98PRO%20V2%20努巴尼源@2x.png?x-oss-process=image/resize,w_384) |
| VGN V98 Pro V3 | `vgn-v98-pro-v3.png` | [厂商图](https://static.vgnclub.com/vgn/web/V98PRO%20V3%20海盐.png?x-oss-process=image/resize,w_384) |
| VGN V98 Pro V4 | `vgn-v98-pro-v4.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/VGNV98ProV4极地限定522.png?x-oss-process=image/resize,w_384) |
| VGN V87 | `vgn-v87.png` | [厂商图](https://static.vgnclub.com/vgn/web/V87@2x.png?x-oss-process=image/resize,w_384) |
| VGN V87 V2 | `vgn-v87-v2.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/V87ProV2白蓝雾透.png?x-oss-process=image/resize,w_384) |
| VGN N75 | `vgn-n75.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/N75%20经典极光白@2x.png?x-oss-process=image/resize,w_384) |
| VGN N75 Pro | `vgn-n75-pro.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/N75%20果冻橙@2x.png?x-oss-process=image/resize,w_384) |
| VGN N75 V2 | `vgn-n75-v2.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/N75V2粉蓝渐变0213.png?x-oss-process=image/resize,w_384) |
| VGN V108 | `vgn-v108.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/VGNV108石间云迹@2x.png?x-oss-process=image/resize,w_384) |
| VGN S99 | `vgn-s99.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/S99%20远山蓝@2x.png?x-oss-process=image/resize,w_384) |
| VGN S99 Pro | `vgn-s99-pro.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/S99PRO%20月夜@2x.png?x-oss-process=image/resize,w_384) |
| VGN A75 | `vgn-a75.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/A75%20灰色渐变侧刻@2x.png?x-oss-process=image/resize,w_384) |
| VGN S87 | `vgn-s87.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/S87%20怦然心动@2x.png?x-oss-process=image/resize,w_384) |
| VGN 霓虹 75 Turbo | `vgn-neon75-turbo.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/霓虹75Turbo黑金雾透.png?x-oss-process=image/resize,w_384) |
| VGN 霓虹 75 Air | `vgn-neon75-air.png` | [厂商图](https://static.vgnclub.com/vgn/web/keyboard/霓虹75Air三模绿色雾透.png?x-oss-process=image/resize,w_384) |
| VGN 飞龙 Y2 Pro Max | `vgn-y2-pro-max.png` | [厂商图](https://static.vgnclub.com/vgn/web/mouse/飞龙Y2ProMax粉.png?x-oss-process=image/resize,w_384) |
| VGN 蜻蜓 F1 SE | `vgn-f1-se.png` | [厂商图](https://static.vgnclub.com/vgn/web/mouse/F1%20SE%20玫红@2x.png?x-oss-process=image/resize,w_384) |
| VGN 海妖 V1 | `vgn-haiyao-v1.png` | [厂商图](https://static.vgnclub.com/vgn/web/earphone/海妖V1%20白@2x.png?x-oss-process=image/resize,w_384) |
| VGN 海妖 V2 | `vgn-haiyao-v2.png` | [厂商图](https://static.vgnclub.com/vgn/web/earphone/VGN海妖V2白蓝.png?x-oss-process=image/resize,w_384) |
| VGN 周听 | `vgn-zhouting.png` | [厂商图](https://static.vgnclub.com/vgn/web/earphone/周听%20白@2x.png?x-oss-process=image/resize,w_384) |
| VGN 周听 Turbo | `vgn-zhouting-turbo.png` | [厂商图](https://static.vgnclub.com/vgn/web/earphone/周听%20Turbo%20黑金@2x.png?x-oss-process=image/resize,w_384) |

### Logitech

图片来自以下产品页的官方图库，由厂商图片服务提供 320 × 230 像素的缩略图。

| 型号 | 本地文件 | 来源 |
| --- | --- | --- |
| Logitech MX Master 3S | `logi-master-3s.png` | [产品页](https://www.logitech.com/en-us/shop/p/mx-master-3s) |
| Logitech MX Master 4 | `logi-master-4.png` | [产品页](https://www.logitech.com/en-us/shop/p/mx-master-4) |
| Logitech MX Anywhere 3S | `logi-anywhere-3s.png` | [产品页](https://www.logitech.com/en-us/shop/p/mx-anywhere-3s) |
| Logitech Pebble Mouse 2 M350s | `logi-m350s.png` | [产品页](https://www.logitech.com/en-us/shop/p/pebble-2-m350s-wireless-mouse) |
| Logitech Pebble Keys 2 K380s | `logi-k380s.png` | [产品页](https://www.logitech.com/en-us/shop/p/pebble-keys-2) |
| Logitech MX Keys S | `logi-mxkeys-s.png` | [产品页](https://www.logitech.com/en-us/shop/p/mx-keys-s) |
| Logitech MX Keys Mini | `logi-mxkeys-mini.png` | [产品页](https://www.logitech.com/en-us/shop/p/mx-keys-mini) |
| Logitech Lift | `logi-lift.png` | [产品页](https://www.logitech.com/en-us/shop/p/lift-vertical-ergonomic-mouse) |
| Logitech Signature M650 | `logi-m650.png` | [产品页](https://www.logitech.com/en-us/shop/p/m650-signature-wireless-mouse) |
| Logitech Zone Vibe 100 | `logi-zone-vibe-100.png` | [产品页](https://www.logitech.com/en-us/shop/p/zone-vibe-100-wireless) |
| Logitech Zone 300 | `logi-zone-300.png` | [产品页](https://www.logitech.com/en-us/shop/p/zone-300-wireless-headset) |
| Logitech M720 Triathlon | `logi-m720.png` | [产品页](https://www.logitech.com/en-us/shop/p/m720-triathlon) |
