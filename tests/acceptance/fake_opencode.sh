#!/usr/bin/env bash
# Mock opencode CLI —— 仅供 daily_review 端到端验收使用。
#
# 行为由环境变量 FAKE_OPENCODE_MODE 控制：
#   ok   (默认) : 模拟 AI 评审成功，向 stdout 输出合法的 NDJSON 评审结果
#   fail        : 模拟 opencode 调用失败（退出码 1），用于验证降级路径
#
# 该脚本忽略所有位置参数（run / prompt / --file / --format 等），
# 仅校验 --version。真实调用链：opencode run "<prompt>" --file <f> --format json
set -u

if [ "${1:-}" = "--version" ]; then
  echo "opencode 1.17.18 (mock)"
  exit 0
fi

MODE="${FAKE_OPENCODE_MODE:-ok}"

if [ "$MODE" = "fail" ]; then
  echo "mock opencode: simulated failure" >&2
  exit 1
fi

# 成功路径：输出 NDJSON 文本事件流（两行）。
# 首行为空 text，第二行 text 为完整评审 JSON；解析器会把多段 text 拼接后 json.loads，
# 从而拿到 findings / summary（贴近真实 opencode --format json 的流输出）。
printf '%s\n%s\n' \
'{"type":"text","part":{"text":""}}' \
'{"type":"text","part":{"text":"{\"findings\":[{\"severity\":\"high\",\"category\":\"安全性\",\"comment\":\"检测到疑似硬编码密钥，存在泄露风险\",\"suggestion\":\"请使用密钥管理服务或环境变量注入\"},{\"severity\":\"medium\",\"category\":\"测试\",\"comment\":\"源码改动缺少对应的单元测试覆盖\",\"suggestion\":\"为改动文件补充单元测试\"}],\"summary\":\"该提交存在硬编码密钥风险且测试覆盖不足，建议整改。\"}"}}'
exit 0
