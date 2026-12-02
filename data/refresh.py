#!/usr/bin/env python3
"""Pull open positions for tracked wallets, find markets with >=2 holders (excl. sports/weather). Writes overlap.json."""
import json, urllib.request, concurrent.futures as cf, os, time, re
D=os.path.dirname(os.path.abspath(__file__)); DUST=500
# mention markets ("Will X say ...") have no $ minimum
MENTION=re.compile(r'\b(say|says|said|mention|mentions|mentioned|tweet|post)\b.*["\u201c]|\bmention',re.I)
keep=lambda x: x["currentValue"]>=DUST or bool(MENTION.search(x["title"] or ""))
def get(u):
    for i in range(3):
        try: return json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"Mozilla/5.0"}),timeout=30))
        except Exception as e: err=e; time.sleep(1)
    raise err
W=json.load(open(f"{D}/wallets.json"))
def positions(w):
    # Data API v2 (v1 retired Nov 2026): cursor pagination, snake_case fields, sorted by current value desc
    out,cur=[],None
    for _ in range(20):
        u=f"https://data-api.polymarket.com/v2/positions?user={w['wallet']}&limit=500"+(f"&cursor={cur}" if cur else "")
        d=get(u); rows=d.get("data",[])
        for x in rows:
            out.append(dict(conditionId=x["condition_id"],title=x["title"],slug=x["slug"],eventSlug=x["event_slug"],endDate=x.get("end_date"),icon=x.get("icon"),
              outcome=x["outcome"],size=x["current_size"],avgPrice=x["avg_price"],curPrice=x["current_price"],currentValue=x["current_value"],asset=x["token_id"],redeemable=x.get("redeemable"),fe=x.get("first_entry_at")))
        pg=d.get("pagination") or {}
        if not pg.get("has_more") or not rows: break
        cur=pg.get("next_cursor")
    # full book, including dust, for the Live Trades held bar and consensus; overlap still uses the filtered list
    w["_pos"]=out
    return [x for x in out if not x.get("redeemable") and keep(x)]
with cf.ThreadPoolExecutor(8) as ex: P=dict(zip([w["name"] for w in W],ex.map(positions,W)))
by={}
for n,ps in P.items():
    for x in ps: by.setdefault(x["conditionId"],[]).append(dict(trader=n,**x))
cache_f=f"{D}/events_cache.json"; cache=json.load(open(cache_f)) if os.path.exists(cache_f) else {}
BAD={"sports","weather","soccer","nba","nfl","mlb","nhl","tennis","esports","cricket","golf","ufc","f1","climate & weather"}
res=[]
for cid,hs in by.items():
    if len({h["trader"] for h in hs})<2: continue
    es=hs[0]["eventSlug"]
    if es not in cache:
        ev=get(f"https://gamma-api.polymarket.com/events?slug={es}")
        cache[es]=[t["label"] for t in (ev[0].get("tags") or [])] if ev else []
    tags=cache[es]
    if any(t.lower() in BAD for t in tags): continue
    res.append(dict(conditionId=cid,title=hs[0]["title"],slug=hs[0]["slug"],eventSlug=es,tags=tags,endDate=hs[0].get("endDate"),icon=hs[0].get("icon") or hs[0].get("image"),
      total=sum(h["currentValue"] for h in hs),
      holders=[{k:h[k] for k in("trader","outcome","size","avgPrice","curPrice","currentValue","asset","fe")} for h in hs]))
json.dump(cache,open(cache_f,"w"))
res.sort(key=lambda r:-r["total"]); json.dump(res,open(f"{D}/overlap.json","w"),indent=1)
CASH_TOKENS=("0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb","0x2791bca1f2de4661ed88a30c99a7a9449aa84174","0x3c499c542cef5e3811e1192ce70d8cc03d5c3359")
RPCS=("https://polygon-bor-rpc.publicnode.com","https://polygon.drpc.org")
def wallet_cash(addr):
    data="0x70a08231"+str(addr).lower().replace("0x","").zfill(64)
    body=json.dumps([{"jsonrpc":"2.0","id":i,"method":"eth_call","params":[{"to":t,"data":data},"latest"]} for i,t in enumerate(CASH_TOKENS)]).encode()
    for url in RPCS:
        try:
            req=urllib.request.Request(url,data=body,headers={"content-type":"application/json","User-Agent":"Mozilla/5.0"})
            r=json.load(urllib.request.urlopen(req,timeout=20))
            if isinstance(r,list) and all(isinstance(x,dict) and x.get("result") is not None for x in r):
                return sum(int(x["result"],16)/1e6 for x in r)
        except Exception:
            continue
    return None
try:
    import live_trades
    books={}
    def _port(w):
        return w["name"], live_trades.portfolio_record(w.get("_pos") or [], wallet_cash(w["wallet"]))
    with cf.ThreadPoolExecutor(8) as ex:
        for name, rec in ex.map(_port, W):
            books[name]=rec
    json.dump(books, open(f"{D}/portfolios.json","w"))
    print("portfolios", len(books), "with cash", sum(v.get("cash") is not None for v in books.values()))
except Exception:
    import traceback; traceback.print_exc()
    print("portfolio values failed; keeping previous data/portfolios.json")
print({n:len(p) for n,p in P.items()})
for r in res: print(f"${r['total']:,.0f} | {r['slug']} | {r['tags'][:4]} | "+"; ".join(f"{h['trader']} {h['outcome']} {h['size']:.0f}@{h['avgPrice']:.2f} cur{h['curPrice']}" for h in r["holders"]))
raw={}
try:
    import live_trades
    raw={w["wallet"].lower():w.pop("_pos",[]) for w in W}
    live_trades.publish(W, raw)
except Exception:
    import traceback; traceback.print_exc()
    print("live trades refresh failed; keeping previous data/live.json")
try:
    import live_trades
    live_trades.publish_inflows(W, raw)
except Exception:
    import traceback; traceback.print_exc()
    print("top inflows refresh failed; keeping previous data/inflows.json")
