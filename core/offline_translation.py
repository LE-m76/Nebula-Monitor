"""在 CPU 上运行 Argos Translate 的 OPUS-MT 模型，按需安装和加载单个方向。"""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile, BadZipFile

# https://github.com/argosopentech/argospm-index 中的 1.9 模型。固定摘要，更新时一并核对。
PACKS = {
    "en_zh": ("英语 → 简体中文", "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab"),
    "zh_en": ("简体中文 → 英语", "62e7af5a3a48b530e47b7b3e5c78c2de79073ecd815750d2bf3ab35b4a67da2d"),
}
_SIZES = {"en_zh": 70743021, "zh_en": 74481402}
_FILES = ("sentencepiece.model", "model/model.bin", "model/config.json", "model/shared_vocabulary.json")


def model_dir(pair):
    base = os.getenv("LOCALAPPDATA") or os.getenv("APPDATA") or Path.home()
    return Path(base) / "NebulaMonitor" / "models" / f"translate-{pair}-1_9"


def installed(pair):
    path = model_dir(pair)
    return all((path / name).is_file() for name in _FILES)


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("已取消。")


def _download(url, path, size, cancel, progress):
    from core.updates import VERSION
    for attempt in range(3):
        _check_cancel(cancel)
        offset = path.stat().st_size if path.exists() else 0
        if offset == size:
            return
        headers = {"User-Agent": f"Nebula-Monitor/{VERSION}", "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as response:
                if response.status == 206:
                    if response.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                        raise ValueError("续传位置不匹配，请重新下载。")
                else:
                    offset = 0  # 服务忽略 Range 时从头写入
                percent = -1
                with path.open("ab" if offset else "wb") as output:
                    while True:
                        _check_cancel(cancel)
                        chunk = response.read(128 * 1024)
                        if not chunk:
                            break
                        offset += len(chunk)
                        if offset > size:
                            raise ValueError("语言包大小异常，请导入官方 1.9 版。")
                        output.write(chunk)
                        if progress and offset * 100 // size != percent:
                            percent = offset * 100 // size
                            progress(f"下载语言包 {percent}%")
                if offset == size:
                    return
                message = "下载中断，请重试或导入文件。"
        except InterruptedError:
            raise
        except HTTPError as exc:
            message = f"下载失败 HTTP {exc.code}，可导入文件。"
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(message) from None
        except (OSError, HTTPException) as exc:
            if isinstance(exc, OSError) and exc.filename:
                raise
            message = "连接超时，请检查网络。" if isinstance(exc, TimeoutError) else "连接失败，请检查网络或代理。"
        if attempt < 2:
            if progress:
                progress(f"正在重试 {attempt + 1}/2")
            if cancel is not None:
                cancel.wait(attempt + 1)
            else:
                time.sleep(attempt + 1)
    raise RuntimeError(message)


def install(pair, *, cancel=None, progress=None, archive=None):
    """只有用户点击下载时才联网。临时目录与最终目录同卷，校验成功后整包发布。"""
    label, expected = PACKS[pair]
    target = model_dir(pair)
    if installed(pair):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_cancel(cancel)
    with TemporaryDirectory(dir=target.parent) as tmp:
        tmp = Path(tmp)
        url = f"https://argos-net.com/v1/{target.name}.argosmodel"
        package = tmp / "model.zip"
        try:
            if archive:
                if Path(archive).stat().st_size != _SIZES[pair]:
                    raise ValueError(f"校验失败，请选择 {target.name}.argosmodel 官方原包。")
                shutil.copyfile(archive, package)
            else:
                _download(url, package, _SIZES[pair], cancel, progress)
            _check_cancel(cancel)
            if progress:
                progress("正在校验语言包…")
            with package.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256")
        except InterruptedError:
            raise
        except OSError:
            raise RuntimeError("语言包读写失败，请检查文件权限和空间。") from None
        if digest.hexdigest() != expected:
            raise ValueError(f"校验失败，请选择 {target.name}.argosmodel 官方原包。")
        stage = tmp / "model-pack"
        if progress:
            progress(f"正在安装 {label}")
        try:
            with ZipFile(package) as z:
                for name in (*_FILES, "README.md", "metadata.json"):
                    _check_cancel(cancel)
                    path = stage / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(f"{target.name}/{name}") as src, path.open("xb") as dest:
                        shutil.copyfileobj(src, dest)
        except (BadZipFile, KeyError):
            raise ValueError("语言包内容不完整，请重新获取。") from None
        _check_cancel(cancel)
        if installed(pair):
            return
        if target.exists():
            # 修复残缺安装时保留原有其他文件。
            for path in stage.rglob("*"):
                if path.is_file():
                    dest = target / path.relative_to(stage)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(dest)
        else:
            stage.rename(target)


def detect_language(text):
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]", text):
        return None
    if re.search(r"[\u3400-\u9fff]", text):
        return "zh-CN"
    if re.search("[a-zA-Z]", text):
        return "en"
    return None


def language_pair(text, source, target):
    if source == "auto":
        source = detect_language(text)
        if not source:
            if any(ch.isalpha() for ch in text):
                raise ValueError("无法识别为中文或英文，请指定原文语言。")
            source = "en" if target == "zh-CN" else "zh-CN"
    if source == target:
        raise ValueError("检测到原文和目标语言相同，请交换语言。")
    pair = {("zh-CN", "en"): "zh_en", ("en", "zh-CN"): "en_zh"}.get((source, target))
    if not pair:
        raise ValueError("本机引擎仅支持简体中文与英语互译。")
    return source, pair


def translate_local(text, source, target, *, cancel=None, progress=None):
    source, pair = language_pair(text, source, target)
    _check_cancel(cancel)
    if not installed(pair):
        raise ValueError(f"请在「语言包」中安装 {PACKS[pair][0]}。")
    if progress:
        progress("正在加载本机语言包…")
    # 隔离原生推理库和 Qt。输入输出只通过管道传输，进程退出即归还模型内存。
    command = [sys.executable]
    if getattr(sys, "frozen", False):
        command.append("--offline-worker")
    else:
        command.append(str(Path(__file__).resolve()))
    payload = json.dumps([text, pair], ensure_ascii=False).encode("utf-8")
    start = time.monotonic()
    previous = 0
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
        try:
            while True:
                _check_cancel(cancel)
                elapsed = int(time.monotonic() - start)
                if progress and elapsed > previous:
                    progress(f"正在本机翻译 · {elapsed} 秒")
                    previous = elapsed
                try:
                    raw, errors = child.communicate(payload, timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    _check_cancel(cancel)
    if child.returncode == 3:
        detail = errors.decode("utf-8", "replace").strip().splitlines()
        message = detail[-1][:160] if detail else "无法加载本机组件"
        raise RuntimeError(f"离线组件加载失败 · {message}")
    if child.returncode or not raw:
        raise RuntimeError("本机翻译失败，请检查语言包后重试。")
    return raw.decode("utf-8"), source


def run_worker():
    # 窗口版启动器会把未捕获的异常弹到桌面。只传回错误码，原文永不写入日志。
    try:
        text, pair = json.loads(sys.stdin.buffer.read(64 * 1024))
        if pair not in PACKS or not isinstance(text, str) or len(text) > 5000:
            return 2
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            # PyInstaller 可能将相同的运行库仅收集进其中一个组件目录。
            from contextlib import ExitStack
            with ExitStack() as paths:
                for name in ("numpy.libs", "sentencepiece.libs", "shiboken6", "ctranslate2"):
                    directory = Path(sys._MEIPASS, name)
                    if directory.is_dir():
                        paths.enter_context(os.add_dll_directory(str(directory)))
                result = _infer(text, pair)
        else:
            result = _infer(text, pair)
        sys.stdout.buffer.write(result.encode("utf-8"))
        return 0
    except Exception:
        return 4


def _infer(text, pair):
    target = pair.split("_")[1]
    try:
        import ctranslate2
        import sentencepiece
    except Exception as exc:
        if sys.stderr is not None:
            sys.stderr.buffer.write(f"{type(exc).__name__} · {exc}".encode("utf-8"))
        raise SystemExit(3) from None
    folder = model_dir(pair)
    tokenizer = sentencepiece.SentencePieceProcessor(model_proto=(folder / "sentencepiece.model").read_bytes())
    # 单次任务复用实例。返回后释放模型，避免工具页关闭后仍然常驻。
    translator = ctranslate2.Translator(str(folder / "model"), device="cpu", compute_type="auto",
                                       inter_threads=1, intra_threads=2)
    output = []
    lines = text.splitlines(keepends=True)
    for line in lines:
        if not any(ch.isalpha() for ch in line):
            output.append(line)
            continue
        output.append(line[:len(line) - len(line.lstrip())])
        # 先按句切分，再限制 token 数，避免引擎静默截断超长段落。
        for sentence in re.split(r"(?<=[。！？])|(?<=[.!?])(?=\s)", line.strip()):
            if not sentence:
                continue
            leading = sentence[:len(sentence) - len(sentence.lstrip())]
            if leading:
                output.append(leading)
            tokens = tokenizer.encode(sentence.strip(), out_type=str)
            for start in range(0, len(tokens), 180):
                result = translator.translate_batch([tokens[start:start + 180]], beam_size=2,
                                                    max_decoding_length=512)[0]
                value = tokenizer.decode(result.hypotheses[0]).replace("▁", " ").strip()
                if not value:
                    raise RuntimeError("本机引擎未返回译文，请缩短句子后重试。")
                if target == "en" and output and output[-1] and not output[-1][-1].isspace():
                    output.append(" ")
                output.append(value)
        output.append(line[len(line.rstrip()):])
    return "".join(output)


if __name__ == "__main__":
    sys.exit(run_worker())
