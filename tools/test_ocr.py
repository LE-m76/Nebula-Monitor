"""离线 OCR 回归检查。Windows 上额外用本地绘制的图片测试真实识别器。"""
from io import BytesIO
from pathlib import Path
import os
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.ocr import recognize_image


def sample_png():
    image = Image.new("RGB", (780, 190), "white")
    draw = ImageDraw.Draw(image)
    fonts = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
    font = fonts / "msyh.ttc"
    if font.exists():
        draw.text((25, 10), "示例文字 你好世界", font=ImageFont.truetype(font, 48), fill="black")
    latin = fonts / "arial.ttf"
    draw.text((25, 100), "Data center 123", fill="black",
              font=ImageFont.truetype(latin, 48) if latin.exists() else ImageFont.load_default())
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


class OCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.png = sample_png()

    @patch("core.ocr.subprocess.run")
    def test_bad_input_never_launches_powershell(self, run):
        with self.assertRaises(ValueError):
            recognize_image(b"not an image")
        with self.assertRaises(ValueError):
            recognize_image(self.png, "en'; exit 1")
        with self.assertRaises(ValueError):
            recognize_image(self.png[:16] + struct.pack(">II", 9000, 9000) + self.png[24:])
        run.assert_not_called()

    @patch("core.ocr.subprocess.run")
    def test_multiline_text_and_binary_input(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "你 好 世 界\r\nHello World\r\n".encode())
        self.assertEqual(recognize_image(self.png, "zh-CN"), "你好世界\nHello World")
        args = run.call_args.kwargs
        self.assertEqual(args["input"], self.png)
        self.assertEqual(args["env"]["NEBULA_OCR_LANGUAGE"], "zh-CN")
        self.assertGreater(args["timeout"], 0)
        self.assertTrue(args["creationflags"] & subprocess.CREATE_NO_WINDOW)

    @patch("core.ocr.subprocess.run")
    def test_errors(self, run):
        for status, message in [(0, "未识别到文字"), (2, "语言包"), (3, "语言包"), (1, "识别失败")]:
            run.return_value = subprocess.CompletedProcess([], status, b"")
            with self.assertRaisesRegex(RuntimeError, message):
                recognize_image(self.png)
        run.return_value = subprocess.CompletedProcess([], 4, b"")
        with self.assertRaisesRegex(ValueError, "解码失败"):
            recognize_image(self.png)
        run.side_effect = subprocess.TimeoutExpired("powershell", timeout=20)
        with self.assertRaisesRegex(RuntimeError, "超时"):
            recognize_image(self.png)

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows OCR")
    def test_real_windows_recognition(self):
        try:
            text = recognize_image(self.png, "en")
        except RuntimeError as exc:
            if "缺少 Windows 文字识别语言包" in str(exc):
                self.skipTest("系统未安装中文或英文 OCR")
            raise
        self.assertIn("Data center", text)
        self.assertIn("123", text)

    @unittest.skipUnless(sys.platform == "win32", "需要 Windows OCR")
    def test_real_chinese_recognition(self):
        if not (Path(os.environ["SystemRoot"]) / "Fonts" / "msyh.ttc").exists():
            self.skipTest("系统未安装微软雅黑")
        try:
            text = recognize_image(self.png, "zh-CN")
        except RuntimeError as exc:
            if "缺少 Windows 文字识别语言包" in str(exc):
                self.skipTest("系统未安装中文 OCR")
            raise
        self.assertIn("你好世界", text)
        self.assertIn("\n", text)


if __name__ == "__main__":
    unittest.main()
