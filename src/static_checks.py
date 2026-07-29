"""
静态检查模块
- 可配置规则集执行
- 规则可开关、参数可配置
- 每规则返回：通过/失败 + 命中详情
"""
from __future__ import annotations
import re
import logging
from fnmatch import fnmatch
from typing import Any

logger = logging.getLogger(__name__)


# 静态检查扣分权重
STATIC_DEDUCTION_MAP = {"high": 20, "medium": 10, "low": 5, "info": 0}


class StaticCheckResult:
    """单条规则的检查结果"""

    def __init__(self, rule: str, passed: bool, severity: str, detail: str,
                 deduction: int = 0, suggestion: str = ""):
        self.rule = rule
        self.passed = passed
        self.severity = severity  # high / medium / low / info
        self.detail = detail
        self.deduction = deduction if not passed else 0
        self.suggestion = suggestion

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "passed": self.passed,
            "severity": self.severity,
            "detail": self.detail,
            "deduction": self.deduction,
            "suggestion": self.suggestion,
        }


class StaticChecker:
    """静态检查器"""

    def __init__(self, config: dict):
        sc = config.get("static_checks", {})
        self.enabled_rules = set(sc.get("enabled_rules", []))
        self.message_regex = sc.get("commit_message_regex",
                                     r"^(feat|fix|docs|style|refactor|perf|test|chore|ci|build|revert)(\(.+\))?!?: .{1,100}$")
        self.max_files = sc.get("max_files_per_commit", 30)
        self.max_diff_lines = sc.get("max_diff_lines_per_commit", 1000)
        self.src_patterns = sc.get("src_patterns", ["src/**", "lib/**", "app/**"])
        self.test_patterns = sc.get("test_patterns",
                                     ["**/test_*.py", "**/*_test.py", "**/test/**", "**/tests/**",
                                      "**/*.spec.ts", "**/*.test.ts"])
        self.secret_patterns_raw = sc.get("secret_patterns", [])
        self._secret_res = [re.compile(p, re.IGNORECASE) for p in self.secret_patterns_raw]

        logger.info(f"[静态检查] 启用规则: {sorted(self.enabled_rules) if self.enabled_rules else '无'}")

    def check_all(self, commit: dict, diff_text: str) -> list[StaticCheckResult]:
        """对单个提交执行所有启用的规则"""
        results = []

        if "commit_message_format" in self.enabled_rules:
            results.append(self._check_message_format(commit))

        if "commit_size" in self.enabled_rules:
            results.append(self._check_commit_size(commit, diff_text))

        if "require_test" in self.enabled_rules:
            results.append(self._check_require_test(commit))

        if "secret_scan" in self.enabled_rules:
            results.append(self._check_secrets(diff_text))

        passed = sum(1 for r in results if r.passed)
        failed = len(results) - passed
        logger.info(f"[静态检查] [{commit['sha'][:8]}] {passed}/{len(results)} 通过, "
                     f"{failed} 失败" + (f" -> 规则: {[r.rule for r in results if not r.passed]}" if failed else ""))
        return results

    def _check_message_format(self, commit: dict) -> StaticCheckResult:
        """检查提交信息是否符合规范格式"""
        message = commit.get("message", "")
        try:
            is_valid = bool(re.match(self.message_regex, message))
        except re.error:
            logger.warning(f"commit_message_regex 正则无效: {self.message_regex}")
            is_valid = True  # 正则坏了不阻塞

        if is_valid:
            return StaticCheckResult("commit_message_format", True, "info",
                                     f"提交信息格式正确: {message}")
        return StaticCheckResult("commit_message_format", False, "medium",
                                 f"提交信息不符合规范格式: {message}",
                                 deduction=STATIC_DEDUCTION_MAP["medium"],
                                 suggestion="请使用 Conventional Commits 格式: type(scope): description，"
                                            "如 feat(auth): add login validation")

    def _check_commit_size(self, commit: dict, diff_text: str) -> StaticCheckResult:
        """检查提交规模是否超限"""
        files = commit.get("files", [])
        file_count = len(files)
        line_count = len(diff_text.split("\n")) if diff_text else 0

        issues = []
        if file_count > self.max_files:
            issues.append(f"文件数 {file_count} 超过上限 {self.max_files}")
        if line_count > self.max_diff_lines:
            issues.append(f"diff 行数 {line_count} 超过上限 {self.max_diff_lines}")

        if issues:
            suggestion = ""
            if file_count > self.max_files:
                suggestion += f"将 {file_count} 个文件拆分为多个小提交，每个提交不超过 {self.max_files} 个文件。"
            if line_count > self.max_diff_lines:
                suggestion += f"将 {line_count} 行变更加以拆分，每个提交不超过 {self.max_diff_lines} 行。"
            return StaticCheckResult("commit_size", False, "medium",
                                     "; ".join(issues),
                                     deduction=STATIC_DEDUCTION_MAP["medium"],
                                     suggestion=suggestion.strip())
        return StaticCheckResult("commit_size", True, "info",
                                 f"规模正常: {file_count} 文件, {line_count} 行")

    def _check_require_test(self, commit: dict) -> StaticCheckResult:
        """检查源码改动是否带有测试文件"""
        files = commit.get("files", [])
        src_files = []
        has_test = False

        for f in files:
            # 检查是否是源码文件
            if any(fnmatch(f, pattern) for pattern in self.src_patterns):
                src_files.append(f)
            # 检查是否是测试文件
            if any(fnmatch(f, pattern) for pattern in self.test_patterns):
                has_test = True

        if not src_files:
            return StaticCheckResult("require_test", True, "info", "无源码文件改动，跳过测试检查")

        if has_test:
            return StaticCheckResult("require_test", True, "info",
                                     f"源码改动 {len(src_files)} 个文件，包含测试文件")
        sample_files = ', '.join(src_files[:3])
        return StaticCheckResult("require_test", False, "medium",
                                 f"源码改动 {len(src_files)} 个文件但未包含测试文件: "
                                 f"{sample_files}" +
                                 (f" ... 等{len(src_files)}个" if len(src_files) > 3 else ""),
                                 deduction=STATIC_DEDUCTION_MAP["medium"],
                                 suggestion=f"请为 {sample_files} 等源码文件添加对应的单元测试。"
                                            "测试应覆盖主要逻辑路径和边界条件。")

    def _check_secrets(self, diff_text: str) -> StaticCheckResult:
        """扫描 diff 中的密钥/敏感信息"""
        hits = []
        for pattern_re in self._secret_res:
            matches = pattern_re.findall(diff_text)
            for m in matches:
                # 脱敏显示：只显示模式名，不输出实际值
                hits.append(pattern_re.pattern[:40])

        if hits:
            unique_hits = list(set(hits))
            return StaticCheckResult("secret_scan", False, "high",
                                     f"发现疑似敏感信息: 匹配到 {len(unique_hits)} 种模式 ("
                                     f"{', '.join(unique_hits[:3])}"
                                     f"{'...' if len(unique_hits) > 3 else ''})",
                                     deduction=STATIC_DEDUCTION_MAP["high"],
                                     suggestion="严禁在代码中硬编码密码、密钥、Token 等敏感信息。"
                                                "请改用环境变量、密钥管理服务（如 Vault）或 CI/CD 注入。")
        return StaticCheckResult("secret_scan", True, "info", "未发现敏感信息")
