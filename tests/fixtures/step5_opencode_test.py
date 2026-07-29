#!/usr/bin/env python3
"""
=============================================================================
步骤 5 专项测试 — OpenCode AI 评审端到端验证
=============================================================================

用法:
    cd /home/ygl/ai_project/daily_review
    source .venv/bin/activate
    python tests/fixtures/step5_opencode_test.py
=============================================================================
"""

import json
import logging
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.logging_setup import setup_logging
from src.git_client import GitClient
from src.business_calendar import BusinessCalendar
from src.state import ReviewState
from src.scanner import Scanner
from src.static_checks import StaticChecker
from src.opencode_review import OpenCodeReviewer
from src.report import Report
from src.archive import ReportArchiver

setup_logging(level=logging.INFO)
logger = logging.getLogger("step5_test")

BORDER = "=" * 70
THIN = "-" * 70
PASS = "\033[92m✓ 通过\033[0m"
FAIL = "\033[91m✗ 失败\033[0m"
SKIP = "\033[93m△ 跳过\033[0m"
INFO = "\033[94mℹ\033[0m"

# ── 加载配置 ──────────────────────────────────────────────────
CONFIG_PATH = str(PROJECT_ROOT / "tests/fixtures/test_config.yaml")
REPO_PATH = "/tmp/daily_review_test_repo"
MOCK_OPENCODE = str(PROJECT_ROOT / "tests/fixtures/mock_opencode.py")

config = load_config(CONFIG_PATH)
config["git"]["repo_path"] = REPO_PATH
config["git"]["auto_fetch"] = False
config["opencode"]["command"] = MOCK_OPENCODE
config["opencode"]["retries"] = 0  # 不重试加快速度

print(f"\n{BORDER}")
print(f"  步骤 5 专项测试 — OpenCode 调用 Skill 完成 AI 评审")
print(f"  时间: {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
print(f"  Mock OpenCode: {MOCK_OPENCODE}")
print(f"  仓库: {REPO_PATH}")
print(f"{BORDER}\n")

# ── 初始化组件 ────────────────────────────────────────────────
git_client = GitClient(REPO_PATH)
calendar = BusinessCalendar(config.get("holidays", []))
review_date = calendar.previous_business_day()
review_date_str = review_date.isoformat()

print(f"{INFO} 评审日期: {review_date_str} ({review_date.strftime('%A')})")

# ── 检查状态（跳过已发送） ────────────────────────────────────
state = ReviewState(state_file=str(PROJECT_ROOT / "tests/fixtures/.review_state_test.json"))
if state.is_date_sent(review_date):
    print(f"  {SKIP} {review_date_str} 已发送过，跳过")
    sys.exit(0)

# ── 扫描提交 ──────────────────────────────────────────────────
scanner = Scanner(git_client, calendar, config)
commits = scanner.scan(target_date=review_date)
print(f"\n{INFO} 扫描到 {len(commits)} 条候选人提交\n")

if not commits:
    print(f"  {FAIL} 无匹配提交")
    sys.exit(1)

# ── 检查 opencode 可用性 ──────────────────────────────────────
opencode_reviewer = OpenCodeReviewer(config, str(PROJECT_ROOT))
llm_available = opencode_reviewer.is_available()
print(f"{INFO} OpenCode 可用: {llm_available}")

if not llm_available:
    print(f"  {FAIL} OpenCode (mock) 不可用，无法测试 AI 评审")
    sys.exit(1)

# ── 初始化评审器 ──────────────────────────────────────────────
static_checker = StaticChecker(config)
review_report = Report(review_date_str)

# ── 逐提交评审 ────────────────────────────────────────────────
print(f"\n{THIN}")
print(f"  开始逐提交评审 ({len(commits)} 条): 静态检查 + AI 评审")
print(f"{THIN}\n")

all_results = []  # 记录每个提交的结果

for i, commit in enumerate(commits):
    sha_short = commit["sha"][:8]
    message = commit["message"]
    files = commit.get("files", [])

    print(f"  {'─' * 60}")
    print(f"  [{i+1}/{len(commits)}] [{sha_short}] {commit['author_name']}")
    print(f"      提交信息: {message}")
    print(f"      文件: {len(files)} 个")

    # ── 5a: 获取 diff ──
    t0 = time.perf_counter()
    max_diff = config.get("review", {}).get("max_diff_lines", 3000)
    diff_text, is_truncated, total_lines = git_client.get_diff(commit["sha"], max_lines=max_diff)
    print(f"      diff: {total_lines} 行, 截断={is_truncated}")

    # ── 5b: 静态检查 ──
    t1 = time.perf_counter()
    static_results = static_checker.check_all(commit, diff_text)
    s_pass = [r for r in static_results if r.passed]
    s_fail = [r for r in static_results if not r.passed]
    t_static = time.perf_counter() - t1

    print(f"      静态检查: {len(s_pass)}/{len(static_results)} 通过, 耗时 {t_static*1000:.0f}ms")
    for r in s_fail:
        print(f"        [静态-{r.severity.upper()}] {r.rule}: {r.detail[:100]}")

    # ── 5c: AI 评审（含源码上下文） ──
    changed_files = commit.get("files", [])
    source_context = git_client.get_file_contents(
        commit["sha"], changed_files,
        max_lines_per_file=300, max_files=10,
    ) if changed_files else {}

    t2 = time.perf_counter()
    ai_result = opencode_reviewer.review_commit(commit, diff_text, source_context)
    t_ai = time.perf_counter() - t2

    ai_findings = ai_result.get("findings", [])
    ai_success = ai_result.get("success", False)
    ai_summary = ai_result.get("summary", "")

    print(f"      AI 评审: {'✅ 成功' if ai_success else '❌ 失败'}, "
          f"{len(ai_findings)} 条发现, 耗时 {t_ai*1000:.0f}ms")
    for f in ai_findings:
        sev = f.get("severity", "?").upper()
        cat = f.get("category", "?")
        comment = f.get("comment", "")[:120]
        print(f"        [AI-{sev}] [{cat}] {comment}")
    if ai_summary:
        print(f"        AI 综述: {ai_summary[:150]}")

    # 记录结果
    all_results.append({
        "sha": sha_short,
        "message": message[:60],
        "diff_lines": total_lines,
        "static_pass": len(s_pass),
        "static_fail": len(s_fail),
        "static_deduction": ai_result.get("static_deduction", sum(r.to_dict().get("deduction", 0) for r in s_fail if hasattr(r, "to_dict"))),
        "ai_deduction": ai_result.get("ai_deduction", 0),
        "score": max(0, 100 - sum(r.to_dict().get("deduction", 0) for r in s_fail if hasattr(r, "to_dict")) - ai_result.get("ai_deduction", 0)),
        "static_detail": [(r.rule, r.severity, r.detail[:80]) for r in s_fail],
        "ai_success": ai_success,
        "ai_findings": len(ai_findings),
        "ai_detail": [(f["severity"], f["category"], f["comment"][:80]) for f in ai_findings],
        "ai_summary": ai_summary[:200],
        "time_static_ms": int(t_static * 1000),
        "time_ai_ms": int(t_ai * 1000),
    })

    review_report.add_commit_result(commit, static_results, ai_result)
    print()

# ── 汇总 ──────────────────────────────────────────────────────
print(f"\n{THIN}")
print(f"  评审结果汇总")
print(f"{THIN}\n")

print(f"{'SHA':<10} {'提交信息':<35} {'评分':>6} {'静态扣':>6} {'AI扣':>5} {'AI发现':>6} {'耗时':>8}")
print(f"{'-'*10} {'-'*35} {'-'*6} {'-'*6} {'-'*5} {'-'*6} {'-'*8}")

for r in all_results:
    score = r.get("score", "?")
    static_d = r.get("static_deduction", 0)
    ai_d = r.get("ai_deduction", 0)
    print(f"{r['sha']:<10} {r['message'][:35]:<35} {str(score):>6} "
          f"{-static_d:>6} {-ai_d:>5} {r['ai_findings']:>6} {r.get('time_ai_ms',0):>5}ms")

# ── 报告聚合 ──────────────────────────────────────────────────
review_report.finalize()
print(f"\n  {INFO} 总体评级: {review_report.overall_rating}")
print(f"  {INFO} 问题分布: H={review_report.issue_counts.get('high', 0)} "
      f"M={review_report.issue_counts.get('medium', 0)} "
      f"L={review_report.issue_counts.get('low', 0)}")
print(f"  {INFO} 静态问题: {review_report.total_static_issues}, "
      f"AI 发现: {review_report.total_ai_findings}")

# ── 输出报告 ──────────────────────────────────────────────────
print(f"\n{THIN}")
print(f"  AI 评审报告 (Markdown 预览)")
print(f"{THIN}\n")
md = review_report.to_markdown()
print(md[:2000])
if len(md) > 2000:
    print(f"\n  ... (共 {len(md)} 字符，完整报告见归档)")

# ── 归档 ──────────────────────────────────────────────────────
archive_dir = Path(PROJECT_ROOT) / "tests" / "fixtures" / "archive"
config["archive"]["dir"] = str(archive_dir)
archiver = ReportArchiver(config)
json_path, md_path = archiver.archive(review_report, review_date_str)

print(f"\n{THIN}")
print(f"  归档文件")
print(f"{THIN}")
print(f"  JSON: {json_path}")
print(f"  MD:   {md_path}")

# ── 验证: 确认 AI 评审确实产生了 findings ─────────────────────
ai_active_commits = [r for r in all_results if r["ai_success"]]
total_ai_findings = sum(r["ai_findings"] for r in all_results)

print(f"\n{THIN}")
print(f"  验证结论")
print(f"{THIN}\n")

checks = []

# 1. OpenCode 可用并成功调用
checks.append(("OpenCode 可用性", llm_available))
checks.append(("AI 评审成功调用", len(ai_active_commits) > 0))

# 2. 静态检查 + AI 评审均产生结果
checks.append(("静态检查发现问题", review_report.total_static_issues > 0))
checks.append(("AI 评审发现问题", total_ai_findings > 0))

# 3. 特定的期望结果
# commit 2: "random changes" 应被 AI 检测到风格/可读性问题
commit_2 = [r for r in all_results if "random" in r["message"].lower()]
if commit_2:
    checks.append((f"[5dbfa89] AI评审检测到格式问题", commit_2[0]["ai_findings"] > 0))

# commit 5: 密钥
commit_5 = [r for r in all_results if "config" in r["message"] and "api" in r["message"]]
if commit_5:
    ai_sev = [d[0] for d in commit_5[0]["ai_detail"]]
    checks.append((f"[ae8d81b] AI评审检测到高危安全", "high" in ai_sev))

# commit 1: 合规提交
commit_1 = [r for r in all_results if "JWT" in r["message"] or "token" in r["message"]]
if commit_1:
    # 合规提交 AI 不应有高危发现
    has_high = any(d[0] == "high" for d in commit_1[0]["ai_detail"])
    checks.append((f"[fea7931] 合规提交无高危AI发现", not has_high))

all_ok = True
for desc, ok in checks:
    status = PASS if ok else FAIL
    if not ok:
        all_ok = False
    print(f"  {status} {desc}")

print(f"\n  {'=' * 40}")
print(f"  总验证项: {len(checks)}, 通过: {sum(1 for _, o in checks if o)}, "
      f"失败: {sum(1 for _, o in checks if not o)}")

# 清理
state_file = PROJECT_ROOT / "tests/fixtures/.review_state_test.json"
state_file.unlink(missing_ok=True)

print(f"\n{BORDER}")
if all_ok:
    print(f"  {PASS} 步骤 5 (AI 评审) 端到端验证全部通过！")
else:
    print(f"  {FAIL} 存在未通过的验证项，请检查 mock opencode 和测试仓库。")
print(f"{BORDER}\n")

sys.exit(0 if all_ok else 1)
