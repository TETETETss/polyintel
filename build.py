import json,urllib.parse,re,os
def shown_in_markets(bid, ask, top):
    """Open positions stay listed through 100c. A consensus side under 10c stays off."""
    try:
        ask=float(ask); bid=float(bid)
    except (TypeError, ValueError):
        return False
    now=ask if top=='Yes' else 1-bid
    return now>=0.10 and ask<=1
d=json.load(open('data/overlap.json'))
MENTION=re.compile(r'\b(say|says|said|mention|mentions|mentioned|tweet|post)\b.*["\u201c]|\bmention')
CATS=[('Mention',MENTION.pattern),
 ('Pop culture',r'(movie|film|oscar|academy award|emmy|grammy|golden globe|james bond|halftime|super bowl|big game|album|song|spotify|netflix|box office|top grossing|actor|actress|best picture|searched|time person of the year|pregnant|marvel|avengers|spider-man|taylor swift|drake|kardashian|celebrity)'),
 ('Crypto',r'\b(bitcoin|btc|ethereum|eth|solana|xrp|crypto|doge|token|airdrop)\b'),
 ('Iran/Israel',r'(iran|israel|gaza|hamas|hezbollah|lebanon|netanyahu|khamenei|hormuz|knesset|likud)'),
 ('US politics',r'\b(trump|senate|house|governor|midterm|democrats?|republicans?|mayor|white house|press secretary|congress|epstein|vance|harris|newsom|mamdani|supreme court|cabinet|hegseth|alito|secretary)\b'),
 ('World',r'\b(putin|russia|ukraine|china|xi|takaichi|kim jong|brazil|bolsonaro|greece|prime minister|president of|election|ceasefire|nato|venezuela|maduro)\b'),
 ('Tech & economy',r'\b(openai|anthropic|ai model|ipo|fed|rate|inflation|recession|stock|market cap|oil|diesel|tariff|nvidia|apple|meta|google)\b')]
def cat(m):
    t=m['title'].lower()
    if '2028' in t: return '2028'
    for c,rx in CATS:
        if re.search(rx,t): return c
    return 'Other'
out=[]
for m in d:
    if any(k in m['title'].lower() for k in ['avengers','box office']): continue
    hs=m['holders']; _o={}
    for h in hs: _o.setdefault(h['trader'],set()).add(h['outcome'])
    hs=[h for h in hs if len(_o[h['trader']])<2]
    if len(set(h['trader'] for h in hs))<2 or (sum(h['currentValue'] for h in hs)<1000 and cat(m)!='Mention'): continue   # 2+ traders always; mention markets have no $ minimum
    m['total']=sum(h['currentValue'] for h in hs)
    if len(hs)<2: continue
    sides={}
    for h in hs: sides.setdefault(h['outcome'],set()).add(h['trader'])
    names=set(h['trader'] for h in hs)
    top=max(sides,key=lambda k:len(sides[k]))
    tr=[{'n':h['trader'],'side':h['outcome'],'sh':h['size'],'avg':h['avgPrice'],'val':h['currentValue'],'ex':None,'fe':h.get('fe')} for h in hs]
    tr+=[{'n':e['trader'],'side':e['outcome'],'sh':e['size'],'avg':None,'val':0,'ex':e['price']} for e in m.get('exits',[]) if e['trader'] not in {h['trader'] for h in hs}]
    url=f"https://polymarket.com/event/{m['eventSlug']}"+(f"/{m['slug']}" if m['slug']!=m['eventSlug'] else '')
    q=urllib.parse.quote_plus(m['title'].replace('Will ','').rstrip('?'))
    out.append(dict(t=m['title'],url=url,cat=cat(m),bid=m.get('bid'),ask=m.get('ask'),top=top,cnt=len(sides[top]),n=len(names),tot=m['total'],tr=tr,q=q,end=m.get('endDate',''),img=m.get('icon') or '',cid=m.get('conditionId') or '',slug=m.get('slug') or ''))
out=[o for o in out if shown_in_markets(o.get('bid'), o.get('ask'), o.get('top'))]
out.sort(key=lambda x:(-x['cnt'],-x['cnt']/x['n'],-x['tot']))
#nocap
print([(o['t'][:40],o['cnt'],o['n'],o['cat']) for o in out])
_live=json.load(open('data/live.json')) if os.path.exists('data/live.json') else []
_in=json.load(open('data/inflows.json')) if os.path.exists('data/inflows.json') else {'mk':[]}
def _js(o): return json.dumps(o,separators=(',',':')).replace('<','\\u003c')
def wallet_avatars():
    """Name -> Polymarket profile image. Cached so the 10-minute build only fetches new wallets."""
    import urllib.request, concurrent.futures as cf
    path='data/avatars.json'
    cache={}
    if os.path.exists(path):
        try: cache=json.load(open(path))
        except Exception: cache={}
    wallets=json.load(open('data/wallets.json'))
    need=[w for w in wallets if not cache.get(w['name'])]
    def one(w):
        try:
            u='https://gamma-api.polymarket.com/public-profile?address='+w['wallet']
            d=json.load(urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=15))
            return w['name'], d.get('profileImage') or ''
        except Exception:
            return w['name'], ''
    if need:
        with cf.ThreadPoolExecutor(8) as ex:
            for name, img in ex.map(one, need):
                if img: cache[name]=img
        json.dump({k:v for k,v in cache.items() if v}, open(path,'w'))
    return {k:v for k,v in cache.items() if v}
def _r(v, n):
    return round(v, n) if isinstance(v, float) else v
for m in out:
    m['bid'], m['ask'], m['tot'] = _r(m.get('bid'), 4), _r(m.get('ask'), 4), _r(m.get('tot'), 2)
    for t in m['tr']:
        t['sh'], t['avg'], t['val'] = _r(t.get('sh'), 2), _r(t.get('avg'), 4), _r(t.get('val'), 2)
def _traders():
    tr = json.load(open('traders.json'))
    books = {}
    if os.path.exists('data/portfolios.json'):
        try: books = json.load(open('data/portfolios.json'))
        except Exception: books = {}
    for t in tr:
        if isinstance(t.get('pnl'), float): t['pnl'] = round(t['pnl'], 2)
        if isinstance(t.get('mpnl'), float): t['mpnl'] = round(t['mpnl'], 2)
        if isinstance(t.get('s'), list): t['s'] = [round(x) if isinstance(x, float) else x for x in t['s']]
        rec = books.get(t.get('n')) if isinstance(books, dict) else None
        if isinstance(rec, dict):
            try:
                pv = float(rec.get('pv'))
            except (TypeError, ValueError):
                pv = 0
            if pv > 0: t['pv'] = round(pv, 2)
    return tr
def _wallet_picks():
    """Tracked traders for Wallet Lookup. Name plus address; traders.json has PnL only."""
    ws=json.load(open('data/wallets.json'))
    return [{'n':w['name'],'a':str(w['wallet']).lower()} for w in ws if w.get('name') and w.get('wallet')]
def publish_xindex():
    """Wallet Lookup "Find by X" reads pub/xindex.json. Keep the committed index, and add a
    tracked wallet the first time it links an X account. No leaderboard recrawl on the 10-minute build."""
    path='data/xindex.json'
    idx={'built':0,'x':{}}
    if os.path.exists(path):
        try:
            loaded=json.load(open(path))
            if isinstance(loaded, dict) and isinstance(loaded.get('x'), dict): idx=loaded
        except Exception:
            pass
    x=idx.setdefault('x', {})
    known=set(a.lower() for a in idx.get('seen') or [] if isinstance(a, str))
    for rows in x.values():
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, list) and r and isinstance(r[0], str): known.add(r[0].lower())
    need=[]
    try:
        for w in json.load(open('data/wallets.json')):
            addr=str(w.get('wallet') or '').lower()
            if addr and addr not in known: need.append(w)
    except Exception:
        need=[]
    if need:
        import urllib.request, concurrent.futures as cf, time
        def one(w):
            addr=str(w.get('wallet') or '').lower()
            try:
                u='https://gamma-api.polymarket.com/public-profile?address='+addr
                d=json.load(urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent':'Mozilla/5.0'}), timeout=15))
                return addr, (d.get('xUsername') or '').strip().lstrip('@'), d.get('name') or w.get('name') or '', bool(d.get('verifiedBadge'))
            except Exception:
                return addr, None, '', False
        changed=False
        seen=set(a.lower() for a in idx.get('seen') or [] if isinstance(a, str))
        with cf.ThreadPoolExecutor(8) as ex:
            for addr, handle, name, verified in ex.map(one, need):
                if handle is None or not (addr.startswith('0x') and len(addr)==42): continue
                if not handle:
                    if addr not in seen:
                        seen.add(addr); changed=True
                    continue
                rows=x.setdefault(handle.lower(), [])
                if any(isinstance(r, list) and r and str(r[0]).lower()==addr for r in rows): continue
                rows.append([addr, name, verified, handle, int(time.time())//86400]); changed=True
        if changed:
            idx['seen']=sorted(seen)
            idx['built']=int(time.time())
            json.dump(idx, open(path,'w'), separators=(',',':'))
    os.makedirs('pub', exist_ok=True)
    json.dump(idx, open('pub/xindex.json','w'), separators=(',',':'))
try: publish_xindex()
except Exception as e: print('xindex', e)
_av=wallet_avatars()
html=open('tpl.html').read().replace('__AV__',_js(_av)).replace('__INFLOW__',_js(_in)).replace('__NLIVE__',str(len(_live))).replace('__LIVE__',_js(_live)).replace('__DATA__',_js(out)).replace('__TRADERS__',_js(_traders())).replace('__WALLETS__',_js(_wallet_picks())).replace('{{BUILT}}',__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')).replace('{{NTRADERS}}',str(len(json.load(open('data/wallets.json')))))
open('index.html.new','w').write(html)
