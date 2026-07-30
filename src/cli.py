"""
命令行入口模块
- 子命令: run / serve / status
- run: 执行一次完整评审流程
- serve: 启动长期运行服务（poll 或 webhook）
- status: 查看状态
"""
import argparse
import logging
import sys
import time
import traceback
from pathlib import Path

from .config import load_config
from .logging_setup import setup_logging
from .git_client import GitClient
from .business_calendar import BusinessCalendar
from .scanner import Scanner
from .state import ReviewState
from .static_checks import StaticChecker
from .opencode_review import OpenCodeReviewer
from .report import Report
from .archive import ReportArchiver
from .notifier import EmailNotifier
from .scheduler import Scheduler

logger = logging.getLogger("cli")


def run_review(config: dict, config_path: str = "config.yaml") -> bool:
    """执行一次完整评审流程

    Returns:
        是否全部成功（包括邮件发送）
    """
    project_root = str(Path(config_path).parent.resolve())
    start_time = time.perf_counter()
    pid = __import__("os").getpid()

    logger.info("=" * 60)
    logger.info(f"[触发] 模式: {config.get('trigger', {}).get('mode', 'manual')}, "
                 f"PID: {pid}, 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 60)

    # ---- 1. git pull（拉取远端并合并到本地，更新工作区代码） ----
    git = GitClient(config["git"]["repo_path"])
    if config["git"].get("auto_fetch", True):
        remote = config["git"].get("remote", "origin")
        branch = config["git"].get("branch", "main")
        try:
            git.pull(remote, branch)
        except Exception as e:
            logger.error(f"[git pull] 失败: {e}")
            return False
    else:
        logger.info("[git pull] auto_fetch=false，跳过")

    # ---- 2. 计算上一个工作日 ----
    calendar = BusinessCalendar(config.get("holidays", []))
    review_date = calendar.previous_business_day()
    review_date_str = review_date.isoformat()
    logger.info(f"[工作日] 目标日期: {review_date_str}")

    # # ---- 3. 状态检查（防同日重跑） ----
    # state = ReviewState()
    # if state.is_date_sent(review_date):
    #     logger.info(f"[状态] {review_date_str} 已发送过报告，跳过本次运行")
    #     return True

    # ---- 4. 扫描提交 ----
    scanner = Scanner(git, calendar, config)
    commits = scanner.scan(target_date=review_date)

    # ---- 5. 评审 ----
    static_checker = StaticChecker(config)
    opencode_reviewer = OpenCodeReviewer(config, project_root)
    llm_available = opencode_reviewer.is_available()

    if not llm_available:
        logger.warning("[opencode] opencode 不可用，将仅执行静态检查")

    report = Report(review_date_str)

    if not commits:
        logger.info("[评审] 无匹配提交，生成空摘要")
        report.set_no_commits()
    else:
        logger.info(f"[评审] 开始逐提交评审，共 {len(commits)} 条")
        for i, commit in enumerate(commits):
            sha_short = commit["sha"][:8]
            logger.info(f"[{i + 1}/{len(commits)}] [{sha_short}] "
                         f"{commit['author_name']} - {commit['message'][:60]}")

            # 获取 diff
            max_diff = config.get("review", {}).get("max_diff_lines", 3000)
            diff_text, is_truncated, total_lines = git.get_diff(commit["sha"], max_lines=max_diff)
            logger.info(f"[{i + 1}/{len(commits)}] [{sha_short}] "
                         f"diff: {total_lines} 行, "
                         f"文件: {len(commit.get('files', []))}, "
                         f"截断: {is_truncated}")
            if is_truncated:
                commit["_diff_truncated"] = True

            # 静态检查
            t_static = time.perf_counter()
            static_results = static_checker.check_all(commit, diff_text)
            static_elapsed = time.perf_counter() - t_static
            logger.info(f"[{i + 1}/{len(commits)}] [{sha_short}] "
                         f"静态检查: {sum(1 for r in static_results if r.passed)}/{len(static_results)} 通过, "
                         f"耗时 {static_elapsed:.1f}s")

            # AI 评审（含源码上下文）
            if llm_available:
                # 拉取变更文件的最新内容作为上下文
                changed_files = commit.get("files", [])
                source_context = git.get_file_contents(
                    commit["sha"], changed_files,
                    max_lines_per_file=300, max_files=10,
                ) if changed_files else {}

                t_ai = time.perf_counter()
                ai_result = opencode_reviewer.review_commit(commit, diff_text, source_context)
                ai_elapsed = time.perf_counter() - t_ai
                findings_count = len(ai_result.get("findings", []))
                logger.info(f"[{i + 1}/{len(commits)}] [{sha_short}] "
                             f"AI评审: {'成功' if ai_result['success'] else '降级'}, "
                             f"{findings_count} 条发现, "
                             f"输出 {len(ai_result.get('summary', ''))} 字符, "
                             f"耗时 {ai_elapsed:.1f}s")
            else:
                ai_result = {
                    "success": False,
                    "findings": [],
                    "summary": "opencode 不可用，跳过 AI 评审",
                    "error": "opencode 不可用",
                    "elapsed_ms": 0,
                }

            report.add_commit_result(commit, static_results, ai_result)

    # ---- 6. 报告聚合 ----
    report.finalize()
    logger.info(f"[报告] 总体评级: {report.overall_rating}")

    # ---- 7. 归档 ----
    archiver = ReportArchiver(config)
    json_path, md_path = archiver.archive(report, review_date_str)

    # ---- 8. 邮件发送 ----
    try:
        notifier = EmailNotifier(config)
    except ValueError as e:
        logger.error(f"[邮件] 配置错误: {e}")
        return False

    sent = notifier.send(report, review_date_str)

    # ---- 9. 更新状态（仅邮寄成功后才更新，保证幂等） ----
    if sent:
        state.mark_sent(review_date)
        logger.info(f"[状态] 已标记 {review_date_str} 发送成功")
    else:
        logger.error(f"[状态] 邮件发送失败，不更新状态 → 下次重跑补发")

    # ---- 结束 ----
    total_elapsed = time.perf_counter() - start_time
    exit_code = 0 if sent else 1
    logger.info("=" * 60)
    logger.info(f"[结束] 总耗时 {total_elapsed:.1f}s, "
                 f"提交数 {report.total_commits}, "
                 f"邮件 {'成功' if sent else '失败'}, "
                 f"退出码 {exit_code}")
    logger.info("=" * 60)

    return sent


def _cmd_run(args) -> int:
    """CLI run 子命令"""
    config_path = args.config
    config = load_config(config_path)

    # 日志级别
    log_level = logging.DEBUG if args.debug else logging.INFO
    setup_logging(level=log_level, log_file=args.log_file)

    success = run_review(config, config_path)
    return 0 if success else 1


def _cmd_serve(args) -> int:
    """CLI serve 子命令（poll 或 webhook 常驻）"""
    config_path = args.config
    config = load_config(config_path)
    setup_logging(level=logging.INFO, log_file=args.log_file)

    def _run():
        try:
            return run_review(config, config_path)
        except Exception:
            logger.error(f"评审异常:\n{traceback.format_exc()}")
            return False

    scheduler = Scheduler(config, _run)
    scheduler.start()
    return 0


def _cmd_status(args) -> int:
    """CLI status 子命令"""
    state = ReviewState()
    last_date = state.get_last_review_date()
    if last_date:
        print(f"上次评审日期: {last_date}")
        print(f"已发送日期数: {len(state._data.get('sent_dates', []))}")
        print(f"上次发送时间: {state._data.get('last_sent_at', '未知')}")
    else:
        print("尚未执行过评审")
    return 0


def main() -> int:
    """主入口"""
    parser = argparse.ArgumentParser(
        description="Git Commit Quality Review - 代码提交质量评审工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python -m src.cli run                    # 手动执行一次评审
  python -m src.cli run -c my_config.yaml  # 使用自定义配置
  python -m src.cli serve                  # 按配置启动 poll/webhook 服务
  python -m src.cli status                 # 查看状态
        """,
    )

    parser.add_argument("-c", "--config", default="config.yaml", help="配置文件路径 (默认: config.yaml)")
    parser.add_argument("-l", "--log-file", default=None, help="日志文件路径 (默认: 仅控制台)")
    parser.add_argument("--debug", action="store_true", help="开启 DEBUG 日志级别")

    sub = parser.add_subparsers(dest="command", help="子命令")

    # 子命令同样接受全局参数，以支持 `run -c config.yaml --debug` 写法
    # （argparse 会把子命令之后的选项交给子解析器解析，故需在此声明）
    for _sp in (
        sub.add_parser("run", help="手动执行一次评审流程"),
        sub.add_parser("serve", help="启动常驻服务 (poll 或 webhook，取决于配置)"),
        sub.add_parser("status", help="查看评审状态"),
    ):
        _sp.add_argument("-c", "--config", default="config.yaml", help="配置文件路径 (默认: config.yaml)")
        _sp.add_argument("-l", "--log-file", default=None, help="日志文件路径 (默认: 仅控制台)")
        _sp.add_argument("--debug", action="store_true", help="开启 DEBUG 日志级别")

    args = parser.parse_args()

    if args.command == "run" or (args.command is None and "run" not in sys.argv):
        # 默认行为 = run
        args.command = "run"
        return _cmd_run(args)
    elif args.command == "serve":
        return _cmd_serve(args)
    elif args.command == "status":
        return _cmd_status(args)
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
