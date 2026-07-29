"""
提交扫描器
- 按「上一个工作日 + 白名单 + 排除 merge」选取提交
- 受 max_commits_per_run 截断
- 返回待评审的 commit 列表
"""
from __future__ import annotations
import logging
from datetime import date
from typing import Optional

from .git_client import GitClient
from .business_calendar import BusinessCalendar

logger = logging.getLogger(__name__)


class Scanner:
    """提交扫描器"""

    def __init__(self, git_client: GitClient, calendar: BusinessCalendar, config: dict):
        self.git = git_client
        self.calendar = calendar
        self.authors = config.get("review", {}).get("authors", [])
        self.exclude_merges = config.get("review", {}).get("exclude_merges", True)
        self.max_commits = config.get("review", {}).get("max_commits_per_run", 50)
        self.branch = config.get("git", {}).get("branch", "HEAD")

    def scan(self, target_date: Optional[date] = None) -> list[dict]:
        """扫描上一个工作日的提交

        Args:
            target_date: 目标工作日，为 None 则自动计算上一个工作日

        Returns:
            待评审的 commit 列表 [{sha, author_name, author_email, date, message, files, stats}, ...]
        """
        if target_date is None:
            target_date = self.calendar.previous_business_day()
        date_str = target_date.isoformat()

        logger.info(f"[扫描] 目标日期: {date_str}, 白名单 {len(self.authors)} 人, "
                     f"排除merge={self.exclude_merges}, 上限={self.max_commits}")

        # 获取该日期范围内的所有候选提交
        commits = self.git.get_commits(
            since=date_str,
            until=date_str,
            authors=self.authors,
            exclude_merges=self.exclude_merges,
            branch=self.branch,
        )

        logger.info(f"[扫描] 候选提交: {len(commits)} 条")

        # 截断到上限
        truncated = False
        if len(commits) > self.max_commits:
            logger.warning(f"[扫描] 提交数 {len(commits)} 超过上限 {self.max_commits}，"
                           f"仅处理前 {self.max_commits} 条，剩余 {len(commits) - self.max_commits} 条下次运行继续")
            commits = commits[:self.max_commits]
            truncated = True

        # 附加截断标记
        for c in commits:
            c["_truncated_run"] = truncated

        # 概要输出
        total_files = sum(len(c.get("files", [])) for c in commits)
        total_added = sum(c.get("stats", {}).get("added", 0) for c in commits)
        total_deleted = sum(c.get("stats", {}).get("deleted", 0) for c in commits)
        logger.info(f"[扫描] 最终评审: {len(commits)} 条提交, "
                     f"{total_files} 个文件, +{total_added}/-{total_deleted} 行")

        return commits
