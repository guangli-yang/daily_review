"""
OpenCode Review 模块
- 通过 opencode 命令行调用可配置的 review skill
- skill 读取自定义 review 规格文件辅助评审
- 返回结构化评审意见（严重级别 + 评论）
"""
from __future__ import annotations
import json
import logging
import subprocess
import time
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 默认 opencode 超时（秒）
DEFAULT_TIMEOUT = 300
DEFAULT_RETRIES = 2

# AI 评审扣分权重
AI_DEDUCTION_MAP = {"high": 15, "medium": 8, "low": 3, "info": 0}


class OpenCodeReviewer:
    """通过 opencode CLI 调用 review skill 进行代码评审"""

    def __init__(self, config: dict, project_root: str = "."):
        oc = config.get("opencode", {})
        self.command = oc.get("command", "opencode")
        self.project_root = Path(project_root).resolve()
        self.skill_dir = self.project_root / oc.get("skill_dir", "./skills/code-review").lstrip("./")
        self.spec_file = self.project_root / oc.get("spec_file", "./specs/review_spec.md").lstrip("./")
        self.timeout = oc.get("timeout", DEFAULT_TIMEOUT)
        self.retries = oc.get("retries", DEFAULT_RETRIES)

        # 临时文件目录（避免 /tmp 被 opencode 安全策略拦截）
        self._tmp_dir = self.project_root / ".review_tmp"
        self._tmp_dir.mkdir(parents=True, exist_ok=True)

        # CLI 参数（适配 opencode 1.17.x: opencode run "prompt" --file <file> --format json）
        self.oc_subcommand = oc.get("subcommand", "run")
        self.oc_input_flag = oc.get("input_flag", "--file")
        self.oc_model = oc.get("model", "")
        self.oc_model_flag = oc.get("model_flag", "--model")
        self.oc_agent = oc.get("agent", "")
        self.oc_agent_flag = oc.get("agent_flag", "--agent")

        if not self.skill_dir.exists():
            logger.warning(f"Skill 目录不存在: {self.skill_dir}，将无法使用 opencode review")
        if not self.spec_file.exists():
            logger.warning(f"Review 规格文件不存在: {self.spec_file}，将使用默认评审维度")

    def is_available(self) -> bool:
        """检查 opencode 是否可用"""
        try:
            result = subprocess.run(
                [self.command, "--version"],
                capture_output=True, text=True, timeout=10
            )
            logger.debug(f"opencode 可用: {result.stdout.strip() or '(no version output)'}")
            return True
        except FileNotFoundError:
            logger.warning("opencode 命令未找到，LLM 评审不可用")
            return False
        except Exception as e:
            logger.warning(f"opencode 检查失败: {e}")
            return False

    def review_commit(self, commit: dict, diff_text: str,
                      source_context: Optional[dict[str, str]] = None) -> dict:
        """对单个提交进行 AI 评审

        Args:
            commit: 提交信息字典
            diff_text: diff 文本
            source_context: 变更文件的源码内容 {filepath: content, ...}，
                            提供后 AI 可结合源码上下文做更精准的评审

        Returns:
            {
                "success": bool,
                "findings": [{...}],
                "summary": "...",
                "ai_deduction": int,
                "deduction_details": [...],
                "elapsed_ms": int
            }
        """
        sha_short = commit["sha"][:8]
        logger.info(f"[opencode] 开始评审 [{sha_short}] {commit['author_name']} - {commit['message'][:60]}")

        t0 = time.perf_counter()

        # 准备输入：提交信息 + diff
        input_text = self._build_review_input(commit, diff_text, source_context)

        last_error = None
        for attempt in range(self.retries + 1):
            if attempt > 0:
                logger.warning(f"[opencode] [{sha_short}] 第 {attempt}/{self.retries} 次重试...")
                time.sleep(2)

            try:
                output = self._call_opencode(input_text, sha_short)
                result = self._parse_output(output, sha_short)
                result["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
                result["success"] = True

                # 计算 AI 评审扣分及明细
                ai_deduction = 0
                deduction_details = []
                for f in result.get("findings", []):
                    sev = f.get("severity", "low")
                    d = AI_DEDUCTION_MAP.get(sev, 0)
                    ai_deduction += d
                    deduction_details.append({
                        "severity": sev,
                        "category": f.get("category", "代码质量"),
                        "reason": f.get("comment", ""),
                        "deduction": d,
                        "suggestion": f.get("suggestion", "请根据评审意见修复相关问题。"),
                    })
                result["ai_deduction"] = ai_deduction
                result["deduction_details"] = deduction_details

                logger.info(f"[opencode] [{sha_short}] 评审完成, {len(result.get('findings', []))} 条发现, "
                            f"扣分 {ai_deduction}, 耗时 {result['elapsed_ms']}ms")
                return result
            except Exception as e:
                last_error = str(e)
                logger.error(f"[opencode] [{sha_short}] 调用失败 (attempt {attempt + 1}): {e}")

        # 所有重试均失败，降级返回
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.error(f"[opencode] [{sha_short}] 全部 {self.retries + 1} 次尝试失败，降级为仅静态结果")
        return {
            "success": False,
            "findings": [],
            "summary": f"LLM 评审不可用 (错误: {last_error})",
            "error": last_error,
            "elapsed_ms": elapsed_ms,
            "ai_deduction": 0,
            "deduction_details": [],
        }

    def _build_review_input(self, commit: dict, diff_text: str,
                            source_context: Optional[dict[str, str]] = None) -> str:
        """构建发送给 opencode skill 的输入文本"""
        lines = [
            "## 提交信息",
            f"- SHA: {commit['sha']}",
            f"- 作者: {commit['author_name']} <{commit['author_email']}>",
            f"- 日期: {commit['date']}",
            f"- 提交信息: {commit['message']}",
            f"- 变更文件数: {len(commit.get('files', []))}",
            f"- 文件列表: {', '.join(commit.get('files', [])[:20])}" +
            (f" ... 等{len(commit['files'])}个" if len(commit.get('files', [])) > 20 else ""),
            "",
            "## 代码 Diff",
            "```diff",
            diff_text,
            "```",
        ]

        # 如果有源码上下文，追加到输入中
        if source_context:
            lines.append("")
            lines.append("## 源码上下文（变更文件的最新内容，帮助理解修改背景）")
            lines.append("")
            for filepath, content in source_context.items():
                # 根据文件扩展名选择代码块语言
                ext = filepath.rsplit(".", 1)[-1] if "." in filepath else ""
                lang_map = {"py": "python", "js": "javascript", "ts": "typescript",
                            "go": "go", "java": "java", "rs": "rust",
                            "md": "markdown", "yaml": "yaml", "yml": "yaml",
                            "json": "json", "sh": "bash", "sql": "sql"}
                lang = lang_map.get(ext.lower(), "")
                lines.append(f"### {filepath}")
                lines.append(f"```{lang}")
                lines.append(content)
                lines.append("```")
                lines.append("")

        return "\n".join(lines)

    def _call_opencode(self, input_text: str, sha_short: str) -> str:
        """调用 opencode CLI 执行 review skill。

        适配 opencode 1.17.x: opencode run "审查提示" --file 文件 --format json
        命令模板由 config.yaml opencode 段控制（command/subcommand/model_flag/model 等）。
        调用失败时 stderr 完整打印到日志方便排错。
        """
        # 构建审查提示词
        review_prompt = (
            "你是一个严格的专业代码审查员。请立即对附件文件中的提交进行代码审查，"
            "不要询问、不要等待、不要确认，直接输出审查结果。"
            "逐维度检查：安全性、正确性、性能、可读性、错误处理、测试覆盖、代码风格。"
            "每个发现必须包含 severity、category、comment、suggestion。"
            "只输出以下 JSON，不要其他内容："
            "{\"findings\":[{\"severity\":\"high|medium|low|info\","
            "\"category\":\"安全性|正确性|性能|可读性|测试|错误处理|代码风格\","
            "\"comment\":\"具体描述\",\"suggestion\":\"具体修改建议\"}],"
            "\"summary\":\"50-200字中文综述\"}"
        )

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", prefix=f"review_input_{sha_short}_",
            delete=False, encoding="utf-8", dir=str(self._tmp_dir)
        ) as tmp:
            tmp.write(input_text)
            input_file = tmp.name

        try:
            cmd = [self.command, self.oc_subcommand, review_prompt,
                   self.oc_input_flag, input_file,
                   "--format", "json"]

            # 可选：指定 model 和 agent
            if self.oc_model:
                cmd.extend([self.oc_model_flag, self.oc_model])
            if self.oc_agent:
                cmd.extend([self.oc_agent_flag, self.oc_agent])

            # 确保子进程 PATH 含 ~/.local/bin（cron/非交互 shell 缺少此路径）
            import os
            env = os.environ.copy()
            local_bin = str(Path.home() / ".local" / "bin")
            current_path = env.get("PATH", "")
            if local_bin not in current_path:
                env["PATH"] = f"{local_bin}:{current_path}"

            logger.info(f"[opencode] 执行: {' '.join(cmd)}")
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                encoding="utf-8",
                errors="replace",
                env=env,
            )

            stdout = (result.stdout or "").strip()
            stderr = (result.stderr or "").strip()

            if result.returncode != 0:
                logger.error(f"[opencode] 退出码 {result.returncode}\n"
                             f"  stderr: {stderr[:1000]}\n"
                             f"  stdout: {stdout[:500]}")
                raise RuntimeError(f"opencode 退出码 {result.returncode}: {stderr[:200]}")

            if not stdout:
                logger.error(f"[opencode] 返回空输出\n  stderr: {stderr[:1000]}")
                raise RuntimeError("opencode 返回空输出")

            logger.debug(f"[opencode] [{sha_short}] 输出长度: {len(stdout)} 字符")
            return stdout

        except subprocess.TimeoutExpired:
            raise RuntimeError(f"opencode 执行超时 ({self.timeout}s)")
        finally:
            try:
                Path(input_file).unlink(missing_ok=True)
            except Exception:
                pass



    def _parse_output(self, output: str, sha_short: str) -> dict:
        """解析 opencode 输出为结构化结果。

        支持三种输出格式（按优先级）：
          1. NDJSON 流（opencode --format json）：逐行提取 text 事件再解析
          2. 单行 JSON 对象
          3. Markdown 中包裹的 JSON 代码块
          4. 纯文本回退
        """
        import re

        # ── 1. NDJSON 流 ──
        lines = output.strip().split("\n")
        if len(lines) > 1 and all(l.strip().startswith("{") for l in lines if l.strip()):
            collected_texts = []
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "text":
                    text = event.get("part", {}).get("text", "")
                    if text:
                        collected_texts.append(text)
            if collected_texts:
                combined = "".join(collected_texts)
                logger.debug(f"[opencode] [{sha_short}] NDJSON: 提取 {len(collected_texts)} 段文本, 共 {len(combined)} 字符")
                # 尝试解析组合后的文本
                try:
                    return self._normalize(json.loads(combined))
                except json.JSONDecodeError:
                    pass
                # 不是 JSON，尝试从中提取 JSON 代码块
                json_match = re.search(r'```(?:json)?\s*\n(.*?)\n\s*```', combined, re.DOTALL)
                if json_match:
                    try:
                        return self._normalize(json.loads(json_match.group(1)))
                    except json.JSONDecodeError:
                        pass
                return {
                    "findings": [],
                    "summary": combined[:2000],
                    "raw_output": output[:3000],
                    "ai_deduction": 0,
                    "deduction_details": [],
                }

        # ── 2. 单行 JSON ──
        try:
            data = json.loads(output)
            return self._normalize(data)
        except json.JSONDecodeError:
            pass

        # ── 3. Markdown 代码块 ──
        json_match = re.search(r'```(?:json)?\s*\n(.*?)\n\s*```', output, re.DOTALL)
        if json_match:
            try:
                data = json.loads(json_match.group(1))
                return self._normalize(data)
            except json.JSONDecodeError:
                pass

        # ── 4. 纯文本回退 ──
        logger.warning(f"[opencode] [{sha_short}] 无法解析为 JSON，使用原始输出作为总结")
        return {
            "findings": [],
            "summary": output[:2000],
            "raw_output": output,
            "ai_deduction": 0,
            "deduction_details": [],
        }

    def _normalize(self, data: dict) -> dict:
        """规范化解析结果"""
        findings = data.get("findings", data.get("issues", []))
        normalized = []
        ai_deduction = 0
        deduction_details = []
        for f in findings:
            severity = str(f.get("severity", f.get("level", "info"))).lower()
            if severity not in ("high", "medium", "low", "info"):
                severity = "info"
            deduction = AI_DEDUCTION_MAP.get(severity, 0)
            suggestion = f.get("suggestion", "")
            if not suggestion:
                # 无建议时根据严重级别生成默认建议
                suggestion = {
                    "high": "此为高危问题，建议立即修复后再合并代码。",
                    "medium": "建议在本迭代内修复此问题。",
                    "low": "可在后续迭代中优化。",
                    "info": "",
                }.get(severity, "")
            norm_item = {
                "severity": severity,
                "category": f.get("category", f.get("type", "代码质量")),
                "comment": f.get("comment", f.get("description", f.get("message", ""))),
                "deduction": deduction,
                "suggestion": suggestion,
            }
            normalized.append(norm_item)
            ai_deduction += deduction
            deduction_details.append({
                "severity": severity,
                "category": norm_item["category"],
                "reason": norm_item["comment"],
                "deduction": deduction,
                "suggestion": suggestion,
            })
        return {
            "findings": normalized,
            "summary": data.get("summary", ""),
            "ai_deduction": ai_deduction,
            "deduction_details": deduction_details,
        }
