#!/usr/bin/env python3
"""
Mock OpenCode CLI — 模拟 opencode 命令的 AI 评审行为

支持:
  opencode --version                          → 输出版本号
  opencode run --skill-dir <dir> --input-file <file>  → 读取输入，智能分析后返回 JSON

行为:
  - 解析输入中的提交信息和 diff 内容
  - 按 review_spec.md 的维度逐项检查
  - 根据实际 diff 内容生成针对性的 findings
  - 输出 JSON 格式结果（直接 JSON 输出，非 markdown 包裹）
"""

import json
import re
import sys
from pathlib import Path


def analyze_commit(input_text: str) -> dict:
    """分析提交内容，返回评审结果"""
    findings = []

    # ── 提取提交信息 ──
    message = ""
    files_list = ""
    author_name = ""
    diff_content = ""
    source_context_map = {}  # {filepath: content}

    msg_match = re.search(r'- 提交信息:\s*(.+)', input_text)
    if msg_match:
        message = msg_match.group(1)

    author_match = re.search(r'- 作者:\s*(.+?)\s*<', input_text)
    if author_match:
        author_name = author_match.group(1)

    files_match = re.search(r'- 文件列表:\s*(.+)', input_text)
    if files_match:
        files_list = files_match.group(1)

    # 提取 diff 内容（在 ```diff 和 ``` 之间）
    diff_match = re.search(r'```diff\s*\n(.*?)\n```', input_text, re.DOTALL)
    if diff_match:
        diff_content = diff_match.group(1)

    # 提取源码上下文（在 "## 源码上下文" 之后，格式 ### filepath\n```lang\ncontent\n```）
    if '## 源码上下文' in input_text:
        ctx_blocks = re.findall(
            r'### (.+?)\n```[a-z]*\n(.*?)\n```',
            input_text[input_text.index('## 源码上下文'):], re.DOTALL
        )
        for filepath, content in ctx_blocks:
            source_context_map[filepath.strip()] = content

    # ── 1. 安全性检查 ──
    secret_patterns = [
        (r'password\s*[:=]\s*["\']', '疑似硬编码密码'),
        (r'API_KEY\s*[:=]\s*["\']', '疑似硬编码 API 密钥'),
        (r'AKIA[0-9A-Z]{16}', '疑似 AWS Access Key'),
        (r'-----BEGIN.*PRIVATE KEY-----', '疑似私钥泄露'),
        (r'secret\s*[:=]\s*["\']', '疑似硬编码 secret'),
    ]
    found_secrets = []
    for pattern, desc in secret_patterns:
        if re.search(pattern, diff_content, re.IGNORECASE):
            found_secrets.append(desc)

    if found_secrets:
        findings.append({
            "severity": "high",
            "category": "安全性",
            "comment": f"AI 评审发现潜在安全风险: {', '.join(found_secrets)}。",
            "deduction": 15,
            "suggestion": "严禁在代码中硬编码敏感信息。请改用环境变量（os.environ）、密钥管理服务（Vault/KMS）或 CI/CD 安全变量注入。对已泄露的密钥应立即轮换。"
        })

    # ── 2. 错误处理检查 ──
    if re.search(r'open\(|read\(|write\(|requests\.|fetch\(|db\.|\.execute\(', diff_content):
        if not re.search(r'try|except|\.get\(.*,\s*None\)|with\s+\w+\s+as', diff_content):
            findings.append({
                "severity": "medium",
                "category": "错误处理",
                "comment": "发现外部调用（文件/数据库/网络）但缺少显式的异常处理（try/except）。",
                "deduction": 8,
                "suggestion": "对所有外部 I/O 操作添加 try/except 块捕获具体异常类型（如 IOError、ConnectionError），并提供有意义的错误信息或降级策略。"
            })

    # ── 3. 可读性检查 ──
    # 检查过长的函数
    lines_added = len([l for l in diff_content.split('\n') if l.startswith('+') and not l.startswith('+++')])
    if lines_added > 200:
        findings.append({
            "severity": "medium",
            "category": "可读性",
            "comment": f"单次提交新增 {lines_added} 行代码，远超合理规模。",
            "deduction": 8,
            "suggestion": f"将 {lines_added} 行变更拆分为多个独立提交，每个提交聚焦单一功能点或模块，便于 code review 和问题追溯。"
        })

    # ── 4. 命名检查 ──
    single_letter_vars = re.findall(r'\b([a-zA-Z])\s*=', diff_content)
    if len(set(single_letter_vars)) >= 3:
        findings.append({
            "severity": "low",
            "category": "可读性",
            "comment": "发现较多单字母变量名，降低代码可读性。",
            "deduction": 3,
            "suggestion": "使用有意义的变量名替代单字母命名（如用 user_count 替代 n，用 file_path 替代 f）。"
        })

    # ── 5. 正确性检查 ──
    if re.search(r'\.execute\(.*\+|\.execute\(.*f["\']|\.execute\(.*%', diff_content):
        findings.append({
            "severity": "high",
            "category": "安全性",
            "comment": "发现疑似 SQL 字符串拼接，可能存在 SQL 注入风险。",
            "deduction": 15,
            "suggestion": "严禁使用字符串拼接构造 SQL。请改用参数化查询（如 ? 占位符 + 参数元组），或使用 ORM 提供的安全查询接口。"
        })

    if 'threading' in diff_content and 'join()' not in diff_content:
        findings.append({
            "severity": "medium",
            "category": "正确性",
            "comment": "涉及多线程编程但未显式等待线程结束（thread.join），可能导致竞态条件或资源泄漏。",
            "deduction": 8,
            "suggestion": "确保所有启动的线程都通过 join() 等待结束，或使用 concurrent.futures.ThreadPoolExecutor 管理线程生命周期。"
        })

    # ── 6. 测试覆盖 ──
    test_files = re.findall(r'test[s]?[/\\]|[tT]est_|_test\.|\bspec\.', files_list)
    src_files_in_src = [f for f in files_list.split(',') if f.strip().startswith('src/')]
    if src_files_in_src and not test_files:
        findings.append({
            "severity": "medium",
            "category": "测试",
            "comment": f"本次改动了 {len(src_files_in_src)} 个源码文件但未包含测试文件。",
            "deduction": 8,
            "suggestion": f"为 src/ 下的改动添加对应的单元测试，覆盖主要逻辑路径和边界条件。测试文件应遵循项目命名规范（如 test_*.py）。"
        })

    # ── 7. 代码风格 ──
    if re.search(r'TODO|FIXME|HACK|XXX', diff_content):
        findings.append({
            "severity": "low",
            "category": "代码风格",
            "comment": "代码中包含 TODO/FIXME/HACK 等技术债务标记。",
            "deduction": 3,
            "suggestion": "在合并前解决这些标记所指的问题，或创建对应的 issue 跟踪并提供明确的完成计划。"
        })

    # ── 8. 性能检查 ──
    if re.search(r'for\s+\w+\s+in\s+\w+.*\.execute\(', diff_content):
        findings.append({
            "severity": "medium",
            "category": "性能",
            "comment": "疑似 N+1 查询模式（在循环中执行数据库查询），可能导致性能瓶颈。",
            "deduction": 8,
            "suggestion": "将循环内的单条查询合并为批量查询（如 WHERE id IN (...)），或使用 JOIN 一次性获取关联数据。"
        })

    # ── 9. 源码上下文检查（基于完整文件内容） ──
    if source_context_map:
        for fpath, content in source_context_map.items():
            lines_count = content.count('\n')
            # 文件过大
            if lines_count > 500:
                findings.append({
                    "severity": "low",
                    "category": "可读性",
                    "comment": f"文件 {fpath} 共 {lines_count} 行，超过 500 行建议拆分。",
                    "deduction": 3,
                    "suggestion": f"考虑将 {fpath} 按职责拆分为多个模块/类文件，提高可维护性。"
                })
            # 检查存在 try 但没有具体异常类型
            if re.search(r'\btry\b', content) and not re.search(r'except\s+\w+Error|except\s+\w+Exception', content):
                findings.append({
                    "severity": "low",
                    "category": "错误处理",
                    "comment": f"文件 {fpath} 使用了裸露的 except，可能吞掉意外异常。",
                    "deduction": 3,
                    "suggestion": "使用具体的异常类型（如 except ValueError）替代 bare except，避免隐藏程序错误。"
                })

    # ── 生成总结 ──
    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for f in findings:
        severity_counts[f["severity"]] = severity_counts.get(f["severity"], 0) + 1

    if not findings:
        summary = f"AI 评审完成：本次提交由 {author_name or '未知'} 提交，代码质量整体良好。未发现明显问题，建议进行人工复审确认。"
    else:
        parts = [f"本次提交由 {author_name or '未知'} 提交，AI 评审发现 {len(findings)} 个问题。"]
        if severity_counts["high"]:
            parts.append(f"高危 {severity_counts['high']} 项，需立即处理。")
        if severity_counts["medium"]:
            parts.append(f"中危 {severity_counts['medium']} 项，建议本迭代修复。")
        if severity_counts["low"]:
            parts.append(f"低危 {severity_counts['low']} 项，可后续改进。")

        # 添加各发现类别的汇总
        categories = set(f["category"] for f in findings)
        parts.append(f"涉及维度: {'、'.join(sorted(categories))}。")
        summary = " ".join(parts)

    # 如果 diff 超过 3000 行，注明截断
    diff_lines = diff_content.count('\n')
    if diff_lines > 2500:
        summary += " 注意：diff 行数较多，可能存在截断，审查可能不完整。"

    return {
        "findings": findings[:8],  # 最多 8 条发现
        "summary": summary[:300],
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: opencode <command> [options]", file=sys.stderr)
        sys.exit(1)

    command = sys.argv[1]

    # ── --version ──
    if command == "--version":
        print("mock-opencode v1.0.0 (simulated AI review)")
        sys.exit(0)

    # ── run --skill-dir <dir> --input-file <file> ──
    if command == "run":
        skill_dir = None
        input_file = None
        i = 2
        while i < len(sys.argv):
            if sys.argv[i] == "--skill-dir" and i + 1 < len(sys.argv):
                skill_dir = sys.argv[i + 1]
                i += 2
            elif sys.argv[i] == "--input-file" and i + 1 < len(sys.argv):
                input_file = sys.argv[i + 1]
                i += 2
            else:
                i += 1

        if not input_file:
            print('{"error": "缺少 --input-file 参数"}', file=sys.stderr)
            sys.exit(1)

        # 读取输入文件
        try:
            with open(input_file, "r", encoding="utf-8") as f:
                input_text = f.read()
        except FileNotFoundError:
            print(f'输入文件不存在: {input_file}', file=sys.stderr)
            sys.exit(1)

        # 如果提供了 skill_dir，模拟读取 spec 文件的行为
        if skill_dir and Path(skill_dir).exists():
            # 检查 skill 目录中的 prompt.md
            prompt_file = Path(skill_dir) / "prompt.md"
            if prompt_file.exists():
                pass  # 在实际 opencode 中会读取 prompt 作为系统提示

        # 执行分析
        result = analyze_commit(input_text)

        # 直接输出 JSON（_parse_output 会先尝试直接 JSON 解析）
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0)

    print(f"未知命令: {command}", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
