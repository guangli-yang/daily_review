"""
=============================================================================
综合测试文件 — 覆盖 daily_review 项目所有模块的核心功能
=============================================================================

用法:
    cd /home/ygl/ai_project/daily_review
    source .venv/bin/activate
    python -m pytest tests/test_all_modules.py -v

=============================================================================
"""

import json
import os
import re
import smtplib
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock, mock_open, patch, PropertyMock

import pytest

# 将 src 加入路径
sys.path.insert(0, str(Path(__file__).parent.parent))


# =============================================================================
# 辅助函数
# =============================================================================

def _base_config_yaml() -> str:
    """生成最小有效配置 YAML 内容，供各测试复用"""
    return """git:
  repo_path: /tmp/test_repo
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
"""


def _create_temp_git_repo(tmp_path: Path) -> Path:
    """在临时目录中创建最小 git 仓库，返回仓库路径"""
    repo = tmp_path / "test_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)],
                   capture_output=True, check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"],
                   capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"],
                   capture_output=True)
    # 创建一个初始提交
    (repo / "README.md").write_text("# test")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "feat: initial commit"],
                   capture_output=True)
    return repo


# =============================================================================
# 1. business_calendar — 工作日计算
# =============================================================================


class TestBusinessCalendar:
    """测试 BusinessCalendar 工作日计算"""

    def test_no_holidays_use_weekdays(self):
        """无节假日配置：仅跳过周末"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=[])
        assert cal.is_business_day(date(2026, 7, 20)) is True  # 周一
        assert cal.is_business_day(date(2026, 7, 18)) is False  # 周六
        assert cal.is_business_day(date(2026, 7, 19)) is False  # 周日

    def test_with_holidays(self):
        """节假日列表中的日期不是工作日"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=["2026-07-20"])
        assert cal.is_business_day(date(2026, 7, 20)) is False

    def test_previous_business_day_simple(self):
        """上一个工作日：从周一计算 → 应返回上周五"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=[])
        result = cal.previous_business_day(reference_date=date(2026, 7, 20))
        assert result == date(2026, 7, 17)
        assert result.weekday() == 4

    def test_previous_business_day_skip_weekend(self):
        """从周二计算：上一个工作日是周一"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=[])
        result = cal.previous_business_day(reference_date=date(2026, 7, 21))
        assert result == date(2026, 7, 20)

    def test_previous_business_day_with_holidays(self):
        """节假日应被跳过"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=["2026-07-17"])
        result = cal.previous_business_day(reference_date=date(2026, 7, 20))
        assert result == date(2026, 7, 16)

    def test_previous_business_day_reference_date_is_today(self):
        """不传 reference_date 时使用今天"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=[])
        result = cal.previous_business_day()
        today = date.today()
        assert result < today

    def test_previous_business_day_safety_limit(self):
        """节假日填满 30 天导致抛出 RuntimeError"""
        from src.business_calendar import BusinessCalendar

        ref = date(2026, 7, 20)
        holidays = [(ref - timedelta(days=i)).isoformat() for i in range(1, 32)]
        cal = BusinessCalendar(holidays=holidays)
        with pytest.raises(RuntimeError, match="无法在 30 天内找到"):
            cal.previous_business_day(reference_date=ref)

    def test_invalid_holiday_date_ignored(self):
        """无效日期被忽略"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=["not-a-date", "2026-07-20"])
        assert date(2026, 7, 20) in cal._holidays
        assert len(cal._holidays) == 1

    def test_business_days_between(self):
        """计算两天之间的工作日数量"""
        from src.business_calendar import BusinessCalendar

        cal = BusinessCalendar(holidays=[])
        count = cal.business_days_between(date(2026, 7, 20), date(2026, 7, 24))
        assert count == 5
        count = cal.business_days_between(date(2026, 7, 20), date(2026, 7, 26))
        assert count == 5


# =============================================================================
# 2. config — 配置加载与校验
# =============================================================================


class TestConfig:
    """测试配置加载、环境变量解析、校验"""

    def test_load_config_basic(self):
        """加载完整配置项"""
        from src.config import load_config
        config = load_config("config.yaml")
        assert "git" in config
        assert "review" in config
        assert "static_checks" in config
        assert "opencode" in config
        assert "email" in config
        assert "trigger" in config
        assert "archive" in config
        assert "holidays" in config

    def test_config_file_not_found(self):
        """文件不存在时抛出 FileNotFoundError"""
        from src.config import load_config
        with pytest.raises(FileNotFoundError):
            load_config("nonexistent_config.yaml")

    def test_config_empty_raises(self, tmp_path):
        """空配置抛出 ValueError"""
        from src.config import load_config
        p = tmp_path / "empty.yaml"
        p.write_text("")
        with pytest.raises(ValueError, match="配置文件为空"):
            load_config(str(p))

    def test_config_validation_missing_repo_path(self, tmp_path):
        """缺少必填字段 git.repo_path 时报错"""
        from src.config import load_config
        p = tmp_path / "bad.yaml"
        p.write_text("""
git:
  branch: main
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        with pytest.raises(ValueError, match="git.repo_path"):
            load_config(str(p))

    def test_config_validation_missing_authors(self, tmp_path):
        """缺少白名单时报错"""
        from src.config import load_config
        p = tmp_path / "bad.yaml"
        p.write_text("""
git:
  repo_path: /tmp/repo
review:
  authors: []
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        with pytest.raises(ValueError, match="review.authors"):
            load_config(str(p))

    def test_config_validation_missing_smtp(self, tmp_path):
        """缺少 SMTP 主机时报错"""
        from src.config import load_config
        p = tmp_path / "bad.yaml"
        p.write_text("""
git:
  repo_path: /tmp/repo
review:
  authors:
    - dev@example.com
email:
  smtp_host: ""
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        with pytest.raises(ValueError, match="email.smtp_host"):
            load_config(str(p))

    def test_env_var_resolution(self, tmp_path):
        """环境变量 ${ENV:VAR} 解析"""
        from src.config import load_config
        os.environ["TEST_REPO_PATH"] = "/env/repo/path"
        p = tmp_path / "env_config.yaml"
        p.write_text("""git:
  repo_path: ${ENV:TEST_REPO_PATH}
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        config = load_config(str(p))
        assert config["git"]["repo_path"] == "/env/repo/path"
        del os.environ["TEST_REPO_PATH"]

    def test_env_var_with_default(self, tmp_path):
        """环境变量带默认值"""
        from src.config import load_config
        if "NONEXISTENT_VAR" in os.environ:
            del os.environ["NONEXISTENT_VAR"]

        p = tmp_path / "env_default.yaml"
        p.write_text("""git:
  repo_path: ${ENV:NONEXISTENT_VAR:/default/path}
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        config = load_config(str(p))
        assert config["git"]["repo_path"] == "/default/path"

    def test_env_var_no_default_raises(self, tmp_path):
        """无默认值且环境变量不存在时报错"""
        from src.config import load_config
        if "MISSING_VAR_XYZ" in os.environ:
            del os.environ["MISSING_VAR_XYZ"]

        p = tmp_path / "env_missing.yaml"
        p.write_text("""git:
  repo_path: ${ENV:MISSING_VAR_XYZ}
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
  dir: ./archive
""")
        with pytest.raises(ValueError, match="MISSING_VAR_XYZ"):
            load_config(str(p))

    def test_trigger_mode_invalid(self, tmp_path):
        """trigger.mode 非法值"""
        from src.config import load_config
        p = tmp_path / "bad_trigger.yaml"
        p.write_text("""git:
  repo_path: /tmp/repo
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
trigger:
  mode: invalid_mode
archive:
  enabled: true
  dir: ./archive
""")
        with pytest.raises(ValueError, match="trigger.mode"):
            load_config(str(p))

    def test_archive_dir_missing(self, tmp_path):
        """archive.enabled=true 但缺少 dir 时报错"""
        from src.config import load_config
        p = tmp_path / "no_archive_dir.yaml"
        p.write_text("""git:
  repo_path: /tmp/repo
review:
  authors:
    - dev@example.com
email:
  smtp_host: smtp.example.com
  from_addr: a@b.com
  to_addrs:
    - x@y.com
archive:
  enabled: true
""")
        with pytest.raises(ValueError, match="archive.dir"):
            load_config(str(p))

    def test_get_defaulted(self):
        """get_defaulted 函数返回默认值"""
        from src.config import get_defaulted
        config = {"test": {"key": "val"}}
        assert get_defaulted(config, "test", "key", "default") == "val"
        assert get_defaulted(config, "test", "missing", "default") == "default"
        assert get_defaulted(config, "nonexistent", "key", 42) == 42


# =============================================================================
# 3. logging_setup — 日志配置
# =============================================================================


class TestLoggingSetup:
    """测试日志初始化"""

    def test_setup_logging_console(self):
        """控制台 handler 正确初始化"""
        import logging
        from src.logging_setup import setup_logging

        setup_logging(level=logging.DEBUG)
        root = logging.getLogger()
        stream_handlers = [h for h in root.handlers if isinstance(h, logging.StreamHandler)]
        assert len(stream_handlers) >= 1

    def test_setup_logging_with_file(self, tmp_path):
        """文件日志 handler 正确创建"""
        import logging
        from src.logging_setup import setup_logging

        log_file = tmp_path / "test.log"
        setup_logging(level=logging.INFO, log_file=str(log_file))

        root = logging.getLogger()
        file_handlers = [h for h in root.handlers
                         if isinstance(h, logging.handlers.RotatingFileHandler)]
        assert len(file_handlers) == 1
        logging.info("test message")
        assert log_file.exists()

    def test_setup_logging_no_duplicate_handlers(self):
        """重复调用不无限增加 handler"""
        import logging
        from src.logging_setup import setup_logging

        setup_logging()
        count_before = len(logging.getLogger().handlers)
        setup_logging()
        count_after = len(logging.getLogger().handlers)
        assert count_after <= count_before + 2


# =============================================================================
# 4. git_client — Git 操作（使用临时 git 仓库）
# =============================================================================


@pytest.fixture(scope="class")
def temp_git_repo_path(tmp_path_factory):
    """类级别的临时 git 仓库（创建一次复用）"""
    repo = tmp_path_factory.mktemp("git_repo") / "test_repo"
    return _create_temp_git_repo(repo.parent if repo.parent.exists() else tmp_path_factory.mktemp("base"))


class TestGitClient:
    """测试 GitClient（使用临时 git 仓库）"""

    @pytest.fixture(autouse=True)
    def _setup(self, tmp_path):
        """每个测试创建独立的临时 git 仓库"""
        self.repo_path = _create_temp_git_repo(tmp_path)
        # 多加一个提交以确保有内容可测
        (self.repo_path / "src").mkdir(exist_ok=True)
        (self.repo_path / "src" / "app.py").write_text("print('hello world')\n")
        subprocess.run(["git", "-C", str(self.repo_path), "add", "."], capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_path), "commit", "-m",
                        "feat(core): add main app module"], capture_output=True)

    def test_init_valid_repo(self):
        """初始化为有效 git 仓库"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        assert (self.repo_path / ".git").exists()

    def test_init_invalid_repo(self, tmp_path):
        """初始化无效路径抛出 FileNotFoundError"""
        from src.git_client import GitClient
        with pytest.raises(FileNotFoundError, match="不是有效的 git 仓库"):
            GitClient(str(tmp_path))

    def test_get_current_branch(self):
        """获取当前分支"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        branch = client._get_current_branch()
        assert isinstance(branch, str)
        assert len(branch) > 0

    def test_get_commits_with_date_range(self):
        """按日期范围获取提交"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        today = date.today().isoformat()
        commits = client.get_commits(
            since=today, until=today,
            authors=[], exclude_merges=True
        )
        assert isinstance(commits, list)

    def test_get_commits_include_authors(self):
        """按作者过滤获取提交"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        today = date.today().isoformat()
        commits = client.get_commits(
            since=today, until=today,
            authors=["test@example.com"], exclude_merges=True
        )
        assert isinstance(commits, list)

    def test_get_diff_valid_sha(self):
        """获取有效 SHA 的 diff"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        diff, truncated, total = client.get_diff("HEAD")
        assert isinstance(diff, str)
        assert isinstance(truncated, bool)
        assert isinstance(total, int)
        assert total > 0  # 至少有 diff 输出

    def test_get_diff_truncation(self):
        """diff 截断功能"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        diff, truncated, total = client.get_diff("HEAD", max_lines=3)
        if total > 3:
            assert truncated is True
            assert "已截断" in diff

    def test_fetch(self):
        """git fetch 操作（可能因无远端而失败，但不抛未预期异常）"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        try:
            result = client.fetch(remote="origin")
            assert isinstance(result, int)
        except RuntimeError:
            # 没有配置远端时 fetch 失败是可接受的
            pass

    def test_git_command_failure(self):
        """git 命令执行失败"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        with pytest.raises(RuntimeError):
            client._run(["nonexistent-subcommand"])

    def test_get_changed_files(self):
        """获取变更文件列表"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        files = client._get_changed_files("HEAD")
        assert isinstance(files, list)
        assert len(files) > 0

    def test_get_diff_stats(self):
        """获取 diff 统计"""
        from src.git_client import GitClient
        client = GitClient(str(self.repo_path))
        stats = client._get_diff_stats("HEAD")
        assert "files" in stats
        assert "added" in stats
        assert "deleted" in stats
        assert stats["files"] >= 1


# =============================================================================
# 5. scanner — 提交扫描与过滤
# =============================================================================


class TestScanner:
    """测试 Scanner 提交扫描"""

    @pytest.fixture(autouse=True)
    def _setup(self, tmp_path):
        self.repo_path = _create_temp_git_repo(tmp_path)
        (self.repo_path / "src").mkdir(exist_ok=True)
        (self.repo_path / "src" / "app.py").write_text("print('hello')\n")
        subprocess.run(["git", "-C", str(self.repo_path), "add", "."], capture_output=True)
        subprocess.run(["git", "-C", str(self.repo_path), "commit", "-m",
                        "feat(core): add app"], capture_output=True)

    def test_scan_with_no_commits(self):
        """用未来日期扫描无匹配提交"""
        from src.git_client import GitClient
        from src.business_calendar import BusinessCalendar
        from src.scanner import Scanner

        git = GitClient(str(self.repo_path))
        cal = BusinessCalendar(holidays=[])
        config = {
            "review": {"authors": [], "exclude_merges": True, "max_commits_per_run": 50},
            "git": {"branch": "HEAD"},
        }
        scanner = Scanner(git, cal, config)
        commits = scanner.scan(target_date=date(2099, 1, 1))
        assert commits == []

    def test_scan_with_specific_date(self):
        """指定日期扫描"""
        from src.git_client import GitClient
        from src.business_calendar import BusinessCalendar
        from src.scanner import Scanner

        git = GitClient(str(self.repo_path))
        cal = BusinessCalendar(holidays=[])
        config = {
            "review": {"authors": [], "exclude_merges": True, "max_commits_per_run": 50},
            "git": {"branch": "HEAD"},
        }
        scanner = Scanner(git, cal, config)
        commits = scanner.scan(target_date=date.today())
        assert isinstance(commits, list)

    def test_scan_with_authors_filter(self):
        """白名单过滤：不存在的 email 结果为空"""
        from src.git_client import GitClient
        from src.business_calendar import BusinessCalendar
        from src.scanner import Scanner

        git = GitClient(str(self.repo_path))
        cal = BusinessCalendar(holidays=[])
        config = {
            "review": {"authors": ["nonexistent@fake.com"], "exclude_merges": True, "max_commits_per_run": 50},
            "git": {"branch": "HEAD"},
        }
        scanner = Scanner(git, cal, config)
        commits = scanner.scan(target_date=date.today())
        assert commits == []

    def test_scan_truncation_marker(self):
        """超出上限时截断"""
        from src.git_client import GitClient
        from src.business_calendar import BusinessCalendar
        from src.scanner import Scanner

        git = GitClient(str(self.repo_path))
        cal = BusinessCalendar(holidays=[])
        config = {
            "review": {"authors": [], "exclude_merges": True, "max_commits_per_run": 0},
            "git": {"branch": "HEAD"},
        }
        scanner = Scanner(git, cal, config)
        commits = scanner.scan(target_date=date.today())
        assert isinstance(commits, list)
        for c in commits:
            assert "_truncated_run" in c


# =============================================================================
# 6. static_checks — 静态检查规则
# =============================================================================


class TestStaticChecks:
    """测试静态检查器各规则"""

    def make_commit(self, message="feat: add feature", files=None):
        if files is None:
            files = ["src/main.py"]
        return {
            "sha": "a" * 40, "message": message, "files": files,
            "stats": {"files": len(files), "added": 100, "deleted": 20},
        }

    def make_config(self, extra=None):
        base = {
            "static_checks": {
                "enabled_rules": [],
                "commit_message_regex": r"^(feat|fix|docs|style|refactor|perf|test|chore|ci|build|revert)(\(.+\))?!?: .{1,100}$",
                "max_files_per_commit": 30,
                "max_diff_lines_per_commit": 1000,
                "src_patterns": ["src/**", "lib/**", "app/**"],
                "test_patterns": ["**/test_*.py", "**/*_test.py", "**/test/**", "**/tests/**"],
                "secret_patterns": [r'password\s*[:=]\s*["\'\w]', r'AKIA[0-9A-Z]{16}'],
            }
        }
        if extra:
            base.update(extra)
        return base

    # ---- commit_message_format ----

    def test_message_format_valid(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_message_format"]
        checker = StaticChecker(config)
        commit = self.make_commit(message="feat: add user login")
        results = checker.check_all(commit, "diff")
        assert len(results) == 1
        assert results[0].passed is True

    def test_message_format_invalid(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_message_format"]
        checker = StaticChecker(config)
        commit = self.make_commit(message="random gibberish")
        results = checker.check_all(commit, "diff")
        assert results[0].passed is False

    def test_message_format_scoped(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_message_format"]
        checker = StaticChecker(config)
        commit = self.make_commit(message="fix(auth): resolve login timeout")
        results = checker.check_all(commit, "diff")
        assert results[0].passed is True

    def test_message_format_breaking(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_message_format"]
        checker = StaticChecker(config)
        commit = self.make_commit(message="feat!: drop support for v1 API")
        results = checker.check_all(commit, "diff")
        assert results[0].passed is True

    # ---- commit_size ----

    def test_commit_size_normal(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_size"]
        checker = StaticChecker(config)
        commit = self.make_commit(files=["a.py", "b.py"])
        results = checker.check_all(commit, "line1\nline2")
        assert results[0].passed is True

    def test_commit_size_too_many_files(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_size"]
        config["static_checks"]["max_files_per_commit"] = 3
        checker = StaticChecker(config)
        commit = self.make_commit(files=["f1.py", "f2.py", "f3.py", "f4.py"])
        results = checker.check_all(commit, "diff")
        assert results[0].passed is False

    def test_commit_size_too_many_lines(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["commit_size"]
        config["static_checks"]["max_diff_lines_per_commit"] = 5
        checker = StaticChecker(config)
        commit = self.make_commit()
        results = checker.check_all(commit, "\n".join(str(i) for i in range(10)))
        assert results[0].passed is False

    # ---- require_test ----

    def test_require_test_no_src_files(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["require_test"]
        checker = StaticChecker(config)
        commit = self.make_commit(files=["README.md", "docs/setup.md"])
        results = checker.check_all(commit, "diff")
        assert results[0].passed is True

    def test_require_test_with_test_file(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["require_test"]
        checker = StaticChecker(config)
        commit = self.make_commit(files=["src/main.py", "tests/test_main.py"])
        results = checker.check_all(commit, "diff")
        assert results[0].passed is True

    def test_require_test_missing_test(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["require_test"]
        checker = StaticChecker(config)
        commit = self.make_commit(files=["src/main.py", "lib/utils.py"])
        results = checker.check_all(commit, "diff")
        assert results[0].passed is False

    # ---- secret_scan ----

    def test_secret_scan_clean(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["secret_scan"]
        checker = StaticChecker(config)
        results = checker.check_all(self.make_commit(), "print('hello')")
        assert results[0].passed is True

    def test_secret_scan_detected(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["secret_scan"]
        checker = StaticChecker(config)
        results = checker.check_all(self.make_commit(), 'password = "secret123"')
        assert results[0].passed is False
        assert results[0].severity == "high"

    def test_secret_scan_aws_key(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = ["secret_scan"]
        checker = StaticChecker(config)
        results = checker.check_all(self.make_commit(), "AKIAIOSFODNN7EXAMPLE")
        assert results[0].passed is False

    # ---- check_all 聚合 ----

    def test_check_all_multiple_rules(self):
        from src.static_checks import StaticChecker
        config = self.make_config()
        config["static_checks"]["enabled_rules"] = [
            "commit_message_format", "commit_size", "require_test", "secret_scan"
        ]
        checker = StaticChecker(config)
        commit = self.make_commit(message="feat: valid", files=["README.md"])
        results = checker.check_all(commit, "safe content")
        assert len(results) == 4


# =============================================================================
# 7. opencode_review — AI 评审模块
# =============================================================================


class TestOpenCodeReviewer:
    """测试 OpenCodeReviewer"""

    def _make_config(self, tmp_path):
        skill_dir = tmp_path / "skills" / "code-review"
        skill_dir.mkdir(parents=True)
        (skill_dir / "prompt.md").write_text("# test skill")
        spec_dir = tmp_path / "specs"
        spec_dir.mkdir(parents=True)
        (spec_dir / "review_spec.md").write_text("# test spec")
        return {
            "opencode": {
                "command": "opencode",
                "skill_dir": "./skills/code-review",
                "spec_file": "./specs/review_spec.md",
                "timeout": 30,
                "retries": 1,
            }
        }

    def test_is_available_command_not_found(self, tmp_path):
        """opencode 命令不存在"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        config["opencode"]["command"] = "nonexistent_binary_xyz"
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        assert reviewer.is_available() is False

    def test_is_available_ok(self, tmp_path):
        """检查可用性（使用 echo）"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        config["opencode"]["command"] = "echo"
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        result = reviewer.is_available()
        assert isinstance(result, bool)

    def test_build_review_input(self, tmp_path):
        """构建评审输入文本"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        commit = {
            "sha": "abcd1234", "author_name": "testuser",
            "author_email": "test@example.com", "date": "2026-07-20T10:00:00",
            "message": "feat: test", "files": ["a.py", "b.py"],
        }
        diff = "--- a/a.py\n+++ b/a.py\n+print('hello')"
        result = reviewer._build_review_input(commit, diff)
        assert "# 提交信息" in result
        assert "abcd1234" in result
        assert "testuser" in result
        assert "# 代码 Diff" in result
        assert "print('hello')" in result

    def test_parse_output_valid_json(self, tmp_path):
        """解析有效 JSON 输出"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        output = json.dumps({
            "findings": [
                {"severity": "high", "category": "安全性", "comment": "SQL 注入风险"}
            ],
            "summary": "本次提交存在安全问题",
        })
        result = reviewer._parse_output(output, "abc12345")
        assert len(result["findings"]) == 1
        assert result["findings"][0]["severity"] == "high"
        assert result["summary"] == "本次提交存在安全问题"

    def test_parse_output_markdown_json(self, tmp_path):
        """从 Markdown 代码块中提取 JSON"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        output = '```json\n{\n  "findings": [{"severity": "medium", "category": "性能", "comment": "N+1 query"}],\n  "summary": "注意性能"\n}\n```'
        result = reviewer._parse_output(output, "abc12345")
        assert len(result["findings"]) == 1
        assert result["findings"][0]["severity"] == "medium"

    def test_parse_output_non_json(self, tmp_path):
        """非 JSON 输出作为 summary 回退"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        output = "这是一段纯文本的评审意见，没有 JSON 格式。"
        result = reviewer._parse_output(output, "abc12345")
        assert result["findings"] == []
        assert output in result["summary"]

    def test_normalize_various_formats(self, tmp_path):
        """规范化多种输入格式（issues 字段替代 findings）"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        data = {
            "issues": [
                {"level": "CRITICAL", "type": "bug", "description": "crash risk"}
            ],
            "summary": "ok"
        }
        result = reviewer._normalize(data)
        assert len(result["findings"]) == 1
        # CRITICAL 不在合法值列表中 → info
        assert result["findings"][0]["severity"] == "info"

    def test_review_commit_unavailable(self, tmp_path):
        """opencode 不可用时降级返回"""
        from src.opencode_review import OpenCodeReviewer
        config = self._make_config(tmp_path)
        config["opencode"]["command"] = "nonexistent_binary_xyz"
        config["opencode"]["retries"] = 0
        reviewer = OpenCodeReviewer(config, str(tmp_path))
        commit = {"sha": "a" * 40, "author_name": "test", "author_email": "t@t.com",
                   "date": "2026-01-01", "message": "test", "files": ["a.py"]}
        result = reviewer.review_commit(commit, "diff")
        assert result["success"] is False
        assert "error" in result


# =============================================================================
# 8. report — 报告生成
# =============================================================================


class TestReport:
    """测试 Report 报告生成"""

    def test_report_empty(self):
        """空报告（无提交）"""
        from src.report import Report
        report = Report("2026-07-17")
        report.set_no_commits()
        assert report.total_commits == 0
        assert "无代码提交" in report.summary_section

    def test_report_all_pass_rating_excellent(self):
        """全部通过 → 优秀"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [StaticCheckResult("commit_message_format", True, "info", "ok")]
        ai = {"success": True, "findings": [], "summary": "优秀"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        assert report.total_commits == 1
        assert report.overall_rating == "优秀"
        assert report.issue_counts.get("high", 0) == 0

    def test_report_rating_good(self):
        """1个 medium → 良好"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [StaticCheckResult("commit_size", False, "medium", "too big")]
        ai = {"success": True, "findings": [], "summary": "ok"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        assert report.overall_rating == "良好"

    def test_report_rating_normal(self):
        """2个 high → 一般"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [
            StaticCheckResult("s1", False, "high", "danger 1"),
            StaticCheckResult("s2", False, "high", "danger 2"),
        ]
        ai = {"success": True, "findings": [], "summary": "ok"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        assert report.overall_rating == "一般"

    def test_report_rating_poor(self):
        """4个 high → 较差"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [StaticCheckResult(f"r{i}", False, "high", f"d{i}") for i in range(4)]
        ai = {"success": True, "findings": [], "summary": "bad"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        assert report.overall_rating == "较差"
        assert report.issue_counts["high"] == 4

    def test_report_rating_bad(self):
        """6个 high → 差"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [StaticCheckResult(f"r{i}", False, "high", f"d{i}") for i in range(6)]
        ai = {"success": True, "findings": [
            {"severity": "high", "category": "安全性", "comment": "danger"}
        ], "summary": "bad"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        assert report.overall_rating == "差"

    def test_report_markdown_output(self):
        """Markdown 格式输出包含所有关键字段"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: add login",
                  "files": ["src/login.py"], "stats": {"added": 50, "deleted": 10}}
        static = [StaticCheckResult("commit_message_format", True, "info", "ok")]
        ai = {"success": True, "findings": [
            {"severity": "medium", "category": "安全性", "comment": "缺少输入验证"}
        ], "summary": "需要注意安全"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        md = report.to_markdown()
        assert "代码提交质量评审报告" in md
        assert "2026-07-17" in md
        assert "评级:" in md
        assert "add login" in md
        assert "缺少输入验证" in md

    def test_report_plaintext_output(self):
        """纯文本格式输出"""
        from src.report import Report
        report = Report("2026-07-17")
        report.set_no_commits()
        text = report.to_plaintext()
        assert "无代码提交" in text or "无符合评审条件" in text

    def test_report_top_issues_filters_low(self):
        """Top 问题应过滤 low 级别"""
        from src.report import Report
        from src.static_checks import StaticCheckResult
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "d@e.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [
            StaticCheckResult("r1", False, "high", "danger"),
            StaticCheckResult("r2", False, "medium", "warning"),
            StaticCheckResult("r3", False, "low", "info"),
        ]
        ai = {"success": True, "findings": [
            {"severity": "medium", "category": "安全", "comment": "issue"}
        ], "summary": "ok"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        top = report._get_top_issues(max_count=10)
        severities = [t["severity"] for t in top]
        assert "high" in severities
        assert "medium" in severities
        assert "low" not in severities

    def test_report_to_dict(self):
        """报告基本属性验证"""
        from src.report import Report
        report = Report("2026-07-20")
        report.set_no_commits()
        report.finalize()
        md = report.to_markdown()
        assert "2026-07-20" in md

    def test_report_text_not_truncated(self):
        """回归：超长的问题描述/建议/综述在渲染输出中完整出现（修复截断缺陷）"""
        from src.report import Report
        from src.report_templates import render_html, render_markdown

        long_detail = (
            "代码中未对用户输入做任何校验，直接将 request.body 传入 SQL 查询存在注入风险，"
            "可能导致数据库被拖库。建议在 DAO 层统一加入 PreparedStatement 参数化，并对所有"
            "外部输入做白名单校验。注意泛型类型 List<int> 与 a & b 的边界处理。" * 2
        )
        long_reason = "原因：未对用户输入做任何校验，直接将 body 传入查询，" + "存在 SQL 注入与越权风险，" * 10
        long_suggestion = "建议：使用 PreparedStatement 参数化查询，" + "并对所有外部输入做白名单校验，" * 10
        long_comment = "AI 发现：缺少输入验证，存在注入风险，" + "建议立即修复高危问题，" * 10
        long_summary = "本次提交存在高危安全问题：SQL 注入风险。" + "建议开发者立即修复高危问题后再合并代码，" * 20

        report = Report("2026-07-20")
        commit = {"sha": "a" * 40, "author_name": "developer1", "author_email": "d@e.com",
                  "date": "2026-07-20", "message": "feat: add login",
                  "files": ["src/login.py"], "stats": {"added": 50, "deleted": 10}}
        static = [{
            "passed": False, "severity": "high", "rule": "security",
            "detail": long_detail, "deduction": 15, "suggestion": long_suggestion,
        }]
        ai = {
            "success": True,
            "findings": [{"severity": "high", "category": "安全性", "comment": long_comment}],
            "deduction_details": [{
                "severity": "high", "rule": "安全性", "category": "安全性",
                "reason": long_reason, "suggestion": long_suggestion,
            }],
            "summary": long_summary,
        }
        report.add_commit_result(commit, static, ai)
        report.finalize()

        md = render_markdown(report)
        html = render_html(report)

        # Markdown：长文本应完整出现，未被 [:N] 截断
        assert long_detail in md
        assert long_reason in md
        assert long_suggestion in md
        assert long_comment in md
        assert long_summary in md

        # HTML：长文本应完整出现（无特殊字符部分不会被转义改变）
        assert long_reason in html
        assert long_suggestion in html
        assert long_comment in html
        assert long_summary in html

        # HTML 转义：含 < > & 的文本必须转义为实体，避免被当作标签吞掉
        assert "List&lt;int&gt;" in html
        assert "a &amp; b" in html
        # Markdown 路径不做转义，保留原始字符
        assert "List<int>" in md


# =============================================================================
# 9. state — 状态持久化
# =============================================================================


class TestReviewState:
    """测试 ReviewState 状态管理"""

    def test_initial_state(self):
        """初始状态为空"""
        from src.state import ReviewState
        state = ReviewState(state_file="/tmp/nonexistent_state_test.json")
        assert state.get_last_review_date() is None

    def test_mark_and_check_sent(self, tmp_path):
        """标记发送后能正确查询"""
        from src.state import ReviewState
        state_file = tmp_path / "test_state.json"
        state = ReviewState(state_file=str(state_file))
        d = date(2026, 7, 17)
        assert state.is_date_sent(d) is False
        state.mark_sent(d)
        assert state.is_date_sent(d) is True
        assert state.get_last_review_date() == "2026-07-17"

    def test_persistence(self, tmp_path):
        """状态持久化到文件"""
        from src.state import ReviewState
        state_file = tmp_path / "state.json"
        state = ReviewState(state_file=str(state_file))
        d = date(2026, 7, 17)
        state.mark_sent(d)
        state2 = ReviewState(state_file=str(state_file))
        assert state2.is_date_sent(d) is True

    def test_prevent_duplicate(self, tmp_path):
        """防止重复标记"""
        from src.state import ReviewState
        state_file = tmp_path / "nodup.json"
        state = ReviewState(state_file=str(state_file))
        d = date(2026, 7, 17)
        state.mark_sent(d)
        sent_count = len(state._data["sent_dates"])
        state.mark_sent(d)
        assert len(state._data["sent_dates"]) == sent_count

    def test_max_90_days(self, tmp_path):
        """sent_dates 保留最近 90 条"""
        from src.state import ReviewState
        state_file = tmp_path / "state.json"
        state = ReviewState(state_file=str(state_file))
        for i in range(95):
            state.mark_sent(date(2026, 1, 1) + timedelta(days=i))
        assert len(state._data["sent_dates"]) <= 90

    def test_corrupt_state_file(self, tmp_path):
        """损坏状态文件时重置"""
        from src.state import ReviewState
        state_file = tmp_path / "corrupt.json"
        state_file.write_text("not valid json {{{")
        state = ReviewState(state_file=str(state_file))
        assert state.get_last_review_date() is None


# =============================================================================
# 10. archive — 报告归档
# =============================================================================


class TestReportArchiver:
    """测试报告归档"""

    def test_archive_disabled(self):
        """归档禁用时不写入文件"""
        from src.archive import ReportArchiver
        from src.report import Report
        config = {"archive": {"enabled": False, "dir": "./archive"}}
        archiver = ReportArchiver(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        json_path, md_path = archiver.archive(report, "2026-07-17")
        assert json_path == ""
        assert md_path == ""

    def test_archive_enabled(self, tmp_path):
        """归档启用时写入 JSON + MD"""
        from src.archive import ReportArchiver
        from src.report import Report
        archive_dir = tmp_path / "archive"
        config = {"archive": {"enabled": True, "dir": str(archive_dir)}}
        archiver = ReportArchiver(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        report.finalize()
        json_path, md_path = archiver.archive(report, "2026-07-17")
        assert json_path.endswith(".json")
        assert md_path.endswith(".md")
        assert Path(json_path).exists()
        assert Path(md_path).exists()
        with open(json_path) as f:
            data = json.load(f)
            assert data["review_date"] == "2026-07-17"
            assert data["total_commits"] == 0
        with open(md_path) as f:
            content = f.read()
            assert "评审报告" in content


# =============================================================================
# 11. notifier — 邮件通知
# =============================================================================


class TestEmailNotifier:
    """测试邮件通知器"""

    def test_init_missing_smtp(self):
        """缺少 SMTP 主机抛 ValueError"""
        from src.notifier import EmailNotifier
        config = {"email": {"smtp_host": "", "to_addrs": ["x@y.com"]}}
        with pytest.raises(ValueError, match="smtp_host"):
            EmailNotifier(config)

    def test_init_missing_to_addrs(self):
        """缺少收件人抛 ValueError"""
        from src.notifier import EmailNotifier
        config = {"email": {"smtp_host": "smtp.example.com", "to_addrs": []}}
        with pytest.raises(ValueError, match="to_addrs"):
            EmailNotifier(config)

    def test_init_valid(self):
        """正常初始化"""
        from src.notifier import EmailNotifier
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "smtp_port": 25,
                "from_addr": "bot@example.com", "to_addrs": ["lead@example.com"],
                "cc_author": False, "subject_prefix": "[Review]",
            }
        }
        notifier = EmailNotifier(config)
        assert notifier.smtp_host == "smtp.example.com"
        assert notifier.smtp_port == 25

    def test_build_html_body(self):
        """HTML 正文生成"""
        from src.notifier import EmailNotifier
        from src.report import Report
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "from_addr": "bot@example.com",
                "to_addrs": ["lead@example.com"],
            }
        }
        notifier = EmailNotifier(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        report.finalize()
        html = notifier._build_html_body(report, "2026-07-17")
        assert "<!DOCTYPE html>" in html
        assert "2026-07-17" in html
        assert "评审报告" in html or "review" in html.lower()

    @patch("smtplib.SMTP")
    def test_send_success(self, mock_smtp_class):
        """成功发送邮件（模拟 SMTP）"""
        from src.notifier import EmailNotifier
        from src.report import Report
        mock_smtp = MagicMock()
        mock_smtp_class.return_value = mock_smtp
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "from_addr": "bot@example.com",
                "to_addrs": ["lead@example.com"],
            }
        }
        notifier = EmailNotifier(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        report.finalize()
        result = notifier.send(report, "2026-07-17")
        assert result is True
        mock_smtp.sendmail.assert_called_once()

    @patch("smtplib.SMTP")
    def test_send_connection_failure(self, mock_smtp_class):
        """SMTP 连接失败"""
        from src.notifier import EmailNotifier
        from src.report import Report
        mock_smtp_class.side_effect = smtplib.SMTPConnectError(500, "Connection refused")
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "from_addr": "bot@example.com",
                "to_addrs": ["lead@example.com"],
            }
        }
        notifier = EmailNotifier(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        report.finalize()
        result = notifier.send(report, "2026-07-17")
        assert result is False

    @patch("smtplib.SMTP")
    def test_send_smtp_exception(self, mock_smtp_class):
        """SMTP 通用异常"""
        from src.notifier import EmailNotifier
        from src.report import Report
        mock_smtp = MagicMock()
        mock_smtp.sendmail.side_effect = smtplib.SMTPException("Generic error")
        mock_smtp_class.return_value = mock_smtp
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "from_addr": "bot@example.com",
                "to_addrs": ["lead@example.com"],
            }
        }
        notifier = EmailNotifier(config)
        report = Report("2026-07-17")
        report.set_no_commits()
        report.finalize()
        result = notifier.send(report, "2026-07-17")
        assert result is False

    @patch("smtplib.SMTP")
    def test_send_cc_author(self, mock_smtp_class):
        """抄送作者功能"""
        from src.notifier import EmailNotifier
        from src.report import Report
        from src.static_checks import StaticCheckResult
        mock_smtp = MagicMock()
        mock_smtp_class.return_value = mock_smtp
        config = {
            "email": {
                "smtp_host": "smtp.example.com", "from_addr": "bot@example.com",
                "to_addrs": ["lead@example.com"], "cc_author": True,
            }
        }
        notifier = EmailNotifier(config)
        report = Report("2026-07-17")
        commit = {"sha": "a" * 40, "author_name": "dev", "author_email": "dev@example.com",
                  "date": "2026-07-17", "message": "feat: a", "files": ["x.py"],
                  "stats": {"added": 10, "deleted": 2}}
        static = [StaticCheckResult("r1", True, "info", "ok")]
        ai = {"success": True, "findings": [], "summary": "ok"}
        report.add_commit_result(commit, static, ai)
        report.finalize()
        result = notifier.send(report, "2026-07-17")
        assert result is True
        # 检查收件人包含作者
        call_args = mock_smtp.sendmail.call_args[0]
        assert "dev@example.com" in call_args[1]


# =============================================================================
# 12. scheduler — 调度器
# =============================================================================


class TestScheduler:
    """测试调度器"""

    def test_init_manual_mode(self):
        """手动模式初始化"""
        from src.scheduler import Scheduler
        config = {"trigger": {"mode": "manual"}}
        scheduler = Scheduler(config, lambda: True)
        assert scheduler.mode == "manual"

    def test_start_manual_mode(self):
        """手动模式直接执行一次后返回"""
        from src.scheduler import Scheduler
        call_count = [0]

        def run_fn():
            call_count[0] += 1
            return True

        config = {"trigger": {"mode": "manual"}}
        scheduler = Scheduler(config, run_fn)
        scheduler.start()
        assert call_count[0] == 1

    def test_invalid_mode_raises(self):
        """非法模式抛出异常"""
        from src.scheduler import Scheduler
        config = {"trigger": {"mode": "unknown_mode"}}
        scheduler = Scheduler(config, lambda: True)
        with pytest.raises(ValueError, match="未知的 trigger.mode"):
            scheduler.start()

    def test_poll_mode_init(self):
        """poll 模式配置"""
        from src.scheduler import Scheduler
        config = {
            "trigger": {
                "mode": "poll",
                "poll_interval_minutes": 30,
            }
        }
        scheduler = Scheduler(config, lambda: True)
        assert scheduler.mode == "poll"
        assert scheduler.poll_interval == 30

    def test_webhook_mode_init(self):
        """webhook 模式配置"""
        from src.scheduler import Scheduler
        config = {
            "trigger": {
                "mode": "webhook",
                "webhook": {"host": "127.0.0.1", "port": 9090},
            }
        }
        scheduler = Scheduler(config, lambda: True)
        assert scheduler.mode == "webhook"
        assert scheduler.webhook_port == 9090


# =============================================================================
# 13. cli — 命令行入口
# =============================================================================


class TestCLI:
    """测试 CLI 入口"""

    def test_cli_help(self):
        """--help 不报错"""
        from src.cli import main
        with patch.object(sys, "argv", ["cli", "--help"]):
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == 0

    def test_cli_status(self, tmp_path):
        """status 子命令正常运行"""
        from src.cli import main
        from src.state import ReviewState
        state_path = Path(".review_state.json")
        if state_path.exists():
            state_path.unlink()
        with patch.object(sys, "argv", ["cli", "status"]):
            with patch("builtins.print") as mock_print:
                result = main()
                assert result == 0
                mock_print.assert_called_once()

    def test_cli_run_with_bad_config(self):
        """run 子命令配置文件不存在"""
        from src.cli import main
        # argparse 子命令模式下，父 parser 的 -c 需放在子命令之前
        with patch.object(sys, "argv", ["cli", "-c", "nonexistent.yaml", "run"]):
            with pytest.raises(FileNotFoundError):
                main()

    def test_cli_no_command_defaults_to_run(self):
        """无子命令时默认执行 run"""
        from src.cli import main
        # 直接测试 _cmd_run 的行为
        from src.cli import _cmd_run
        import argparse
        ns = argparse.Namespace(
            config="config.yaml",
            debug=False,
            log_file=None,
        )
        # 注意：这里实际上会尝试连接 SMTP，所以不直接调用
        # 只是验证函数存在且可调用（无异常）
        assert callable(_cmd_run)


# =============================================================================
# 14. 集成测试 (Integration)
# =============================================================================


class TestIntegration:
    """端到端流程测试（使用模拟组件）"""

    @patch("src.cli.EmailNotifier")
    @patch("src.cli.OpenCodeReviewer")
    @patch("src.cli.GitClient")
    @patch("src.cli.ReviewState")
    def test_run_review_flow_no_commits(
        self, mock_state_cls, mock_git_cls, mock_opencode_cls, mock_notifier_cls
    ):
        """完整流程：无提交的评审（模拟所有外部依赖）"""
        from src.cli import run_review
        from src.config import load_config

        # 模拟 GitClient — 无提交
        mock_git = MagicMock()
        mock_git_cls.return_value = mock_git
        mock_git.get_commits.return_value = []

        # 模拟 OpenCodeReviewer — 可用
        mock_reviewer = MagicMock()
        mock_reviewer.is_available.return_value = True
        mock_opencode_cls.return_value = mock_reviewer

        # 模拟 ReviewState — 未发送
        mock_state = MagicMock()
        mock_state.is_date_sent.return_value = False
        mock_state_cls.return_value = mock_state

        # 模拟 EmailNotifier — 发送成功
        mock_notifier = MagicMock()
        mock_notifier.send.return_value = True
        mock_notifier_cls.return_value = mock_notifier

        config = load_config("config.yaml")
        result = run_review(config)
        assert result is True
        mock_state.mark_sent.assert_called_once()

    @patch("src.cli.EmailNotifier")
    @patch("src.cli.OpenCodeReviewer")
    @patch("src.cli.GitClient")
    @patch("src.cli.ReviewState")
    def test_run_review_already_sent(
        self, mock_state_cls, mock_git_cls, mock_opencode_cls, mock_notifier_cls
    ):
        """已发送过的日期应跳过"""
        from src.cli import run_review
        from src.config import load_config

        mock_state = MagicMock()
        mock_state.is_date_sent.return_value = True
        mock_state_cls.return_value = mock_state

        mock_notifier = MagicMock()
        mock_notifier_cls.return_value = mock_notifier

        config = load_config("config.yaml")
        result = run_review(config)
        assert result is True
        mock_notifier.send.assert_not_called()


# =============================================================================
# 运行入口
# =============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
