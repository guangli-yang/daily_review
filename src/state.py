"""
状态持久化模块
- 按「工作日日期」标记已发送状态
- 防同日重跑重复发信
- 邮件发送成功后才更新状态（幂等保证）
"""
import json
import logging
from pathlib import Path
from datetime import date
from typing import Optional

logger = logging.getLogger(__name__)

# 默认状态文件路径
DEFAULT_STATE_FILE = ".review_state.json"


class ReviewState:
    """评审状态管理器

    状态文件结构:
    {
        "last_review_date": "2026-07-17",    # 上次成功评审+发送的工作日
        "sent_dates": ["2026-07-17"],         # 已发送邮件的工作日列表
        "last_sent_at": "2026-07-20T09:00:00" # 上次发送时间戳
    }
    """

    def __init__(self, state_file: str = DEFAULT_STATE_FILE):
        self.state_file = Path(state_file)
        self._data: dict = {"last_review_date": None, "sent_dates": [], "last_sent_at": None}
        self._load()

    def _load(self) -> None:
        """从文件加载状态"""
        if self.state_file.exists():
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    self._data.update(loaded)
                logger.debug(f"已加载状态文件: {self.state_file} (last={self._data.get('last_review_date')})")
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(f"状态文件损坏，将重置: {e}")
                self._data = {"last_review_date": None, "sent_dates": [], "last_sent_at": None}
        else:
            logger.debug("状态文件不存在，初始化为新状态")

    def save(self) -> None:
        """保存状态到文件（仅邮件发送成功后调用）"""
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)
        logger.info(f"状态已更新: last_review_date={self._data['last_review_date']}")

    def is_date_sent(self, business_date: date) -> bool:
        """判断某个工作日是否已经发送过邮件"""
        date_str = business_date.isoformat()
        return date_str in self._data.get("sent_dates", [])

    def mark_sent(self, business_date: date) -> None:
        """标记某工作日已成功发送邮件"""
        from datetime import datetime
        date_str = business_date.isoformat()
        sent_dates = self._data.get("sent_dates", [])
        if date_str not in sent_dates:
            sent_dates.append(date_str)
            # 保留最近 90 天的记录
            if len(sent_dates) > 90:
                sent_dates = sent_dates[-90:]
        self._data["last_review_date"] = date_str
        self._data["sent_dates"] = sent_dates
        self._data["last_sent_at"] = datetime.now().isoformat()
        self.save()

    def get_last_review_date(self) -> Optional[str]:
        """获取上次评审的工作日"""
        return self._data.get("last_review_date")
