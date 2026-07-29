"""
报告生成模块
- 聚合静态检查结果 + AI 评审结果
- 生成总体质量评级 + 分严重级别问题清单 + 总结
- 输出 Markdown 和纯文本两种格式
"""
from __future__ import annotations
import logging
from typing import Any

logger = logging.getLogger(__name__)


class Report:
    """评审报告"""

    def __init__(self, review_date: str):
        self.review_date = review_date
        self.commit_results: list[dict] = []
        self.summary_section = ""
        self.overall_rating = "未知"
        self.issue_counts: dict[str, int] = {"high": 0, "medium": 0, "low": 0, "info": 0}
        self.total_commits = 0
        self.total_static_issues = 0
        self.total_ai_findings = 0

    def add_commit_result(self, commit: dict, static_results: list, ai_result: dict) -> None:
        """添加一个提交的评审结果"""
        self.total_commits += 1

        static_dicts = [r.to_dict() if hasattr(r, "to_dict") else r for r in static_results]

        # ── 计算评分 ──
        score = 100
        static_deduction = 0
        deduction_list = []  # [{source, severity, rule/category, reason, deduction, suggestion}]

        for r in static_dicts:
            if not r.get("passed", True):
                d = r.get("deduction", 0)
                static_deduction += d
                deduction_list.append({
                    "source": "静态检查",
                    "severity": r.get("severity", "info"),
                    "rule": r.get("rule", ""),
                    "reason": r.get("detail", ""),
                    "deduction": d,
                    "suggestion": r.get("suggestion", ""),
                })

        ai_deduction = ai_result.get("ai_deduction", 0)
        for detail in ai_result.get("deduction_details", []):
            deduction_list.append({
                "source": "AI 评审",
                "severity": detail.get("severity", "info"),
                "rule": detail.get("category", "代码质量"),
                "reason": detail.get("reason", ""),
                "deduction": detail.get("deduction", 0),
                "suggestion": detail.get("suggestion", ""),
            })

        score = max(0, 100 - static_deduction - ai_deduction)

        entry = {
            "sha": commit["sha"],
            "sha_short": commit["sha"][:8],
            "author_name": commit["author_name"],
            "author_email": commit["author_email"],
            "date": commit["date"],
            "message": commit["message"],
            "files": len(commit.get("files", [])),
            "diff_stats": commit.get("stats", {}),
            "static_results": static_dicts,
            "ai_success": ai_result.get("success", False),
            "ai_findings": ai_result.get("findings", []),
            "ai_summary": ai_result.get("summary", ""),
            "ai_error": ai_result.get("error"),
            "score": score,
            "static_deduction": static_deduction,
            "ai_deduction": ai_deduction,
            "deduction_list": deduction_list,
        }

        # 统计
        for r in static_dicts:
            if not r.get("passed", True):
                self.total_static_issues += 1
                severity = r.get("severity", "info")
                self.issue_counts[severity] = self.issue_counts.get(severity, 0) + 1

        for f in ai_result.get("findings", []):
            self.total_ai_findings += 1
            severity = f.get("severity", "info")
            self.issue_counts[severity] = self.issue_counts.get(severity, 0) + 1

        self.commit_results.append(entry)

    def set_no_commits(self) -> None:
        """设置无提交状态"""
        self.total_commits = 0
        self.summary_section = f"## 评审日期: {self.review_date}\n\n**该工作日无代码提交，或所有提交均不满足评审条件（非白名单/Merge）。**"

    def finalize(self) -> None:
        """完成报告，计算总体评级并生成总结"""
        total_issues = self.issue_counts.get("high", 0) + self.issue_counts.get("medium", 0) + \
                       self.issue_counts.get("low", 0) + self.issue_counts.get("info", 0)

        if total_issues == 0 and self.total_commits > 0:
            self.overall_rating = "优秀"
        elif self.issue_counts.get("high", 0) == 0 and self.issue_counts.get("medium", 0) <= 2:
            self.overall_rating = "良好"
        elif self.issue_counts.get("high", 0) <= 2:
            self.overall_rating = "一般"
        elif self.issue_counts.get("high", 0) <= 5:
            self.overall_rating = "较差"
        else:
            self.overall_rating = "差"

        logger.info(f"[报告] 总体评级: {self.overall_rating}, "
                     f"提交: {self.total_commits}, "
                     f"静态问题: {self.total_static_issues}, "
                     f"AI发现: {self.total_ai_findings}, "
                     f"分布: H={self.issue_counts.get('high', 0)} "
                     f"M={self.issue_counts.get('medium', 0)} "
                     f"L={self.issue_counts.get('low', 0)}")

    def to_markdown(self) -> str:
        """生成 Markdown 格式报告（使用统一模版）"""
        from .report_templates import render_markdown
        return render_markdown(self)

    def to_plaintext(self) -> str:
        """生成纯文本格式报告（用于邮件正文）"""
        md = self.to_markdown()
        # 简单转换：去掉 # 但保留结构
        lines = md.split("\n")
        result = []
        for line in lines:
            # 去掉 markdown 标记但保留缩进结构
            line = line.replace("### ", "  ").replace("## ", " ").replace("# ", "")
            line = line.replace("**", "").replace("*", "-")
            line = line.replace("`", "'")
            result.append(line)
        return "\n".join(result)

    def _get_top_issues(self, max_count: int = 5) -> list[dict]:
        """获取 Top 问题列表（高危+中等优先级，按严重级别排序）"""
        all_issues = []

        for entry in self.commit_results:
            sha_short = entry["sha_short"]
            author = entry["author_name"]

            # 静态检查问题
            for r in entry.get("static_results", []):
                if not r.get("passed", True):
                    sev = r.get("severity", "low")
                    if sev in ("high", "medium"):
                        all_issues.append({
                            "severity": sev,
                            "sha_short": sha_short,
                            "author_name": author,
                            "detail": r.get("detail", ""),
                        })

            # AI 发现问题
            for f in entry.get("ai_findings", []):
                sev = f.get("severity", "low")
                if sev in ("high", "medium"):
                    all_issues.append({
                        "severity": sev,
                        "sha_short": sha_short,
                        "author_name": author,
                        "detail": f"{f.get('category', '')}: {f.get('comment', '')}",
                    })

        # 按严重级别排序：high > medium
        sev_order = {"high": 0, "medium": 1}
        all_issues.sort(key=lambda x: sev_order.get(x["severity"], 99))

        return all_issues[:max_count]
