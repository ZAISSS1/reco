"""週選跨式：回測逐筆（bt_trades.json，Excel 匯出）＋網站實際進場的每日損益（FinMind 選擇權日資料）
出場規則（同回測）：倍數基數＝min(進場價,100)；當天盤中碰10倍→10倍；當晚夜盤或隔天日盤開盤≥5倍→開盤價；
之後開盤≥10倍→開盤價、盤中碰10倍→10倍；其餘放到結算。費用每口每邊22元，歸零不收出場費。"""
import json, os, datetime, urllib.request, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__))
LIVE_FROM = '2026/11/03'           # 這天起的進場用網站紀錄算（回測 Excel 到 11/02 已結束的單）
API = 'https://api.finmindtrade.com/api/v4/data'
_C = {}


def fm(start, end, tok):
    k = (start, end)
    if k not in _C:
        q = urllib.parse.urlencode(dict(dataset='TaiwanOptionDaily', data_id='TXO', start_date=start, end_date=end, token=tok))
        _C[k] = json.loads(urllib.request.urlopen(API + '?' + q, timeout=120).read()).get('data', [])
    return _C[k]


def tx_open(d, tok):
    """結算日台指期近月日盤開盤（近似最後結算價，FinMind 價內結算價常給 0 時用）"""
    k = ('TX', d)
    if k not in _C:
        q = urllib.parse.urlencode(dict(dataset='TaiwanFuturesDaily', data_id='TX', start_date=d, end_date=d, token=tok))
        L = [r for r in json.loads(urllib.request.urlopen(API + '?' + q, timeout=60).read()).get('data', [])
             if r['trading_session'] == 'position' and r['contract_date'].strip().isdigit() and float(r['open'] or 0) > 0]
        _C[k] = float(sorted(L, key=lambda r: r['contract_date'])[0]['open']) if L else None
    return _C[k]


def parity(rows, con, d):
    """到期日同合約 Call−Put 收盤反推結算指數（和回測一致）"""
    C, P = {}, {}
    for q in rows:
        if q['date'] != d or q['trading_session'] != 'position' or q['contract_date'].strip() != con or float(q['close'] or 0) <= 0: continue
        (C if q['call_put'] == 'call' else P)[float(q['strike_price'])] = float(q['close'])
    S = sorted(k + C[k] - P[k] for k in C if k in P)
    return S[len(S) // 2] if S else None


def con_code(h):
    n, e = h.get('name') or '', (h.get('exp') or '').replace('/', '')
    if '月選' in n: return e[:6]
    return e[:6] + 'W' + n[-1]


def settle(rows, con, K, cp, px, q, d0, exp, today, tok=None):
    base = min(px, 100); cpn = 'call' if cp == 'C' else 'put'
    R = [r for r in rows if r['contract_date'].strip() == con and float(r['strike_price']) == K and r['call_put'] == cpn]
    pos = sorted([r for r in R if r['trading_session'] == 'position'], key=lambda r: r['date'])
    night = {r['date']: r for r in R if r['trading_session'] == 'after_market'}
    days = [r for r in pos if d0 <= r['date'] <= exp]
    mark = None; res = None
    for k, r in enumerate(days):
        o, hi = float(r['open'] or 0), float(r['max'] or 0)
        if k == 0:
            if hi >= 10 * base: res = (10 * base, '當天碰10倍', r['date'])
        else:
            nt = night.get(r['date']); no, nh = (float(nt['open'] or 0), float(nt['max'] or 0)) if nt else (0, 0)
            if no > 0 and ((k == 1 and no >= 5 * base) or no >= 10 * base): res = (no, '夜盤開盤≥5倍' if k == 1 and no < 10 * base else '夜盤開盤≥10倍', r['date'] + ' 夜')
            elif nh >= 10 * base: res = (10 * base, '夜盤碰10倍', r['date'] + ' 夜')
            elif o > 0 and ((k == 1 and o >= 5 * base) or o >= 10 * base): res = (o, '開盤≥5倍' if k == 1 and o < 10 * base else '開盤≥10倍', r['date'])
            elif hi >= 10 * base: res = (10 * base, '盤中碰10倍', r['date'])
        if res: break
        if float(r['close'] or 0) > 0: mark = float(r['close'])
        if r['date'] == exp:
            sp = float(r['settlement_price'] or 0)
            if sp == 0:
                F = parity(rows, con, exp) or (tx_open(exp, tok) if tok else None)
                if F: sp = max(F - K, 0) if cp == 'C' else max(K - F, 0)
            res = (round(sp, 1), '結算', exp); break
    if not res:
        # 最後一個日盤之後已收盤的夜盤（期交所把夜盤標成隔天日期）：隔天日盤資料還沒出來前也要先判斷
        last = days[-1]['date'] if days else d0; k = max(len(days), 1)
        for nd in sorted(n for n in night if last < n <= exp):
            nt = night[nd]; no, nh = float(nt['open'] or 0), float(nt['max'] or 0)
            if no > 0 and ((k == 1 and no >= 5 * base) or no >= 10 * base): res = (no, '夜盤開盤≥5倍' if k == 1 and no < 10 * base else '夜盤開盤≥10倍', nd + ' 夜')
            elif nh >= 10 * base: res = (10 * base, '夜盤碰10倍', nd + ' 夜')
            if res: break
            if float(nt['close'] or 0) > 0: mark = float(nt['close'])
    fee =lambda x: 22 * q + (22 * q if x > 0 else 0)
    if res:
        xp, how, xd = res
        return dict(xp=xp, how=how, xd=xd, pnl=round((xp - px) * 50 * q - fee(xp)), done=True)
    m = mark if mark is not None else px
    return dict(xp=m, how='持有中', xd='', pnl=round((m - px) * 50 * q - fee(m)), done=False)


def live(H, tok, today):
    """回傳實際交易（新到舊），結果寫回 H[d]['res']（結束的不再重算）"""
    out = []
    for d, h in sorted(H.items()):
        if d < LIVE_FROM or h.get('verdict') != '進場': continue
        legs = [x for x in h.get('legs', []) if x.get('q')]
        if not legs: continue
        if not (h.get('res') and all(r.get('done') for r in h['res'])):
            try:
                d0, exp = d.replace('/', '-'), h['exp'].replace('/', '-')
                rows = fm(d0, min(exp, today), tok); con = con_code(h)
                h['res'] = [dict(cp=x['cp'], K=x['K'], px=x['px'], q=x['q'], **settle(rows, con, x['K'], x['cp'], x['px'], x['q'], d0, exp, today, tok)) for x in legs]
            except Exception as e:
                print('實際損益計算失敗', d, e)
        out.append(dict(d=d, wd=h.get('wd'), name=h.get('name'), exp=h.get('exp'), chg=h.get('chg'), r10=h.get('r10'), r3=h.get('r3'),
                        ma=h.get('ma'), ma_below=h.get('ma_below'), ma_n=h.get('ma_n'), res=h.get('res') or []))
    return out[::-1]


def bt():
    try: return [x for x in json.load(open(os.path.join(HERE, 'bt_trades.json'), encoding='utf-8')) if x['d'] < LIVE_FROM]
    except Exception: return []
