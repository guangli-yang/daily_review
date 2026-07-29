"""
报告归档模块
- 将评审报告保存到本地磁盘
- 格式：JSON（结构数据）+ Markdown（可读报告）
"""
from __future__ import annotations
import json
import logging
import time
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class ReportArchiver:
    """报告归档器"""

    def __init__(self, config: dict):
        archive = config.get("archive", {})
        self.enabled = archive.get("enabled", True)
        self.archive_dir = Path(archive.get("dir", "./archive"))
        logger.debug(f"归档目录: {self.archive_dir} (启用={self.enabled})")

    def archive(self, report, review_date: str) -> tuple[str, str]:
        """归档评审报告

        Args:
            report: Report 对象
            review_date: 评审日期 YYYY-MM-DD

        Returns:
            (json_path, md_path)
        """
        t0 = time.perf_counter()

        if not self.enabled:
            logger.info("[归档] 归档已禁用，跳过")
            return "", ""

        self.archive_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"review_{review_date}_{timestamp}"

        # JSON 归档
        json_path = self.archive_dir / f"{base_name}.json"
        json_data = {
            "report_generated_at": datetime.now().isoformat(),
            "review_date": review_date,
            "overall_rating": report.overall_rating,
            "total_commits": report.total_commits,
            "issue_counts": report.issue_counts,
            "commits": [],
        }
        for entry in report.commit_results:
            json_data["commits"].append({
                "sha": entry["sha"],
                "sha_short": entry["sha_short"],
                "author_name": entry["author_name"],
                "author_email": entry["author_email"],
                "date": entry["date"],
                "message": entry["message"],
                "score": entry.get("score", 100),
                "static_deduction": entry.get("static_deduction", 0),
                "ai_deduction": entry.get("ai_deduction", 0),
                "deduction_list": entry.get("deduction_list", []),
                "static_results": entry.get("static_results", []),
                "ai_findings": entry.get("ai_findings", []),
                "ai_success": entry.get("ai_success", False),
                "ai_summary": entry.get("ai_summary", ""),
            })

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_data, f, indent=2, ensure_ascii=False)

        # Markdown 归档
        md_path = self.archive_dir / f"{base_name}.md"
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(report.to_markdown())

        elapsed = time.perf_counter() - t0
        logger.info(f"[归档] JSON: {json_path.resolve()}, "
                     f"MD: {md_path.resolve()}, 耗时 {elapsed:.1f}s")
        return str(json_path), str(md_path)
