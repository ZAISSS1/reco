# 每日進場檢查工具：只做W・週四不進場（100點版）＋20日漲跌篩選＋120MA條件
import urllib.request, urllib.error, urllib.parse, csv, io, json, datetime, os, sys, webbrowser, html, re, time
from collections import defaultdict

if sys.stdout is None:  # 用 pythonw（排程）執行時沒有主控台
    sys.stdout = sys.stderr = open(os.devnull, 'w', encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = next((p for p in (os.path.join(HERE, 'finmind_token.txt'), os.path.join(os.path.dirname(HERE), 'finmind_token.txt'),
                               os.path.join(os.path.dirname(os.path.dirname(HERE)), 'finmind_token.txt'))
                   if os.path.exists(p)), '')
EARLY = '--early' in sys.argv     # 12:00 前已確定不進場的提前通知：不等資料、寄信
MANUAL = EARLY or '--manual' in sys.argv   # 網頁「立即更新」按鈕觸發：不等 12:00 資料、不寄信
CLOUD = '--cloud' in sys.argv     # 雲端（GitHub）模式：不開瀏覽器、不跳視窗、輸出到 site/index.html
now_tw = lambda: datetime.datetime.utcnow() + datetime.timedelta(hours=8)   # 一律用台灣時間
today_tw = lambda: now_tw().date()
LOW, HIGH = -1.0, 3.0            # 20日漲跌在這個區間 → 不進場
RULE = {0: 7, 1: 6, 2: 5, 4: 3}  # 週一剩7、週二剩6、週三剩5、週五剩3；週四不進場
WD = '一二三四五六日'


def _open(req, timeout=60):
    """連線暫時失敗（例如期交所 520、逾時）就重試，最多 4 次；401/403/404 等不重試。"""
    for i in range(4):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if i == 3 or (e.code < 500 and e.code != 429):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if i == 3:
                raise
        time.sleep(5 * (i + 1))


SINGLE_LOTS = 2                  # 只剩一腳能買時，把另一腳預算加進來買幾口（改成 1 就是 A+ 原版）


def taifex_daily(start, end):
    """期交所一次最多查一個月，分段下載。"""
    out, s = {}, start
    while s <= end:
        e = min(s + datetime.timedelta(27), end)
        out.update(_taifex_chunk(s, e))
        s = e + datetime.timedelta(1)
    return out


def _taifex_chunk(start, end):
    data = urllib.parse.urlencode(dict(down_type=1, commodity_id='TX', commodity_id2='',
                                       queryStartDate=start.strftime('%Y/%m/%d'),
                                       queryEndDate=end.strftime('%Y/%m/%d'))).encode()
    raw = _open(urllib.request.Request('https://www.taifex.com.tw/cht/3/futDataDown', data=data),
                                 timeout=120).read()
    by = defaultdict(list)
    for x in csv.reader(io.StringIO(raw.decode('big5', 'replace'))):
        if len(x) > 17 and x[1].strip() == 'TX' and x[17].strip() == '一般' and '/' not in x[2]:
            try:
                by[x[0].strip()].append((int(x[9] or 0), float(x[6]), x[2].strip()))
            except ValueError:
                pass
    return {d: max(L)[1:] for d, L in by.items()}  # 成交量最大的月份（近月）收盤


_FM = {}   # 已收盤日期的快取（背景監看用，避免重複下載）


def finmind_bars(day, tok):
    if day not in _FM:
        b = _finmind_bars(day, tok)
        if not b or day >= today_tw().isoformat():
            return b
        _FM[day] = b
    return _FM[day]


def _finmind_bars(day, tok):
    url = f"https://api.finmindtrade.com/api/v4/data?dataset=TaiwanFuturesTick&data_id=TX&start_date={day}"
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + tok})
    js = json.loads(_open(req, timeout=180).read())
    rows = [x for x in js.get('data', []) if x['date'][:10] == day and '08:45' <= x['date'][11:16] <= '13:45'
            and x['contract_date'].isdigit()]
    if not rows:
        return {}
    near = min(x['contract_date'] for x in rows)
    bars = {}
    for x in rows:
        if x['contract_date'] != near:
            continue
        hh, mm = int(x['date'][11:13]), int(x['date'][14:16])
        if (hh, mm) == (13, 45):
            hh, mm = 13, 44
        m = hh * 60 + mm
        b = m - (m - 525) % 5
        k = f'{b // 60:02d}:{b % 60:02d}'
        p = x['price']
        v = bars.get(k)
        if v is None:
            bars[k] = [p, p, p, p]
        else:
            v[1] = max(v[1], p); v[2] = min(v[2], p); v[3] = p
    return bars


def mis_bars_today():
    """期交所行情網：台指期近月今天日盤的1分K → 合成5分K（盤中就有，FinMind 要收盤後才有）。"""
    H = {'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'}
    def post(ep, body):
        req = urllib.request.Request('https://mis.taifex.com.tw/futures/api/' + ep, data=json.dumps(body).encode(), headers=H)
        return json.loads(_open(req, timeout=60).read())['RtData']
    L = post('getQuoteList', {"MarketType": "0", "SymbolType": "F", "KindID": "1", "CID": "TXF", "ExpireMonth": "",
                              "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"})['QuoteList']
    sid = next(x['SymbolID'] for x in L if re.match(r'^TXF[A-L]\d-F$', x['SymbolID']))  # 第一個＝近月
    r = post('getChartData1M', {"SymbolID": sid})
    if r.get('Quote', {}).get('CDate') != f'{today_tw():%Y%m%d}':
        return {}                                      # 休市日會回傳前一天的資料
    bars = {}
    for t, o_, h, l, c, v in r.get('Ticks', []):
        m = int(t[:2]) * 60 + int(t[2:4]) - 1          # 時間是這根1分K的結束時間
        if not 525 <= m <= 824:
            continue
        b = m - (m - 525) % 5; k = f'{b // 60:02d}:{b % 60:02d}'
        o_, h, l, c = float(o_), float(h), float(l), float(c)
        x = bars.get(k)
        if x is None: bars[k] = [o_, h, l, c]
        else: x[1] = max(x[1], h); x[2] = min(x[2], l); x[3] = c
    return bars


def taifex_quotes():
    """期交所即時行情（日盤）：回傳 W 週選每一檔的 (到期日, 履約價, C/P, 成交價, 買價, 賣價, 時間)。"""
    body = {"MarketType": "0", "SymbolType": "O", "KindID": "1", "CID": "TXO", "ExpireMonth": "",
            "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}
    req = urllib.request.Request('https://mis.taifex.com.tw/futures/api/getQuoteList', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'})
    L = json.loads(_open(req, timeout=60).read())['RtData']['QuoteList']
    out = []
    for x in L:
        name = x.get('DispEName', '')
        m = re.match(r'^(\w{3})(\d+)([A-X])\d-O$', x.get('SymbolID', ''))
        e = re.search(r'\((\d{4}/\d{2}/\d{2})\)', name)
        mm = re.match(r'^TXO(\d{2})(\d)$', name)
        if not m:
            continue
        if e and re.search(r'W\d', name):
            exp = e.group(1)
        elif mm:  # 月選：到期日＝該月第三個週三
            y, mo = 2020 + int(mm.group(2)), int(mm.group(1))
            d1 = datetime.date(y, mo, 1)
            exp = (d1 + datetime.timedelta((2 - d1.weekday()) % 7 + 14)).strftime('%Y/%m/%d')
            name = f'TXO {y}/{mo:02d} 月選'
        else:
            continue
        cp = 'C' if m.group(3) <= 'L' else 'P'
        f = lambda v: float(v) if v not in ('', None) and float(v) > 0 else None
        out.append(dict(exp=exp, K=int(m.group(2)), cp=cp, last=f(x.get('CLastPrice')),
                        bid=f(x.get('CBidPrice1')), ask=f(x.get('CAskPrice1')), t=x.get('CTime', ''),
                        name=name if mm else name.split(' ')[0], monthly=bool(mm)))
    return out


def pick_options(D):
    """找下一個週三到期的 W，挑權利金最接近100點（85~110）的 Call 與 Put。"""
    target = next_wed(D)
    q = taifex_quotes()
    exps = sorted({x['exp'] for x in q})
    if not exps:
        return dict(error='期交所即時行情抓不到 W 週選')
    best = min(exps, key=lambda e: abs((datetime.datetime.strptime(e, '%Y/%m/%d').date() - target).days))
    if abs((datetime.datetime.strptime(best, '%Y/%m/%d').date() - target).days) > 2:
        return dict(error=f'找不到 {target:%m/%d} 附近到期的 W（目前掛牌：{", ".join(exps)}）')
    q = [x for x in q if x['exp'] == best]
    if any(not x['monthly'] for x in q):
        q = [x for x in q if not x['monthly']]
    res = dict(exp=best, name=q[0]['name'], monthly=q[0]['monthly'])
    for cp in 'CP':
        cand = []
        for x in q:
            if x['exp'] != best or x['cp'] != cp:
                continue
            px = x['last'] or ((x['bid'] + x['ask']) / 2 if x['bid'] and x['ask'] else None)
            if px:
                cand.append((abs(px - 100), x['K'], px, x))
        if cand:
            _, K, px, x = min(cand, key=lambda a: (a[0], a[1]))
            res[cp] = dict(K=K, px=px, bid=x['bid'], ask=x['ask'], t=x['t'], ten=round(min(px, 100) * 10),
                           five=round(min(px, 100) * 5), inrange=85 <= px <= 110)
        else:
            res[cp] = None
    return res


def popup(title, text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x40 | 0x40000)  # 資訊圖示＋置頂
    except Exception:
        pass


def next_wed(D):
    """週五→下週三（剩3日）；週一/二/三→下週的週三。"""
    if D.weekday() == 4:
        return D + datetime.timedelta(5)
    return D + datetime.timedelta((2 - D.weekday()) % 7 + (7 if D.weekday() <= 2 else 0))



# ── 空頭警示（1-3 研究，2026-12）：只提示，不改進場判斷、合約和口數 ──
CAP_START, CAP_FROM = 100000, '2026/11/03'   # 本金 10 萬；網站實際交易從這天開始累計
CAP_STOP, CAP_FLOOR = 50000, 30000           # 本金停止線（建議暫停）／完全停


def bear_status(closes, prev):
    """用台指期近月收盤（到昨天）算空頭排列、60日跌幅、觀察線。"""
    c = [closes[d][0] for d in prev]
    m = lambda a: sum(a) / len(a)
    pc = c[-1]
    b = dict(pc=pc, n=len(c))
    if len(c) < 140:
        b['err'] = f'收盤資料只有 {len(c)} 天，需要 140 天'
        return b
    ma20, ma60, ma120, ma120o = m(c[-20:]), m(c[-60:]), m(c[-120:]), m(c[-140:-20])
    b.update(ma20=ma20, ma60=ma60, ma120=ma120, ma120_down=ma120 < ma120o, r60=(pc / c[-61] - 1) * 100,
             hi=max(c), dd=(pc / max(c) - 1) * 100)
    b['arr'] = pc < ma20 < ma60 < ma120 and ma120 < ma120o
    # 觀察線：過去 120 日（不含昨天）最低收盤，若比之前高點低 20% 以上，就是「大跌後低點」
    w = c[-121:-1]; j = min(range(len(w)), key=lambda k: w[k]); L = w[j]; jd = prev[-121 + j]
    pk = max(c[:len(c) - 121 + j + 1])
    if L <= pk * 0.8:
        reb = max(w[j + 1:]) if j < len(w) - 1 else L
        b.update(line=L, line_d=jd, line_gap=(pc / L - 1) * 100, broke=pc < L and reb >= L * 1.1)
    return b


def capital_status(b):
    """帳戶估計＝本金 10 萬＋網站實際交易（2026/11/03 起）累計淨損益。"""
    import reco_trades
    H = load_history()
    if not H:   # 本機版沒有 history.json → 讀旁邊 reco-cloud 的雲端紀錄
        alt = os.path.join(os.path.dirname(HERE), 'reco-cloud', 'history.json')
        if os.path.exists(alt): H = json.load(open(alt, encoding='utf-8'))
    tok = os.environ.get('FINMIND_TOKEN') or (open(TOKEN_FILE, encoding='utf-8').read().strip() if TOKEN_FILE else '')
    live = reco_trades.live(H, tok, today_tw().isoformat()) if H else []
    pn = sum(x['pnl'] for t in live for x in t['res'] if t['d'] >= CAP_FROM)
    eq = CAP_START + pn
    above60 = b.get('ma60') is not None and b['pc'] > b['ma60']
    if eq < CAP_FLOOR: st, msg = 'red', f'帳戶估 {eq:,.0f} < 3 萬：建議完全停'
    elif eq < CAP_STOP and not above60: st, msg = 'red', f'帳戶估 {eq:,.0f} < 5 萬：建議暫停，等收盤站回 60 日線'
    elif eq < CAP_STOP: st, msg = 'orange', f'帳戶估 {eq:,.0f} < 5 萬，已站回 60 日線：可恢復，建議每腳 1 口'
    else: st, msg = 'green', f'帳戶估 {eq:,.0f}（停止線 5 萬）'
    return dict(eq=eq, n=len(live), st=st, msg=msg)


def bear_lines(o):
    """回傳 (燈號, [文字行])，給網頁、信件、Bark 共用。"""
    b, cap = o.get('bear') or {}, o.get('cap') or {}
    if b.get('err'): return 'wait', [f"空頭警示：{b['err']}"]
    L = []
    arr = b['arr']
    L.append(f"空頭排列：{'成立 ⚠' if arr else '沒有'}（昨收 {b['pc']:,.0f}・20日線 {b['ma20']:,.0f}・60日線 {b['ma60']:,.0f}・120日線 {b['ma120']:,.0f}{'↓' if b['ma120_down'] else '↑'}）")
    L.append(f"60日漲跌 {b['r60']:+.1f}%・距近 140 日高點 {b['dd']:+.1f}%")
    if 'line' in b:
        L.append(f"觀察線（大跌後低點）：{b['line']:,.0f}（{b['line_d'][5:]}），" + ('已跌破 ⚠' if b['broke'] else f"目前還高 {b['line_gap']:+.1f}%"))
    else:
        L.append('觀察線：近 120 日沒有跌 20% 以上的低點')
    if cap: L.append('本金：' + cap['msg'])
    if arr: L.insert(0, '⚠ 建議：空頭排列亮燈期間，每腳只買 1 口（網站顯示 ×2 口時，自己改買 1 口）')
    lv = 'red' if cap.get('st') == 'red' else ('orange' if arr or b.get('broke') or cap.get('st') == 'orange' else 'green')
    return lv, L


def main():
    D = today_tw()
    if len(sys.argv) > 1 and sys.argv[1][:1].isdigit():
        D = datetime.datetime.strptime(sys.argv[1], '%Y-%m-%d').date()
    while D.weekday() >= 5:
        D += datetime.timedelta(1)
    Ds = D.strftime('%Y/%m/%d')
    closes = taifex_daily(D - datetime.timedelta(210), D)   # 210 天：空頭警示的 120 日線需要約 140 個交易日
    prev = sorted(d for d in closes if d < Ds)
    o = dict(date=Ds, wd=WD[D.weekday()], wd_ok=D.weekday() in RULE)
    # ② 20日漲跌：昨天收盤 vs 今天往回數第20個交易日的收盤
    pc_d, ref_d = prev[-1], prev[-20]
    pc, ref = closes[pc_d][0], closes[ref_d][0]
    chg = (pc / ref - 1) * 100
    o.update(pc_d=pc_d, pc=pc, ref_d=ref_d, ref=ref, chg=chg, chg_ok=not (LOW < chg < HIGH))
    # A+ 短線篩選：10日漲跌（昨收 vs 往回第11個交易日）、3日漲跌（昨收 vs 往回第4個交易日）
    r10 = (pc / closes[prev[-11]][0] - 1) * 100
    r3 = (pc / closes[prev[-4]][0] - 1) * 100
    o.update(r10=r10, r3=r3)
    try:   # 空頭警示：只提示，不影響下面的進場判斷
        o['bear'] = bear_status(closes, prev)
    except Exception as e:
        o['bear'] = dict(err=f'計算失敗：{e}')
    try:
        o['cap'] = capital_status(o['bear'])
    except Exception as e:
        o['cap'] = dict(st='wait', msg=f'帳戶估算失敗：{e}')
    # ③ 120MA（排程模式下，若今天上午資料還沒齊，每分鐘重試，最多 10 次）
    try:
        tok = os.environ.get('FINMIND_TOKEN') or open(TOKEN_FILE, encoding='utf-8').read().strip()
        past = []
        for d in prev[-3:]:
            past += [(d, k, *v) for k, v in sorted(finmind_bars(d.replace('/', '-'), tok).items())]
        retry = ('--notify' in sys.argv or CLOUD) and o['wd_ok'] and o['chg_ok'] and not MANUAL
        for attempt in range(10 if retry else 1):
            tb = {}
            if D == today_tw():
                try: tb = mis_bars_today()
                except Exception: tb = {}
            t_ = now_tw()
            if D == today_tw() and t_.hour < 12:           # 12:00 前只看已收完的 5 分K（多等 1 分鐘）
                tb = {k: v for k, v in tb.items() if int(k[:2]) * 60 + int(k[3:]) + 6 <= t_.hour * 60 + t_.minute}
            elif len([k for k in tb if k < '12:00']) < 39:
                tb = finmind_bars(Ds.replace('/', '-'), tok) or tb
            seq = past + [(Ds, k, *v) for k, v in sorted(tb.items())]
            morning = [i for i, s in enumerate(seq) if s[0] == Ds and s[1] < '12:00']
            if len(morning) >= 39 or D != today_tw():
                break
            time.sleep(60)
        below = touch = above = 0
        for i in morning:
            m = sum(s[5] for s in seq[i - 119:i + 1]) / 120
            l, h = seq[i][4], seq[i][3]
            if l <= m <= h: touch += 1
            elif l > m: above += 1
            else: below += 1
        if len(morning) < 35 and not touch and not above and D != today_tw() or not morning:
            ma = dict(status=f'今天上午的5分K還不夠（目前 {len(morning)} 根，需要 39 根）。請 12:00 之後再執行，或自行看盤確認')
        else:
            ma = dict(status='OK' if touch == 0 and above == 0 else 'NG', below=below, touch=touch, above=above,
                      n=len(morning), last_ma=round(m))
    except Exception as e:
        ma = dict(status=f'無法取得 FinMind 資料：{e}')
    o['ma'] = ma
    if o['wd_ok']:
        o['contract'] = (f"{next_wed(D):%m/%d}（週三）到期的 W，剩約 {RULE[D.weekday()]} 個交易日；"
                         f"權利金選最接近 100 點（85~110）的 Call 與 Put 各 1 口")
    monthly = o['wd_ok'] and 15 <= next_wed(D).day <= 21   # 第三個週三＝月選結算，沒有 W
    if not o['wd_ok']:
        verdict, why = '不進場', '今天是星期四，規則不做'
    elif monthly:
        verdict, why = '不進場', f'{next_wed(D):%m/%d} 是月選結算日（沒有W週選），規則只買W'
    elif not o['chg_ok']:
        verdict, why = '不進場', f'20日漲跌 {chg:+.2f}%，落在 −1% ~ +3% 之間（慢漲或盤整）'
    elif ma['status'] == 'NG':
        verdict, why = '不進場', '上午的 K 棒有碰到或站上 120MA'
    elif ma['status'] == 'OK' and ma.get('n', 39) < 39 and D == today_tw():
        verdict, why = '待確認', f"目前上午 {ma['n']}/39 根都在 120MA 下方，要 12:00 收完 39 根才算數（暫定）"
    elif ma['status'] == 'OK':
        verdict, why = '進場', '三個條件全部符合'
    else:
        verdict, why = '待確認', '星期和 20 日漲跌都符合，只剩 120MA 條件要確認'
    o['verdict'], o['why'] = verdict, why
    o['final_no'] = verdict == '不進場'      # 星期／月選／20日／120MA 不合格：之後不會再變
    if True:  # 不進場也列出履約價供參考
        try:
            o['opt'] = pick_options(D)
            op_ = o['opt']
            if op_.get('P'):   # A+：不買 Put ＝ 20日漲>3% 或 3日跌>2%
                if chg >= HIGH: op_['P']['skip'] = '20日漲 > 3%'
                elif r3 < -2: op_['P']['skip'] = f'3日跌 {r3:.1f}%（> 2%）'
            if op_.get('C') and r10 > 3:   # A+：不買 Call ＝ 10日漲>3%
                op_['C']['skip'] = f'10日漲 {r10:.1f}%（> 3%）'
            buy = [cp for cp in 'CP' if op_.get(cp) and op_[cp]['inrange'] and not op_[cp].get('skip')]
            for cp in buy:
                op_[cp]['q'] = SINGLE_LOTS if len(buy) == 1 else 1
            o['buy'] = buy
            both = all(op_.get(cp) and op_[cp].get('skip') for cp in 'CP')
            if both and verdict in ('進場', '待確認'):
                o['final_no'] = True
            if verdict == '待確認' and not buy and not both:
                why += '；目前報價買不到，12:00 再看'
            elif verdict in ('進場', '待確認') and not buy:
                verdict, why = '不進場', '條件符合，但 Call 和 Put 都被篩掉或買不到'
            elif verdict == '進場' and len(buy) == 1:
                nm = 'Call' if buy[0] == 'C' else 'Put'
                why = f'三個條件全部符合・只買 {nm} {SINGLE_LOTS} 口（另一腳預算加進來）'
            elif verdict == '進場':
                why = '三個條件全部符合・Call＋Put 各 1 口'
            o['verdict'], o['why'] = verdict, why
        except Exception as e:
            o['opt'] = dict(error=f'抓即時報價失敗：{e}')
    if CLOUD:
        save_history(o)
    write_html(o, [(d, closes[d][0]) for d in prev[-25:]])
    lines = [f"{Ds}（週{o['wd']}）→ {verdict}：{why}",
             f"20日漲跌：{pc_d} 收 {pc:,.0f} vs {ref_d} 收 {ref:,.0f} = {chg:+.2f}%",
             f"短線：10日 {r10:+.2f}%、3日 {r3:+.2f}%",
             f"120MA：{ma_text(ma)}"]
    op = o.get('opt')
    if op:
        if op.get('error'):
            lines.append(op['error'])
        else:
            tag = '【僅供參考，今天不進場】' if verdict == '不進場' else ''
            lines.append(f"{tag}合約：{op['name']}（{op['exp']} 到期）")
            for cp, nm in (('C', 'Call'), ('P', 'Put')):
                v = op.get(cp)
                if not v:
                    lines.append(f"  {nm}：抓不到報價")
                elif v.get('skip'):
                    lines.append(f"  {nm}：履約價 {v['K']}，價格 {v['px']:g}（{v['skip']}，A+方案這一腳不買）")
                elif v['inrange']:
                    lines.append(f"  {nm}：履約價 {v['K']}，價格 {v['px']:g}，買 {v.get('q', 1)} 口（10倍出場價 {v['ten']}）")
                else:
                    lines.append(f"  {nm}：最接近100點的是履約價 {v['K']}，價格 {v['px']:g}"
                                 f"（超出85~110，依規則這一腳不買）")
    print('\n'.join(lines))
    if '--notify' in sys.argv:
        popup('選擇權-1200週選跨式-交易工具', '\n'.join(lines))
    if (CLOUD and not MANUAL) or (EARLY and o.get('final_no')) or '--mail' in sys.argv:
        send_mail(mail_subject(o), mail_body(o))
        send_bark(o)


def mail_body(o):
    """信件內文：先列進場條件，空一行，再列要買的合約、履約價、價格、口數。"""
    ok = lambda b: '✅' if b else '❌'
    ma = o['ma']
    ma_ok = ma['status'] == 'OK'
    ma_mark = ok(ma_ok) if ma['status'] in ('OK', 'NG') else '⏳'
    L = [f"【{o['verdict']}】{o['why']}", f"{o['date']}（週{o['wd']}）", '',
         '■ 進場條件',
         f"{ok(o['wd_ok'])} ① 星期：週{o['wd']}（週四不做）",
         f"{ok(o['chg_ok'])} ② 20日漲跌：{o['chg']:+.2f}%（不能在 −1% ~ +3%）",
         f"　　　{o['pc_d'][5:]} 收 {o['pc']:,.0f} ／ {o['ref_d'][5:]} 收 {o['ref']:,.0f}",
         f"{ma_mark} ③ 120MA：上午39根要全在MA下方",
         f"　　　{ma_text(ma)}",
         f"🔎 ④ 短線篩選：10日 {o['r10']:+.2f}%、3日 {o['r3']:+.2f}%",
         '　　　（10日漲>3% 不買Call、3日跌>2% 不買Put）', '']
    lv, bl = bear_lines(o)
    L += [f"■ 空頭警示 {dict(green='🟢', orange='🟠', red='🔴', wait='⏳')[lv]}（只提醒，不影響上面的進場判斷）"] + ['　' + x for x in bl] + ['']
    op = o.get('opt') or {}
    L.append('■ 買什麼' if o['verdict'] == '進場' else '■ 合約（今天不進場，僅供參考）')
    if op.get('error'):
        L.append(op['error'])
    elif op:
        L.append(f"合約：{op['name']}（臺指選擇權 W 週選・{op['exp']} 週三到期）")
        for cp, nm in (('C', 'Call'), ('P', 'Put')):
            v = op.get(cp)
            L.append('')
            if not v:
                L.append(f"▸ {nm}：抓不到報價")
            elif v.get('skip'):
                L.append(f"▸ {nm}：不買（{v['skip']}）")
                L.append(f"　　參考：履約價 {v['K']:,}・價格 {v['px']:g} 點")
            elif not v['inrange']:
                L.append(f"▸ {nm}：不買（最接近100點的價格 {v['px']:g}，超出 85~110）")
                L.append(f"　　參考：履約價 {v['K']:,}")
            else:
                q = v.get('q', 1)
                act = '買' if o['verdict'] == '進場' else '（若進場）買'
                L += [f"▸ {nm}：{act} {q} 口",
                      f"　　履約價：{v['K']:,}",
                      f"　　價格：{v['px']:g} 點（買價 {v['bid'] or '-'}／賣價 {v['ask'] or '-'}）",
                      f"　　金額：約 {v['px'] * 50 * q:,.0f} 元（{v['px']:g} 點 × 50 × {q} 口）",
                      f"　　出場：5倍 {v['five']}・10倍 {v['ten']:,} 點"]
    L += ['', '網頁：https://zaisss1.github.io/reco/']
    return '\n'.join(L)


def mail_subject(o):
    """信件標題：結果＋合約名稱＋要買的腳。例：【進場】11/06 TX2W2（11/11到期）Call 42800 ×2口 @106"""
    op = o.get('opt') or {}
    s = f"【{o['verdict']}】{o['date'][5:]}"
    t = now_tw()
    if EARLY:
        s = f"（{t:%H:%M} 提前確定）" + s
    elif CLOUD and t.hour * 60 + t.minute >= 13 * 60:      # GitHub 排程延遲時，標題註明實際送達時間
        s = f"（延遲 {t:%H:%M} 才送達）" + s
    if op.get('name'):
        s += f" {op['name']}（{op['exp'][5:]}到期）"
    legs = [f"{'Call' if cp == 'C' else 'Put'} {op[cp]['K']} ×{op[cp].get('q', 1)}口 @{op[cp]['px']:g}"
            for cp in o.get('buy', [])] if o['verdict'] == '進場' else []
    return s + (' ' + '＋'.join(legs) if legs else '')


def send_mail(subject, body):
    """用 Gmail 寄信。帳號密碼只從環境變數讀（GitHub Secrets）：GMAIL_USER、GMAIL_APP_PASSWORD；MAIL_TO 可選。"""
    user, pw = os.environ.get('GMAIL_USER', ''), os.environ.get('GMAIL_APP_PASSWORD', '').replace(' ', '')
    if not (user and pw):
        print('（沒有設定 GMAIL_USER / GMAIL_APP_PASSWORD，略過寄信）')
        return
    import smtplib
    from email.mime.text import MIMEText
    from email.header import Header
    to = [a.strip() for a in (os.environ.get('MAIL_TO') or user).split(',') if a.strip()]
    msg = MIMEText(body, 'plain', 'utf-8')
    msg['Subject'] = Header(subject, 'utf-8')
    msg['From'], msg['To'] = user, ', '.join(to)
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=30) as s:
            s.login(user, pw)
            s.sendmail(user, to, msg.as_string())
        print('已寄信：' + subject)
    except Exception as e:
        print(f'寄信失敗：{e}')


BARK_FILE = r'C:\Users\ihave\Desktop\我的專案\外匯USDJPY\4-1_H4吞噬新聞提醒\bark.txt'   # 本機共用（和台指開盤提醒同一支）


def send_bark(o):
    """Bark 手機推播。金鑰從環境變數 BARK_KEY（GitHub Secret）或本機 bark.txt 讀，不印出。"""
    key = os.environ.get('BARK_KEY', '').strip()
    if not key and os.path.exists(BARK_FILE):
        key = open(BARK_FILE, encoding='utf-8').read().strip()
    if not key:
        print('（沒有 Bark 金鑰，略過推播）')
        return
    op, go = o.get('opt') or {}, o['verdict'] == '進場'
    body = [o['why']]
    lv, bl = bear_lines(o)
    if lv in ('orange', 'red'): body.append(dict(orange='🟠', red='🔴')[lv] + ' 空頭警示（只提醒）：' + '；'.join(x for x in bl if x.startswith('⚠') or '本金' in x))
    if go and op.get('name'):
        body.append(f"{op['name']}（{op['exp'][5:]}到期）")
        body += [f"買 {'Call' if cp == 'C' else 'Put'} {op[cp]['K']:,} ×{op[cp].get('q', 1)}口 @{op[cp]['px']:g}"
                 f"（5倍 {op[cp]['five']}・10倍 {op[cp]['ten']:,}）" for cp in o.get('buy', [])]
    data = json.dumps(dict(device_key=key, title=mail_subject(o) + '｜週選', body='\n'.join(body),
                           sound='alarm' if go else 'minuet', level='timeSensitive' if go else 'active',
                           group='週選擇權', url='https://zaisss1.github.io/reco/'), ensure_ascii=False).encode('utf-8')
    try:
        _open(urllib.request.Request('https://api.day.app/push', data=data,
                                     headers={'Content-Type': 'application/json; charset=utf-8'}), timeout=20)
        print('Bark 已推播')
    except Exception as e:
        print(f'Bark 失敗：{type(e).__name__}')


def ma_text(ma):
    if ma['status'] in ('OK', 'NG'):
        return f"上午{ma['n']}根：MA下{ma['below']}、碰到{ma['touch']}、MA上{ma['above']}"
    return ma['status']


HIST_FILE = os.path.join(HERE, 'history.json')


def load_history():
    try:
        return json.load(open(HIST_FILE, encoding='utf-8'))
    except Exception:
        return {}


def hist_record(o, src='live', t=None):
    """把當天結果整理成一筆歷史紀錄。"""
    op = o.get('opt') or {}
    buy = o.get('buy') or []
    legs = []
    for cp in 'CP':
        v = op.get(cp)
        if v:
            legs.append(dict(cp=cp, K=v['K'], px=v['px'], q=v.get('q', 1) if cp in buy else 0,
                             skip=v.get('skip') or ('' if v['inrange'] else '超出85~110')))
    ma = o.get('ma') or {}
    r = lambda k: round(o[k], 2) if isinstance(o.get(k), (int, float)) else None
    return dict(date=o['date'], wd=o['wd'], verdict=o['verdict'], why=o['why'], chg=r('chg'), r10=r('r10'), r3=r('r3'),
                ma=ma.get('status') if ma.get('status') in ('OK', 'NG') else None, ma_n=ma.get('n'), ma_below=ma.get('below'),
                name=op.get('name'), exp=op.get('exp'), legs=legs, t=t or f"{now_tw():%H:%M}", src=src)


def save_history(o):
    """每天 12:00 之後第一次的正式結果存一筆（之後的「立即更新」不覆蓋，保留接近 12:00 的進場價）。"""
    H = load_history()
    D = datetime.datetime.strptime(o['date'], '%Y/%m/%d').date()
    t = now_tw()
    if D == today_tw() and t.hour < 12:
        return                                   # 12:00 前是暫定結果，不存
    old = H.get(o['date'])
    if old and old.get('verdict') != '待確認' and not str(old.get('why', '')).startswith('目前上午'):
        return
    H[o['date']] = hist_record(o)
    json.dump(dict(sorted(H.items())), open(HIST_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def history_html():
    H = load_history()
    if not H:
        return ''
    col = {'進場': '#0a7d4f', '不進場': '#b4232c', '待確認': '#a16207'}
    rows = []
    for d, h in sorted(H.items(), reverse=True):
        legs = [x for x in h.get('legs', []) if x.get('q')]
        if h['verdict'] == '進場' and legs:
            what = '<br>'.join(f"{'Call' if x['cp'] == 'C' else 'Put'} {x['K']} ×{x['q']}口 @{x['px']:g}" for x in legs)
            what = f"<b>{html.escape(h.get('name') or '')}</b>（{(h.get('exp') or '')[5:]}到期）<br>{what}"
        else:
            what = html.escape(h.get('why', ''))
        f = lambda v: '—' if v is None else f'{v:+.1f}%'
        sub = f"20日 {f(h.get('chg'))}・10日 {f(h.get('r10'))}・3日 {f(h.get('r3'))}"
        if h.get('ma'):
            sub += f"・MA {h.get('ma_below')}/{h.get('ma_n')}"
        tag = '補登' if h.get('src') == 'backfill' else h.get('t', '')
        rows.append(f"<tr><td class='hd'>{d[5:]}<span>週{h['wd']}</span></td>"
                    f"<td><span class='hv' style='color:{col.get(h['verdict'], '#888')}'>{h['verdict']}</span></td>"
                    f"<td class='hw'>{what}<div class='hs'>{sub}</div></td><td class='ht'>{tag}</td></tr>")
    n_in = sum(1 for h in H.values() if h['verdict'] == '進場')
    return (f"<section><div class='sh'><div><div class='k'>HISTORY</div><div class='h'>歷史紀錄"
            f"<span class='exp'>{len(H)} 個交易日・進場 {n_in} 次</span></div></div></div>"
            f"<table class='hist'>{''.join(rows)}</table>"
            f"<div class='hs' style='margin-top:10px'>每天記 12:00 之後第一次的正式結果；「補登」是用期交所成交資料回推 12:00 前最後成交價。</div></section>")


def trades_html(asof=''):
    """實際交易（每天用 FinMind 重算損益，結束的單寫回 history.json）＋回測逐筆"""
    try:
        import reco_trades
        H = load_history()
        tok = os.environ.get('FINMIND_TOKEN') or (open(TOKEN_FILE, encoding='utf-8').read().strip() if TOKEN_FILE else '')
        live = reco_trades.live(H, tok, today_tw().isoformat()) if H else []
        if CLOUD and H: json.dump(dict(sorted(H.items())), open(HIST_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        bt = reco_trades.bt()
    except Exception as e:
        return f"<section><div class='note'>交易紀錄載入失敗：{html.escape(str(e))}</div></section>"
    sg = lambda v: f"<span style='color:{'#d92d20' if v >= 0 else '#079455'};font-weight:600'>{v:+,}</span>"
    pct = lambda v: '—' if v is None else f'{v:+.1f}%'
    rows = []; tot = 0
    for t in live:
        legs = t['res']; pn = sum(x['pnl'] for x in legs); tot += pn
        lg = '<br>'.join(f"{'Call' if x['cp'] == 'C' else 'Put'} {x['K']:,} ×{x['q']} @{x['px']:g}" for x in legs)
        ex = '<br>'.join(f"{x['how']}{(' ' + x['xd'][5:]) if x['xd'] else ''}・{x['xp']:g}" for x in legs)
        rows.append(f"<tr><td class='hd'>{t['d'][5:]}<span>週{t['wd']}</span></td><td class='hw'><b>{html.escape(t['name'] or '')}</b>（{(t['exp'] or '')[5:]}到期）<br>{lg}"
                    f"<div class='hs'>20日 {pct(t['chg'])}・10日 {pct(t['r10'])}・3日 {pct(t['r3'])}</div></td><td class='hw'>{ex}</td><td class='ht'>{sg(pn)}</td></tr>")
    live_sec = (f"<section><div class='sh'><div><div class='k'>TRADES</div><div class='h'>實際交易<span class='exp'>{len(live)} 組・合計 {tot:+,}</span></div></div></div>"
                f"<table class='hist'>{''.join(rows) or '<tr><td>還沒有實際進場</td></tr>'}</table>"
                "<div class='hs' style='margin-top:10px'>網站 12:00 進場紀錄（2026/11/03 起），每天用期交所日資料（FinMind）照出場規則重算；持有中的用最新收盤估。淨損益已扣每口每邊 22 元。</div></section>")
    by = {}
    for x in bt: by.setdefault(x['d'], []).append(x)
    br = []; cum = 0
    for d in sorted(by):
        L = by[d]; pn = sum(x['pnl'] for x in L); cum += pn
        lg = '<br>'.join(f"{'Call' if x['cp'] == 'C' else 'Put'} {x['K']:,} ×{x['q']} @{x['px']:g} → {x['st']} {x['xp']:g}" for x in L)
        br.append((d, f"<tr><td class='hd'>{d[2:]}</td><td class='hw'>{L[0]['con']}<br>{lg}<div class='hs'>20日 {pct(L[0]['chg'])}・10日 {pct(L[0]['r10'])}・3日 {pct(L[0]['r3'])}</div></td>"
                      f"<td class='ht'>{sg(pn)}<div class='hs'>累計 {cum:,}</div></td></tr>"))
    bt_sec = (f"<section><div class='sh'><div><div class='k'>BACKTEST</div><div class='h'>回測逐筆<span class='exp'>{len(by)} 組・淨 {cum:+,}</span></div></div></div>"
              f"<details><summary>展開 2019～2026/11/02 每一組（進場條件、履約價、出場、損益）</summary><table class='hist'>{''.join(r for _, r in reversed(br))}</table></details></section>")
    # 每年損益（回測＋實際，每天重算）
    Y = {}; seq = []
    for d in sorted(by): seq.append((d, sum(x['pnl'] for x in by[d]), '回測'))
    for t in live[::-1]: seq.append((t['d'], sum(x['pnl'] for x in t['res']), '實際'))
    eq = pk = dd = 0
    for d, v, src in seq:
        eq += v; pk = max(pk, eq); dd = min(dd, eq - pk)
        y = Y.setdefault(d[:4], [0, 0, 0, 0]); y[0] += 1; y[1] += v > 0; y[2] += v; y[3] += src == '實際'
    yr = ''.join(f"<tr><td>{y}</td><td>{a}{f'（實際 {r}）' if r else ''}</td><td>{round(w / a * 100)}%</td><td>{sg(round(v))}</td></tr>" for y, (a, w, v, r) in sorted(Y.items()))
    last = max([d for d, _, _ in seq] or [''])
    sum_sec = (f"<section><div class='sh'><div><div class='k'>SUMMARY</div><div class='h'>每年損益（回測＋實際）<span class='exp'>資料更新至 {asof or today_tw().strftime('%Y/%m/%d')}</span></div></div></div>"
               f"<div class='hs' style='margin-bottom:10px'>{len(seq)} 組・勝率 {round(sum(v > 0 for _, v, _ in seq) / max(len(seq), 1) * 100)}%・淨 {eq:+,}・最大回撤 {dd:,}・最後進場 {last}</div>"
               f"<table class='hist yr'><tr><td>年</td><td>組數</td><td>勝率</td><td>淨損益</td></tr>{yr}</table></section>")
    return live_sec + sum_sec + bt_sec


def bear_html(o):
    lv, bl = bear_lines(o)
    col = dict(green='#0a7d4f', orange='#a16207', red='#b4232c', wait='#8a8a85')[lv]
    lab = dict(green='無', orange='注意', red='本金警示', wait='待確認')[lv]
    rows = ''.join(f"<div style='padding:9px 0;border-top:1px solid var(--line);font-size:14px;line-height:1.6'>{html.escape(x)}</div>" for x in bl)
    return (f"<section><div class='sh'><div><div class='k'>BEAR WATCH</div><div class='h'>空頭警示"
            f"<span class='exp' style='color:{col};font-weight:700'>{lab}</span></div></div></div>"
            f"<div style='border-left:4px solid {col};padding-left:12px'>{rows}</div>"
            "<div class='hs' style='margin-top:10px'>只是提醒，不會改變上面的進場判斷、合約和口數。"
            "空頭排列＝收盤&lt;20日線&lt;60日線&lt;120日線且120日線下彎（2000、2008 在這階段之後再跌約 50%）；"
            "本金停止線：帳戶估計 &lt; 5 萬建議暫停、站回 60 日線再恢復（每腳 1 口）、&lt; 3 萬完全停。"
            "帳戶估計＝10 萬＋網站實際交易（2026/11/03 起）累計淨損益，和實際帳戶可能有差。</div></section>")


def write_html(o, hist):
    V = o['verdict']
    accent = {'進場': '#0a7d4f', '不進場': '#b4232c', '待確認': '#a16207'}[V]
    en = {'進場': 'ENTER', '不進場': 'STAND BY', '待確認': 'PENDING'}[V]
    ma = o['ma']
    if ma['status'] in ('OK', 'NG'):
        ma_val = f"{ma['below']} / {ma['n']}"
        ma_sub = f"碰到 {ma['touch']}・在上 {ma['above']}・MA≈{ma['last_ma']:,}"
        ma_ok = 'ok' if ma['status'] == 'OK' else 'ng'
    else:
        ma_val, ma_sub, ma_ok = '—', ma['status'], 'wait'

    def cond(idx, name, rule, val, sub, st):
        lab = {'ok': '符合', 'ng': '不符合', 'wait': '待確認'}[st]
        return (f"<div class='cond'><div class='ci'>{idx}</div><div><div class='t'>{name}</div>"
                f"<div class='s'>{rule}</div></div><div class='cv'><div class='t'>{val}</div>"
                f"<div class='s'>{html.escape(sub)}</div></div><div class='chip {st}'>{lab}</div></div>")

    conds = (cond('01', '星期', '週四不做', f"週{o['wd']}", '', 'ok' if o['wd_ok'] else 'ng')
             + cond('02', '20日漲跌', '不在 −1% ~ +3%', f"{o['chg']:+.2f}%",
                    f"{o['pc_d'][5:]} {o['pc']:,.0f} ／ {o['ref_d'][5:]} {o['ref']:,.0f}",
                    'ok' if o['chg_ok'] else 'ng')
             + cond('03', '120MA', '上午39根全在下方', ma_val, ma_sub, ma_ok)
             + cond('04', '短線篩選', 'Call：10日漲>3%不買／Put：3日跌>2%不買', f"{o['r10']:+.2f}% ／ {o['r3']:+.2f}%",
                    '10日 ／ 3日（只決定買哪一腳）', 'ok' if o['r10'] <= 3 and o['r3'] >= -2 else 'wait'))

    op = o.get('opt') or {}
    legs = ''
    if op.get('error'):
        legs = f"<div class='note'>{html.escape(op['error'])}</div>"
    elif op:
        cards = ''
        for cp, nm in (('C', 'CALL'), ('P', 'PUT')):
            v = op.get(cp)
            if not v:
                cards += f"<div class='leg off'><div class='lt'>{nm}</div><div class='strike'>—</div><div class='flag'>抓不到報價</div></div>"
                continue
            ok = v['inrange'] and not v.get('skip')
            other = '預算移到另一腳' if len(o.get('buy', [])) == 1 else ''
            flag = (f"<div class='flag'>{html.escape(v['skip'])}・不買這一腳{('・' + other) if other else ''}</div>" if v.get('skip')
                    else '' if v['inrange'] else f"<div class='flag'>超出 85~110・不買{('・' + other) if other else ''}</div>")
            qty = f"<div class='qty'>× {v.get('q', 1)} 口</div>" if ok else ''
            cards += (f"<div class='leg{'' if ok else ' off'}'>{qty}<div class='lt'>{nm}</div>"
                      f"<div class='strike'>{v['K']:,}</div><div class='px'>{v['px']:g}<span>點</span></div>"
                      f"<div class='grid'><div><span>買／賣</span>{v['bid'] or '—'} / {v['ask'] or '—'}</div>"
                      f"<div><span>5 倍</span>{v['five']:,}</div><div><span>10 倍出場</span>{v['ten']:,}</div></div>{flag}</div>")
        tag = "<span class='ref'>僅供參考・今天不進場</span>" if V == '不進場' else ''
        if (o.get('bear') or {}).get('arr'):
            cards = ("<div class='note' style='grid-column:1/-1;color:#a16207;font-weight:600'>⚠ 空頭排列亮燈：建議每腳只買 1 口"
                     "（下面顯示的口數是原規則，自己改成 1 口）</div>") + cards
        legs = (f"<div class='sh'><div><div class='k'>CONTRACT</div><div class='h'>{html.escape(op['name'])}"
                f"<span class='exp'>{op['exp']} 到期</span></div></div>{tag}</div><div class='legs'>{cards}</div>")

    cl = [c for _, c in hist]
    lo, hi = min(cl), max(cl)
    W, H = 640, 120
    pts = ' '.join(f"{i * W / (len(cl) - 1):.1f},{H - 8 - (c - lo) / ((hi - lo) or 1) * (H - 16):.1f}"
                   for i, c in enumerate(cl))
    ri = len(cl) - 20 if len(cl) >= 20 else 0
    rx = ri * W / (len(cl) - 1)
    spark = (f"<svg viewBox='0 0 {W} {H}' preserveAspectRatio='none' class='spark'>"
             f"<line x1='{rx:.1f}' y1='0' x2='{rx:.1f}' y2='{H}' class='rl'/><polyline points='{pts}' class='pl'/></svg>"
             f"<div class='sx'><span>{hist[0][0][5:]}</span><span>┆ 20日基準 {hist[ri][0][5:]}</span><span>{hist[-1][0][5:]}</span></div>")
    rows = ''.join(f"<tr><td>{d}</td><td>{c:,.0f}</td></tr>" for d, c in reversed(hist))

    page = f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><title>選擇權-1200週選跨式-交易工具</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%23141414'/%3E%3Crect x='7' y='12' width='6' height='12' rx='1' fill='%233ddc97'/%3E%3Crect x='17' y='6' width='8' height='19' rx='1' fill='%23ff6b5e'/%3E%3C/svg%3E">
<link rel="apple-touch-icon" href="icon.svg">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Noto+Sans+TC:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{{--bg:#f5f4f0;--card:#fff;--ink:#141414;--mute:#8a8a85;--line:#e4e2dc;--acc:{accent}}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111110;--card:#1a1a19;--ink:#f2f1ec;--mute:#8d8c86;--line:#2c2c2a}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:Inter,"Noto Sans TC","Microsoft JhengHei",sans-serif;-webkit-font-smoothing:antialiased}}
.wrap{{max-width:760px;margin:0 auto;padding:32px 16px 48px}}
header{{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;padding-bottom:18px;border-bottom:1.5px solid var(--ink)}}
.brand{{font-size:26px;font-weight:700;letter-spacing:-.03em}}
.tabs{{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0 0}}
.tabs a{{flex:1;text-align:center;padding:8px 4px;border:1px solid var(--line);border-radius:999px;font-size:13px;color:var(--mute);text-decoration:none;font-weight:600;white-space:nowrap}}
.tabs a b{{font-variant-numeric:tabular-nums;margin-right:4px}}
.tabs a.on{{background:var(--ink);color:var(--bg);border-color:var(--ink)}}
.brand span{{display:block;font-weight:400;color:var(--mute);font-size:13px;margin-top:4px;letter-spacing:.08em}}
.date{{text-align:right;font-size:12px;color:var(--mute);line-height:1.6;white-space:nowrap}} .date b{{display:block;color:var(--ink);font-size:15px;font-weight:600}}
.hero{{padding:36px 0 30px;border-bottom:1px solid var(--line)}}
.k{{font-size:11px;letter-spacing:.2em;color:var(--mute);font-weight:600}}
.verdict{{display:flex;align-items:baseline;gap:14px;margin:10px 0 8px}}
.verdict .v{{font-size:60px;font-weight:700;letter-spacing:-.02em;color:var(--acc);line-height:1}}
.verdict .e{{font-size:12px;letter-spacing:.24em;color:var(--acc);font-weight:600}}
.why{{font-size:15px;opacity:.75}}
section{{padding:28px 0;border-bottom:1px solid var(--line)}}
.sh{{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:16px;gap:10px;flex-wrap:wrap}}
.h{{font-size:20px;font-weight:600;margin-top:4px}} .exp{{font-size:13px;color:var(--mute);font-weight:400;margin-left:10px}}
.ref{{font-size:12px;color:#b4232c;border:1px solid currentColor;padding:4px 12px;border-radius:999px}}
.legs{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}
.leg{{position:relative;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px}}
.qty{{position:absolute;top:18px;right:18px;font-size:13px;font-weight:700;color:#fff;background:var(--acc);padding:4px 12px;border-radius:999px}}
.leg.off .strike,.leg.off .px,.leg.off .grid{{opacity:.45}}
.lt{{font-size:11px;letter-spacing:.24em;font-weight:700;color:var(--mute)}}
.strike{{font-size:42px;font-weight:700;letter-spacing:-.03em;margin:8px 0 2px;font-variant-numeric:tabular-nums}}
.px{{font-size:18px;font-weight:600}} .px span{{font-size:12px;color:var(--mute);margin-left:3px;font-weight:400}}
.grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:16px;padding-top:12px;border-top:1px solid var(--line);font-size:13px;font-variant-numeric:tabular-nums}}
.grid span{{display:block;font-size:11px;color:var(--mute);margin-bottom:3px}}
.flag{{margin-top:12px;font-size:12px;color:#b4232c}}
.cond{{display:grid;grid-template-columns:30px 1fr auto 72px;align-items:center;gap:14px;padding:15px 0;border-top:1px solid var(--line)}}
.cond:first-of-type{{border-top:0;padding-top:4px}}
.ci{{font-size:12px;color:var(--mute);font-weight:600}}
.t{{font-size:15px;font-weight:600}} .s{{font-size:12px;color:var(--mute);margin-top:3px}}
.cv{{text-align:right;font-variant-numeric:tabular-nums}}
.chip{{font-size:12px;text-align:center;padding:6px 0;border-radius:999px;font-weight:600}}
.chip.ok{{background:#0a7d4f1c;color:#0a7d4f}} .chip.ng{{background:#b4232c1c;color:#b4232c}} .chip.wait{{background:#a162071c;color:#a16207}}
.spark{{width:100%;height:120px;display:block}}
.pl{{fill:none;stroke:var(--ink);stroke-width:1.8;vector-effect:non-scaling-stroke}}
.rl{{stroke:var(--mute);stroke-dasharray:3 4;vector-effect:non-scaling-stroke}}
.sx{{display:flex;justify-content:space-between;font-size:11px;color:var(--mute);margin-top:8px}}
details{{margin-top:16px;font-size:13px}} summary{{cursor:pointer;color:var(--mute)}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-variant-numeric:tabular-nums}}
td{{padding:7px 0;border-bottom:1px solid var(--line)}} td+td{{text-align:right}}
.hist td{{vertical-align:top;padding:11px 6px 11px 0;text-align:left}} .hist td+td{{text-align:left}}
.hist .hd{{white-space:nowrap;font-weight:600;font-variant-numeric:tabular-nums;width:58px}} .hist .hd span{{display:block;font-size:11px;color:var(--mute);font-weight:400}}
.hist .hv{{font-weight:700;white-space:nowrap}} .hist .hw{{font-size:13px;line-height:1.6}} .hist .ht{{font-size:11px;color:var(--mute);white-space:nowrap;text-align:right!important}}
.hs{{font-size:11px;color:var(--mute);margin-top:3px}}
.note{{font-size:13px;padding:14px 16px;border-radius:12px;background:var(--card);border:1px solid var(--line);color:#a16207}}
footer{{padding-top:22px;font-size:12px;color:var(--mute);line-height:1.8}}
@media (max-width:560px){{header{{flex-direction:column;align-items:flex-start;gap:10px}} .date{{text-align:left}} .brand{{font-size:21px}} .tabs a{{font-size:12px}} .legs{{grid-template-columns:1fr}} .verdict .v{{font-size:46px}}
.cond{{grid-template-columns:24px 1fr auto 62px;gap:8px}} .brand span{{display:block;margin:4px 0 0}}}}
</style></head><body><div class="wrap">
<header><div class="brand">選擇權-1200週選跨式-交易工具<span>12:00 買 100 點・5倍／10倍出場</span></div>
<div class="date"><b>{o['date']}・週{o['wd']}</b>更新 {now_tw():%H:%M}</div></header>
<nav class="tabs"><a href="https://zaisss1.github.io/txo-open-alert/"><b>08:45</b>日內波段</a><a href="https://zaisss1.github.io/reco/" class="on"><b>12:00</b>週選跨式</a><a href="https://zaisss1.github.io/txo-mstraddle/"><b>12:00</b>月選跨式</a><a href="https://zaisss1.github.io/txo-swing-alert/"><b>13:30</b>月週波段</a><a href="https://zaisss1.github.io/tw-crash-entry/"><b>盤後</b>台股大跌進場工具</a></nav>
<div class="hero"><div class="k">TODAY</div><div class="verdict"><div class="v">{V}</div><div class="e">{en}</div></div>
<div class="why">{html.escape(o['why'])}</div></div>
<section>{legs}</section>
<section><div class="sh"><div><div class="k">CHECKLIST</div><div class="h">進場條件</div></div></div>{conds}</section>
{bear_html(o)}
{history_html()}
{trades_html(hist[-1][0] if hist else '')}
<section><div class="sh"><div><div class="k">TAIEX FUTURES</div><div class="h">近 25 日收盤</div></div>
<div class="exp">{lo:,.0f} – {hi:,.0f}</div></div>{spark}
<details><summary>查看每日收盤</summary><table>{rows}</table></details></section>
<footer>規則（A+方案・單腳加碼）｜只做 W 週選・週一剩7／週二剩6／週三剩5／週五剩3・週四不進場・權利金 85~110 點<br>
不買 Put：20日漲 &gt; 3% 或 3日跌 &gt; 2%｜不買 Call：10日漲 &gt; 3%｜只剩一腳時，把另一腳預算加進來買 {SINGLE_LOTS} 口<br>
出場｜開盤跳空 ≥10 倍→開盤價・當晚夜盤或隔天日盤開盤 ≥5 倍→開盤價・盤中碰 10 倍→10 倍價・其餘放到結算<br>
報價來自期交所行情資訊網（可能延遲），下單以券商報價為準。歷史回測不代表未來，非投資建議。</footer>
</div></body></html>"""
    stamp = f"{o['date']} {now_tw():%H:%M}"
    page = page.replace('</nav>', '</nav>' + NOTIFY_JS.replace('__STAMP__', stamp), 1)
    p = os.path.join(HERE, '今日進場檢查.html')
    if CLOUD:
        sd = os.path.join(HERE, 'site'); os.makedirs(sd, exist_ok=True); p = os.path.join(sd, 'index.html')
        json.dump(dict(stamp=stamp, title=mail_subject(o), body=o['why']),
                  open(os.path.join(sd, 'status.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        open(os.path.join(sd, 'sw.js'), 'w', encoding='utf-8').write(SW_JS)
    open(p, 'w', encoding='utf-8').write(page)
    if '--no-open' not in sys.argv and not CLOUD:
        webbrowser.open('file:///' + p.replace('\\', '/'))


NOTIFY_JS = """<div id="nt" class="note" style="display:none;margin-top:18px;color:var(--ink);line-height:2">
<button id="upd" style="padding:6px 16px;border-radius:999px;border:0;background:var(--ink);color:var(--bg);font-weight:700;cursor:pointer">⟳ 立即更新</button>
<span id="upds" style="margin-left:8px;color:var(--mute)"></span>
<div id="ntw" style="display:none"><b>網頁通知</b>：開著這個網頁時，今天結果一更新就跳通知。<button id="ntb" style="margin-left:10px;padding:5px 14px;border-radius:999px;border:1px solid var(--line);background:var(--acc);color:#fff;font-weight:600;cursor:pointer">開啟通知</button>
<span id="nts" style="margin-left:8px;color:var(--mute)"></span></div>
<div id="tkw" style="display:none;margin-top:6px;font-size:12px;color:var(--mute);line-height:1.7">
第一次使用要設定 GitHub 金鑰（只存在這台裝置的瀏覽器裡）：<br>
① 到 <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">GitHub 建立 Fine-grained token</a>，Repository access 選「Only select repositories → reco」<br>
② Permissions → Repository → <b>Actions：Read and write</b>，其他都不用開，按 Generate，複製金鑰<br>
③ 貼在下面按儲存：<br>
<input id="tki" type="password" placeholder="github_pat_…" style="width:260px;max-width:100%;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)">
<button id="tks" style="padding:5px 12px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer">儲存並更新</button></div></div>
<script>
(function(){
  var STAMP = "__STAMP__", REPO = "ZAISSS1/reco";
  if (location.protocol !== 'https:' && location.hostname !== 'localhost') return;
  var $ = function(id){ return document.getElementById(id); };
  $('nt').style.display = 'block';
  var ls = {get: function(k){ try { return localStorage.getItem(k) || ''; } catch (e) { return ''; } },
            set: function(k, v){ try { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch (e) {} }};
  var fastUntil = 0, reg = null, hasN = 'Notification' in window;

  // ── 網頁通知 ──
  if (hasN) {
    $('ntw').style.display = 'block';
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').then(function(r){ reg = r; }).catch(function(){});
    var show = function(){
      var p = Notification.permission;
      $('ntb').style.display = p === 'granted' ? 'none' : 'inline-block';
      $('nts').textContent = p === 'granted' ? '✓ 已開啟，請讓這個分頁保持開著' : p === 'denied' ? '瀏覽器已封鎖通知，請到網址列左邊的設定改成允許' : '';
    };
    $('ntb').onclick = function(){ Notification.requestPermission().then(show); };
    show();
  }
  function notify(t, b){
    if (!hasN || Notification.permission !== 'granted') return;
    var opt = {body: b, icon: 'data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%23141414'/%3E%3Crect x='7' y='12' width='6' height='12' rx='1' fill='%233ddc97'/%3E%3Crect x='17' y='6' width='8' height='19' rx='1' fill='%23ff6b5e'/%3E%3C/svg%3E', tag: 'reco', renotify: true, requireInteraction: true};
    try { if (reg && reg.showNotification) return reg.showNotification(t, opt); new Notification(t, opt); } catch (e) {}
  }

  // ── 立即更新：叫 GitHub 雲端馬上重算一次（手動更新不寄 Gmail） ──
  function dispatch(){
    var tok = ls.get('reco_gh');
    if (!tok) { $('tkw').style.display = 'block'; $('upds').textContent = '請先設定金鑰'; return; }
    $('upd').disabled = true; $('upds').textContent = '送出中…';
    fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/reco.yml/dispatches', {
      method: 'POST',
      headers: {'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json'},
      body: JSON.stringify({ref: 'main', inputs: {manual: 'true'}})
    }).then(function(r){
      if (r.status === 204) {
        $('upds').textContent = '雲端重算中，約 1～3 分鐘，完成後網頁會自動更新…';
        fastUntil = Date.now() + 8 * 60000;
        try { sessionStorage.setItem('reco_manual', '1'); } catch (e) {}
        setTimeout(function(){ $('upd').disabled = false; }, 120000);
        setTimeout(poll, 20000);
      } else {
        $('upd').disabled = false;
        if (r.status === 401 || r.status === 403 || r.status === 404) {
          ls.set('reco_gh', ''); $('tkw').style.display = 'block';
          $('upds').textContent = '金鑰無效或權限不足（' + r.status + '），請重新設定';
        } else $('upds').textContent = '送出失敗（' + r.status + '），請稍後再試';
      }
    }).catch(function(){ $('upd').disabled = false; $('upds').textContent = '連線失敗，請稍後再試'; });
  }
  $('upd').onclick = dispatch;
  $('tks').onclick = function(){
    var v = $('tki').value.trim(); if (!v) return;
    ls.set('reco_gh', v); $('tki').value = ''; $('tkw').style.display = 'none'; dispatch();
  };

  // ── 定時檢查有沒有新結果 ──
  function tw(){ return new Date(Date.now() + (new Date().getTimezoneOffset() + 480) * 60000); }
  function poll(){
    fetch('status.json?t=' + Date.now(), {cache: 'no-store'}).then(function(r){ return r.json(); }).then(function(j){
      if (j.stamp && j.stamp !== STAMP) {
        var manual = ''; try { manual = sessionStorage.getItem('reco_manual') || ''; } catch (e) {}
        if (ls.get('reco_seen') !== j.stamp && !manual) notify(j.title, j.body);   // 自己按的更新就不跳通知
        ls.set('reco_seen', j.stamp);
        var rl = ''; try { rl = sessionStorage.getItem('reco_rl') || ''; } catch (e) {}
        if (rl !== j.stamp) {                       // 每個新結果只重新整理一次，避免 CDN 快取造成無限重整
          try { sessionStorage.setItem('reco_rl', j.stamp); sessionStorage.removeItem('reco_manual'); } catch (e) {}
          setTimeout(function(){ location.href = location.pathname + '?v=' + Date.now(); }, 1500);
        }
      }
    }).catch(function(){}).finally(function(){
      var d = tw(), m = d.getHours() * 60 + d.getMinutes(), wk = d.getDay() >= 1 && d.getDay() <= 5;
      var wait = Date.now() < fastUntil ? 10000 : (wk && m >= 715 && m <= 810) ? 30000 : 300000;   // 按更新後每 10 秒；11:55~13:30 每 30 秒；其他每 5 分
      clearTimeout(window.__recoT); window.__recoT = setTimeout(poll, wait);
    });
  }
  window.__recoT = setTimeout(poll, 5000);
})();
</script>"""

SW_JS = """self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({type: 'window'}).then(cs => cs.length ? cs[0].focus() : self.clients.openWindow('./')));
});
"""


def tick(b):
    return '<b style="color:#1a7f37">✔ 符合</b>' if b else '<b style="color:#cf222e">✘ 不符合</b>'


if __name__ == '__main__':
    main()
