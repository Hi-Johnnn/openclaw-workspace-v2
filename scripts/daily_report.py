#!/usr/bin/env python3
"""
当日汇总脚本
每天22点自动运行，从Notion查询当日交易数据，生成汇总发到飞书
"""
import subprocess
import json
import os
from datetime import datetime, timedelta

# Notion配置
NOTION_TOKEN = 'YOUR_NOTION_TOKEN'
NOTION_DB = 'ab691ab2-fa11-4309-8248-583c92f578ea'

# 转账汇款分类ID（不计入收支）
TRANSFER_CAT_ID = 'cfc331f6-f3b8-464d-833a-c7189bf48e41'

# 大类映射（细分 → 大类）
BIG_CATEGORY = {
    # 食
    '食-早午晚餐': '食', '食-外卖': '食', '食-烟酒茶饮': '食', '食-水果零食': '食', '食-日常餐饮': '食',
    # 衣
    '衣-服装': '衣', '衣-鞋帽': '衣', '衣-饰品': '衣',
    # 住
    '住-房租': '住', '住-水电煤': '住', '住-家居用品': '住',
    # 行
    '行-私家车': '行', '行-公共交通': '行', '行-打车': '行', '行-市内交通': '行',
    # 玩
    '玩-运动': '玩', '玩-娱乐': '玩', '玩-旅游': '玩', '玩-游戏': '玩',
    # 用
    '用-日用品': '用', '用-电子产品': '用', '用-护肤美妆': '用',
    # 养
    '养-医疗': '养', '养-保险': '养', '养-宠物': '养',
    # 学
    '学-教育': '学', '学-书籍': '学',
    # 其
    '其-其他': '其',
}

def notion_date_to_beijing(date_str):
    """将UTC时间转北京时区"""
    if not date_str:
        return ''
    try:
        dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        dt = dt + timedelta(hours=8)
        return dt.strftime('%Y-%m-%d')
    except:
        return ''

def notion_query(payload):
    cmd = [
        'curl', '-s', '-X', 'POST',
        'https://api.notion.com/v1/databases/' + NOTION_DB + '/query',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Content-Type: application/json',
        '-H', 'Notion-Version: 2022-06-28',
        '-d', json.dumps(payload)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return json.loads(result.stdout)

def notion_get_page(page_id):
    cmd = [
        'curl', '-s',
        f'https://api.notion.com/v1/pages/{page_id}',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28'
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return json.loads(result.stdout)

def get_category_name(cat_id, cache):
    if cat_id in cache:
        return cache[cat_id]
    page = notion_get_page(cat_id)
    title = ''
    for fname in ['Name', '名称']:
        name_field = page.get('properties', {}).get(fname, {})
        if name_field.get('title'):
            title = name_field['title'][0]['text']['content']
            break
    cache[cat_id] = title
    return title

def get_records_for_date(target_date):
    """获取指定日期的所有记录
    
    注意：Notion API 对 date-only 字符串有 bug，需用完整 datetime 格式
    """
    cat_cache = {}
    all_records = []
    has_more = True
    cursor = None

    # 构造当天 00:00:00+08:00 和 23:59:59+08:00
    day_start = f"{target_date}T00:00:00+08:00"
    day_end = f"{target_date}T23:59:59+08:00"

    while has_more:
        payload = {
            'page_size': 100,
            'filter': {
                'and': [
                    {'property': '时间', 'date': {'on_or_after': day_start}},
                    {'property': '时间', 'date': {'on_or_before': day_end}}
                ]
            }
        }
        if cursor:
            payload['start_cursor'] = cursor

        data = notion_query(payload)

        for item in data.get('results', []):
            props = item['properties']

            # 名称
            name = ''
            if props.get('名称', {}).get('title'):
                name = props['名称']['title'][0]['text']['content']

            # 金额（绝对值）
            amount = props.get('金额', {}).get('number', 0)

            # 类型：从「类型」字段取（rollup，来自分类）
            type_rollup = props.get('类型', {}).get('rollup', {})
            type_list = type_rollup.get('array', [])
            trans_type = ''
            if type_list and isinstance(type_list, list):
                select = type_list[0].get('select', {})
                trans_type = select.get('name', '')

            # 公式字段（保留备用）
            income_amt = props.get('收入金额', {}).get('formula', {}).get('number', 0)
            expense_amt = props.get('支出金额', {}).get('formula', {}).get('number', 0)
            transfer_amt = props.get('转账金额', {}).get('formula', {}).get('number', 0)

            # 分类
            category_ids = []
            category_names = []
            for rel in props.get('分类', {}).get('relation', []):
                cat_id = rel['id']
                category_ids.append(cat_id)
                cat_name = get_category_name(cat_id, cat_cache)
                if cat_name:
                    category_names.append(cat_name)

            record = {
                'id': item['id'],
                'name': name,
                'date': target_date,
                'amount': amount,
                'income': income_amt,
                'expense': expense_amt,
                'transfer': transfer_amt,
                'type': trans_type,
                'category': ', '.join(category_names) if category_names else '',
                'category_ids': category_ids
            }
            all_records.append(record)

        has_more = data.get('has_more', False)
        cursor = data.get('next_cursor')
        if cursor:
            payload['start_cursor'] = cursor
        else:
            has_more = False

    return all_records

def compute_summary(records, target_date):
    """计算当日汇总"""
    total_income = 0.0
    total_expense = 0.0
    total_transfer = 0.0
    income_details = []
    expense_details = []
    expense_by_big = {}

    for r in records:
        name = r['name']
        amount = r['amount']
        trans_type = r.get('type', '')
        cat_name = r['category'].split(',')[0].strip()

        # 跳过转账
        if trans_type == '转账':
            continue

        if trans_type == '收入':
            total_income += amount
            income_details.append((name, amount, ''))
        elif trans_type == '支出':
            total_expense += amount
            expense_details.append((name, amount, cat_name))

            # 按大类归类：取分类中"－"前面的字符
            big_cat = cat_name.split('－')[0].split('-')[0].strip() if cat_name else '其他'
            if big_cat not in expense_by_big:
                expense_by_big[big_cat] = 0.0
            expense_by_big[big_cat] += amount

    # 按金额排序
    income_details.sort(key=lambda x: -x[1])
    expense_details.sort(key=lambda x: -x[1])
    expense_by_big_sorted = sorted(expense_by_big.items(), key=lambda x: -x[1])

    return {
        'date': target_date,
        'income': total_income,
        'expense': total_expense,
        'transfer': total_transfer,
        'balance': total_income - total_expense,
        'income_details': income_details,
        'expense_details': expense_details,
        'expense_by_big': expense_by_big_sorted,
    }

def format_summary(summary):
    """格式化成飞书消息"""
    lines = []
    lines.append(f"📊 **{summary['date']} 收支分析**")
    lines.append("")
    lines.append("**1️⃣ 大项统计**")
    lines.append(f"  收入：¥{summary['income']:.2f}")
    lines.append(f"  支出：¥{summary['expense']:.2f}")
    lines.append(f"  转账：¥{summary.get('transfer', 0):.2f}")
    lines.append(f"  结余：¥{summary['balance']:.2f}")
    lines.append("")
    lines.append("**2️⃣ 支出分类**")
    if summary['expense_by_big']:
        for cat, amount in summary['expense_by_big']:
            pct = amount / summary['expense'] * 100 if summary['expense'] > 0 else 0
            lines.append(f"  {cat}：¥{amount:.2f} ({pct:.1f}%)")
    else:
        lines.append("  （无支出）")
    lines.append("")
    lines.append("**3️⃣ 支出明细**")
    if summary['expense_details']:
        lines.append("| 名称 | 金额 | 类型 |")
        lines.append("|------|------|------|")
        for name, amount, cat_type in summary['expense_details']:
            lines.append(f"| {name} | ¥{amount:.2f} | {cat_type} |")
    else:
        lines.append("  （无支出）")

    return '\n'.join(lines)

def send_feishu(message):
    """发送飞书消息"""
    cmd = [
        'openclaw', 'message', 'send',
        '--channel', 'feishu',
        '--account', 'main',
        '--target', 'ou_268782b33ff413749dd8ca80f77f012a',
        '--message', message
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result.returncode == 0

def main():
    # 默认查今天
    today = datetime.now().strftime('%Y-%m-%d')
    target_date = today

    records = get_records_for_date(target_date)
    summary = compute_summary(records, target_date)
    message = format_summary(summary)

    print(f"=== 当日汇总 {target_date} ===")
    print(f"收入: ¥{summary['income']:.2f}")
    print(f"支出: ¥{summary['expense']:.2f}")
    print(f"结余: ¥{summary['balance']:.2f}")
    print(f"收入明细: {len(summary['income_details'])}笔")
    print(f"支出明细: {len(summary['expense_details'])}笔")
    print()

    if send_feishu(message):
        print(f"✅ 飞书消息发送成功")
    else:
        print(f"❌ 飞书消息发送失败")

if __name__ == '__main__':
    main()
