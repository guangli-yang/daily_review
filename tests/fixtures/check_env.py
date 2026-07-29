#!/usr/bin/env python3
"""
目标机环境检查脚本
用法: python3 check_env.py
"""
import subprocess, sys, os, socket

def run(cmd, shell=False):
    try:
        r = subprocess.run(cmd, shell=shell, capture_output=True, text=True, timeout=10)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return -1, str(e)

OK = "✅"
NO = "❌"
WARN = "⚠️ "
results = []

def check(name, ok, detail=""):
    icon = OK if ok else WARN if ok is None else NO
    results.append((ok, name, detail))
    print(f"  {icon} {name}")
    if detail:
        for line in detail.split("\n")[:5]:
            print(f"       {line}")

print("=" * 55)
print("  环境检查 — Git Commit Quality Review")
print("=" * 55)
print()

# ── 1. Python 版本 ──
ver = sys.version_info
check("Python >= 3.10", ver >= (3,10),
      f"当前: Python {ver.major}.{ver.minor}.{ver.micro}  ({sys.executable})")

# ── 2. Git ──
code, out = run(["git", "--version"])
check("Git 已安装", code == 0, out)

# ── 3. opencode CLI ──
code, out = run(["opencode", "--version"])
check("OpenCode CLI 已安装", code == 0,
      out if code == 0 else "未找到 opencode 命令，请安装: https://github.com/opencode-ai/opencode")

# ── 4. Python 依赖 ──
deps = ["yaml", "requests", "flask", "apscheduler"]
for dep in deps:
    code, out = run([sys.executable, "-c", f"import {dep}"])
    check(f"pip 包: {dep}", code == 0,
          "" if code == 0 else f"请运行: pip install {dep}")

# ── 5. SMTP 25端口可达 ──
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(3)
    s.connect(("smtp.internal.example.com", 25))
    s.close()
    check("SMTP 25 端口可达 (smtp.internal.example.com)", True)
except Exception:
    check("SMTP 25 端口", None,
          "smtp.internal.example.com:25 不可达（请确认实际 SMTP 地址并修改 config.yaml）")

# ── 6. 磁盘写入权限 ──
try:
    fp = "/tmp/daily_review_write_test"
    with open(fp, "w") as f: f.write("ok")
    os.unlink(fp)
    check("磁盘写入权限", True)
except Exception as e:
    check("磁盘写入权限", False, str(e))

# ── 汇总 ──
print()
print("=" * 55)
ok_count   = sum(1 for r in results if r[0] is True)
warn_count = sum(1 for r in results if r[0] is None)
fail_count = sum(1 for r in results if r[0] is False)
print(f"  通过: {ok_count}  警告: {warn_count}  失败: {fail_count}")
print("=" * 55)

if fail_count > 0:
    print("\n  ❌ 存在失败项，请先解决后再部署。")
elif warn_count > 0:
    print("\n  ⚠️  存在警告项，可部署但部分功能受限。")
else:
    print("\n  ✅ 环境就绪，可部署。")
