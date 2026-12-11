"""启动脚本：python run.py（或在项目目录执行 python -m app）。"""
from __future__ import annotations

import os
import sys

# 允许直接 `python run.py` 运行，而不依赖包安装
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
