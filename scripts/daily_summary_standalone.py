#!/usr/bin/env python3
"""
每日日终总结 - 独立脚本版本
由cron触发，自己负责发消息，不依赖announce投递
"""
import subprocess
import os
import re
from datetime import datetime, timedelta

MEMORY_DIR = '/home/john-liu/.openclaw/workspace/memory'
WORKSPACE = '/home/john-liu/.openclaw/workspace'
ERRORS_FILE = os.path.join(WORKSPACE, 'ERRORS.md')
LEARNINGS_FILE = os.path.join(WORKSPACE, 'LEARNINGS.md')

# 昨天的日期
yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

# 读取ERRORS.md
errors_content = ''
if os.path.exists(ERRORS_FILE):
    with open(ERRORS_FILE, 'r') as f:
        errors_content = f.read()

# 读取LEARNINGS.md
learnings_content = ''
if os.path.exists(LEARNINGS_FILE):
    with open(LEARNINGS_FILE, 'r') as f:
        learnings_content = f.read()

# 提取昨日条目
all_errors = re.findall(r'(### \d{4}-\d{2}-\d{2}.*?(?=\n### |\n<!--|$))', errors_content, re.DOTALL)
yesterday_errors = [e for e in all_errors if yesterday in e]

all_learnings = re.findall(r'(### \d{4}-\d{2}-\d{2}.*?(?=\n### |\n<!--|$))', learnings_content, re.DOTALL)
yesterday_learnings = [l for l in all_learnings if yesterday in l]

# 构建代码块内容
block_lines = []

if yesterday_errors:
    block_lines.append("**⚠️ 昨日错误教训**")
    block_lines.append("")
    for e in yesterday_errors:
        title_match = re.search(r'### \d{4}-\d{2}-\d{2}：(.+)$', e, re.MULTILINE)
        title = title_match.group(1) if title_match else e.strip()[:60]
        lesson_match = re.search(r'\*\*教训\*\*：(.+)', e)
        lesson = lesson_match.group(1) if lesson_match else ""
        block_lines.append(f"• **{title}**")
        if lesson:
            block_lines.append(f"  {lesson}")
        block_lines.append("")
elif errors_content and "<!-- 在这里记录 -->" not in errors_content and all_errors:
    block_lines.append("⚠️ 昨日错误教训：（无新增）")
    block_lines.append("")

# 中间空两行分隔
block_lines.append("")
block_lines.append("")

if yesterday_learnings:
    block_lines.append("**💡 昨日新技能/经验**")
    block_lines.append("")
    for i, l in enumerate(yesterday_learnings, 1):
        title_match = re.search(r'### \d{4}-\d{2}-\d{2}：(.+)$', l, re.MULTILINE)
        title = title_match.group(1) if title_match else l.strip()[:60]
        content_match = re.search(r'\*\*核心内容\*\*：(.+)', l)
        content = content_match.group(1) if content_match else ""
        block_lines.append(f"**{i}. {title}**")
        if content:
            block_lines.append(f"   {content}")
        block_lines.append("")
elif learnings_content and "<!-- 在这里记录 -->" not in learnings_content and all_learnings:
    block_lines.append("💡 昨日新技能/经验：（无新增）")
    block_lines.append("")

block_content = '\n'.join(block_lines)

# 汇总数据
error_count = len(yesterday_errors)
learn_count = len(yesterday_learnings)
summary = f"昨日错误教训：{error_count}条 | 昨日新学技能、经验：{learn_count}条"

# 消息分两部分：标题 + 代码块 + 汇总
header = f"📅 {yesterday} 日终回顾"
footer = f"——🦐\n昨日错误教训：{error_count}条\n昨日新学技能、经验：{learn_count}条"

# 完整消息（标题放代码块外面，汇总放代码块下面）
# Feishu卡片里代码块不会自动换行，用\n\n让段落之间有间隔
full_message = f"{header}\n\n```\n{block_content}\n```\n\n{footer}"

# 直接调用openclaw message send发送
cmd = [
    'openclaw', 'message', 'send',
    '--channel', 'feishu',
    '--account', 'main',
    '--target', 'ou_268782b33ff413749dd8ca80f77f012a',
    '--message', full_message
]

result = subprocess.run(cmd, capture_output=True, text=True)
print(f"发送结果: {result.returncode}")
if result.stdout:
    print(f"stdout: {result.stdout}")
if result.stderr:
    print(f"stderr: {result.stderr[:500]}")

print(f"\n[MESSAGE_SENT_AT_{yesterday}]")
print(f"摘要长度: {len(full_message)} 字符")