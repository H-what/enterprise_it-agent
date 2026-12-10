"""日志配置。"""

import logging
import sys


def setup_logging(level: str = "INFO") -> None:
    """初始化根日志，输出到标准输出。"""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )
