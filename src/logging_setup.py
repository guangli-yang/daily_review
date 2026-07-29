"""
统一日志配置模块
- 控制台输出：结构化关键日志
- 文件输出：完整日志（可选）
- 格式：[时间] [级别] [模块] 消息
"""
import logging
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional

# 日志格式：时间 | 级别 | 模块 | 消息
_CONSOLE_FMT = logging.Formatter(
    "[%(asctime)s] [%(levelname)-7s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# 文件日志格式（含更多上下文）
_FILE_FMT = logging.Formatter(
    "[%(asctime)s] [%(levelname)-7s] [%(name)s] [%(filename)s:%(lineno)d] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def setup_logging(level: int = logging.INFO, log_file: Optional[str] = None) -> None:
    """初始化全局日志配置

    Args:
        level: 控制台日志级别，默认 INFO
        log_file: 文件日志路径，为 None 则不写文件
    """
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)  # root 设最低，由 handler 各自控制级别

    # 清除已有的 handler（防止重复）
    for h in root.handlers[:]:
        root.removeHandler(h)

    # ---- 控制台 handler ----
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(_CONSOLE_FMT)
    root.addHandler(console)

    # ---- 文件 handler（可选） ----
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(_FILE_FMT)
        root.addHandler(file_handler)
        root.info(f"日志文件: {log_path.resolve()}")
