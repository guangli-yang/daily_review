# 端到端验收标准（ACCEPTANCE）

> 本文档定义 `daily_review` 的标准化端到端验收流程。每次需要验收时，按本文的
> **判定标准** 执行 `tests/acceptance/run_acceptance.py`，全部场景 PASS 即视为验收通过。

## 1. 目的与适用范围

覆盖从「git 扫描 → 工作日判断 → 静态检查 → AI 评审 → 报告 → 归档 → 邮件 → 状态」
的完整链路，并验证关键非功能属性：**AI 降级、幂等防重复、空提交、配置校验、环境变量注入、
多白名单人员匹配**。

代码改动（新增/修复/重构 `src/` 下任何模块）后，都应跑一遍本验收。

## 2. 前置条件

| 项 | 要求 | 验证命令 |
|----|------|----------|
| Python | ≥ 3.8（兼容目标 3.8） | `python --version` |
| git | 已安装 | `git --version` |
| 依赖 | `yaml`、`requests` 已装（建议用项目 `.venv`） | `python -c "import yaml, requests"` |
| opencode | **不要求**（验收用 mock 替身） | — |

> 说明：验收通过内置 `fake_opencode.sh`（mock）与 `smtp_sink.py`（本地 SMTP 捕获）
> 实现完全离线、无副作用的端到端验证，不依赖真实 AI 服务与邮件网关。

## 3. 一键执行

```bash
cd /home/ygl/ai_project/daily_review
source .venv/bin/activate            # 如未使用 venv 可省略
python tests/acceptance/run_acceptance.py
# 保留工作目录便于排查：
python tests/acceptance/run_acceptance.py --keep
```

- 退出码 `0` = 全部通过；`1` = 存在失败；`2` = 环境/启动异常。
- 验收目标工作日 = 运行当天的「上一个工作日」，仓库提交自动按该日构造，无需手改日期。
- 每个场景的 CLI 完整输出保存在 `<work-dir>/<场景>/run.log`，失败时据此排查。

## 4. 验收场景与判定标准

| 场景 | 说明 | 关键配置/输入 | PASS 判定标准 |
|------|------|--------------|---------------|
| **A 主流程** | AI 评审成功路径 | mock opencode=ok；alice 有「规范+测试」与「问题+密钥」两提交；bob 提交被过滤 | ①退出码=0 ②邮件增量=1 ③归档 JSON 存在且 `total_commits>=1` ④至少一条 `ai_success=true` ⑤静态检查检出 `secret_scan` 失败 ⑥状态文件 `sent_dates` 含目标工作日 |
| **C 幂等** | 同工作日重跑 | 复用 A 的目录与状态文件，再次 `run` | ①退出码=0 ②邮件增量=**0**（不重复发信）③日志含「已发送过报告，跳过」 |
| **B 降级** | opencode 调用失败 | mock opencode=fail（`retries=0`） | ①退出码=0（降级不应致失败）②邮件增量=1 ③归档中至少一条 `ai_success=false`（降级生效） |
| **D 空提交** | 白名单作者当日无提交 | 仓库仅含非白名单 bob 提交 | ①退出码=0 ②邮件增量=1 ③归档 `total_commits=0`（生成空摘要仍发信） |
| **E 配置校验** | 缺必填项 | `email.smtp_host` 为空 | ①退出码≠0 ②日志含「配置校验失败」 |
| **F 环境变量** | `${ENV:VAR}` 注入 | `smtp_host/port` 用 `${ENV:...}` 并提供环境变量 | ①退出码=0 ②邮件增量=1（变量正确解析） |
| **G 多作者** | 多个白名单人员同时提交 | 两个白名单 alice+carol 各有提交，非白名单 bob 存在 | ①退出码=0 ②邮件增量=1 ③`total_commits>=3`（alice×2 + carol×1）④alice 和 carol 均在结果中 ⑤bob@outside.com 不在结果中 |

> 注意：所有场景均 `auto_fetch: false`。因为验收仓库是本地新建、`origin` remote 不存在，
> 若开启 `auto_fetch` 会因 `git pull origin <branch>` 失败而导致验收整体失败——这是被验收系统的预期行为，
> 验收环境必须规避（生产环境需保证 remote 存在或显式关闭）。

## 5. 验收通过总判据

- ✅ 七个场景全部 PASS（退出码 0）。
- ✅ 既有单元测试 `python -m pytest` 全绿（见第 6 节）。
- ⚠️ 若有任一场景 FAIL：查看对应 `<work-dir>/<场景>/run.log`，修复后重跑，
  禁止在 FAIL 状态下判定验收通过。

## 6. 回归测试（每次验收一并执行）

```bash
source .venv/bin/activate
python -m pytest -q                 # 主测试套件应全部通过
python compat_check.py              # 兼容性检查应全部通过
```

## 7. 人工补充验收（自动化之外，按需）

以下依赖真实外部环境，无法离线自动化，由实施者在目标机手动确认并登记：

1. **serve 模式（poll/webhook）**：按 `config.yaml` 的 `trigger.mode` 启动常驻服务，
   确认能按周期/事件触发 `run_review`。
2. **真实 opencode 评审**：在能联网且 opencode 可用的目标机，配置真实 `opencode.command`
   跑一次，确认 AI findings 结构与评分合理。
3. **生产邮件网关**：将 `email.smtp_host/port` 指向真实 SMTP 中继，确认收件人收到 HTML 报告。
4. **跨版本 Python**：在目标机 Python 3.8 上跑一次主流程，确认无语法/API 不兼容。

## 8. 已知陷阱（Known Pitfalls）

### 8.1 多白名单人员只命中一人（BRE `\|` 交替兼容性）

- **现象**：配置了 N 个白名单 author，但 `git log --author=pattern1\|pattern2` 只匹配到第一个
- **根因**：`git log --author` 使用 POSIX 基本正则（BRE），`\|` 作为交替操作符是 **GNU 扩展**，
  在 musl/BSD 等非 GNU libc 环境中不被识别，导致只有第一个模式生效或全部不匹配
- **修复**：用多个 `--author` 标志代替单条正则交替（Git 原生对多个 `--author` 做 OR 语义）
  ```bash
  # 错误（不可靠）
  git log --author=alice@test\.com\|bob@test\.com
  # 正确（跨平台兼容）
  git log --author=alice@test.com --author=bob@test.com
  ```
- **验收覆盖**：场景 G（`总判据` → 第 4 节 G）专门验证多白名单人员同时提交的场景

### 8.2 opencode `--model` 须带 provider 前缀

- **现象**：`opencode run --model glm-4.7` 报错 `model not found: glm-4.7/`
- **根因**：opencode 模型 ID 格式为 `provider_id/model_id`；不加 provider 时 opencode 会把
  整个 `glm-4.7` 当成 provider、模型名为空，显示为 `glm-4.7/`
- **修复**：运行 `opencode models` 查看完整模型列表（含 provider 前缀），
  然后在 `config.yaml` 中写 `opencode.model: "zhipuai/glm-4.7"`（provider_id 视具体配置而定）
- **验收说明**：验收用 mock opencode 不涉及此陷阱，但生产部署时必须注意

### 8.3 `auto_fetch` 开关与验收环境隔离

- **现象**：验收仓库是本地新建、无 remote，`auto_fetch: true` 时 `git pull origin <branch>` 失败导致验收中断
- **修复**：验收 config 始终设 `auto_fetch: false`；生产环境再设为 true（并保证 remote 存在）

---

- 新增验收维度时，在 `tests/acceptance/run_acceptance.py` 增加场景函数与 `results` 条目，
  并同步更新本文第 4 节表格。
- mock 行为集中在 `fake_opencode.sh`（`FAKE_OPENCODE_MODE=ok|fail`），
  SMTP 捕获在 `smtp_sink.py`，二者均仅用于验收，禁止在生产配置中引用。
- 验收工作目录默认 `.acceptance_work/`（运行后自动清理），已被 `.gitignore` 忽略。

---
*最后更新：2026-07-21（新增场景 G + 已知陷阱 §8）*
