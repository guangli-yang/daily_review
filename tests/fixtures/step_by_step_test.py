#!/usr/bin/env python3
"""
=============================================================================
逐步端到端测试 — 验证 run_review() 流程的每一步
=============================================================================

用法:
    cd /home/ygl/ai_project/daily_review
    source .venv/bin/activate
    python tests/fixtures/step_by_step_test.py

依赖条件:
    1. 测试 git 仓库: /tmp/daily_review_test_repo (由 gen_test_repo.py 创建)
    2. 测试配置文件:  tests/fixtures/test_config.yaml
    3. 虚拟环境中装有 requests, pyyaml, flask, apscheduler
=============================================================================
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

# 项目根目录加入 sys.path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.logging_setup import setup_logging
from src.git_client import GitClient
from src.business_calendar import BusinessCalendar
from src.state import ReviewState
from src.scanner import Scanner
from src.static_checks import StaticChecker, StaticCheckResult
from src.opencode_review import OpenCodeReviewer
from src.report import Report
from src.archive import ReportArchiver
from src.notifier import EmailNotifier

# ── 日志配置 ─────────────────────────────────────────────────
setup_logging(level=logging.INFO)
logger = logging.getLogger("step_test")

BORDER = "=" * 70
THIN = "-" * 70
PASS = "\033[92m✓ 通过\033[0m"
FAIL = "\033[91m✗ 失败\033[0m"
SKIP = "\033[93m△ 跳过\033[0m"
INFO = "\033[94mℹ\033[0m"

results = {}  # 记录每步结果


def report_step(name, ok, detail=""):
    status = PASS if ok else FAIL if ok is False else SKIP
    results[name] = {"ok": ok, "detail": detail}
    print(f"  {status} {name}")
    if detail:
        for line in detail.strip().split("\n"):
            print(f"       {line}")
    print()


# ── 加载配置 ──────────────────────────────────────────────────
print(f"\n{BORDER}")
print(f"  逐步端到端测试 — Git Commit Quality Review")
print(f"  时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
print(f"{BORDER}\n")

CONFIG_PATH = str(PROJECT_ROOT / "tests/fixtures/test_config.yaml")
REPO_PATH = "/tmp/daily_review_test_repo"

print(f"{INFO} 配置文件: {CONFIG_PATH}")
print(f"{INFO} 仓库路径: {REPO_PATH}\n")

try:
    config = load_config(CONFIG_PATH)
    print(f"  {PASS} 配置加载成功")
except Exception as e:
    print(f"  {FAIL} 配置加载失败: {e}")
    sys.exit(1)

# ── 覆盖关键配置 ──────────────────────────────────────────────
config["git"]["repo_path"] = REPO_PATH
config["git"]["auto_fetch"] = False  # 测试环境跳过 fetch
config["email"]["smtp_host"] = "smtp.internal.example.com"
config["email"]["from_addr"] = "test@example.com"
config["email"]["to_addrs"] = ["fake@example.com"]

# =====================================================================
#  步骤 0: 环境检查 — 仓库是否存在、有无提交
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 0: 环境预检查")
print(f"{THIN}")

repo = Path(REPO_PATH)
if not (repo / ".git").exists():
    report_step("git 仓库存在", False, f"{REPO_PATH} 不是有效 git 仓库，请先运行 gen_test_repo.py")
    sys.exit(1)

log_count = subprocess.run(
    ["git", "-C", REPO_PATH, "log", "--oneline"],
    capture_output=True, text=True
)
commit_count = len(log_count.stdout.strip().split("\n")) if log_count.stdout.strip() else 0
report_step("git 仓库包含提交", commit_count >= 3,
            f"{REPO_PATH} 包含 {commit_count} 条提交\n{log_count.stdout.strip()[:300]}")

git_client = GitClient(REPO_PATH)

# =====================================================================
#  步骤 1: git fetch (跳过)
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 1: git fetch")
print(f"{THIN}")

if config["git"].get("auto_fetch", True):
    try:
        remote = config["git"].get("remote", "origin")
        new_count = git_client.fetch(remote)
        report_step("git fetch", True, f"远端新增 {new_count} 个提交")
    except Exception as e:
        report_step("git fetch", False, f"fetch 失败: {e}")
else:
    report_step("git fetch", None, "auto_fetch=false，已跳过")

# =====================================================================
#  步骤 2: 计算上一个工作日
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 2: 计算上一个工作日")
print(f"{THIN}")

calendar = BusinessCalendar(config.get("holidays", []))
try:
    review_date = calendar.previous_business_day()
    review_date_str = review_date.isoformat()
    today = date.today()
    day_diff = (today - review_date).days
    is_weekend = review_date.weekday() >= 5
    report_step("计算上一个工作日", True,
                f"今天={today.isoformat()}, "
                f"工作日={review_date_str} ({review_date.strftime('%A')}), "
                f"向前 {day_diff} 天, "
                f"周末={is_weekend} (应该是 False)")
except Exception as e:
    report_step("计算上一个工作日", False, str(e))
    sys.exit(1)

# =====================================================================
#  步骤 3: 状态检查（防同日重跑）
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 3: 状态检查（防同日重跑）")
print(f"{THIN}")

state = ReviewState(state_file=str(PROJECT_ROOT / "tests/fixtures/.review_state_test.json"))
already_sent = state.is_date_sent(review_date)
report_step("防重复检查", True,
            f"日期={review_date_str}, 已发送={already_sent}, "
            f"(期望: False，即尚未发送)")

if already_sent:
    print(f"  {SKIP} 该日期已发送过，后续步骤将跳过（这是预期行为）")
    sys.exit(0)

# =====================================================================
#  步骤 4: 扫描提交
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 4: 扫描提交（白名单 + 排除 merge + 截断）")
print(f"{THIN}")

authors = config.get("review", {}).get("authors", [])
max_commits = config.get("review", {}).get("max_commits_per_run", 50)
branch = config.get("git", {}).get("branch", "main")

# 先看候选（不过滤日期作为预览）
candidate_commits = git_client.get_commits(
    since=review_date_str, until=review_date_str,
    authors=[], exclude_merges=True, branch=branch
)
candidate_count = len(candidate_commits)

# 正式扫描（含白名单过滤）
scanner = Scanner(git_client, calendar, config)
commits = scanner.scan(target_date=review_date)

all_author_emails = list(set(c.get("author_email", "") for c in commits)) if commits else []
detail_lines = [
    f"候选提交(未过滤): {candidate_count} 条",
    f"白名单: {authors}",
    f"经白名单过滤后: {len(commits)} 条",
    f"排除 merge: {config.get('review', {}).get('exclude_merges', True)}",
    f"提交上限: {max_commits}",
    f"作者分布: {all_author_emails}",
]
report_step("扫描提交", len(commits) > 0,
            "\n".join(detail_lines))

if not commits:
    print(f"  {FAIL} 候选人中没有命中白名单的提交，请检查白名单配置")
    sys.exit(0)

# =====================================================================
#  步骤 5: 逐提交评审 (静态检查 + AI 评审)
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 5: 逐提交评审（静态检查 + AI 评审）")
print(f"{THIN}")

static_checker = StaticChecker(config)

# 检查 opencode 可用性
opencode_reviewer = OpenCodeReviewer(config, str(PROJECT_ROOT))
llm_available = opencode_reviewer.is_available()
print(f"  {INFO} OpenCode AI 评审: {'可用' if llm_available else '不可用 (仅静态检查)'}\n")

review_report = Report(review_date_str)

static_pass_count = 0
static_fail_count = 0
ai_success_count = 0
ai_findings_total = 0

for i, commit in enumerate(commits):
    sha_short = commit["sha"][:8]
    message = commit["message"]

    # 5a: 获取 diff
    max_diff = config.get("review", {}).get("max_diff_lines", 3000)
    diff_text, is_truncated, total_lines = git_client.get_diff(commit["sha"], max_lines=max_diff)

    # 5b: 静态检查
    static_results = static_checker.check_all(commit, diff_text)
    s_pass = [r for r in static_results if r.passed]
    s_fail = [r for r in static_results if not r.passed]
    static_pass_count += len(s_pass)
    static_fail_count += len(s_fail)

    # 5c: AI 评审
    ai_result = None
    if llm_available:
        ai_result = opencode_reviewer.review_commit(commit, diff_text)
    else:
        ai_result = {
            "success": False, "findings": [],
            "summary": "opencode 不可用，跳过 AI 评审",
            "error": "opencode 不可用", "elapsed_ms": 0
        }

    if ai_result.get("success"):
        ai_success_count += 1
    ai_findings_total += len(ai_result.get("findings", []))

    # 详细输出当前提交审查结果
    print(f"  [{i+1}/{len(commits)}] [{sha_short}] {commit['author_name']} — {message[:70]}")
    print(f"       diff: {total_lines} 行, 截断={is_truncated}, "
          f"文件数={len(commit.get('files', []))}")
    for r in static_results:
        icon = "✓" if r.passed else "✗"
        print(f"       {icon} [{r.severity}] {r.rule}: {r.detail[:100]}")
    if ai_result.get("success"):
        f_count = len(ai_result.get("findings", []))
        print(f"       AI 评审: 成功, {f_count} 条发现")
    else:
        print(f"       AI 评审: 不可用 ({ai_result.get('error', 'n/a')[:60]})")
    print()

    review_report.add_commit_result(commit, static_results, ai_result)

# 汇总
detail_5 = [
    f"评审提交数: {len(commits)}",
    f"静态检查: 通过 {static_pass_count}, 失败 {static_fail_count}, 共 {static_pass_count + static_fail_count} 项",
    f"AI 评审成功数: {ai_success_count}/{len(commits)}",
    f"AI 发现总数: {ai_findings_total}",
]
report_step("逐提交评审", True, "\n".join(detail_5))

# =====================================================================
#  步骤 6: 报告聚合
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 6: 报告聚合 & 总体评级")
print(f"{THIN}")

review_report.finalize()

detail_6 = [
    f"总体评级: {review_report.overall_rating}",
    f"问题分布: H={review_report.issue_counts.get('high', 0)} "
    f"M={review_report.issue_counts.get('medium', 0)} "
    f"L={review_report.issue_counts.get('low', 0)} "
    f"I={review_report.issue_counts.get('info', 0)}",
    f"总提交: {review_report.total_commits}",
    f"静态问题: {review_report.total_static_issues}",
    f"AI 发现: {review_report.total_ai_findings}",
]

# 重点关注
top_issues = review_report._get_top_issues(max_count=5)
if top_issues:
    detail_6.append(f"重点关注 ({len(top_issues)} 条):")
    for issue in top_issues:
        detail_6.append(f"  [{issue['severity'].upper()}] [{issue['sha_short']}] "
                        f"{issue['author_name']}: {issue['detail'][:80]}")
else:
    detail_6.append("无高危或中等问题")

report_step("报告聚合", True, "\n".join(detail_6))

# 输出 Markdown 报告片段
print(f"  ── Markdown 报告前 30 行预览 ──")
md_preview = "\n".join(review_report.to_markdown().split("\n")[:30])
print(md_preview)
print(f"  ... (完整报告见归档文件)")
print()

# =====================================================================
#  步骤 7: 归档
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 7: 报告归档 (JSON + Markdown)")
print(f"{THIN}")

archiver = ReportArchiver(config)
json_path, md_path = archiver.archive(review_report, review_date_str)

if json_path and md_path:
    jp = Path(json_path)
    mp = Path(md_path)
    detail_7 = [
        f"JSON: {jp.resolve()} ({jp.stat().st_size} bytes)",
        f"MD:   {mp.resolve()} ({mp.stat().st_size} bytes)",
    ]

    # 验证 JSON 内容
    with open(json_path) as f:
        jdata = json.load(f)
    detail_7.append(f"JSON 验证: review_date={jdata['review_date']}, "
                    f"commits={jdata['total_commits']}, "
                    f"rating={jdata['overall_rating']}")

    # 验证 MD 内容
    with open(md_path) as f:
        mdata = f.read()
    assert "评审报告" in mdata
    detail_7.append("MD 验证: 包含「评审报告」标题")

    # 清理归档文件
    jp.unlink(missing_ok=True)
    mp.unlink(missing_ok=True)

    report_step("归档", True, "\n".join(detail_7))
else:
    report_step("归档", False, "归档被禁用或路径为空")

# =====================================================================
#  步骤 8: 邮件发送 (模拟)
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 8: SMTP 邮件发送")
print(f"{THIN}")

# 构建邮件但使用 mock SMTP 测试（因为无真实 SMTP）
email_config = dict(config.get("email", {}))
email_config["smtp_host"] = "smtp.internal.example.com"

try:
    notifier = EmailNotifier(config)
except ValueError as e:
    report_step("邮件通知器初始化", False, str(e))
    notifier = None

if notifier:
    # 验证 HTML 和纯文本正文
    html = notifier._build_html_body(review_report, review_date_str)
    plain = review_report.to_plaintext()

    html_checks = [
        f"HTML 长度: {len(html)} 字符",
        f"HTML 包含 doctype: {'<!DOCTYPE html>' in html}",
        f"HTML 包含评审日期: {review_date_str in html}",
        f"Plaintext 长度: {len(plain)} 字符",
    ]
    report_step("邮件正文生成", True, "\n".join(html_checks))

    # 尝试实际发送（测试环境无 SMTP，预期失败，标记为跳过）
    try:
        sent = notifier.send(review_report, review_date_str)
        if sent:
            report_step("邮件实际发送", True,
                        f"SMTP {email_config['smtp_host']}:{email_config.get('smtp_port', 25)} 发送成功")
        else:
            report_step("邮件实际发送", None,
                        f"SMTP 不可达（预期，无真实服务器）→ 等同于跳过")
    except Exception as e:
        report_step("邮件实际发送", None,
                    f"SMTP 不可达（预期）: {str(e)[:100]}")
else:
    report_step("邮件发送", None, "邮件通知器不可用")

# =====================================================================
#  步骤 9: 更新状态
# =====================================================================
print(f"\n{THIN}")
print(f"  步骤 9: 更新状态（幂等保证）")
print(f"{THIN}")

# 模拟「邮件发送成功」后更新状态
# 注意：在实际流程中，只有邮件成功才调 mark_sent
state.mark_sent(review_date)

state2 = ReviewState(state_file=str(PROJECT_ROOT / "tests/fixtures/.review_state_test.json"))
is_sent = state2.is_date_sent(review_date)

report_step("状态标记", is_sent,
            f"日期 {review_date_str} 已标记为已发送: {is_sent}, "
            f"last_review_date={state2.get_last_review_date()}")

# 清理测试状态文件
state_file = PROJECT_ROOT / "tests/fixtures/.review_state_test.json"
state_file.unlink(missing_ok=True)

# =====================================================================
#  汇总
# =====================================================================
print(f"\n{BORDER}")
print(f"  测试结果汇总")
print(f"{BORDER}")
print()

total = len(results)
passed = sum(1 for r in results.values() if r["ok"] is True)
failed = sum(1 for r in results.values() if r["ok"] is False)
skipped = sum(1 for r in results.values() if r["ok"] is None)
partial = sum(1 for r in results.values() if r["ok"] is False)

print(f"  {'步骤':<30} {'结果':<10}  说明")
print(f"  {'-'*28}  {'-'*8}   {'-'*30}")
for name, r in results.items():
    status = "通过" if r["ok"] is True else "失败" if r["ok"] is False else "跳过"
    detail_first = r["detail"].split("\n")[0] if r["detail"] else ""
    print(f"  {name:<30} {status:<10} {detail_first[:60]}")
print()
print(f"  通过: {passed} / {total}, 失败: {failed}, 跳过: {skipped}")
print()

# 最终判定
if failed == 0:
    print(f"  {PASS} 所有核心流程步骤验证通过！")
else:
    print(f"  {FAIL} 有 {failed} 个步骤验证失败，请检查配置和环境。")

print(f"\n{BORDER}\n")
sys.exit(0 if failed == 0 else 1)
