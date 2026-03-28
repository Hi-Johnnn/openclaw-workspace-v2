#!/bin/bash
# Subagent监控：检查是否有异常的subagent运行
# 异常阈值：活跃超30分钟，或超1个活跃subagent
ALERT_THRESHOLD_MIN=30
MAX_ACTIVE=1

# 获取60分钟内活跃的session
SESSIONS=$(openclaw sessions --active 60 2>/dev/null | grep -v "plugins" | grep "agent:")

# 找subagent session（key里含subagent）
SUBAGENTS=$(echo "$SESSIONS" | grep "subagent" | grep -v "^$")

if [ -z "$SUBAGENTS" ]; then
    echo "[$(date)] OK: 无活跃subagent"
    exit 0
fi

# 统计数量
COUNT=$(echo "$SUBAGENTS" | grep -c ".")
echo "[$(date)] 检测到 $COUNT 个活跃subagent"

# 检查每个subagent的运行时长
for line in $SUBAGENTS; do
    # 提取session key中的时间信息
    AGE=$(echo "$line" | grep -oE "[0-9]+(m|h ago)" | head -1)
    if echo "$AGE" | grep -q "h"; then
        # 超1小时，直接告警
        openclaw message send --channel feishu --account main --target ou_268782b33ff413749dd8ca80f77f012a \
            --message "⚠️ 小虾监控：subagent运行超1小时（$AGE），请检查"
    fi
done

# 数量超阈值
if [ "$COUNT" -gt "$MAX_ACTIVE" ]; then
    openclaw message send --channel feishu --account main --target ou_268782b33ff413749dd8ca80f77f012a \
        --message "⚠️ 小虾监控：有 $COUNT 个活跃subagent（正常≤1个），请检查"
fi

echo "[$(date)] 检查完成"
