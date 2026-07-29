"""
Git 客户端模块
- 通过 subprocess 调用 git 命令
- 操作：fetch、获取提交列表、获取 diff
- 所有命令均带超时和错误处理
"""
from __future__ import annotations
import logging
import subprocess
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 默认 git 命令超时（秒）
DEFAULT_TIMEOUT = 120


class GitClient:
    """Git 客户端封装，所有操作基于本地仓库路径"""

    def __init__(self, repo_path: str):
        self.repo_path = Path(repo_path).resolve()
        if not (self.repo_path / ".git").exists():
            raise FileNotFoundError(f"不是有效的 git 仓库: {self.repo_path}")
        logger.debug(f"GitClient 初始化: {self.repo_path}")

    def _run(self, args: list[str], timeout: int = DEFAULT_TIMEOUT, capture: bool = True) -> subprocess.CompletedProcess:
        """执行 git 命令并处理错误"""
        cmd = ["git", "-C", str(self.repo_path)] + args
        cmd_str = " ".join(cmd)
        logger.debug(f"执行: {cmd_str}")

        try:
            result = subprocess.run(
                cmd,
                capture_output=capture,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                logger.error(f"git 命令失败 [{result.returncode}]: {cmd_str}\n{stderr}")
                raise RuntimeError(f"git 命令失败: {' '.join(args)}\n{stderr}")
            return result
        except subprocess.TimeoutExpired:
            logger.error(f"git 命令超时 ({timeout}s): {cmd_str}")
            raise RuntimeError(f"git 命令超时 ({timeout}s): {' '.join(args)}")
        except FileNotFoundError:
            logger.error("git 命令不可用，请确认已安装 git")
            raise RuntimeError("git 命令不可用，请确认已安装 git")

    def fetch(self, remote: str = "origin") -> int:
        """执行 git fetch，返回新增的 commit 数（估计值）"""
        t0 = time.perf_counter()

        before_refs = self._get_fetch_head() if False else None
        self._run(["fetch", remote, "--prune", "--quiet"], timeout=300)
        elapsed = time.perf_counter() - t0
        logger.info(f"git fetch [{remote}]: 完成, 耗时 {elapsed:.1f}s")

        # 尝试获取 fetch 前后的差异量（粗略估计）
        try:
            # 计算当前分支领先/落后
            branch = self._get_current_branch()
            behind = self._run(["rev-list", "--count", f"HEAD..{remote}/{branch}"])
            new_count = int(behind.stdout.strip())
            logger.info(f"git fetch [{remote}]: 远端新提交约 {new_count} 个")
            return new_count
        except Exception:
            logger.warning("无法确定远端新提交数量")
            return -1

    def pull(self, remote: str = "origin", branch: Optional[str] = None, ff_only: bool = True) -> int:
        """执行 git pull：拉取远端并合并/快进到本地当前分支，确保本地工作区代码同步更新

        Args:
            remote: 远端名称
            branch: 目标分支；为 None 时使用当前分支
            ff_only: True 时仅快进合并（不创建 merge commit，分叉/冲突时更安全地失败）

        Returns:
            本次拉取的新提交数（估计值；无法计算时返回 -1）
        """
        if branch is None:
            branch = self._get_current_branch()
        t0 = time.perf_counter()

        # 先 fetch 远端引用，用于估算新提交数
        self._run(["fetch", remote, "--prune", "--quiet"], timeout=300)

        new_count = -1
        try:
            behind = self._run(["rev-list", "--count", f"HEAD..{remote}/{branch}"])
            new_count = int(behind.stdout.strip())
            logger.info(f"git pull [{remote}/{branch}]: 远端新提交约 {new_count} 个")
        except Exception:
            logger.warning("无法确定远端新提交数量")

        # 执行 pull（fetch + 合并/快进），更新本地工作区代码
        args = ["pull", remote, branch]
        if ff_only:
            args.append("--ff-only")
        self._run(args, timeout=300)

        elapsed = time.perf_counter() - t0
        logger.info(f"git pull [{remote}/{branch}]: 本地更新完成, 拉取 {new_count} 个新提交, 耗时 {elapsed:.1f}s")
        return new_count

    def _get_current_branch(self) -> str:
        result = self._run(["rev-parse", "--abbrev-ref", "HEAD"])
        return result.stdout.strip()

    def _get_fetch_head(self) -> Optional[str]:
        try:
            result = self._run(["rev-parse", "FETCH_HEAD"])
            return result.stdout.strip()
        except Exception:
            return None

    def get_commits(
        self,
        since: str,
        until: str,
        authors: list[str],
        exclude_merges: bool = True,
        branch: str = "HEAD",
    ) -> list[dict]:
        """获取指定时间范围内的提交列表

        Args:
            since: 起始日期（YYYY-MM-DD）
            until: 结束日期（YYYY-MM-DD）
            authors: git author email 白名单
            exclude_merges: 是否排除 merge commit
            branch: 分支名

        Returns:
            [{sha, author_name, author_email, date, message, files[], stats}, ...]
        """
        t0 = time.perf_counter()
        logger.info(f"获取提交: {since}~{until}, 白名单 {len(authors)} 人, 排除merge={exclude_merges}")

        base_args = ["log", branch, f"--since={since}T00:00:00", f"--until={until}T23:59:59",
                     "--format=%H%n%an%n%ae%n%aI%n%s"]

        if exclude_merges:
            base_args.append("--no-merges")

        # 如果没有指定 authors 就不过滤
        if authors:
            # 多个 --author 标志为 OR 语义（git 原生支持），比单条 BRE \| 交替更兼容可靠
            # 参见 ACCEPTANCE.md §已知陷阱：多白名单人员只命中一人的问题
            for a in authors:
                base_args.append(f"--author={a}")

        result = self._run(base_args, timeout=60)
        output = result.stdout.strip()

        if not output:
            elapsed = time.perf_counter() - t0
            logger.info(f"获取提交: 无匹配提交, 耗时 {elapsed:.1f}s")
            return []

        commits = []
        lines = output.split("\n")
        # 每 5 行一条记录：hash, author_name, author_email, date, message
        i = 0
        while i + 4 < len(lines):
            sha = lines[i].strip()
            author_name = lines[i + 1].strip()
            author_email = lines[i + 2].strip()
            date = lines[i + 3].strip()
            message = lines[i + 4].strip()
            commits.append({
                "sha": sha,
                "author_name": author_name,
                "author_email": author_email,
                "date": date,
                "message": message,
            })
            i += 5

        # 获取每个提交的文件统计
        for c in commits:
            c["files"] = self._get_changed_files(c["sha"])
            c["stats"] = self._get_diff_stats(c["sha"])

        elapsed = time.perf_counter() - t0
        logger.info(f"获取提交: 共 {len(commits)} 条, 耗时 {elapsed:.1f}s")
        return commits

    def _get_changed_files(self, sha: str) -> list[str]:
        """获取某个提交的变更文件列表"""
        try:
            result = self._run(["diff-tree", "--no-commit-id", "--name-only", "-r", sha])
            return [f for f in result.stdout.strip().split("\n") if f]
        except Exception:
            return []

    def _get_diff_stats(self, sha: str) -> dict:
        """获取某个提交的 diff 统计（文件数、+行、-行）"""
        try:
            result = self._run(["diff-tree", "--no-commit-id", "--numstat", "-r", sha])
            lines = result.stdout.strip().split("\n")
            files_count = 0
            added = 0
            deleted = 0
            for line in lines:
                if not line:
                    continue
                parts = line.split("\t")
                if len(parts) >= 2:
                    files_count += 1
                    try:
                        added += int(parts[0]) if parts[0] != "-" else 0
                        deleted += int(parts[1]) if parts[1] != "-" else 0
                    except ValueError:
                        pass
            return {"files": files_count, "added": added, "deleted": deleted}
        except Exception:
            return {"files": 0, "added": 0, "deleted": 0}

    def get_diff(self, sha: str, max_lines: int = 3000) -> tuple[str, bool, int]:
        """获取某个提交的完整 diff

        Returns:
            (diff_text, is_truncated, total_lines)
        """
        t0 = time.perf_counter()
        result = self._run(["show", "--format=", sha], timeout=60)
        diff_text = result.stdout

        total_lines = len(diff_text.split("\n"))
        is_truncated = False

        if total_lines > max_lines:
            lines_list = diff_text.split("\n")
            diff_text = "\n".join(lines_list[:max_lines])
            diff_text += f"\n\n... [DIFF 已截断: 共 {total_lines} 行, 仅展示前 {max_lines} 行] ..."
            is_truncated = True

        elapsed = time.perf_counter() - t0
        logger.debug(f"获取 diff [{sha[:8]}]: {total_lines} 行, 截断={is_truncated}, 耗时 {elapsed:.1f}s")
        return diff_text, is_truncated, total_lines

    def get_file_content(self, sha: str, filepath: str, max_lines: int = 300) -> str:
        """获取某个提交中指定文件的内容（用于 AI 评审的源码上下文）

        Args:
            sha: 提交的 SHA
            filepath: 相对于仓库根目录的文件路径
            max_lines: 单文件截断上限（避免超长文件撑爆 prompt）

        Returns:
            文件内容文本，可能被截断
        """
        result = self._run(["show", f"{sha}:{filepath}"], timeout=30)
        content = result.stdout
        lines = content.split("\n")
        total = len(lines)

        if total > max_lines:
            content = "\n".join(lines[:max_lines])
            content += f"\n... [文件已截断: 共 {total} 行, 仅展示前 {max_lines} 行] ..."

        logger.debug(f"获取文件 [{sha[:8]}] {filepath}: {total} 行")
        return content

    def get_file_contents(self, sha: str, filepaths: list[str],
                          max_lines_per_file: int = 300, max_files: int = 10) -> dict[str, str]:
        """批量获取提交中多个文件的内容

        Args:
            sha: 提交的 SHA
            filepaths: 文件路径列表
            max_lines_per_file: 单文件截断上限
            max_files: 最多取几个文件（避免 prompt 过长）

        Returns:
            {filepath: content_text, ...}
        """
        result = {}
        for fp in filepaths[:max_files]:
            try:
                result[fp] = self.get_file_content(sha, fp, max_lines=max_lines_per_file)
            except Exception as e:
                logger.warning(f"无法获取文件内容 [{sha[:8]}] {fp}: {e}")
                result[fp] = f"[无法读取: {e}]"
        if len(filepaths) > max_files:
            logger.info(f"文件数 {len(filepaths)} 超过上限 {max_files}, 仅展示前 {max_files} 个")
        return result
