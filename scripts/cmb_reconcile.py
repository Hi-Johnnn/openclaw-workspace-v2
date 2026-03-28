#!/usr/bin/env python3
"""
招商银行信用卡对账脚本
用法：START_DATE=2026-03 END_DATE=2026-03 python3 cmb_reconcile.py
"""
import subprocess
import imaplib
import re
import json
import os
import ssl
from collections import defaultdict
from datetime import datetime, timedelta

# ===================== 配置 =====================
NOTION_TOKEN = 'YOUR_NOTION_TOKEN_HERE'
NOTION_DB = 'ab691ab2-fa11-4309-8248-583c92f578ea'
QQ_EMAIL = 'johnnn.liu@qq.com'
QQ_AUTH_CODE = 'YOUR_QQ_AUTH_CODE'
CMB_ACCOUNT_ID = '79fd63bb-7658-4a72-84d5-279eaa227282'

# ===================== Notion =====================
def notion_query(payload):
    cmd = [
        'curl', '-s', '--max-time', '30', '-X', 'POST',
        f'https://api.notion.com/v1/databases/{NOTION_DB}/query',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28',
        '-H', 'Content-Type: application/json',
        '-d', json.dumps(payload)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {'results': [], 'has_more': False}

def notion_get_page(page_id):
    cmd = [
        'curl', '-s', '--max-time', '30',
        f'https://api.notion.com/v1/pages/{page_id}',
        '-H', f'Authorization: Bearer {NOTION_TOKEN}',
        '-H', 'Notion-Version: 2022-06-28'
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}

def notion_patch(page_id, properties):
    payload = {'properties': properties}
    cmd = [
        'curl', '-s', '--max-time', '30', '-X', 'PATCH',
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

def notion_date_to_beijing(date_str):
    if not date_str:
        return ''
    try:
        dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        return dt.strftime('%Y-%m-%d')
    except:
        return date_str[:10]

def get_category_name(page_id, cache):
    if page_id in cache:
        return cache[page_id]
    page = notion_get_page(page_id)
    for fname in ['Name', '名称', '交易账户']:
        nf = page.get('properties', {}).get(fname, {})
        if nf.get('type') == 'title' and nf.get('title'):
            name = nf['title'][0]['text']['content']
            cache[page_id] = name
            return name
    return ''

def update_status(page_id, status_name='已对账'):
    return notion_patch(page_id, {
        'properties': {'对账状态': {'status': {'name': status_name}}}
    })

# ===================== 招行账单解析 =====================
def parse_cmb_bill(html):
    """从HTML中解析交易明细"""
    # 找到交易日/记账日表格区域
    pattern = r'<tr[^>]*>.*?</tr>'
    rows = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)
    
    transactions = []
    for row in rows:
        cells = re.findall(r'<td[^>]*>(.*?)</td>', row, re.DOTALL | re.IGNORECASE)
        if not cells:
            continue
        # 清洗HTML标签
        cleaned = []
        for cell in cells:
            text = re.sub(r'<[^>]+>', '', cell).strip()
            text = text.replace('&nbsp;', '').replace('&amp;', '&')
            cleaned.append(text)
        
        # 跳过表头
        if any('交易日' in c or 'TransDate' in c for c in cleaned):
            continue
        if any('记账日' in c or 'PostDate' in c for c in cleaned):
            continue
        # 跳过非数据行
        if not any(re.match(r'^\d{4}$', c.strip()) for c in cleaned):
            continue
        
        transactions.append(cleaned)
    
    return transactions

def format_cmb_transactions(transactions, year):
    """解析并格式化交易数据"""
    result = []
    for t in transactions:
        trans_date = ''
        post_date = ''
        desc = ''
        amount_str = ''
        amount_found = False
        
        for i, c in enumerate(t):
            c = c.strip()
            if not amount_found and re.match(r'^\d{4}$', c):
                if not trans_date:
                    trans_date = c
                else:
                    post_date = c
            elif not amount_found and (c.startswith('¥') or c == '-'):
                next_c = t[i+1].strip() if i+1 < len(t) else ''
                amount_str = c.lstrip('¥').strip()
                if not amount_str and next_c and re.match(r'^[\d.]+$', next_c):
                    amount_str = next_c
                    amount_found = True
                elif amount_str:
                    amount_found = True
            elif c and not c.startswith('-') and '¥' not in c and len(c) > 1 and c.upper() not in ('CN', 'HK', 'US', 'JP', 'KR', 'TW', 'MO', 'SG', 'MY', 'TH', 'VN', 'PH', 'ID') and not desc:
                desc = c
        
        if not amount_str:
            continue
        
        try:
            amount = float(amount_str)
        except:
            continue
        
        # 转换日期
        if trans_date:
            mm = int(trans_date[:2])
            dd = int(trans_date[2:4])
            full_date = f"{year}-{mm:02d}-{dd:02d}"
        elif post_date:
            mm = int(post_date[:2])
            dd = int(post_date[2:4])
            full_date = f"{year}-{mm:02d}-{dd:02d}"
        else:
            full_date = ''
        
        # 分期交易取记账日
        is_installment = '分期' in desc or re.search(r'第[一二三四五六七八九十\d]+期', desc)
        if is_installment and post_date:
            mm = int(post_date[:2])
            dd = int(post_date[2:4])
            full_date = f"{year}-{mm:02d}-{dd:02d}"
        
        trans_type = '消费' if amount > 0 else '还款'
        
        result.append({
            'date': full_date,
            'desc': desc,
            'amount': amount,
            'type': trans_type,
        })
    
    return result

def fetch_cmb_bills(year, month):
    """从QQ邮箱获取招行账单"""
    bills = []
    search_since = f"01-{month:02b}-{year}"
    from_months = sorted(set([
        f"{year}-{month:02d}",
    ]))
    
    from datetime import datetime as dt
    for y, m in [(year, month)]:
        search_date = dt(y, m, 1).strftime('%d-%b-%Y')
        
        context = ssl.create_default_context()
        mail = imaplib.IMAP4_SSL('imap.qq.com', 993, ssl_context=context)
        mail.login(QQ_EMAIL, QQ_AUTH_CODE)
        mail.select('INBOX', readonly=True)
        
        search_criteria = f'FROM "ccsvc@message.cmbchina.com" SINCE {search_date}'
        _, msgnums = mail.search(None, search_criteria)
        msgs = msgnums[0].split()
        
        for num in msgs:
            _, data = mail.fetch(num, '(RFC822)')
            import email
            from email.header import decode_header
            msg = email.message_from_bytes(data[0][1])
            
            subject_parts = decode_header(msg['Subject'] or '')
            subject = ''
            for part, enc in subject_parts:
                if isinstance(part, bytes):
                    subject += part.decode(enc or 'utf-8', errors='replace')
                else:
                    subject += part
            
            if '电子账单' not in subject:
                continue
            
            date_str = msg['Date']
            if date_str:
                try:
                    from email.utils import parsedate_to_datetime
                    msg_date = parsedate_to_datetime(date_str).astimezone()
                    msg_year = msg_date.year
                    msg_month = msg_date.month
                    if msg_year != year or msg_month != month:
                        continue
                except:
                    pass
            
            # 获取邮件正文
            body = ''
            if msg.is_multipart():
                for part in msg.walk():
                    ct = part.get_content_type()
                    if ct == 'text/html':
                        charset = part.get_content_charset() or 'utf-8'
                        body = part.get_payload(decode=True).decode(charset, errors='replace')
                        break
            else:
                charset = msg.get_content_charset() or 'utf-8'
                body = msg.get_payload(decode=True).decode(charset, errors='replace')
            
            trans = parse_cmb_bill(body)
            formatted = format_cmb_transactions(trans, str(year))
            
            bills.append({
                'year': year,
                'month': month,
                'date': f"{year}-{month:02d}",
                'transactions': formatted,
                'subject': subject,
            })
        
        mail.logout()
    
    return bills

def get_notion_records_for_cmb(year, month):
    """获取Notion中指定月份的招行信用卡记录（向前扩展7天）"""
    from datetime import date
    start_date = date(year, month, 1) - timedelta(days=7)
    end_date = date(year, month, 28)
    start = f"{start_date}T00:00:00+08:00"
    end = f"{end_date}T23:59:59+08:00"
    
    cat_cache = {}
    account_cache = {}
    all_records = []
    has_more, cursor = True, None
    
    while has_more:
        payload = {
            'page_size': 100,
            'filter': {'and': [
                {'property': '时间', 'date': {'on_or_after': start}},
                {'property': '时间', 'date': {'on_or_before': end}}
            ]}
        }
        if cursor:
            payload['start_cursor'] = cursor
        
        data = notion_query(payload)
        for item in data.get('results', []):
            props = item['properties']
            name = props.get('名称', {}).get('title', [{}])[0].get('text', {}).get('content', '')
            time_str = props.get('时间', {}).get('date', {}).get('start', '')
            amount = props.get('金额', {}).get('number', 0)
            
            # 对账状态
            status_prop = props.get('对账状态', {})
            status_name = status_prop.get('status', {}).get('name', '') or ''
            
            account_ids = []
            for field in ['账户', '转入账户']:
                for rel in props.get(field, {}).get('relation', []):
                    account_ids.append(rel['id'])
            
            is_cmb = any(CMB_ACCOUNT_ID in aid for aid in account_ids)
            if not is_cmb:
                continue
            
            # 分类
            category_names = []
            for rel in props.get('分类', {}).get('relation', []):
                cat_id = rel['id']
                cat_name = get_category_name(cat_id, cat_cache)
                if cat_name:
                    category_names.append(cat_name)
            
            record = {
                'id': item['id'],
                'name': name,
                'date': notion_date_to_beijing(time_str),
                'datetime': notion_date_to_beijing(time_str) + (' ' + time_str[11:16] if time_str and len(time_str) > 16 else ''),
                'month': notion_date_to_beijing(time_str)[:7],
                'amount': amount,
                'category': ', '.join(category_names) if category_names else '',
                'account_ids': account_ids,
                'status': status_name,
            }
            all_records.append(record)
        
        has_more = data.get('has_more', False)
        cursor = data.get('next_cursor')
    
    return all_records

# ===================== 主逻辑 =====================
def main():
    year = int(os.environ.get('START_DATE', '')[:4]) if os.environ.get('START_DATE') else 2026
    month = int(os.environ.get('START_DATE', '')[5:7]) if os.environ.get('START_DATE') else 3
    end_year = int(os.environ.get('END_DATE', '')[:4]) if os.environ.get('END_DATE') else year
    end_month = int(os.environ.get('END_DATE', '')[5:7]) if os.environ.get('END_DATE') else month
    
    for y, m in [(year, month)]:
        print(f"\n{'='*50}")
        print(f"招行对账 {y}-{m:02d} ~ {end_year}-{end_month:02d}")
        print(f"{'='*50}")
        
        # 1. 获取账单
        print(f"\n1. 从QQ邮箱拉取招行{y}年{m}月账单...")
        bills = fetch_cmb_bills(y, m)
        if not bills:
            print("  未找到账单，跳过")
            continue
        
        # 2. 解析账单交易
        all_bill_trans = []
        for bill in bills:
            all_bill_trans.extend(bill['transactions'])
        
        # 去重
        seen = set()
        unique_trans = []
        for t in all_bill_trans:
            key = (t['date'], t['desc'], t['amount'])
            if key not in seen:
                seen.add(key)
                unique_trans.append(t)
        
        print(f"  找到 {len(unique_trans)} 笔账单交易（含去重）")
        
        # 3. 获取Notion记录
        print(f"\n2. 从Notion获取{y}年{m}月招行记录...")
        notion_records = get_notion_records_for_cmb(y, m)
        print(f"  找到 {len(notion_records)} 条记录")
        
        # 4. 对账：按(日期+金额)分组计数
        print(f"\n3. 开始对账...")
        
        # 账单分组：(日期+金额) -> [交易列表]
        bill_group = defaultdict(list)
        for t in unique_trans:
            key = (t['date'], abs(t['amount']))
            bill_group[key].append(t)
        
        # Notion分组：(日期+金额) -> [记录列表]
        notion_group = defaultdict(list)
        for r in notion_records:
            key = (r['date'], abs(r['amount']))
            notion_group[key].append(r)
        
        all_keys = set(bill_group.keys()) | set(notion_group.keys())
        
        to_update = []
        not_in_bill = []
        not_in_notion = []
        count_mismatch = []
        
        for key in sorted(all_keys):
            notion_list = notion_group.get(key, [])
            bill_list = bill_group.get(key, [])
            notion_count = len(notion_list)
            bill_count = len(bill_list)
            
            if notion_count == 0:
                for t in bill_list:
                    not_in_notion.append(t)
            elif bill_count == 0:
                for r in notion_list:
                    not_in_bill.append(r)
            elif notion_count == bill_count:
                for r in notion_list:
                    to_update.append(r)
            else:
                for r in notion_list:
                    count_mismatch.append({'record': r, 'notion_count': notion_count, 'bill_count': bill_count})
                for t in bill_list[notion_count:]:
                    not_in_notion.append(t)
        
        print(f"  ✅ 匹配（笔数相等）: {len(to_update)} 笔")
        print(f"  ❌ 账单有Notion无: {len(not_in_notion)} 笔")
        print(f"  ❓ Notion有账单无: {len(not_in_bill)} 笔")
        
        # 5. 更新状态
        print(f"\n4. 更新Notion状态...")
        updated = 0
        for record in to_update:
            result = update_status(record['id'])
            if result.get('id'):
                updated += 1
        print(f"  已更新 {updated} 笔为「已对账」")
        
        # 6. 输出结果
        print(f"\n{'='*50}")
        print(f"📋 {y}年{m}月招行对账结果")
        print(f"{'='*50}")
        print(f"待更新为已对账: {len(to_update)} 笔")
        print(f"Notion有账单无: {len(not_in_bill)} 笔")
        print(f"笔数不匹配: {len(count_mismatch)} 笔")
        print(f"账单有Notion无: {len(not_in_notion)} 笔")
        
        if to_update:
            print(f"\n**✅ 已自动更新为已对账（{len(to_update)}笔）**")
        
        if not_in_bill:
            print(f"\n**❌ Notion有账单无（{len(not_in_bill)}笔）**")
            print(f"| 时间 | 名称 | 金额 | 分类 | 对账状态 |")
            print(f"|------|------|------|------|------|")
            for r in not_in_bill:
                cat = r.get('category', '')
                status = r.get('status', '') or '未对账'
                print(f"| {r['datetime']} | {r['name']} | ¥{abs(r['amount']):.2f} | {cat} | {status} |")
        
        if count_mismatch:
            print(f"\n**⚠️ 笔数不匹配（{len(count_mismatch)}笔）**")
            print(f"| 时间 | 名称 | 金额 | 对账状态 | Notion笔数 | 账单笔数 |")
            print(f"|------|------|------|------|-----------|----------|")
            for item in count_mismatch:
                r = item['record']
                status = r.get('status', '') or '未对账'
                print(f"| {r['datetime']} | {r['name']} | ¥{abs(r['amount']):.2f} | {status} | {item['notion_count']} | {item['bill_count']} |")
        
        # 过滤只保留对账月份的账单交易
        target_month = f"{y}-{m:02d}"
        filtered_not_in_notion = [t for t in not_in_notion if t['date'].startswith(target_month)]
        
        if filtered_not_in_notion:
            print(f"\n**❓ 账单有Notion无（{len(filtered_not_in_notion)}笔）**")
            print(f"| 时间 | 描述 | 金额 | 类型 |")
            print(f"|------|------|------|------|")
            for t in filtered_not_in_notion:
                print(f"| {t['date']} | {t['desc']} | ¥{abs(t['amount']):.2f} | {t['type']} |")
        
        # 保存结果
        result_data = {
            'config': {'start_date': f'{y}-{m:02d}', 'end_date': f'{end_year}-{end_month:02d}', 'bank': 'CMB'},
            'bill_transactions': unique_trans,
            'notion_records': notion_records,
            'to_update': [{'date': r['date'], 'name': r['name'], 'amount': r['amount'], 'id': r['id'], 'datetime': r.get('datetime', '')} for r in to_update],
            'not_in_bill': [{'date': r['date'], 'name': r['name'], 'amount': r['amount'], 'id': r.get('id', ''), 'datetime': r.get('datetime', ''), 'status': r.get('status', '')} for r in not_in_bill],
            'not_in_notion': [{'date': t['date'], 'desc': t['desc'], 'amount': t['amount'], 'type': t['type']} for t in filtered_not_in_notion],
            'count_mismatch': [{'record': item['record'], 'notion_count': item['notion_count'], 'bill_count': item['bill_count']} for item in count_mismatch],
        }
        
        with open('/home/john-liu/.openclaw/workspace/scripts/cmb_reconcile_result.json', 'w', encoding='utf-8') as f:
            json.dump(result_data, f, ensure_ascii=False, indent=2)
        
        print(f"\n💾 结果已保存到 cmb_reconcile_result.json")

if __name__ == '__main__':
    main()
