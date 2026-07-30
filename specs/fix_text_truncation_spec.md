# 修复报告文本截断缺陷 — 变更规格（Spec）

> 关联问题：邮件「问题清单」与「提交评审详情」中的问题描述 / 修改建议文字内容被截断，长文本无法完整显示与保存。
> 状态：待实施（Craft 模式）
> 优先级：高（影响报告可读性，属核心渲染缺陷）

---

## 1. 背景与问题现象

用户通过邮件查看 `daily_review` 生成的评审报告时，发现：

1. **邮件顶部「问题清单 / 重点关注」列表**：问题描述文字显示不全，尾部被省略。
2. **邮件「逐提交评审详情」表格**：`问题`（reason）与 `建议`（suggestion）两列文字显示不全。
3. **Markdown 归档文件**：上述问题同样存在于保存的 `.md` 报告中（同一渲染链路）。
4. **提交评审详细信息**：AI 综述（ai_summary）也存在被截断现象。

用户诉求：**排查并去除文本截断，确保长文本内容能够完整渲染和保存。**

---

## 2. 根因分析

经排查，截断发生在 **模板渲染层**（`src/report_templates.py` 与 `src/notifier.py` 的 `*_build_html_body` 死代码），**而非数据层**：

- 上游数据（`Report` / `ReportArchiver`）在 JSON 归档中始终保存了 `deduction_list`、`ai_findings`、`ai_summary` 等**全量文本**，数据未被裁切。
- 邮件正文 HTML 走 `render_html()`，纯文本/Markdown 归档走 `to_plaintext()` / `render_markdown()`，两者均复用 `report_templates.py` 模板。
- 模板中对多个**自由文本字段**硬编码了 `[:N]` 切片，把长内容直接砍短。
- 因此同一处模板缺陷会同时影响「邮件显示」与「Markdown 归档保存」。

### 2.1 截断点清单（精确位置）

| 文件:行 | 字段 | 当前上限 | 出现位置 |
|---------|------|---------|---------|
| `src/report_templates.py:95` | `issue['detail']` | `[:150]` | Markdown 顶部「重点关注」列表 |
| `src/report_templates.py:155` | `d['reason']` / `d['suggestion']` | `[:100]` | Markdown 提交详情扣分明细表 |
| `src/report_templates.py:161` | `entry['ai_summary']` | `[:300]` | Markdown 提交详情 AI 综述 |
| `src/report_templates.py:307` | `issue['detail']` | `[:120]` | HTML 顶部「重点关注」列表（邮件） |
| `src/report_templates.py:361-362` | `d['reason']` / `d['suggestion']` | `[:100]` | HTML 提交卡片扣分明细表（邮件） |
| `src/report_templates.py:370` | `entry['ai_summary']` | `[:300]` | HTML 提交卡片 AI 综述（邮件） |
| `src/notifier.py:185` | `issue['detail']` | `[:120]` | 死代码 `_build_html_body` 重点关注列表 |
| `src/notifier.py:210` | `r.get('detail','')` | `[:120]` | 死代码 `_build_html_body` 静态检查明细 |
| `src/notifier.py:216` | `f.get('comment','')` | `[:120]` | 死代码 `_build_html_body` AI 发现明细 |

### 2.2 附加风险（HTML 渲染安全）

当前 HTML 模板将动态文本**未经 `html.escape` 转义**直接拼入标签。若问题描述 / 建议中混入 `<` `>` `&`（如代码段 `List<int>`、C++ 模板），浏览器会将其当标签解析，导致内容「看似消失」。因此修复截断的同时，需对 HTML 路径的自由文本做转义，以保证「完整且正确渲染」。

---

## 3. 修复方案

### 3.1 核心修复：移除所有显示字段的 `[:N]` 切片

对 §2.1 列出的 9 处截断，直接去掉 `[:N]` 切片，让长文本完整渲染与保存。

**Markdown 路径**（无需转义，原样输出）：
- `_md_summary`：`f"{issue['author_name']}: {issue['detail']}"`
- `_md_commit_detail` 扣分明细：`f"| {d['reason']} | {d['suggestion']} |"`
- `_md_commit_detail` AI 综述：`lines.append(f"> {entry['ai_summary']}")`

**HTML 路径**（需同时做转义，见 §3.2）：
- `_html_summary`：`f'[{issue["sha_short"]}] {_esc(issue["detail"])}</li>'`
- `_html_commit_card` 扣分明细：`f'<td ...>{_esc(d["reason"])}</td>'` / `{_esc(d["suggestion"])}`
- `_html_commit_card` AI 综述：`f'...📝 {_esc(entry["ai_summary"])}</div>'`
- `notifier.py` 死代码三处：`_esc(issue["detail"])` / `_esc(r.get("detail",""))` / `_esc(f.get("comment",""))`

### 3.2 转义辅助函数

在 `src/report_templates.py` 顶部新增：

```python
from html import escape as _html_escape

def _esc(text) -> str:
    """HTML 转义自由文本，确保 & < > 在邮件中正确显示为字面字符。"""
    return _html_escape(str(text), quote=True)
```

`src/notifier.py` 的 `_build_html_body` 若保留即用，需同样 `from html import escape`。

### 3.3 保留不动的范围（明确不做改动）

以下字段属**简短标题 / 摘要**，非用户反馈的问题字段，本次不改动以避免范围扩大：

- `src/report_templates.py:113` `entry["message"][:40]`（Markdown 评分表提交标题）
- `src/report_templates.py:134` `entry['message'][:80]`（Markdown 详情提交标题）
- `src/report_templates.py:323` `entry['message'][:45]`（HTML 评分表提交标题）
- `src/report_templates.py:347` `entry['message'][:80]`（HTML 提交卡片标题）
- `src/notifier.py:202` `entry["message"][:80]`（死代码提交标题）

> 说明：提交标题是单行摘要，按设计截断，与「问题描述 / 建议被截断」是不同性质的问题，不在本次修复范围。

### 3.4 数据层确认（无需改动）

- JSON 归档（`ReportArchiver`）本就保存全量文本 → 不截断，无需改动。
- 修复后 `to_markdown()`（MD 归档）与 `render_html()`（邮件 HTML）均输出完整文本。
- `notifier.py._build_html_body` 为未被 `send()` 调用的死代码，本次一并修复以保一致性；若团队决定清理死代码，可改为删除该函数（二选一，默认修复）。

---

## 4. 验收标准（Acceptance Criteria）

1. **邮件 HTML**：一条 `detail` / `reason` / `suggestion` / `ai_summary` 超过原上限（如 120/100/300 字）的问题，在邮件 HTML 正文中**完整出现**，且尾部无 `...` 或缺失。
2. **Markdown 归档**：同一内容在 `to_markdown()` 输出中**完整出现**。
3. **HTML 转义安全**：包含 `<int>`、`a & b` 等字符的问题描述，在邮件中显示为字面文本，不被当作 HTML 标签吞掉。
4. **零回归**：`tests/test_all_modules.py` 现有断言无一条依赖截断长度，修复后全部通过。
5. **回归测试**：新增单元测试，断言「超长 `detail` / `reason` / `suggestion` / `ai_summary` 在 `render_html` 与 `render_markdown` 输出中完整出现」。

---

## 5. 涉及文件清单

| 文件 | 改动类型 |
|------|---------|
| `src/report_templates.py` | 新增 `_esc()`；移除 6 处 `[:N]` 切片；HTML 路径加转义 |
| `src/notifier.py` | 死代码 `_build_html_body` 移除 3 处 `[:N]` 切片 + 转义 |
| `tests/test_all_modules.py` | 新增 1 条回归断言（长文本完整渲染） |

---

## 6. 验证步骤

```bash
# 运行现有测试（应全部通过）
python -m pytest tests/ -q

# 可选：手动渲染验证
python -c "
from src.report_templates import render_html, render_markdown
# 构造含超长 reason/suggestion/detail/ai_summary 的 mock report
# 断言 render_html(report) 与 render_markdown(report) 均包含完整文本
"
```

---

## 7. 备注（非本次范围，供后续讨论）

- 报告中**不包含** diff / 源码片段本身，因此不存在「源码截断」问题；读者了解问题细节的唯一入口是 `reason`/`suggestion`，更凸显修复其截断的紧迫性。
- AI 评审输入侧存在 `max_diff_lines: 3000` 及 `max_lines_per_file=300` 的上下文上限（`config.yaml` / `src/cli.py`），属 AI 输入侧截断，与本次邮件显示截断不同，留作后续独立评估。
