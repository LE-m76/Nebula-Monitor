"""Windows 本地 OCR。通过标准输入传递 PNG，避免图片落盘或出现在命令行。"""
from __future__ import annotations

import base64
import os
import re
import struct
import subprocess


# Windows PowerShell 5.1 可以直接访问系统的 WinRT OCR，无需安装 Python 扩展。
# 图片和语言均作为数据传递，不参与脚本拼接。子进程退出时一并释放 WinRT 资源。
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Wait-Operation($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}

$tag = $env:NEBULA_OCR_LANGUAGE
$installed = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
if (-not $installed.Count) { exit 2 }
if ($tag -eq 'auto') {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if (-not $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($installed[0])
    }
} else {
    $language = [Windows.Globalization.Language]::new($tag)
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
    # 中文识别器也能读取英文，中文系统通常没有单独安装英语 OCR。
    if (-not $engine -and $tag -match '^en(-|$)') {
        $chinese = $installed | Where-Object { $_.LanguageTag -like 'zh-*' } | Select-Object -First 1
        if ($chinese) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($chinese)
        }
    }
}
if (-not $engine) { exit 3 }

$memory = [System.IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($memory)
$memory.Position = 0
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
try {
    $decoder = Wait-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
} catch { exit 4 }
$result = Wait-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $result.Lines) { [Console]::WriteLine($line.Text) }
"""

# Windows OCR 常在每个汉字之间插入空格，只合并中日文字及其标点，保留英文单词和换行。
_CJK = r"\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff60"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])[ \t]+(?=[{_CJK}])")


def recognize_image(png: bytes, language: str = "auto") -> str:
    """在工作线程中识别 PNG，返回可编辑的多行文本。auto 使用 Windows 首选识别器。"""
    if len(png) < 33 or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
        raise ValueError("无法读取图片，请重新选择或粘贴图片。")
    width, height = struct.unpack_from(">II", png, 16)
    if not width or not height or max(width, height) > 10_000 or width * height > 32_000_000:
        raise ValueError("图片尺寸超出识别范围，请裁剪或缩小后重试。")
    if not re.fullmatch(r"auto|[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,2}", language):
        raise ValueError("请选择有效的图片源语言。")

    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                              "WindowsPowerShell", "v1.0", "powershell.exe")
    command = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Mta", "-EncodedCommand", command],
            input=png, capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "NEBULA_OCR_LANGUAGE": language},
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("图片识别超时，请裁剪图片后重试。") from exc
    except OSError as exc:
        raise RuntimeError("无法启动 Windows PowerShell，请检查系统组件。") from exc

    if result.returncode in (2, 3):
        label = "" if language == "auto" else f"（{language}）"
        raise RuntimeError(f"缺少 Windows 文字识别语言包{label}，请在系统设置的「时间和语言」中添加对应语言。")
    if result.returncode == 4:
        raise ValueError("图片解码失败，请重新选择或粘贴图片。")
    if result.returncode:
        raise RuntimeError("Windows 文字识别失败，请检查 OCR 语言包或更换图片。")
    text = result.stdout.decode("utf-8-sig").strip().replace("\r\n", "\n")
    if not text:
        raise RuntimeError("未识别到文字，请选择文字更清晰的图片或更改源语言。")
    return _CJK_GAP.sub("", text)
