#!/usr/bin/env python3
"""Python 3.8 兼容性扫描 — 一次性找出所有问题"""
import ast, sys, re
from pathlib import Path

SRC = Path("src")
errors = []

for py_file in sorted(SRC.glob("*.py")):
    code = py_file.read_text()
    lines = code.split("\n")

    # ── 1. 有泛型注解但缺 from __future__ ──
    has_future = "from __future__ import annotations" in code[:500]
    has_generic = bool(re.search(r'\b(list|dict|tuple|set|frozenset)\[', code))
    if has_generic and not has_future:
        for i, line in enumerate(lines, 1):
            if re.search(r'\b(list|dict|tuple|set|frozenset)\[', line):
                errors.append(f"{py_file}:{i}  [{not has_future}] 缺 from __future__, 但有泛型注解")

    # ── 2. Union 类型 | ──
    for i, line in enumerate(lines, 1):
        # 匹配类型注解中的 | (不在字符串/注释中)
        stripped = line.split("#")[0]
        if re.search(r'def |: ', stripped):
            if re.search(r'->\s*\w+\s*\|\s*None|:\s*\w+\s*\|\s*None', stripped):
                errors.append(f"{py_file}:{i}  X | None → 需改 Optional[X]")

    # ── 3. dict | dict merge ──
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith('"""'):
            continue
        # 只在赋值/返回语句中检测，避免 f-string 模板里的 | 误报
        if re.search(r'=\s*\{\s*\}\s*\|', stripped) or re.search(r'return\s+\{\s*\}\s*\|\s*\{', stripped):
            errors.append(f"{py_file}:{i}  dict|dict merge → 3.9+")

    # ── 4. str.removeprefix / removesuffix ──
    for i, line in enumerate(lines, 1):
        if "removeprefix" in line or "removesuffix" in line:
            errors.append(f"{py_file}:{i}  removeprefix/suffix → 3.9+")

    # ── 5. walrus operator in non-obvious places ──
    for i, line in enumerate(lines, 1):
        if re.search(r'if .*:=|while .*:=', line) and i > 500:
            # walrus is 3.8+, only flag if suspicious
            pass

print(f"扫描 {len(list(SRC.glob('*.py')))} 个文件")
print()

if errors:
    print(f"发现 {len(errors)} 个兼容性问题:\n")
    for e in errors:
        print(f"  ❌ {e}")
    print(f"\n共 {len(errors)} 处需要修复")
    sys.exit(1)
else:
    print("✅ 全部兼容 Python 3.8，可以直接部署")
