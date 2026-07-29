"""
配置加载与校验模块
- 加载 config.yaml
- 支持 ${ENV:VAR_NAME} 和 ${ENV:VAR_NAME:default} 环境变量注入
- 校验必填字段
"""
import os
import re
import logging
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# 环境变量引用正则：${ENV:VAR_NAME} 或 ${ENV:VAR_NAME:default_value}
_ENV_RE = re.compile(r'\$\{ENV:([^:}]+)(?::([^}]*))?\}')


def _resolve_env(value: Any) -> Any:
    """递归解析值中的 ${ENV:...} 引用"""

    if isinstance(value, str):
        def _replace(m: re.Match) -> str:
            var_name = m.group(1)
            default = m.group(2)
            resolved = os.environ.get(var_name, default)
            if resolved is None:
                raise ValueError(
                    f"环境变量 {var_name} 未设置，且未提供默认值。"
                    f"请设置该环境变量或在配置中使用 ${{ENV:{var_name}:default}} 语法。"
                )
            return resolved

        return _ENV_RE.sub(_replace, value)

    if isinstance(value, dict):
        return {k: _resolve_env(v) for k, v in value.items()}

    if isinstance(value, list):
        return [_resolve_env(item) for item in value]

    return value


def load_config(config_path: str) -> dict:
    """加载并校验 config.yaml，返回解析后的字典"""

    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"配置文件不存在: {config_path}")

    logger.info(f"加载配置文件: {path.resolve()}")
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if raw is None:
        raise ValueError("配置文件为空")

    config = _resolve_env(raw)
    _validate(config, config_path)
    logger.info("配置校验通过")
    return config


def _validate(config: dict, path: str) -> None:
    """校验 config 结构完整性和字段合法性"""

    errors = []

    # === git 段校验 ===
    git = config.get("git", {})
    if not git.get("repo_path"):
        errors.append("git.repo_path 为必填项，请指定本地仓库路径")
    if not isinstance(git.get("branch", ""), str):
        errors.append("git.branch 必须为字符串")

    # === review 段校验 ===
    review = config.get("review", {})
    authors = review.get("authors", [])
    if not isinstance(authors, list) or len(authors) == 0:
        errors.append("review.authors 必须为包含至少一个 git author email 的列表")
    if not isinstance(review.get("max_diff_lines", 3000), int) or review.get("max_diff_lines", 3000) <= 0:
        errors.append("review.max_diff_lines 必须为正整数")
    if not isinstance(review.get("max_commits_per_run", 50), int) or review.get("max_commits_per_run", 50) <= 0:
        errors.append("review.max_commits_per_run 必须为正整数")

    # === static_checks 段校验 ===
    sc = config.get("static_checks", {})
    if "enabled_rules" in sc and not isinstance(sc["enabled_rules"], list):
        errors.append("static_checks.enabled_rules 必须为列表")

    # === opencode 段校验 ===
    oc = config.get("opencode", {})
    if "timeout" in oc and (not isinstance(oc["timeout"], int) or oc["timeout"] <= 0):
        errors.append("opencode.timeout 必须为正整数")

    # === email 段校验 ===
    email = config.get("email", {})
    if not email.get("smtp_host"):
        errors.append("email.smtp_host 为必填项")
    if not email.get("from_addr"):
        errors.append("email.from_addr 为必填项")
    to = email.get("to_addrs", [])
    if not isinstance(to, list) or len(to) == 0:
        errors.append("email.to_addrs 必须为包含至少一个收件人地址的列表")
    if not isinstance(email.get("smtp_port", 25), int):
        errors.append("email.smtp_port 必须为整数")

    # === trigger 段校验 ===
    trigger = config.get("trigger", {})
    mode = trigger.get("mode", "manual")
    if mode not in ("manual", "poll", "webhook"):
        errors.append(f"trigger.mode 无效值: {mode}，合法值: manual / poll / webhook")

    # === archive 段校验 ===
    archive = config.get("archive", {})
    if archive.get("enabled", True) and not archive.get("dir"):
        errors.append("archive.dir 为必填项（archive.enabled=true 时）")

    # === holidays 段校验 ===
    holidays = config.get("holidays", [])
    if not isinstance(holidays, list):
        errors.append("holidays 必须为列表")

    if errors:
        for e in errors:
            logger.error(f"[配置校验错误] {e}")
        raise ValueError(f"配置校验失败 ({len(errors)} 项):\n" + "\n".join(f"  - {e}" for e in errors))


def get_defaulted(config: dict, section: str, key: str, default: Any) -> Any:
    """取配置值，缺失时返回默认值"""
    return config.get(section, {}).get(key, default)
