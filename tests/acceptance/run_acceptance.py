#!/usr/bin/env python3
"""daily_review 端到端验收 harness（标准化验收执行器）。

自动搭建隔离环境，依次验证以下场景，每个场景给出 PASS/FAIL 判定：
  A  端到端主流程（AI 评审成功路径）
  C  幂等防重复（同工作日重跑跳过，不重复发信）
  B  AI 评审降级（opencode 失败后降级为仅静态结果，仍可发信）
  D  空提交（白名单作者当日无提交，生成空摘要并仍发信）
  E  配置校验（缺必填项时启动即失败，退出码非 0）
  F  环境变量注入（${ENV:VAR} 正确解析）
  G  多白名单人员匹配（两个白名单作者均被捕获，非白名单被过滤）

用法:
  python tests/acceptance/run_acceptance.py [--work-dir DIR] [--keep]
退出码: 0 = 全部通过, 1 = 存在失败
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent.parent  # tests/acceptance -> tests -> 项目根
sys.path.insert(0, str(PROJECT_ROOT))

from src.business_calendar import BusinessCalendar  # noqa: E402


def banner(msg: str) -> None:
    print("\n" + "=" * 72)
    print(msg)
    print("=" * 72)


def count_emails(capture_dir: Path) -> int:
    return len(list(capture_dir.glob("*.eml")))


def wait_for_port(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_cli(scenario_dir: Path, env_extra: dict, timeout: int = 180) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env["PATH"] = env.get("PATH", "") + ":/usr/bin:/bin"
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "src.cli", "run", "-c", "config.yaml", "--debug"],
        cwd=str(scenario_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def make_repo(repo_dir: Path, target_date: str, with_alice: bool,
              with_carol: bool = False) -> None:
    """构造临时 git 仓库。target_date 当天（上一个工作日）有提交，便于 scanner 命中。"""
    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo_dir)], check=True)

    dt = f"{target_date}T10:00:00"

    def commit(message: str, files: dict[str, str], email: str, name: str) -> None:
        for rel, content in files.items():
            p = repo_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", email], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", name], check=True)
        env = dict(os.environ)
        env["GIT_AUTHOR_DATE"] = dt
        env["GIT_COMMITTER_DATE"] = dt
        subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", message],
                       env=env, check=True)

    if with_alice:
        # 规范提交：含测试 -> 静态检查应通过 require_test
        commit("feat: add calc module with tests",
               {"src/calc.py": "def add(a, b):\n    return a + b\n",
                "tests/test_calc.py": "from src.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"},
               "alice@test.com", "Alice")
        # 问题提交：提交信息不规范 + 含硬编码密钥 + 无测试 -> 触发多条静态失败
        commit("update stuff",
               {"src/secret.py": 'API_KEY = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"\n'
                                  'password = "hunter2"\n'},
               "alice@test.com", "Alice")
    if with_carol:
        # 第二位白名单人员提交，用于验证多 --author 标志 OR 语义
        commit("fix: correct typo in docs",
               {"src/utils.py": "# fixed typo\nx = 1\n"},
               "carol@test.com", "Carol")
    # 非白名单作者提交（用于验证作者过滤，永远不应进入评审）
    commit("chore: bob external change",
           {"src/other.py": "x = 1\n"},
           "bob@outside.com", "Bob")


def build_config(*, repo_abs: str, archive_rel: str, fake_abs: str, port: int,
                 mode: str = "ok", env_inject: bool = False,
                 bad_email: bool = False) -> str:
    if env_inject:
        # 仅注入字符串字段 smtp_host；数值字段 smtp_port 保持字面值，
        # 避免环境变量注入产生的字符串触发 int 校验（属系统真实行为）。
        smtp_host = "${ENV:ACCEPT_SMTP_HOST:127.0.0.1}"
        smtp_port = str(port)
    else:
        smtp_host = "127.0.0.1"
        smtp_port = str(port)
    if bad_email:
        smtp_host = ""  # 触发 email.smtp_host 必填校验失败
    retries = 0 if mode == "fail" else 1
    return f"""git:
  repo_path: {repo_abs}
  auto_fetch: false
  remote: origin
  branch: HEAD
review:
  authors:
    - alice@test.com
  exclude_merges: true
  max_commits_per_run: 50
  max_diff_lines: 3000
static_checks:
  enabled_rules:
    - commit_message_format
    - commit_size
    - require_test
    - secret_scan
  commit_message_regex: '^(feat|fix|docs|style|refactor|perf|test|chore|ci|build|revert)(\\(.+\\))?!?: .{{1,100}}$'
  max_files_per_commit: 30
  max_diff_lines_per_commit: 1000
  src_patterns:
    - src/**
  test_patterns:
    - '**/test_*.py'
  secret_patterns:
    - 'password\\s*=\\s*\\S+'
    - 'ghp_[A-Za-z0-9]{{20,}}'
opencode:
  command: {fake_abs}
  subcommand: run
  input_flag: '--file'
  timeout: 60
  retries: {retries}
  model: ''
  agent: ''
email:
  smtp_host: {smtp_host}
  smtp_port: {smtp_port}
  from_addr: bot@test.com
  to_addrs:
    - reviewer@test.com
  subject_prefix: '[Code Review]'
archive:
  enabled: true
  dir: {archive_rel}
trigger:
  mode: manual
holidays: []
"""


def write_config(scenario_dir: Path, text: str) -> None:
    (scenario_dir / "config.yaml").write_text(text, encoding="utf-8")


def build_config_multi(*, repo_abs: str, archive_rel: str, fake_abs: str, port: int,
                       mode: str = "ok") -> str:
    """config 变体：两个白名单作者 alice@test.com + carol@test.com，用于多作者场景。"""
    retries = 0 if mode == "fail" else 1
    return f"""git:
  repo_path: {repo_abs}
  auto_fetch: false
  remote: origin
  branch: HEAD
review:
  authors:
    - alice@test.com
    - carol@test.com
  exclude_merges: true
  max_commits_per_run: 50
  max_diff_lines: 3000
static_checks:
  enabled_rules:
    - commit_message_format
    - commit_size
    - require_test
    - secret_scan
  commit_message_regex: '^(feat|fix|docs|style|refactor|perf|test|chore|ci|build|revert)(\\(.+\\))?!?: .{{1,100}}$'
  max_files_per_commit: 30
  max_diff_lines_per_commit: 1000
  src_patterns:
    - src/**
  test_patterns:
    - '**/test_*.py'
  secret_patterns:
    - 'password\\s*=\\s*\\S+'
    - 'ghp_[A-Za-z0-9]{{20,}}'
opencode:
  command: {fake_abs}
  subcommand: run
  input_flag: '--file'
  timeout: 60
  retries: {retries}
  model: ''
  agent: ''
email:
  smtp_host: 127.0.0.1
  smtp_port: {port}
  from_addr: bot@test.com
  to_addrs:
    - reviewer@test.com
  subject_prefix: '[Code Review]'
archive:
  enabled: true
  dir: {archive_rel}
trigger:
  mode: manual
holidays: []
"""


def link_skills_specs(scenario_dir: Path) -> None:
    for name in ("skills", "specs"):
        link = scenario_dir / name
        target = PROJECT_ROOT / name
        if not link.exists() and target.exists():
            link.symlink_to(target)


def latest_archive_json(archive_dir: Path):
    files = list(archive_dir.glob("review_*.json"))
    if not files:
        return None
    return json.loads(files[-1].read_text(encoding="utf-8"))


def record_log(scenario_dir: Path, proc: subprocess.CompletedProcess, name: str = "run.log") -> None:
    (scenario_dir / name).write_text(
        f"=== exit={proc.returncode} ===\n--- STDOUT ---\n{proc.stdout}\n--- STDERR ---\n{proc.stderr}\n",
        encoding="utf-8",
    )


def judge(label: str, passed: bool, reasons: list[str]) -> dict:
    status = "PASS" if passed else "FAIL"
    print(f"  [{status}] {label}")
    for r in reasons:
        print(f"          - {r}")
    return {"label": label, "passed": passed, "reasons": reasons}


def main() -> int:
    parser = argparse.ArgumentParser(description="daily_review 端到端验收")
    parser.add_argument("--work-dir", default=str(PROJECT_ROOT / ".acceptance_work"))
    parser.add_argument("--keep", action="store_true", help="保留工作目录（默认运行后清理）")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    capture_dir = work_dir / "smtp_capture"

    fake_abs = str((HERE / "fake_opencode.sh").resolve())
    os.chmod(fake_abs, 0o755)

    target_date = BusinessCalendar().previous_business_day().isoformat()
    print(f"验收目标工作日（上一个工作日）: {target_date}")
    print(f"工作目录: {work_dir}")

    # ---- 启动 SMTP 捕获 ----
    port = find_free_port()
    sink = subprocess.Popen(
        [sys.executable, str(HERE / "smtp_sink.py"), str(capture_dir), str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if not wait_for_port("127.0.0.1", port):
        print("ERROR: SMTP 捕获服务未启动", file=sys.stderr)
        sink.kill()
        return 2
    print(f"SMTP 捕获已启动: 127.0.0.1:{port}")

    results: list[dict] = []

    try:
        # ================= 场景 A：端到端主流程 =================
        banner("场景 A：端到端主流程（AI 成功路径）")
        a_dir = work_dir / "A_main"
        a_dir.mkdir(parents=True, exist_ok=True)
        make_repo(a_dir / "repo", target_date, with_alice=True)
        link_skills_specs(a_dir)
        write_config(a_dir, build_config(
            repo_abs=str((a_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port, mode="ok"))
        mails_before = count_emails(capture_dir)
        proc = run_cli(a_dir, {"FAKE_OPENCODE_MODE": "ok"})
        record_log(a_dir, proc)
        mails_after = count_emails(capture_dir)
        reasons: list[str] = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（应=0）")
        if (mails_after - mails_before) != 1:
            passed = False
            reasons.append(f"邮件增量={mails_after - mails_before}（应=1）")
        data = latest_archive_json(a_dir / "archive")
        if data is None:
            passed = False
            reasons.append("归档 JSON 缺失")
        else:
            if data.get("total_commits", 0) < 1:
                passed = False
                reasons.append(f"total_commits={data.get('total_commits')}（应>=1）")
            commits = data.get("commits", [])
            if not any(c.get("ai_success") for c in commits):
                passed = False
                reasons.append("无 AI 评审成功记录")
            total_ai = sum(len(c.get("ai_findings", [])) for c in commits)
            if total_ai == 0:
                passed = False
                reasons.append("AI 未产出任何 findings")
            secret_failed = any(
                any(r.get("rule") == "secret_scan" and not r.get("passed")
                    for r in c.get("static_results", []))
                for c in commits)
            if not secret_failed:
                passed = False
                reasons.append("静态检查未检出硬编码密钥(secret_scan)")
        state_file = a_dir / ".review_state.json"
        if not state_file.exists():
            passed = False
            reasons.append("状态文件缺失")
        else:
            st = json.loads(state_file.read_text(encoding="utf-8"))
            if target_date not in st.get("sent_dates", []):
                passed = False
                reasons.append(f"状态未标记 {target_date} 已发送")
        results.append(judge("A 端到端主流程", passed, reasons))

        # ================= 场景 C：幂等防重复（复用 A 的目录/状态） =================
        banner("场景 C：幂等防重复（同工作日重跑跳过，不重复发信）")
        mails_before = count_emails(capture_dir)
        proc = run_cli(a_dir, {"FAKE_OPENCODE_MODE": "ok"})
        record_log(a_dir, proc, "run_c.log")  # 独立日志，避免覆盖 A 的 run.log
        mails_after = count_emails(capture_dir)
        reasons = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（应=0）")
        if (mails_after - mails_before) != 0:
            passed = False
            reasons.append(f"幂等失效：邮件增量={mails_after - mails_before}（应=0，不应重复发信）")
        logtext = proc.stdout + proc.stderr
        if "已发送过报告，跳过" not in logtext:
            reasons.append("提示：未检测到 '已发送过报告，跳过' 日志（仅提示，非失败）")
        results.append(judge("C 幂等防重复", passed, reasons))

        # ================= 场景 B：AI 降级 =================
        banner("场景 B：AI 评审降级（opencode 失败后降级，仍可发信）")
        b_dir = work_dir / "B_degrade"
        b_dir.mkdir(parents=True, exist_ok=True)
        make_repo(b_dir / "repo", target_date, with_alice=True)
        link_skills_specs(b_dir)
        write_config(b_dir, build_config(
            repo_abs=str((b_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port, mode="fail"))
        mails_before = count_emails(capture_dir)
        proc = run_cli(b_dir, {"FAKE_OPENCODE_MODE": "fail"})
        record_log(b_dir, proc)
        mails_after = count_emails(capture_dir)
        reasons = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（降级不应导致失败，应=0）")
        if (mails_after - mails_before) != 1:
            passed = False
            reasons.append(f"邮件增量={mails_after - mails_before}（应=1）")
        data = latest_archive_json(b_dir / "archive")
        if data is None:
            passed = False
            reasons.append("归档 JSON 缺失")
        elif not any((not c.get("ai_success")) for c in data.get("commits", [])):
            passed = False
            reasons.append("降级未生效：全部提交 ai_success 仍为 True")
        results.append(judge("B AI 降级", passed, reasons))

        # ================= 场景 D：空提交 =================
        banner("场景 D：空提交（白名单作者当日无提交）")
        d_dir = work_dir / "D_empty"
        d_dir.mkdir(parents=True, exist_ok=True)
        make_repo(d_dir / "repo", target_date, with_alice=False)  # 仅 bob 提交
        link_skills_specs(d_dir)
        write_config(d_dir, build_config(
            repo_abs=str((d_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port, mode="ok"))
        mails_before = count_emails(capture_dir)
        proc = run_cli(d_dir, {"FAKE_OPENCODE_MODE": "ok"})
        record_log(d_dir, proc)
        mails_after = count_emails(capture_dir)
        reasons = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（应=0）")
        if (mails_after - mails_before) != 1:
            passed = False
            reasons.append(f"邮件增量={mails_after - mails_before}（应=1）")
        data = latest_archive_json(d_dir / "archive")
        if data is None:
            passed = False
            reasons.append("归档 JSON 缺失")
        elif data.get("total_commits", -1) != 0:
            passed = False
            reasons.append(f"total_commits={data.get('total_commits')}（空场景应=0）")
        results.append(judge("D 空提交", passed, reasons))

        # ================= 场景 E：配置校验失败 =================
        banner("场景 E：配置校验（缺必填项应启动即失败）")
        e_dir = work_dir / "E_config"
        e_dir.mkdir(parents=True, exist_ok=True)
        make_repo(e_dir / "repo", target_date, with_alice=True)
        link_skills_specs(e_dir)
        write_config(e_dir, build_config(
            repo_abs=str((e_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port,
            mode="ok", bad_email=True))
        proc = run_cli(e_dir, {})
        record_log(e_dir, proc)
        reasons = []
        passed = True
        if proc.returncode == 0:
            passed = False
            reasons.append("配置校验应失败却通过（退出码=0）")
        if "配置校验失败" not in (proc.stdout + proc.stderr):
            reasons.append("提示：未见 '配置校验失败' 文案（仅提示）")
        results.append(judge("E 配置校验", passed, reasons))

        # ================= 场景 F：环境变量注入 =================
        banner("场景 F：环境变量注入（${ENV:VAR} 解析）")
        f_dir = work_dir / "F_env"
        f_dir.mkdir(parents=True, exist_ok=True)
        make_repo(f_dir / "repo", target_date, with_alice=True)
        link_skills_specs(f_dir)
        write_config(f_dir, build_config(
            repo_abs=str((f_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port,
            mode="ok", env_inject=True))
        mails_before = count_emails(capture_dir)
        proc = run_cli(f_dir, {
            "FAKE_OPENCODE_MODE": "ok",
            "ACCEPT_SMTP_HOST": "127.0.0.1",
            "ACCEPT_SMTP_PORT": str(port),
        })
        record_log(f_dir, proc)
        mails_after = count_emails(capture_dir)
        reasons = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（应=0）")
        if (mails_after - mails_before) != 1:
            passed = False
            reasons.append(f"邮件增量={mails_after - mails_before}（应=1）")
        results.append(judge("F 环境变量注入", passed, reasons))

        # ================= 场景 G：多白名单人员匹配 =================
        banner("场景 G：多白名单人员匹配（多 --author 代替 BRE \\| 交替）")
        g_dir = work_dir / "G_multi_author"
        g_dir.mkdir(parents=True, exist_ok=True)
        make_repo(g_dir / "repo", target_date, with_alice=True, with_carol=True)
        link_skills_specs(g_dir)
        write_config(g_dir, build_config_multi(
            repo_abs=str((g_dir / "repo").resolve()),
            archive_rel="./archive", fake_abs=fake_abs, port=port, mode="ok"))
        mails_before = count_emails(capture_dir)
        proc = run_cli(g_dir, {"FAKE_OPENCODE_MODE": "ok"})
        record_log(g_dir, proc)
        mails_after = count_emails(capture_dir)
        reasons = []
        passed = True
        if proc.returncode != 0:
            passed = False
            reasons.append(f"退出码={proc.returncode}（应=0）")
        if (mails_after - mails_before) != 1:
            passed = False
            reasons.append(f"邮件增量={mails_after - mails_before}（应=1）")
        data = latest_archive_json(g_dir / "archive")
        if data is None:
            passed = False
            reasons.append("归档 JSON 缺失")
        else:
            # 应捕获 alice（2 提交）+ carol（1 提交）= 3 条
            if data.get("total_commits", 0) < 3:
                passed = False
                reasons.append(f"total_commits={data.get('total_commits')}（应>=3，alice*2 + carol*1）")
            commit_authors = {c["author_email"] for c in data.get("commits", [])}
            if "alice@test.com" not in commit_authors:
                passed = False
                reasons.append("漏掉白名单作者 alice@test.com")
            if "carol@test.com" not in commit_authors:
                passed = False
                reasons.append("漏掉白名单作者 carol@test.com")
            if "bob@outside.com" in commit_authors:
                passed = False
                reasons.append("误将非白名单作者 bob@outside.com 纳入评审")
        results.append(judge("G 多白名单人员匹配", passed, reasons))

    finally:
        sink.kill()
        try:
            sink.wait(timeout=5)
        except Exception:
            pass

    # ---- 汇总 ----
    banner("验收结果汇总")
    all_pass = True
    for r in results:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  [{mark}] {r['label']}")
        if not r["passed"]:
            all_pass = False
            for reason in r["reasons"]:
                if not reason.startswith("提示"):
                    print(f"          ✗ {reason}")
    print()
    if all_pass:
        print("✅ 全部场景通过：端到端功能符合预期。")
    else:
        print("❌ 存在失败场景，请查看各场景目录下的 run.log 排查。")

    if not args.keep:
        shutil.rmtree(work_dir, ignore_errors=True)
        print(f"（工作目录 {work_dir} 已清理；加 --keep 可保留）")
    else:
        print(f"工作目录保留于: {work_dir}")

    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
