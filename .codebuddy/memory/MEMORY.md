# 项目长期记忆

## 项目概述
- **项目名称**: Git Commit Quality Review
- **位置**: d:/ai_project/daily_review
- **目标**: 基于本地 git 仓库，自动检索上一工作日白名单人员的代码提交，使用静态规则 + OpenCode AI Skill 进行评审，生成报告并通过 SMTP 25 端口明文发送邮件。
- **技术栈**: Python 3.10+, Linux, git subprocess, PyYAML, APScheduler (可选), Flask (可选)

## 关键决策
- **评审范围**: 上一个工作日 + 人员白名单 + 排除 merge
- **邮件策略**: 无论结果都发送（含无提交摘要汇总）
- **AI 评审**: 通过 opencode CLI 调用可配置 review skill（不直接调 LLM API）
- **状态管理**: 按工作日日期防重发，邮件成功才更新状态
- **触发方式**: cron/systemd 单次 run 为主，poll/webhook 为辅
- **日志**: 每个关键流程节点埋结构化日志
- **SMTP**: 内部免认证中继，端口 25，明文无 TLS

## 目录结构
```
config.yaml / requirements.txt / README.md
specs/review_spec.md
skills/code-review/prompt.md
src/{cli,config,logging_setup,git_client,business_calendar,scanner,state,
     static_checks,opencode_review,report,archive,notifier,scheduler}.py
```
