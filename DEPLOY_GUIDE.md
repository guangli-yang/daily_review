# Git Commit Quality Review — 部署配置与使用手册

## 1. 环境要求

| 组件 | 最低版本 | 检查命令 |
|------|---------|---------|
| Python | 3.10+ | `python3 --version` |
| Git | 2.x | `git --version` |
| OpenCode CLI | 最新 | `opencode --version` |
| SMTP 中继 | 端口 25 | `telnet <smtp_host> 25` |

### 手动逐项确认

```bash
python3 --version      # 需 >= 3.10
git --version          # 需已安装
opencode --version     # 需已安装
telnet <你的smtp地址> 25   # 连上即可，Ctrl+] 再 quit 退出
```

---

## 2. Python 依赖

`run` 模式只依赖两个包：

```bash
pip install PyYAML requests
```

验证：

```bash
python3 -c "import yaml, requests; print('依赖OK')"
```

> `flask` 和 `apscheduler` 已改为可选依赖，仅 `serve` 模式需安装。推荐用 cron 定时，不需要它们。

---

## 3. 移植文件清单

从开发机拷到目标机，保持目录结构不变：

```
daily_review/
├── config.yaml          # 【待编辑】配置文件
├── requirements.txt
├── README.md            # 项目说明
├── DEPLOY_GUIDE.md      # 部署与使用手册（本文档，随包提供）
├── skills/
│   └── code-review/
│       └── prompt.md    # AI 评审提示词
├── specs/
│   └── review_spec.md   # 评审维度规格
└── src/
    ├── __init__.py
    ├── cli.py
    ├── config.py
    ├── logging_setup.py
    ├── git_client.py
    ├── business_calendar.py
    ├── scanner.py
    ├── state.py
    ├── static_checks.py
    ├── opencode_review.py
    ├── report.py
    ├── report_templates.py
    ├── archive.py
    ├── notifier.py
    └── scheduler.py
```

**不拷的文件**：`tests/`、`.venv/`、`.git/`、`AGENTS.md`、`compat_check.py`。

---

## 4. 配置 config.yaml（6 项必改）

```yaml
git:
  repo_path: "/data/projects/your-project"    # ← 改：仓库路径

review:
  authors:                                     # ← 改：白名单邮箱
    - "zhangsan@yourcompany.com"

email:
  smtp_host: "smtp.yourcompany.com"           # ← 改：SMTP 地址
  from_addr: "code-review@yourcompany.com"     # ← 改：发件人
  to_addrs:                                    # ← 改：收件人
    - "tech-lead@yourcompany.com"

holidays:                                      # ← 改：实际节假日
  - "2026-10-01"
```

opencode 段已指向 `"./skills/code-review"` 和 `"./specs/review_spec.md"`，只要目录结构没变就不用改。

---

## 5. 使用方式

### 5.1 手动执行

```bash
cd /path/to/daily_review

# 单次执行
python3 -m src.cli run

# DEBUG 模式
python3 -m src.cli run --debug

# 写日志
python3 -m src.cli run -l /var/log/review.log
```

### 5.2 cron 定时（推荐）

```bash
crontab -e
```

写入：

```bash
30 9 * * 1-5 cd /path/to/daily_review && python3 -m src.cli run
```

每周一到五 9:30 自动执行，包括 `git pull` → 扫描 → 评审 → 发邮件。

### 5.3 查看状态

```bash
python3 -m src.cli status
```

---

## 6. 工作流程

```
cron 触发
  → git pull（拉取最新远端提交并合并到本地）
  → 计算上一个工作日（跳过周末 + 节假日）
  → 防重复检查（.review_state.json，同一天不重发）
  → 扫描提交（白名单 + 排除 merge + 截断上限）
  → 逐提交评审:
       ├── 获取 diff + 源码上下文
       ├── 静态检查（格式 / 规模 / 测试 / 密钥）
       └── AI 评审（opencode run --skill-dir ...）
  → 报告聚合（评分 + 评级）
  → 归档落盘（JSON + Markdown）
  → 发送邮件（HTML 格式，统一模版）
  → 更新状态（仅发送成功后写入）
```

---

## 7. 验证移植成功

```bash
# 1. 检查配置
python3 -c "from src.config import load_config; load_config('config.yaml'); print('OK')"

# 2. 检查仓库可达
python3 -c "from src.git_client import GitClient; g = GitClient('/你的仓库路径'); print('分支:', g._get_current_branch())"

# 3. 检查 opencode
opencode --version

# 4. 试运行
python3 -m src.cli run --debug 2>&1 | head -50

# 5. 正式运行
python3 -m src.cli run
```

---

## 8. 自定义

- 编辑 `specs/review_spec.md` → 调整 AI 关注的评审维度
- 编辑 `skills/code-review/prompt.md` → 调整 AI 输出格式和指令
- 修改 `src/report_templates.py` → 调整报告/邮件样式（不会乱）

---

## 9. 常见问题

| 问题 | 排查 |
|------|------|
| 邮件发送失败 | `telnet <smtp_host> 25` 确认端口可达 |
| 扫描不到提交 | 检查 `review.authors` 是否匹配 `git log --author` |
| opencode 不可用 | 仅执行静态检查，AI 跳过，邮件仍正常发送 |
| 同一天跑了两次 | `.review_state.json` 已记录，第二次直接跳过 |
| 缺少 flask/apscheduler | 不需要，run 模式不依赖它们 |

---

*文档生成于 2026-07-20*
