"""
工作日计算模块
- 计算「上一个工作日」的日期
- 自动跳过周末（周六、周日）
- 支持可配置的节假日列表
- 支持时区配置
"""
from __future__ import annotations
import logging
from datetime import date, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


class BusinessCalendar:
    """工作日计算器"""

    def __init__(self, holidays: Optional[list[str]] = None):
        """
        Args:
            holidays: 节假日列表，格式 ['YYYY-MM-DD', ...]
        """
        self._holidays: set[date] = set()
        if holidays:
            for h in holidays:
                try:
                    self._holidays.add(date.fromisoformat(h))
                except ValueError:
                    logger.warning(f"忽略无效节假日日期: {h}")
        logger.debug(f"已加载 {len(self._holidays)} 个节假日")

    def is_business_day(self, d: date) -> bool:
        """判断是否为工作日（周一~周五，且非节假日）"""
        if d.weekday() >= 5:  # 周六(5)、周日(6)
            return False
        if d in self._holidays:
            return False
        return True

    def previous_business_day(self, reference_date: Optional[date] = None) -> date:
        """获取「上一个工作日」

        从 reference_date（默认今天）往前数，
        跳过周末和节假日，返回最近的 past 工作日。

        Returns:
            上一个工作日的日期
        """
        if reference_date is None:
            reference_date = date.today()

        logger.info(f"计算上一个工作日: 参考日期={reference_date.isoformat()}")

        # 从昨天开始往回找
        cursor = reference_date - timedelta(days=1)
        checked = 0
        while not self.is_business_day(cursor):
            reason = "周末" if cursor.weekday() >= 5 else "节假日"
            logger.debug(f"  跳过 {cursor.isoformat()} ({reason})")
            cursor -= timedelta(days=1)
            checked += 1
            if checked > 30:  # 安全上限
                raise RuntimeError("无法在 30 天内找到上一个工作日，请检查节假日配置")

        logger.info(f"上一个工作日: {cursor.isoformat()} (回退 {checked + 1} 天)")
        return cursor

    def business_days_between(self, start: date, end: date) -> int:
        """计算 start 到 end 之间（含两端）的工作日数量"""
        count = 0
        cursor = start
        while cursor <= end:
            if self.is_business_day(cursor):
                count += 1
            cursor += timedelta(days=1)
        return count
