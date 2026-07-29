# Daily Review — Git Commit Quality Review

> 基于本地 Git 仓库自动检索工作日的代码提交，结合静态规则 + AI（OpenCode Skill）进行质量评审，生成可视化报告并通过 SMTP 发送邮件。

[![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 目录

- [功能概述](#功能概述)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
- [安装与依赖](#安装与依赖)
- [配置文件说明](#配置文件说明)
- [CLI 使用方式](#cli-使用方式)
- [评审维度](#评审维度)
- [项目结构](#项目结构)
- [部署指南](#部署指南)
- [验收测试](#验收测试)
- [常见问题](#常见问题)

---

## 功能概述

| 能力 | 说明 |
|------|------|
| **自动日期计算** | 自动识别上一个工作日，跳过周末 + 可配置节假日 |
| **精准白名单** | 按 Git author email 过滤提交，仅评审指定开发者的代码 |
| **多维度静态检查** | 提交规模、测试覆盖、密钥扫描、提交信息格式等 |
| **AI 深度评审** | 集成 OpenCode CLI，从正确性、安全性、性能等 8 个维度进行智能分析 |
| **HTML 邮件报告** | 统一模板输出，包含评级、评分、静态检查结果和 AI 发现 |
| **归档落盘** | 评审结果以 JSON + Markdown 格式归档，便于历史追溯 |
| **防重复幂等** | 基于日期的状态记录，同一天不重复发送 |
| **降级策略** | AI 服务不可用时自动降级为纯静态检查，不影响流程完整性 |

---

## 系统架构

```
cron / 手动触发
    │
    ▼
┌─────────────┐    ┌────────────────┐    ┌──────────────┐
│  Git Client  │───▶│ BusinessCalendar│───▶│  ReviewState  │
│ (git pull)   │    │ (工作日计算)     │    │ (幂等防重复)   │
└─────────────┘    └────────────────┘    └──────────────┘
                                                 │
                                                 ▼
┌─────────────┐    ┌────────────────┐    ┌──────────────┐
│   Scanner    │◀───│   Git Commits   │    │ StaticChecker │
│ (提交扫描)    │    │ (diff + context)│    │ (规则检查)     │
└─────────────┘    └────────────────┘    └──────────────┘
       │                                        │
       ▼                                        ▼
┌─────────────────┐    ┌──────────────┐    ┌──────────────┐
│ OpenCodeReviewer │───▶│    Report     │───▶│  EmailNotifier│
│ (AI 智能评审)     │    │ (聚合 & 评级)  │    │ (SMTP 发送)   │
└─────────────────┘    └──────────────┘    └──────────────┘
                                 │
                                 ▼
                        ┌──────────────┐
                        │ ReportArchiver│
                        │ (JSON + MD)   │
                        └──────────────┘
```

**处理流程（9 步）：**

1. `git pull` — 拉取远端最新提交并合并到本地
2. `BusinessCalendar` — 计算上一个工作日
3. `ReviewState` — 检查防重复状态
4. `Scanner` — 按白名单 + 排除 merge 扫描提交
5. `StaticChecker` — 逐提交执行静态规则
6. `OpenCodeReviewer` — 调用 OpenCode Skill 进行 AI 深度分析
7. `Report` — 聚合结果，输出评分与评级
8. `ReportArchiver` — 归档为 JSON + Markdown
9. `EmailNotifier` — SMTP 明文发送 HTML 报告

---

## 快速开始

```bash
# 1. 克隆项目
git clone git@github.com:guangli-yang/daily_review.git
cd daily_review

# 2. 安装依赖
pip install PyYAML requests

# 3. 编辑配置（至少修改 git.repo_path 和 email 相关项）
vim config.yaml

# 4. 试运行
python -m src.cli run --debug

# 5. 加入 cron 定时任务
# 30 9 * * 1-5 cd /path/to/daily_review && python -m src.cli run
```

---

## 安装与依赖

### 环境要求

| 组件 | 最低版本 | 检查命令 |
|------|---------|---------|
| Python | 3.8+ | `python --version` |
| Git | 2.x | `git --version` |
| OpenCode CLI | 最新 | `opencode --version` |
| SMTP 中继 | — | `telnet <smtp_host> 25` |

### Python 依赖

```text
PyYAML >= 6.0    # YAML 配置解析
requests >= 2.28 # HTTP 请求（预留）
```

> `flask` 和 `apscheduler` 为可选依赖，仅 `serve` 模式需要。

---

## 配置文件说明

所有行为由单一 `config.yaml` 驱动，支持 `${ENV:VAR_NAME}` 环境变量注入。

### 必改项

| 配置路径 | 说明 | 示例 |
|----------|------|------|
| `git.repo_path` | 本地仓库路径 | `/data/projects/my-project` |
| `review.authors` | 人员白名单（git author email） | `developer@company.com` |
| `email.smtp_host` | SMTP 服务器地址 | `smtp.company.com` |
| `email.from_addr` | 发件人地址 | `code-review@company.com` |
| `email.to_addrs` | 收件人列表 | `tech-lead@company.com` |
| `holidays` | 节假日列表 (YYYY-MM-DD) | `2026-10-01` |

### 核心配置段

| 段 | 功能 |
|----|------|
| `git` | 仓库路径、远端名称、自动 fetch |
| `review` | 作者白名单、diff 截断上限、时区 |
| `static_checks` | 启用规则、阈值、密钥模式 |
| `opencode` | CLI 路径、超时、重试、模型配置 |
| `email` | SMTP 地址端口、收件人、发送策略 |
| `trigger` | 运行模式：manual / poll / webhook |
| `archive` | 归档开关和目录 |
| `holidays` | 非工作日日期列表 |

---

## CLI 使用方式

```bash
# 查看帮助
python -m src.cli --help

# 手动执行一次评审（默认命令）
python -m src.cli run

# 使用自定义配置文件
python -m src.cli run -c /path/to/config.yaml

# DEBUG 模式（输出详细日志）
python -m src.cli run --debug

# 日志写入文件
python -m src.cli run -l /var/log/review.log

# 启动常驻服务（poll / webhook 模式）
python -m src.cli serve

# 查看评审状态
python -m src.cli status
```

### Cron 定时调度（推荐）

```bash
# 每周一至五 9:30 自动执行
30 9 * * 1-5 cd /path/to/daily_review && python -m src.cli run
```

---

## 评审维度

### 静态检查规则

| 规则 | 说明 |
|------|------|
| `commit_size` | 单提交文件数/行数超限检查 |
| `require_test` | 源码改动必须包含对应测试文件 |
| `secret_scan` | 密钥、密码、Token 等敏感信息扫描 |
| `commit_message_format` | Conventional Commits 格式校验（可选） |

### AI 评审维度（8 个维度）

| 维度 | 关注点 |
|------|--------|
| 正确性 | 业务逻辑、边界条件、空引用、类型安全、并发 |
| 安全性 | 注入、输入验证、敏感数据、权限、信息泄漏 |
| 性能 | 重复计算、索引、N+1 查询、内存泄漏 |
| 可读性 | 命名、函数长度、嵌套、注释、魔法数字 |
| 错误处理 | 外部调用处理、诊断信息、重试降级 |
| 测试 | 覆盖率、边界条件、Mock 合理性 |
| 代码风格 | 命名规范、缩进、注释代码 |
| 依赖影响 | 新依赖、兼容性、配置迁移 |

每个发现按严重级别分为：`high` / `medium` / `low` / `info`。

---

## 项目结构

```
daily_review/
├── config.yaml              # 配置文件（核心入口）
├── requirements.txt         # Python 依赖
├── README.md                # 项目说明（本文档）
├── DEPLOY_GUIDE.md          # 部署详细指南
├── ACCEPTANCE.md            # 端到端验收标准
├── compat_check.py          # Python 兼容性检查
├── conftest.py              # pytest 配置
│
├── src/                     # 源代码
│   ├── cli.py               # 命令行入口（run/serve/status）
│   ├── config.py            # 配置加载与校验
│   ├── logging_setup.py     # 日志初始化
│   ├── git_client.py        # Git 操作封装
│   ├── business_calendar.py # 工作日计算
│   ├── scanner.py           # 提交扫描与过滤
│   ├── state.py             # 状态管理（幂等）
│   ├── static_checks.py     # 静态检查引擎
│   ├── opencode_review.py   # OpenCode AI 评审集成
│   ├── report.py            # 报告聚合与评级
│   ├── report_templates.py  # 报告/邮件模板
│   ├── archive.py           # 报告归档
│   ├── notifier.py          # SMTP 邮件发送
│   └── scheduler.py         # serve 模式调度
│
├── specs/                   # 评审规格
│   └── review_spec.md       # AI 评审维度定义
│
├── skills/                  # OpenCode Skill
│   └── code-review/
│       └── prompt.md        # AI 评审提示词
│
└── tests/                   # 测试
    ├── acceptance/          # 端到端验收测试
    │   ├── run_acceptance.py # 验收执行器
    │   ├── fake_opencode.sh  # Mock OpenCode
    │   └── smtp_sink.py      # SMTP 捕获器
    └── fixtures/            # 测试固件
```

---

## 部署指南

详细部署文档见 [DEPLOY_GUIDE.md](./DEPLOY_GUIDE.md)，核心步骤：

1. 将 `src/`、`skills/`、`specs/`、`config.yaml`、`requirements.txt` 拷贝至目标机
2. `pip install PyYAML requests`
3. 编辑 `config.yaml` 中 6 项必改配置
4. 验证：`python -m src.cli run --debug`
5. 配置 cron 定时调度

---

## 验收测试

项目提供完整的离线端到端验收测试，无需真实 AI 服务或邮件网关：

```bash
# 运行验收（7 个场景，全部 PASS 即验收通过）
python tests/acceptance/run_acceptance.py

# 单元测试
python -m pytest -q

# 兼容性检查
python compat_check.py
```

验收覆盖场景：主流程、AI 降级、幂等防重复、空提交、配置校验、环境变量注入、多作者匹配。

详细验收标准见 [ACCEPTANCE.md](./ACCEPTANCE.md)。

---

## 常见问题

<details>
<summary><b>邮件发送失败怎么办？</b></summary>

确认 SMTP 端口可达：`telnet <smtp_host> 25`。本工具使用标准 SMTP 端口 25 明文发送。
</details>

<details>
<summary><b>扫描不到任何提交？</b></summary>

检查 `review.authors` 中的 email 是否与 `git log --author` 输出匹配。注意 `git log` 的 `--author` 参数支持多 `--author` 标志做 OR 语义。
</details>

<details>
<summary><b>OpenCode 不可用会怎样？</b></summary>

系统自动降级为纯静态检查模式，AI 评审跳过，邮件仍然正常发送，不会中断流程。
</details>

<details>
<summary><b>同一天意外跑了两次？</b></summary>

不会。`.review_state.json` 记录已发送日期，第二次执行会直接跳过。
</details>

<details>
<summary><b>如何调整 AI 评审的关注点？</b></summary>

编辑 `specs/review_spec.md` 调整评审维度和标准，编辑 `skills/code-review/prompt.md` 调整 AI 输出指令。
</details>

---

## License

MIT © guangli-yang
