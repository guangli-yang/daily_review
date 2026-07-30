"""
=============================================================================
报告模版模块 — 所有报告和邮件的统一格式化入口
=============================================================================

模版分为两部分:
  1. Markdown 模版 — 用于报告文件和纯文本邮件正文
  2. HTML 模版    — 用于邮件 HTML 正文（兼容 Outlook/移动端）

变更集中管理，只改此文件即可统一所有输出格式。
=============================================================================
"""
from datetime import datetime
from html import escape as _html_escape
from typing import Any


def _esc(text) -> str:
    """HTML 转义自由文本，确保 & < > 在邮件中正确显示为字面字符。"""
    return _html_escape(str(text), quote=True)


# =============================================================================
#  全局常量
# =============================================================================

SCORE_ICONS = {90: "🟢", 70: "🟡", 50: "🟠", 0: "🔴"}
SCORE_LABELS = {90: "优秀", 70: "良好", 50: "需改进", 0: "不及格"}


def _score_icon(score: int) -> str:
    for t in sorted(SCORE_ICONS, reverse=True):
        if score >= t: return SCORE_ICONS[t]
    return SCORE_ICONS[0]


def _score_label(score: int) -> str:
    for t in sorted(SCORE_LABELS, reverse=True):
        if score >= t: return SCORE_LABELS[t]
    return SCORE_LABELS[0]


# =============================================================================
#  1. Markdown 模版
# =============================================================================

def _md_header(report: Any) -> str:
    avg = (sum(e.get("score", 0) for e in report.commit_results) /
           max(report.total_commits, 1))
    perfect = sum(1 for e in report.commit_results if e.get("score", 0) >= 100)
    return (
        "# 代码提交质量评审报告\n\n"
        f"> 评审日期: **{report.review_date}** | "
        f"提交: **{report.total_commits}** 个 | "
        f"平均分: **{avg:.0f}** | "
        f"满分: **{perfect}** 个 | "
        f"评级: **{report.overall_rating}**\n\n"
        f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    )


def _md_summary(report: Any) -> str:
    lines = ["---", "", "## 总结", ""]

    if report.total_commits == 0:
        lines.append(
            f"评审日期 **{report.review_date}** (上一个工作日) "
            "无符合评审条件的代码提交。"
        )
        return "\n".join(lines) + "\n\n---\n"

    high = report.issue_counts.get("high", 0)
    medium = report.issue_counts.get("medium", 0)
    low = report.issue_counts.get("low", 0)
    total = high + medium + low

    if total == 0:
        lines.append("**🎉 全部提交均通过检查，无问题发现。**")
        lines.extend(["", "---", ""])
        return "\n".join(lines)

    lines.append(f"共发现 **{total}** 个问题：")
    lines.append("")
    parts = []
    if high: parts.append(f"🔴 高危 {high} 个，须立即修复")
    if medium: parts.append(f"🟡 中等 {medium} 个，建议本迭代修复")
    if low: parts.append(f"🔵 低 {low} 个，可后续改进")
    lines.append(" | ".join(parts))
    lines.append("")

    # 重点关注 Top5
    lines.append("### 重点关注")
    lines.append("")
    top = report._get_top_issues(max_count=5)
    if top:
        for i, issue in enumerate(top, 1):
            sev = issue["severity"].upper()
            icon = "🔴" if sev == "HIGH" else "🟡" if sev == "MEDIUM" else "🔵"
            lines.append(
                f"{i}. {icon} **[{sev}]** [{issue['sha_short']}] "
                f"{issue['author_name']}: {issue['detail']}"
            )
    else:
        lines.append("无高危或中等问题。")

    lines.extend(["", "---", ""])
    return "\n".join(lines)


def _md_score_table(report: Any) -> str:
    lines = ["### 提交评分一览", ""]
    lines.append("| # | 提交 | 作者 | 评分 | 静态扣 | AI扣 | 总扣 |")
    lines.append("|---|------|------|------|--------|------|------|")

    for i, entry in enumerate(report.commit_results, 1):
        score = entry.get("score", 100)
        sd = entry.get("static_deduction", 0)
        ad = entry.get("ai_deduction", 0)
        msg = entry["message"][:40]
        lines.append(
            f"| {i} | [{entry['sha_short']}] {msg} "
            f"| {entry['author_name']} "
            f"| {_score_icon(score)} **{score}** | -{sd} | -{ad} | -{sd+ad} |"
        )
    lines.append("")
    return "\n".join(lines)


def _md_commit_detail(entry: dict, index: int) -> str:
    stats = entry.get("diff_stats", {})
    added, deleted = stats.get("added", 0), stats.get("deleted", 0)
    score = entry.get("score", 100)
    sd = entry.get("static_deduction", 0)
    ad = entry.get("ai_deduction", 0)
    icon = _score_icon(score)
    label = _score_label(score)
    sha = entry.get("sha", "")[:12]

    lines = [
        f"### {index}. [{entry['sha_short']}] {entry['author_name']} — {entry['message'][:80]}",
        "",
        f"**{icon} {score}/100 ({label})** | "
        f"静态 -{sd} | AI -{ad} | "
        f"{entry['files']} 文件, +{added}/-{deleted} | "
        f"`{sha}`",
        "",
    ]

    # ── 扣分明细 ──
    dl = entry.get("deduction_list", [])
    if dl:
        lines.append("#### 扣分明细")
        lines.append("")
        lines.append("| 来源 | 级别 | 检查项 | 扣分 | 问题原因 | 修改建议 |")
        lines.append("|------|------|--------|------|----------|----------|")
        for d in dl:
            sev = d["severity"].upper()
            icon_s = "🔴" if d["severity"] == "high" else "🟡" if d["severity"] == "medium" else "🔵"
            lines.append(
                f"| {d['source']} | {icon_s} {sev} | {d['rule']} | -{d['deduction']} "
                f"| {d['reason']} | {d['suggestion']} |"
            )
        lines.append("")

    # ── AI 综述 ──
    if entry.get("ai_success") and entry.get("ai_summary"):
        lines.append(f"> {entry['ai_summary']}")
        lines.append("")

    lines.extend(["---", ""])
    return "\n".join(lines)


def _md_footer(report: Any) -> str:
    return (
        f"\n---\n"
        f"*由 Git Commit Quality Review 自动生成于 "
        f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n"
    )


def render_markdown(report: Any) -> str:
    parts = [_md_header(report), _md_summary(report)]
    if report.total_commits > 0:
        parts.append("## 逐提交评审详情\n")
        parts.append(_md_score_table(report))
        for i, entry in enumerate(report.commit_results, 1):
            parts.append(_md_commit_detail(entry, i))
    parts.append(_md_footer(report))
    return "\n".join(parts)


# =============================================================================
#  2. HTML 模版
# =============================================================================

def _html_css() -> str:
    return """<style>
      body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',
        'Microsoft YaHei',Arial,sans-serif;color:#333;margin:0;padding:16px;
        line-height:1.6;background:#f0f2f5;}
      .container{max-width:780px;margin:0 auto;background:#fff;border-radius:8px;
        overflow:hidden;box-shadow:0 1px 6px rgba(0,0,0,.08);}
      /* header */
      .header{background:#2c3e50;color:#fff;padding:24px 28px;}
      .header h1{margin:0 0 10px;font-size:20px;display:flex;align-items:center;gap:8px;}
      .header .meta{font-size:13px;opacity:.85;margin-bottom:10px;}
      .header .rating-badge{display:inline-block;font-size:26px;font-weight:bold;
        padding:6px 20px;border-radius:6px;background:rgba(255,255,255,.12);}
      /* stats bar */
      .stats-bar{display:flex;gap:16px;padding:14px 28px;background:#fafbfc;
        border-bottom:1px solid #eee;flex-wrap:wrap;}
      .stat-item{text-align:center;min-width:80px;}
      .stat-value{font-size:22px;font-weight:700;color:#2c3e50;}
      .stat-label{font-size:12px;color:#999;}
      .stat-value.danger{color:#e74c3c;}
      .stat-value.warn{color:#f39c12;}
      .stat-value.ok{color:#27ae60;}
      /* badges */
      .badge{display:inline-block;padding:3px 10px;border-radius:12px;
        font-size:12px;font-weight:600;color:#fff;margin:0 4px;}
      .badge-high{background:#e74c3c;}
      .badge-medium{background:#f39c12;}
      .badge-low{background:#3498db;}
      .badge-info{background:#95a5a6;}
      /* summary */
      .section{padding:14px 28px;}
      .highlight-box{background:#fff3cd;border-left:4px solid #f39c12;
        padding:12px 16px;margin:12px 0;border-radius:0 6px 6px 0;}
      .highlight-box.red{background:#ffeaea;border-left-color:#e74c3c;}
      .highlight-box ul{margin:6px 0 0;padding-left:20px;font-size:13px;}
      .highlight-box li{margin:2px 0;}
      /* tables */
      table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px;}
      th{background:#34495e;color:#fff;padding:8px 12px;text-align:left;font-weight:600;
        white-space:nowrap;}
      td{border:1px solid #e8e8e8;padding:7px 12px;vertical-align:top;}
      tr:nth-child(even) td{background:#fafbfc;}
      /* score */
      .score-box{display:inline-block;padding:4px 12px;border-radius:6px;
        font-size:15px;font-weight:bold;}
      .s-excellent{background:#d4efdf;color:#1e8449;}
      .s-good{background:#fef9e7;color:#b7950b;}
      .s-warn{background:#fdebd0;color:#b9770e;}
      .s-poor{background:#fadbd8;color:#922b21;}
      /* commit card */
      .commit-card{border:1px solid #e0e0e0;border-radius:8px;margin:12px 28px;
        padding:16px 20px;background:#fafbfc;}
      .commit-card h4{margin:0 0 6px;color:#2c3e50;font-size:15px;}
      .commit-card .ci{font-size:12px;color:#888;margin-bottom:8px;}
      /* footer */
      .footer{text-align:center;color:#aaa;font-size:11px;padding:16px;
        border-top:1px solid #eee;}
      /* headings */
      h2{color:#2c3e50;border-bottom:2px solid #3498db;padding-bottom:6px;}
      .section h3{color:#34495e;margin:0 0 8px;font-size:15px;}
      hr{border:none;border-top:1px solid #eee;margin:0;}
      @media(max-width:600px){.container{border-radius:0;}
        .stats-bar{gap:8px;padding:10px 14px;}
        .stat-item{min-width:60px;}.stat-value{font-size:18px;}
        .commit-card{margin:8px;padding:12px;}
        table{font-size:12px;}th,td{padding:6px 8px;}}
    </style>"""


def _html_header(report: Any) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    avg = sum(e.get("score", 0) for e in report.commit_results) / max(report.total_commits, 1)
    perfect = sum(1 for e in report.commit_results if e.get("score", 0) >= 100)
    return f"""
    <div class="header">
      <h1>📋 代码提交质量评审报告</h1>
      <div class="meta">{now} &nbsp;|&nbsp; 评审日期: {report.review_date} &nbsp;|&nbsp; 提交: {report.total_commits} 个</div>
      <div class="rating-badge">总体评级: {report.overall_rating}</div>
    </div>
    <div class="stats-bar">
      <div class="stat-item"><div class="stat-value">{report.total_commits}</div><div class="stat-label">提交数</div></div>
      <div class="stat-item"><div class="stat-value">{avg:.0f}</div><div class="stat-label">平均分</div></div>
      <div class="stat-item"><div class="stat-value ok">{perfect}</div><div class="stat-label">满分提交</div></div>
      <div class="stat-item"><div class="stat-value danger">{report.issue_counts.get("high",0)}</div><div class="stat-label">高危问题</div></div>
      <div class="stat-item"><div class="stat-value warn">{report.issue_counts.get("medium",0)}</div><div class="stat-label">中等问题</div></div>
    </div>"""


def _html_summary(report: Any) -> str:
    high = report.issue_counts.get("high", 0)
    medium = report.issue_counts.get("medium", 0)
    low = report.issue_counts.get("low", 0)
    total = high + medium + low

    html = '<div class="section">'
    if report.total_commits == 0:
        html += f"<p>评审日期 <strong>{report.review_date}</strong> 无符合评审条件的代码提交。</p>"
        return html + "</div>"

    if total == 0:
        html += '<p style="color:#27ae60;font-size:15px">🎉 全部提交均通过检查，无问题发现。继续保持！</p>'
        return html + "</div>"

    cls = "red" if high > 0 else ""
    html += f'<div class="highlight-box {cls}"><strong>共发现 {total} 个问题</strong>'
    if high: html += f' &nbsp; 🔴 高危 {high}'
    if medium: html += f' &nbsp; 🟡 中等 {medium}'
    if low: html += f' &nbsp; 🔵 低 {low}'

    top = report._get_top_issues(max_count=5)
    if top:
        html += "<ul>"
        for issue in top:
            sev = issue["severity"]
            html += (
                f'<li><span class="badge badge-{sev}">{sev.upper()}</span> '
                f'[{issue["sha_short"]}] {_esc(issue["detail"])}</li>'
            )
        html += "</ul>"
    html += "</div></div>"
    return html


def _html_score_table(report: Any) -> str:
    rows = ""
    for i, entry in enumerate(report.commit_results, 1):
        s = entry.get("score", 100)
        sd = entry.get("static_deduction", 0)
        ad = entry.get("ai_deduction", 0)
        cls = "s-excellent" if s >= 90 else "s-good" if s >= 70 else "s-warn" if s >= 50 else "s-poor"
        rows += (
            f"<tr><td>{i}</td>"
            f"<td><code>[{entry['sha_short']}]</code> {entry['message'][:45]}</td>"
            f"<td>{entry['author_name']}</td>"
            f'<td><span class="score-box {cls}">{_score_icon(s)} {s}</span></td>'
            f"<td>-{sd}</td><td>-{ad}</td><td>-{sd+ad}</td></tr>"
        )

    return f"""
    <div class="section"><h3>📈 提交评分一览</h3>
    <table>
      <tr><th>#</th><th>提交</th><th>作者</th><th>评分</th><th>静态</th><th>AI</th><th>总扣</th></tr>
      {rows}
    </table></div>"""


def _html_commit_card(entry: dict, index: int) -> str:
    s = entry.get("score", 100)
    sd = entry.get("static_deduction", 0)
    ad = entry.get("ai_deduction", 0)
    st = entry.get("diff_stats", {})
    added, deleted = st.get("added", 0), st.get("deleted", 0)
    cls = "s-excellent" if s >= 90 else "s-good" if s >= 70 else "s-warn" if s >= 50 else "s-poor"

    html = f"""
    <div class="commit-card">
      <h4>#{index}. [{entry['sha_short']}] {entry['author_name']} — {entry['message'][:80]}</h4>
      <div class="ci">{entry['date']} &nbsp;|&nbsp; {entry['files']} 文件, +{added}/-{deleted}</div>
      <div><span class="score-box {cls}">{_score_icon(s)} {s}/100</span>
        <span style="font-size:12px;color:#999;margin-left:6px">静态 -{sd} AI -{ad}</span></div>"""

    dl = entry.get("deduction_list", [])
    if dl:
        html += '<table style="margin-top:10px"><tr><th>来源</th><th>级别</th><th>检查项</th><th>扣分</th><th>问题</th><th>建议</th></tr>'
        for d in dl:
            sev = d["severity"]
            html += (
                f'<tr><td>{d["source"]}</td>'
                f'<td><span class="badge badge-{sev}">{sev.upper()}</span></td>'
                f'<td>{d["rule"]}</td><td>-{d["deduction"]}</td>'
                f'<td style="font-size:12px">{_esc(d["reason"])}</td>'
                f'<td style="font-size:12px">{_esc(d["suggestion"])}</td></tr>'
            )
        html += "</table>"
    else:
        html += '<p style="color:#27ae60;font-size:12px">✅ 无扣分，通过全部检查</p>'

    # AI 综合评语
    if entry.get("ai_success") and entry.get("ai_summary"):
        html += f'<div style="margin-top:8px;padding:8px 12px;background:#f0f7ff;border-radius:4px;font-size:12px;color:#555">📝 {_esc(entry["ai_summary"])}</div>'

    html += "</div>"
    return html


def _html_footer(report: Any) -> str:
    return f'<div class="footer">由 Git Commit Quality Review 自动生成于 {datetime.now().strftime("%Y-%m-%d %H:%M")}</div>'


def render_html(report: Any) -> str:
    parts = [
        _html_header(report),
        _html_summary(report),
    ]
    if report.total_commits > 0:
        parts.append("<hr>")
        parts.append('<div class="section"><h2>逐提交评审详情</h2></div>')
        parts.append(_html_score_table(report))
        for i, entry in enumerate(report.commit_results, 1):
            parts.append(_html_commit_card(entry, i))
    parts.append("<hr>")
    parts.append(_html_footer(report))
    body = "\n".join(parts)
    return (
        "<!DOCTYPE html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        f"{_html_css()}\n</head>\n"
        f"<body>\n<div class=\"container\">\n{body}\n</div>\n</body>\n</html>"
    )
