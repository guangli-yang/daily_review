"""
邮件通知模块
- 通过 smtplib 连接 SMTP 服务器发送邮件
- 端口固定 25，无 TLS，明文发送
- 内部免认证中继（无 AUTH）
- 支持抄送提交作者（可选）
- HTML 正文由 Markdown 报告转换而来
"""
import logging
import smtplib
import time
from html import escape as _esc
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate, formataddr
from email.header import Header
from typing import Optional

logger = logging.getLogger(__name__)


class EmailNotifier:
    """邮件通知器 — SMTP 25 端口明文发送"""

    def __init__(self, config: dict):
        email = config.get("email", {})
        self.smtp_host = email.get("smtp_host", "")
        self.smtp_port = email.get("smtp_port", 25)
        self.from_addr = email.get("from_addr", "")
        self.to_addrs = email.get("to_addrs", [])
        self.cc_author = email.get("cc_author", False)
        self.subject_prefix = email.get("subject_prefix", "[Code Review]")

        if not self.smtp_host:
            raise ValueError("email.smtp_host 未配置")
        if not self.to_addrs:
            raise ValueError("email.to_addrs 未配置")

        logger.info(f"邮件通知器: {self.smtp_host}:{self.smtp_port}, "
                     f"发件={self.from_addr}, 收件={len(self.to_addrs)}人, "
                     f"抄送作者={self.cc_author}")

    def send(self, report, review_date: str) -> bool:
        """发送评审报告邮件

        Args:
            report: Report 对象
            review_date: 评审日期 YYYY-MM-DD

        Returns:
            是否发送成功
        """
        t0 = time.perf_counter()
        subject = f"{self.subject_prefix} 代码提交质量报告 - {review_date}"

        # 构建邮件
        msg = MIMEMultipart("alternative")
        msg["From"] = formataddr((Header("Code Review Bot", "utf-8").encode(), self.from_addr))
        msg["To"] = ", ".join(self.to_addrs)
        msg["Date"] = formatdate(localtime=True)
        msg["Subject"] = Header(subject, "utf-8")

        # 抄送提交作者（可选）
        cc_list = []
        if self.cc_author and report.commit_results:
            author_emails = set()
            for entry in report.commit_results:
                email_addr = entry.get("author_email", "")
                if email_addr and email_addr not in self.to_addrs:
                    author_emails.add(email_addr)
            cc_list = list(author_emails)
            if cc_list:
                msg["CC"] = ", ".join(cc_list)

        all_recipients = list(self.to_addrs) + cc_list

        # HTML 正文：使用统一模版渲染
        html_body = self._md_to_html(report)
        plain_body = report.to_plaintext()

        msg.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        # 发送
        try:
            logger.info(f"[邮件] 正在连接 {self.smtp_host}:{self.smtp_port} ...")
            smtp = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30)
            smtp.set_debuglevel(False)

            # 不使用 TLS、不登录（内部免认证中继）
            smtp.sendmail(self.from_addr, all_recipients, msg.as_string())
            smtp.quit()

            elapsed = time.perf_counter() - t0
            logger.info(f"[邮件] 发送成功 -> {len(all_recipients)} 位收件人 "
                         f"(含 {len(cc_list)} 位抄送), 耗时 {elapsed:.1f}s")
            return True

        except smtplib.SMTPConnectError as e:
            elapsed = time.perf_counter() - t0
            logger.error(f"[邮件] SMTP 连接失败 [{self.smtp_host}:{self.smtp_port}]: {e}, "
                          f"耗时 {elapsed:.1f}s")
            return False
        except smtplib.SMTPRecipientsRefused as e:
            elapsed = time.perf_counter() - t0
            logger.error(f"[邮件] 收件人被拒绝: {e}, 耗时 {elapsed:.1f}s")
            return False
        except smtplib.SMTPSenderRefused as e:
            elapsed = time.perf_counter() - t0
            logger.error(f"[邮件] 发件人被拒绝 ({self.from_addr}): {e}, 耗时 {elapsed:.1f}s")
            return False
        except smtplib.SMTPException as e:
            elapsed = time.perf_counter() - t0
            logger.error(f"[邮件] SMTP 发送异常: {e}, 耗时 {elapsed:.1f}s")
            return False
        except OSError as e:
            elapsed = time.perf_counter() - t0
            logger.error(f"[邮件] 网络/系统错误: {e}, 耗时 {elapsed:.1f}s")
            return False

    def _md_to_html(self, report) -> str:
        """使用统一模版渲染 HTML 邮件"""
        from .report_templates import render_html
        return render_html(report)

    def _build_html_body(self, report, review_date: str) -> str:
        """生成 HTML 邮件正文"""
        high = report.issue_counts.get("high", 0)
        medium = report.issue_counts.get("medium", 0)
        low = report.issue_counts.get("low", 0)
        info = report.issue_counts.get("info", 0)

        rating_color = {
            "优秀": "#2ecc71", "良好": "#27ae60", "一般": "#f39c12",
            "较差": "#e74c3c", "差": "#c0392b",
        }.get(report.overall_rating, "#95a5a6")

        html = f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{ font-family: 'Segoe UI', Tahoma, Arial, sans-serif; color: #333; max-width: 720px; }}
.header {{ background: #2c3e50; color: white; padding: 20px; border-radius: 8px 8px 0 0; }}
.rating {{ font-size: 28px; font-weight: bold; color: {rating_color}; }}
.summary {{ background: #f8f9fa; padding: 15px; margin: 15px 0; border-left: 4px solid #3498db; }}
.badge {{ display: inline-block; padding: 4px 10px; border-radius: 4px; font-size: 12px; font-weight: bold; color: white; }}
.badge-high {{ background: #e74c3c; }}
.badge-medium {{ background: #f39c12; }}
.badge-low {{ background: #3498db; }}
.badge-info {{ background: #95a5a6; }}
.commit-entry {{ border: 1px solid #ddd; border-radius: 6px; margin: 12px 0; padding: 12px; }}
.commit-header {{ font-weight: bold; margin-bottom: 6px; }}
.finding {{ margin: 4px 0 4px 16px; font-size: 14px; }}
.footer {{ color: #999; font-size: 12px; margin-top: 20px; border-top: 1px solid #eee; padding-top: 10px; }}
</style>
</head>
<body>
<div class="header">
<h2>代码提交质量评审报告</h2>
<p>评审日期: {review_date} | 评审提交数: {report.total_commits}</p>
<p class="rating">总体评级: {report.overall_rating}</p>
</div>
<div class="summary">
<h3>总结</h3>
<p>本次评审了 <strong>{report.total_commits}</strong> 个提交，
发现问题 <strong>{high + medium + low + info}</strong> 个。</p>
<p>
<span class="badge badge-high">高危: {high}</span>
<span class="badge badge-medium">中等: {medium}</span>
<span class="badge badge-low">低: {low}</span>
<span class="badge badge-info">信息: {info}</span>
</p>
"""

        # Top 问题
        top_issues = report._get_top_issues(max_count=5)
        if top_issues:
            html += "<h4>重点关注</h4><ul>"
            for issue in top_issues:
                sev = issue["severity"].upper()
                sev_class = f"badge-{issue['severity']}"
                html += (f'<li><span class="badge {sev_class}">{sev}</span> '
                         f'[{issue["sha_short"]}] {issue["author_name"]}: '
                         f'{_esc(issue["detail"])}</li>')
            html += "</ul>"

        html += "</div>"

        # 逐提交详情（仅列摘要）
        if report.commit_results:
            html += "<h3>提交评审结果</h3>"
            for entry in report.commit_results:
                static_failed = [r for r in entry.get("static_results", []) if not r.get("passed", True)]
                ai_count = len(entry.get("ai_findings", []))
                total_issues = len(static_failed) + ai_count

                color = "#e74c3c" if total_issues > 0 else "#27ae60"
                html += f"""
<div class="commit-entry">
<div class="commit-header" style="color:{color}">
[{entry["sha_short"]}] {entry["author_name"]} — {entry["message"][:80]}
</div>
<div>问题数: {total_issues} (静态: {len(static_failed)}, AI: {ai_count})</div>
"""
                for r in static_failed:
                    sev = r.get("severity", "low")
                    html += (f'<div class="finding">'
                             f'<span class="badge badge-{sev}">{sev.upper()}</span> '
                             f'{_esc(r.get("detail", ""))}'
                             f'</div>')
                for f in entry.get("ai_findings", [])[:3]:
                    sev = f.get("severity", "low")
                    html += (f'<div class="finding">'
                             f'<span class="badge badge-{sev}">{sev.upper()}</span> '
                             f'[{_esc(f.get("category", "代码质量"))}] {_esc(f.get("comment", ""))}'
                             f'</div>')
                if len(entry.get("ai_findings", [])) > 3:
                    html += f'<div class="finding">... 还有 {len(entry["ai_findings"]) - 3} 条 AI 发现</div>'
                html += "</div>"

        html += f"""
<div class="footer">
<p>此报告由 Git Commit Quality Review 自动生成</p>
</div>
</body>
</html>
"""
        return html
