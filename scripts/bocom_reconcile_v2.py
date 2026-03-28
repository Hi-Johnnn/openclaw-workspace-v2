#!/usr/bin/env python3
"""
交通银行信用卡对账脚本 V3

优化点：
1. 按日期+金额分组，统计笔数
2. 如果Notion和账单同一日期+金额笔数不相等，全部标记为差异
3. 包含Page ID、分类、时间等完整信息

用法：
  START_DATE=2024-07 END_DATE=2024-07 python3 bocom_reconcile_v2.py
"""

import subprocess
import imaplib
import ssl
import re
import base64
import json
import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

def notion_date_to_beijing(date_str):
    """将Notion datetime字符串转为北京时区日期（YYYY-MM-DD）"""
    if not date_str:
        return ''
    try:
        # 解析 ISO 格式时间（含时区）
        dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        beijing_tz = timezone(timedelta(hours=8))
        beijing_dt = dt.astimezone(beijing_tz)
        return beijing_dt.strftime('%Y-%m-%d')
    except Exception:
        # 兜底：直接返回原字符串前10位
        return date_str[:10]

# ============ 配置 ============
NOTION_TOKEN = 'YOUR_NOTION_TOKEN'
NOTION_DB = 'ab691ab2-fa11-4309-8248-583c92f578ea'
QQ_EMAIL = 'johnnn.liu@qq.com'
QQ_AUTH_CODE = 'gfipdrgychysbhhh'
BOCOM_ACCOUNT_ID = 'ae190d6b-2293-4f9e-a523-2a6b4780121d'
START_DATE = os.environ.get('START_DATE', '2024-01')
END_DATE = os.environ.get('END_DATE', '2024-01')

# ============ Notion API via curl ============
def notion_query(payload):
    cmd = [
        'curl', '-s', '--max-time', '30',
        '-X', 'POST',
        'https://api.notion.com/v1/databases/' + NOTION_DB + '/query',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28',
        '-H', 'Content-Type: application/json',
        '-d', json.dumps(payload)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return json.loads(result.stdout)

def notion_patch(page_id, payload):
    cmd = [
        'curl', '-s', '--max-time', '30',
        '-X', 'PATCH',
        f'https://api.notion.com/v1/pages/{page_id}',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28',
        '-H', 'Content-Type: application/json',
        '-d', json.dumps(payload)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}

def notion_get_page(page_id):
    cmd = [
        'curl', '-s', '--max-time', '30',
        '-X', 'GET',
        f'https://api.notion.com/v1/pages/{page_id}',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28',
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}

def get_notion_records(start_date=None, end_date=None):
    """获取Notion记录，默认目标月份前后1个月"""
    def add_months(yyyy_mm, offset):
        y, m = map(int, yyyy_mm.split('-'))
        m += offset
        while m > 12: m -= 12; y += 1
        while m < 1: m += 12; y -= 1
        return f"{y:04d}-{m:02d}"
    
    # 默认范围：目标月份前后2个月
    if start_date is None:
        start_date = START_DATE
    if end_date is None:
        end_date = END_DATE
    
    # 目标月份列表
    target_months = set()
    for i in range(-1, 2):
        target_months.add(add_months(start_date, i))
    
    # 过滤日期范围：第一月的第一天 到 最后一月的最后一天
    import calendar
    filter_start = f"{add_months(start_date, -1)[:7]}-01"
    last_month = add_months(end_date, 1)
    last_day = calendar.monthrange(int(last_month[:4]), int(last_month[5:7]))[1]
    filter_end = f"{last_month[:7]}-{last_day:02d}"
    
    all_records = []
    has_more = True
    cursor = None
    category_cache = {}  # 分类ID→名称缓存
    account_name_cache = {}  # 账户ID→名称缓存
    
    while has_more:
        payload = {
            'page_size': 100,
            'filter': {
                'and': [
                    {'property': '时间', 'date': {'on_or_after': filter_start}},
                    {'property': '时间', 'date': {'on_or_before': filter_end}}
                ]
            }
        }
        if cursor:
            payload['start_cursor'] = cursor
        
        data = notion_query(payload)
        
        for item in data.get('results', []):
            props = item['properties']
            name = ''
            if props.get('名称', {}).get('title'):
                name = props['名称']['title'][0]['text']['content']
            time_str = ''
            if props.get('时间', {}).get('date'):
                time_str = props['时间']['date']['start']
            amount = 0
            if props.get('金额', {}).get('number') is not None:
                amount = props['金额']['number']
            status = ''
            if props.get('对账状态', {}).get('status'):
                status = props['对账状态']['status']['name']
            account_ids = []
            for field in ['账户', '转入账户']:
                rel = props.get(field, {}).get('relation', [])
                for r in rel:
                    account_ids.append(r['id'])
            
                    # 分类（relation类型，需要通过页面ID查分类名称）
            # 分类数据库的页面用"Name"字段存名称
            category_ids = []
            category_names = []
            for rel in props.get('分类', {}).get('relation', []):
                cat_id = rel['id']
                category_ids.append(cat_id)
                if cat_id not in category_cache:
                    page = notion_get_page(cat_id)
                    title = ''
                    # 尝试Name或名称字段
                    for fname in ['Name', '名称']:
                        name_field = page.get('properties', {}).get(fname, {})
                        if name_field.get('title'):
                            title = name_field['title'][0]['text']['content']
                            break
                    category_cache[cat_id] = title
                category_names.append(category_cache[cat_id])
            
            # 解析账户名称（整合账户和转入账户两个字段）
            account_names = []
            transfer_account_names = []
            for field, name_list in [('账户', account_names), ('转入账户', transfer_account_names)]:
                rel = props.get(field, {}).get('relation', [])
                for r in rel:
                    acc_id = r['id']
                    if acc_id not in account_name_cache:
                        acc_page = notion_get_page(acc_id)
                        acc_name = ''
                        for fname in ['Name', '名称', '交易账户']:
                            nf = acc_page.get('properties', {}).get(fname, {})
                            if nf.get('type') == 'title' and nf.get('title'):
                                acc_name = nf['title'][0]['text']['content']
                                break
                        account_name_cache[acc_id] = acc_name
                    if account_name_cache[acc_id]:
                        name_list.append(account_name_cache[acc_id])

            all_parts = []
            if account_names:
                all_parts.append(' / '.join(account_names))
            if transfer_account_names:
                all_parts.append('转入: ' + ', '.join(transfer_account_names))
            account_display = ' | '.join(all_parts) if all_parts else ''

            record = {
                'id': item['id'],
                'name': name,
                'time': time_str,
                'date': notion_date_to_beijing(time_str) if time_str else '',
                'datetime': notion_date_to_beijing(time_str) if time_str else '',  # YYYY-MM-DD
                'datetime_full': time_str[11:16] if time_str else '',  # HH:MM
                'month': notion_date_to_beijing(time_str)[:7] if time_str else '',
                'amount': amount,
                'status': status,
                'account_ids': account_ids,
                'account_names': account_display,
                'category': ', '.join(category_names) if category_names else '',
                'category_ids': category_ids
            }
            all_records.append(record)
        
        has_more = data.get('has_more', False)
        cursor = data.get('next_cursor')
    
    return all_records

# ============ 邮件解析 ============
def decode_email_content(raw):
    decoded = base64.b64decode(raw)
    return decoded.decode('gbk', errors='replace')

def parse_bill_transactions(content):
    """解析账单交易
    
    账单分为两个区块：
    - 在"还款、退货、费用返还明细"和"消费、取现、其他费用明细"之间 → 类型: 还款/退货/费用返还
    - 在"消费、取现、其他费用明细"之后 → 类型: 消费/取现/其他费用
    
    交易类型由所属区块决定：先用文本位置定位区块，再用描述前缀做二次确认。
    """
    # 清理HTML用于交易匹配和区块定位
    clean = re.sub(r'<[^>]+>', ' ', content)
    clean = re.sub(r'\s+', ' ', clean)
    
    # 在清理后的文本中定位区块
    repay_match = re.search(r'还款、退货、费用返还明细', clean)
    take_match = re.search(r'消费、取现、其他费用明细', clean)
    
    # 交易匹配模式
    pattern = r'(0[1-9]|1[0-2])/([0-3]\d)\s+(0[1-9]|1[0-2])/([0-3]\d)\s+0301\s+(.*?)\s+CNY\s+([\d,]+\.[0-9]{2})\s+CNY\s+([\d,]+\.[0-9]{2})'
    
    transactions = []
    for match in re.finditer(pattern, clean):
        date_str = match.group(1) + '/' + match.group(2)  # MM/DD
        desc_raw = match.group(5).strip()
        amount = float(match.group(6))
        pos = match.start()
        
        # 判断描述是否以明确的类型前缀开头
        if desc_raw.startswith('还款 '):
            explicit_type = '还款'
            desc_clean = desc_raw[3:]
        elif desc_raw.startswith('退货 '):
            explicit_type = '退货'
            desc_clean = desc_raw[3:]
        elif desc_raw.startswith('费用返还 '):
            explicit_type = '费用返还'
            desc_clean = desc_raw[5:]
        elif desc_raw.startswith('消费 '):
            explicit_type = '消费'
            desc_clean = desc_raw[2:]
        elif desc_raw.startswith('取现 '):
            explicit_type = '取现'
            desc_clean = desc_raw[3:]
        elif desc_raw.startswith('其他费用 '):
            explicit_type = '其他费用'
            desc_clean = desc_raw[4:]
        else:
            explicit_type = None
            desc_clean = desc_raw
        
        # 根据区块位置判断类型
        # 区块1: 在"还款、退货、费用返还明细"之后、"消费、取现、其他费用明细"之前
        # 区块2: 在"消费、取现、其他费用明细"之后
        in_repay_section = repay_match and (take_match is None or pos < take_match.start())
        
        if in_repay_section:
            if explicit_type in ['还款', '退货', '费用返还']:
                trans_type = explicit_type
            elif '还款' in desc_clean:
                trans_type = '还款'
            elif '退货' in desc_clean:
                trans_type = '退货'
            elif '费用返还' in desc_clean:
                trans_type = '费用返还'
            else:
                trans_type = '还款'  # 区块内无前缀时默认还款
        else:
            if explicit_type in ['消费', '取现', '其他费用']:
                trans_type = explicit_type
            elif '取现' in desc_clean:
                trans_type = '取现'
            elif '其他费用' in desc_clean:
                trans_type = '其他费用'
            else:
                trans_type = '消费'  # 区块内无前缀时默认消费
        
        transactions.append({
            'date': date_str,
            'desc': desc_clean,
            'amount': amount,
            'trans_type': trans_type
        })
    
    return transactions

def get_all_bills():
    """获取目标月份前后1个月的账单，不遍历所有邮件"""
    def add_months(yyyy_mm, offset):
        y, m = map(int, yyyy_mm.split('-'))
        m += offset
        while m > 12: m -= 12; y += 1
        while m < 1: m += 12; y -= 1
        return f"{y:04d}-{m:02d}"
    
    # 目标月份 = START_DATE 前后1个月
    target_months = set()
    for i in range(-1, 2):
        target_months.add(add_months(START_DATE, i))
    
    # 目标月份列表（排序）
    target_month_list = sorted([add_months(START_DATE, i) for i in range(-1, 2)])
    
    # IMAP搜索：只用SINCE限定范围（QQ邮箱BEFORE与FROM组合有bug，改用Python过滤）
    # 搜索第1个月初到最后一月+1个月的邮件，确保覆盖
    from datetime import datetime
    search_since = f"{target_month_list[0][:7]}-01"
    since_dt = datetime.strptime(search_since, '%Y-%m-%d')
    since_str = since_dt.strftime('%d-%b-%Y')
    
    context = ssl.create_default_context()
    mail = imaplib.IMAP4_SSL('imap.qq.com', 993, ssl_context=context)
    mail.login(QQ_EMAIL, QQ_AUTH_CODE)
    mail.select('INBOX', readonly=True)
    
    # IMAP搜索：发件人 + 起始日期（不用BEFORE，由Python过滤）
    search_criteria = f'FROM pccc@bocomcc.com SINCE {since_str}'
    status, messages = mail.search(None, search_criteria)
    ids = messages[0].split() if messages[0] else []
    
    print(f"  邮件搜索: {search_criteria}")
    print(f"  命中邮件: {len(ids)} 封")
    
    all_bills = []
    for uid in ids:
        status, msg_data = mail.fetch(uid, '(BODY[TEXT])')
        raw = msg_data[0][1]
        text = decode_email_content(raw)
        period_match = re.search(r'(\d{4}/\d{2}/\d{2}-\d{4}/\d{2}/\d{2})', text)
        if not period_match:
            continue
        period = period_match.group(1)
        bill_month = period[:7].replace('/', '-')
        if bill_month in target_months:
            transactions = parse_bill_transactions(text)
            all_bills.append((period, transactions, bill_month))
    
    mail.logout()
    return all_bills

# ============ 主流程 ============
if __name__ == '__main__':
    print("=" * 50)
    print("交行信用卡对账脚本 V3")
    print("=" * 50)
    print(f"对账期间: {START_DATE} ~ {END_DATE}")
    
    # 1. 获取Notion记录
    print("\n[1] 获取Notion记录...")
    all_records = get_notion_records()
    print(f"  总记录: {len(all_records)}")
    
    # 筛选
    bocom_records = [
        r for r in all_records 
        if r['month'] >= START_DATE and r['month'] <= END_DATE
        and BOCOM_ACCOUNT_ID in r['account_ids']
    ]
    print(f"  交行{START_DATE}记录: {len(bocom_records)} 笔")
    
    # 2. 获取账单
    print("\n[2] 获取账单 (目标月份前后1个月)...")
    all_bills = get_all_bills()
    
    # 统计涉及哪些月份
    bill_months = set(b[2] for b in all_bills)
    print(f"  有效账单: {len(all_bills)} 个, 涉及月份: {sorted(bill_months)}")
    
    # 3. 构建账单查找表
    print("\n[3] 构建账单查找表...")
    bill_lookup = defaultdict(list)
    for period, transactions, bill_month in all_bills:
        period_match = re.match(r'(\d{4})/(\d{2})/(\d{2})-(\d{4})/(\d{2})/(\d{2})', period)
        if not period_match:
            continue
        period_start_year = int(period_match.group(1))
        period_start_month = int(period_match.group(2))
        period_end_year = int(period_match.group(4))
        
        for t in transactions:
            mm, dd = t['date'].split('/')
            trans_month = int(mm)
            if trans_month < period_start_month:
                year = period_end_year
            else:
                year = period_start_year
            date_key = f"{year}-{mm}-{dd}"
            if START_DATE <= date_key[:7] <= END_DATE:
                key = (date_key, t['amount'])
                bill_lookup[key].append(t)  # 存完整交易对象（含trans_type）
    
    print(f"  账单交易: {len(bill_lookup)} 笔")
    
    # 4. 正向对账 - 按笔数比较，不管状态
    print("\n[4] 正向对账...")
    
    # 按(date, amount)分组Notion记录
    notion_group = defaultdict(list)
    for r in bocom_records:
        key = (r['date'], r['amount'])
        notion_group[key].append(r)
    
    # 对比
    to_update = []        # 笔数相同，需要更新为已对账
    not_in_bill = []      # Notion有账单没有
    count_mismatch = []    # 笔数不匹配
    
    all_keys = set(notion_group.keys()) | set(bill_lookup.keys())
    
    for key in sorted(all_keys):
        notion_list = notion_group.get(key, [])
        bill_list = bill_lookup.get(key, [])
        notion_count = len(notion_list)
        bill_count = len(bill_list)
        
        if notion_count == 0:
            # 账单有，Notion没有 → 反向对账处理
            continue
        
        if bill_count == 0:
            # Notion有，账单没有 → 标记差异
            for r in notion_list:
                not_in_bill.append(r)
        elif notion_count == bill_count:
            # 笔数相等 → 更新为已对账（不管原来状态）
            for r in notion_list:
                to_update.append((r['id'], '已对账', r))
        else:
            # 笔数不相等 → 标记差异
            for r in notion_list:
                count_mismatch.append({
                    'record': r,
                    'notion_count': notion_count,
                    'bill_count': bill_count
                })
    
    # 输出
    print("\n--- 笔数相同，已自动更新为已对账 ---")
    for page_id, status, r in to_update:
        print(f"  ✓ [已更新] {r['datetime']} {r['name']} ¥{r['amount']}")
    
    print("\n--- Notion有账单无（需人工核对）---")
    for r in not_in_bill:
        print(f"  ✗ [未匹配] {r['datetime']} {r['name']} ¥{r['amount']} [ID: {r['id']}]")
    
    print("\n--- 笔数不匹配（需人工核对）---")
    for item in count_mismatch:
        r = item['record']
        print(f"  ✗ [笔数不匹配] {r['datetime']} {r['name']} ¥{r['amount']} [Notion:{item['notion_count']} 账单:{item['bill_count']}]")
    
    # 5. 反向对账
    print("\n[5] 反向对账...")
    
    # 收集所有已匹配的key
    matched_keys = set()
    for key in all_keys:
        notion_count = len(notion_group.get(key, []))
        bill_count = len(bill_lookup.get(key, []))
        if notion_count > 0 and bill_count > 0 and notion_count == bill_count:
            matched_keys.add(key)
    
    # 收集账单中有但Notion没有的交易
    notion_keys_set = set()
    for r in bocom_records:
        key = (r['date'], r['amount'])
        notion_keys_set.add(key)
    
    not_in_notion = []
    for period, transactions, bill_month in all_bills:
        period_match = re.match(r'(\d{4})/(\d{2})/(\d{2})-(\d{4})/(\d{2})/(\d{2})', period)
        if not period_match:
            continue
        period_start_year = int(period_match.group(1))
        period_start_month = int(period_match.group(2))
        period_end_year = int(period_match.group(4))
        
        for t in transactions:
            mm, dd = t['date'].split('/')
            trans_month = int(mm)
            if trans_month < period_start_month:
                year = period_end_year
            else:
                year = period_start_year
            date_key = f"{year}-{mm}-{dd}"
            if START_DATE <= date_key[:7] <= END_DATE:
                key = (date_key, t['amount'])
                notion_count = len(notion_group.get(key, []))
                bill_count = len(bill_lookup.get(key, []))
                
                if key not in notion_keys_set:
                    # Notion完全没有这比交易
                    not_in_notion.append({
                        'date': date_key,
                        'desc': t['desc'],
                        'amount': t['amount'],
                        'trans_type': t.get('trans_type', '消费')
                    })
                    print(f"  ? [账单有Notion无] {date_key} {t['desc']} ¥{t['amount']}")
                elif notion_count != bill_count:
                    # 笔数不匹配
                    not_in_notion.append({
                        'date': date_key,
                        'desc': t['desc'],
                        'amount': t['amount'],
                        'trans_type': t.get('trans_type', '消费')
                    })
                    print(f"  ? [笔数不匹配] {date_key} {t['desc']} ¥{t['amount']} [账单出现{bill_count}次]")
    
    # 报告
    print("\n" + "=" * 50)
    print("对账报告")
    print("=" * 50)
    print(f"待更新为已对账: {len(to_update)} 笔")
    print(f"Notion有账单无: {len(not_in_bill)} 笔")
    print(f"笔数不匹配: {len(count_mismatch)} 笔")
    print(f"账单有Notion无: {len(not_in_notion)} 笔")
    
    # 自动更新无差异记录的状态为"已对账"
    if to_update:
        print(f"\n正在更新 {len(to_update)} 笔记录为已对账...")
        updated = 0
        for page_id, _, _ in to_update:
            result = notion_patch(page_id, {
                'properties': {
                    '对账状态': {'status': {'name': '已对账'}}
                }
            })
            if result.get('id'):
                updated += 1
        print(f"已更新 {updated} 笔")
    
    # 保存
    result = {
        'config': {'start_date': START_DATE, 'end_date': END_DATE},
        'forward': {
            'to_update': [{
                'page_id': r[0],
                'date': r[2]['datetime'],
                'time': r[2].get('datetime_full', ''),
                'month': r[2]['month'],
                'name': r[2]['name'],
                'amount': r[2]['amount'],
                'status': r[2]['status'],
                'category': r[2].get('category', ''),
                'account_names': r[2].get('account_names', '')
            } for r in to_update],
            'not_in_bill': [{
                'page_id': r['id'],
                'date': r['datetime'],
                'time': r.get('datetime_full', ''),
                'month': r['month'],
                'name': r['name'],
                'amount': r['amount'],
                'status': r['status'],
                'category': r.get('category', ''),
                'account_names': r.get('account_names', '')
            } for r in not_in_bill],
            'count_mismatch': [{
                'page_id': r['record']['id'],
                'date': r['record']['datetime'],
                'time': r['record'].get('datetime_full', ''),
                'month': r['record']['month'],
                'name': r['record']['name'],
                'amount': r['record']['amount'],
                'status': r['record']['status'],
                'category': r['record'].get('category', ''),
                'account_names': r['record'].get('account_names', ''),
                'notion_count': r['notion_count'],
                'bill_count': r['bill_count']
            } for r in count_mismatch]
        },
        'reverse': not_in_notion
    }
    with open('/home/john-liu/.openclaw/workspace/scripts/reconcile_result.json', 'w') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n结果已保存到 reconcile_result.json")