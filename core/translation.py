"""按段调用 MyMemory。只接收用户确认的纯文本，图片由本地 OCR 单独处理。"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


LANGUAGES = {
    "zh-CN": "简体中文", "en": "英语", "zh-TW": "繁体中文", "ja": "日语",
    "ko": "韩语", "fr": "法语", "de": "德语", "es": "西班牙语",
    "it": "意大利语", "pt": "葡萄牙语", "ru": "俄语", "ar": "阿拉伯语",
    "th": "泰语", "vi": "越南语",
}
MAX_CHARS = 5000
_SEGMENT_BYTES = 500  # https://mymemory.translated.net/doc/spec.php
_QUOTA_ERROR = "MyMemory 的免费翻译额度已用完，请稍后再试。"


@dataclass(frozen=True)
class Translation:
    text: str
    source: str


def _segments(line: str):
    """不切断 UTF-8 字符，优先在句末、标点或空格处分段。"""
    while len(line.encode("utf-8")) > _SEGMENT_BYTES:
        prefix = line.encode("utf-8")[:_SEGMENT_BYTES].decode("utf-8", "ignore")
        cuts = list(re.finditer(r"[。！？.!?；;，,、\s]", prefix))
        end = cuts[-1].end() if cuts and cuts[-1].end() >= len(prefix) // 2 else len(prefix)
        yield line[:end]
        line = line[end:]
    if line:
        yield line


def _request(text: str, source: str, target: str) -> Translation:
    pair = f"{'autodetect' if source == 'auto' else source}|{target}"
    query = urlencode({"langpair": pair, "q": text})
    request = Request("https://api.mymemory.translated.net/get?" + query,
                      headers={"User-Agent": "Nebula-Monitor", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=12) as response:
            payload = json.loads(response.read(1024 * 1024))
    except HTTPError as exc:
        if exc.code == 429:
            raise RuntimeError(_QUOTA_ERROR) from None
        raise RuntimeError(f"翻译服务暂不可用（HTTP {exc.code}），请稍后重试。") from None
    except (URLError, OSError, ValueError):
        # 不将包含原文的请求 URL 写进错误消息。
        raise RuntimeError("无法连接 MyMemory 或响应无效，请检查网络后重试。") from None

    if not isinstance(payload, dict):
        raise RuntimeError("翻译服务返回的数据无效。")
    status = str(payload.get("responseStatus"))
    if status == "429" or payload.get("quotaFinished"):
        raise RuntimeError(_QUOTA_ERROR)
    if "DISTINCT LANGUAGES" in str(payload.get("responseDetails")).upper():
        raise ValueError("原文和译文语言相同，请更换目标语言。")
    data = payload.get("responseData")
    if status != "200" or not isinstance(data, dict):
        raise RuntimeError("翻译失败，请指定原文语言，或稍后重试。")
    result = data.get("translatedText")
    if not isinstance(result, str) or not result.strip():
        raise RuntimeError("未收到译文，请检查原文后重试。")
    detected = data.get("detectedLanguage")
    if not isinstance(detected, str) or detected not in LANGUAGES:
        detected = source
    return Translation(html.unescape(result.strip()), detected)


def translate(text: str, source: str, target: str, *, cancel: Event | None = None,
              progress=None) -> Translation:
    if not text.strip():
        raise ValueError("请输入要翻译的文字。")
    if len(text) > MAX_CHARS:
        raise ValueError(f"单次最多翻译 {MAX_CHARS} 个字符，请分批翻译。")
    if target not in LANGUAGES or (source != "auto" and source not in LANGUAGES):
        raise ValueError("请选择支持的语言。")
    if source == target:
        raise ValueError("原文和译文语言相同，请更换目标语言。")

    pieces = [segment for line in text.splitlines(keepends=True) for segment in _segments(line)]
    total = sum(any(c.isalpha() for c in piece) for piece in pieces)
    output = []
    count = 0
    detected = source
    for piece in pieces:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("已停止翻译。")
        if not any(c.isalpha() for c in piece):
            output.append(piece)
            continue
        count += 1
        if progress and total > 1:
            progress(f"正在翻译第 {count} / {total} 段…")
        result = _request(piece.strip(), source, target)
        if count == 1:
            detected = result.source
        lead = piece[:len(piece) - len(piece.lstrip())]
        tail = piece[len(piece.rstrip()):]
        output.append(lead + result.text + tail)
    return Translation("".join(output), detected)
