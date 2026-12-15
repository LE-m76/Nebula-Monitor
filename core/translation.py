"""共用的翻译入口。每次任务只使用选定的引擎，图片由本机 OCR 处理。"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen


LANGUAGES = {
    "zh-CN": "简体中文", "en": "英语", "zh-TW": "繁体中文", "ja": "日语",
    "ko": "韩语", "fr": "法语", "de": "德语", "es": "西班牙语",
    "it": "意大利语", "pt": "葡萄牙语", "ru": "俄语", "ar": "阿拉伯语",
    "th": "泰语", "vi": "越南语",
}
MAX_CHARS = 5000
ENGINES = {"offline": "星云离线", "libre": "LibreTranslate", "mymemory": "MyMemory"}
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


def destination(settings) -> str:
    if settings.translation_engine == "offline":
        return "星云离线 · 识别与翻译均在本机完成"
    if settings.translation_engine == "libre":
        try:
            host = urlsplit(libre_base(settings.libretranslate_url)).netloc
        except ValueError:
            return "请先配置 LibreTranslate 服务地址"
        return f"翻译时将原文发送至 LibreTranslate（{host}）"
    return "翻译时将原文发送至 MyMemory"


def libre_base(url: str) -> str:
    url = url.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise ValueError("请检查服务地址和端口。") from None
    if (not host or parts.username is not None or parts.query or parts.fragment or port == 0
            or "\\" in url or any(ch.isspace() for ch in url)):
        raise ValueError("请输入服务根地址，密钥请单独填写。")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")):
        raise ValueError("远程服务请使用 HTTPS，本机可用 http://127.0.0.1:5000。")
    return url.removesuffix("/translate")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _libre(text, source, target, endpoint, key):
    codes = {"zh-CN": "zh", "zh-TW": "zt"}
    data = dict(q=text, source=codes.get(source, source), target=codes.get(target, target), format="text")
    if key:
        data["api_key"] = key
    request = Request(libre_base(endpoint) + "/translate", data=json.dumps(data).encode(),
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=25) as response:
            payload = json.loads(response.read(1024 * 1024))
    except HTTPError as exc:
        errors = {400: "请检查语言对及服务字符上限。", 401: "请检查 API 密钥。",
                  403: "请检查 API 密钥或服务权限。", 429: "请求过于频繁，请稍后重试。"}
        raise RuntimeError(f"LibreTranslate · HTTP {exc.code} " + errors.get(exc.code, "请检查服务地址。")) from None
    except (OSError, ValueError):
        raise RuntimeError("无法连接 LibreTranslate，请检查服务地址和运行状态。") from None
    result = payload.get("translatedText") if isinstance(payload, dict) else None
    if not isinstance(result, str) or not result.strip():
        raise RuntimeError("LibreTranslate 未返回有效译文，请检查语言包。")
    detected = payload.get("detectedLanguage")
    code = detected.get("language") if isinstance(detected, dict) else None
    if isinstance(code, str):
        code = {"zh": "zh-CN", "zt": "zh-TW"}.get(code, code)
    return Translation(result, code if isinstance(code, str) and code in LANGUAGES else source)


def translate(text: str, source: str, target: str, *, cancel: Event | None = None,
              progress=None, engine="mymemory", endpoint="", api_key="") -> Translation:
    if not text.strip():
        raise ValueError("请输入要翻译的文字。")
    if len(text) > MAX_CHARS:
        raise ValueError(f"单次最多翻译 {MAX_CHARS} 个字符，请分批翻译。")
    if target not in LANGUAGES or (source != "auto" and source not in LANGUAGES):
        raise ValueError("请选择支持的语言。")
    if source == target:
        raise ValueError("原文和译文语言相同，请更换目标语言。")
    if cancel is not None and cancel.is_set():
        raise InterruptedError("已停止翻译。")
    if engine == "offline":
        from core.offline_translation import translate_local
        return Translation(*translate_local(text, source, target, cancel=cancel, progress=progress))
    if engine == "libre":
        result = _libre(text, source, target, endpoint, api_key)
        if cancel is not None and cancel.is_set():
            raise InterruptedError("已停止翻译。")
        return result
    if engine != "mymemory":
        raise ValueError("请选择有效的翻译引擎。")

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
