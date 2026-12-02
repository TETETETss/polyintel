#!/usr/bin/env python3
"""Latest trades for polyintel's tracked wallets, from Polymarket data-api v2.

v1 routes return HTTP 410. This writes data/live.json (~120 newest fills) for
build.py. data/refresh.py calls publish() after positions are already loaded,
so the existing 10-minute Actions run picks the feed up without a new job.
"""
import json, os, sys, time, urllib.parse, urllib.request, urllib.error
import concurrent.futures as cf

HERE = os.path.dirname(os.path.abspath(__file__))
V2 = "https://data-api.polymarket.com/v2/"

def portfolio_record(rows, cash):
    """Open-position value plus stablecoin cash. Size % is position / this total."""
    pos = 0.0
    for x in rows or []:
        if x.get("redeemable"):
            continue
        try:
            pos += float(x.get("currentValue") or 0)
        except (TypeError, ValueError):
            continue
    try:
        cash_v = None if cash is None else float(cash)
    except (TypeError, ValueError):
        cash_v = None
    pv = pos + (cash_v or 0)
    return {"pv": round(pv, 2), "pos": round(pos, 2), "cash": None if cash_v is None else round(cash_v, 2)}
LIVE_HOURS = float(os.environ.get("LIVE_HOURS", 36))
LIVE_PAGES = int(os.environ.get("LIVE_PAGES", 3))
LIVE_ROWS = int(os.environ.get("LIVE_ROWS", 120))
FILL_GAP = 120
MIN_TRADE_USD = 1.0

def F(p, *names, default=None):
    for n in names:
        if isinstance(p, dict) and n in p and p[n] is not None:
            return p[n]
    return default

def rows_of(d):
    if isinstance(d, list):
        return d, None
    if isinstance(d, dict):
        r = d.get("data")
        if isinstance(r, dict):
            r = r.get("positions") or r.get("items") or r.get("data") or []
        return (r or []), (d.get("pagination") or {}).get("next_cursor")
    return [], None

def get(url, tries=3):
    err = "error"
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read()[:180].decode("utf-8", "replace")
            err = f"{e.code} {body}"
            if e.code < 500 and e.code != 429:
                print("  live http", e.code, url[:90], body)
                return None
        except Exception as e:
            err = str(e)
        time.sleep(0.8 * (i + 1))
    print("  live failed", url[:90], err)
    return None

def norm_ts(x):
    t = F(x, "timestamp", "ts", "time")
    if t is None:
        return 0
    try:
        t = float(t)
    except (TypeError, ValueError):
        return 0
    if t > 1e11:
        t /= 1000
    return int(t)

def market_url(slug, event_slug):
    slug, ev = slug or "", event_slug or ""
    path = f"{ev}/{slug}" if ev and slug and ev != slug else (slug or ev)
    return "https://polymarket.com/event/" + path if path else "https://polymarket.com/"

def activity_pages(addr, now=None):
    """Recent TRADE rows. Activity first, then v2 trades. Never v1."""
    now = time.time() if now is None else now
    cutoff = now - LIVE_HOURS * 3600
    rows, cur = [], None
    for _ in range(max(1, LIVE_PAGES)):
        q = {"user": addr, "limit": 100, "type": "TRADE"}
        if cur:
            q["cursor"] = cur
        d = get(V2 + "activity?" + urllib.parse.urlencode(q))
        if d is None:
            break
        r, cur = rows_of(d)
        rows += r or []
        if not r or not cur:
            break
        if min(norm_ts(x) or cutoff for x in r) < cutoff:
            break
    trades = [x for x in rows if str(F(x, "type", default="TRADE")).upper() == "TRADE"
              and str(F(x, "side", default="")).upper() in ("BUY", "SELL") and norm_ts(x) >= cutoff]
    if trades or rows:
        return trades
    rows, cur = [], None
    for _ in range(max(1, LIVE_PAGES)):
        q = {"user": addr, "limit": 100, "taker_only": "false"}
        if cur:
            q["cursor"] = cur
        d = get(V2 + "trades?" + urllib.parse.urlencode(q))
        if d is None:
            break
        r, cur = rows_of(d)
        rows += r or []
        if not r or not cur:
            break
        if min(norm_ts(x) or cutoff for x in r) < cutoff:
            break
    return [x for x in rows if str(F(x, "side", default="")).upper() in ("BUY", "SELL") and norm_ts(x) >= cutoff]

def parse_trades(addr, name, rows, now=None):
    now = time.time() if now is None else now
    cutoff = now - LIVE_HOURS * 3600
    out = []
    for x in rows or []:
        ts = norm_ts(x)
        side = str(F(x, "side", default="")).upper()
        if side not in ("BUY", "SELL") or not ts or ts < cutoff:
            continue
        if str(F(x, "type", default="TRADE")).upper() not in ("TRADE", ""):
            continue
        try:
            shares = float(F(x, "size", default=0) or 0)
            price = float(F(x, "price", default=0) or 0)
        except (TypeError, ValueError):
            continue
        if shares <= 0:
            continue
        usd = F(x, "usdc_size", "usdcSize")
        try:
            usd = float(usd) if usd is not None else shares * price
        except (TypeError, ValueError):
            usd = shares * price
        if usd < MIN_TRADE_USD:
            continue
        cid = F(x, "condition_id", "conditionId") or ""
        if not cid:
            continue
        outcome = F(x, "outcome") or ("Yes" if str(F(x, "outcome_index", "outcomeIndex")) == "0" else "No")
        out.append({
            "a": addr.lower(),
            "n": name or F(x, "name") or F(x, "pseudonym") or (addr[:6] + "…" + addr[-4:]),
            "avatar": F(x, "profile_image", "profileImage", "profile_image_optimized") or "",
            "cid": cid,
            "t": F(x, "title", "market_title", "question") or "Market",
            "slug": F(x, "slug", "market_slug") or "",
            "ev": F(x, "event_slug", "eventSlug") or "",
            "img": F(x, "icon", "image") or "",
            "side": side, "out": outcome, "shares": shares, "price": price, "usd": usd, "ts": ts,
        })
    return out

def pos_index(raw_by_addr):
    """addr -> condition -> outcome -> shares. Also a cid -> title/slug/icon fallback."""
    idx, meta, vals = {}, {}, {}
    for addr, rows in (raw_by_addr or {}).items():
        addr = addr.lower()
        for p in rows or []:
            if F(p, "redeemable") in (True, "True", "true", 1):
                continue
            try:
                sh = float(F(p, "size", "current_size", default=0) or 0)
            except (TypeError, ValueError):
                continue
            if sh <= 0.01:
                continue
            cid = F(p, "conditionId", "condition_id")
            if not cid:
                continue
            out = F(p, "outcome") or ("Yes" if str(F(p, "outcome_index", "outcomeIndex")) == "0" else "No")
            slot = idx.setdefault(addr, {}).setdefault(cid, {})
            slot[out] = slot.get(out, 0.0) + sh
            try:
                # Dollar value is the v2 position currentValue when the API sends it, otherwise curPrice × size.
                cv = F(p, "currentValue", "current_value")
                cv = float(cv) if cv is not None else sh * float(F(p, "curPrice", "current_price", "cur_price", default=0) or 0)
            except (TypeError, ValueError):
                cv = 0.0
            vslot = vals.setdefault(addr, {}).setdefault(cid, {})
            vslot[out] = vslot.get(out, 0.0) + cv
            m = meta.setdefault(cid, {"t": "", "slug": "", "ev": "", "img": ""})
            m["t"] = m["t"] or F(p, "title", default="") or ""
            m["slug"] = m["slug"] or F(p, "slug", default="") or ""
            m["ev"] = m["ev"] or F(p, "eventSlug", "event_slug", default="") or ""
            m["img"] = m["img"] or F(p, "icon", "image", default="") or ""
    return idx, meta, vals

def _holders(state):
    """One wallet on both outcomes is a hedge and is left out of the count."""
    h = {}
    for addr, sides in state.items():
        live = {o: sh for o, sh in sides.items() if sh > 0.01}
        if len(live) != 1:
            continue
        o = next(iter(live))
        h.setdefault(o, set()).add(addr)
    return h

def _summary(holders):
    if not holders:
        return {"n": 0, "cnt": 0, "top": None, "frac": 0.0}
    counts = {o: len(s) for o, s in holders.items()}
    top = max(counts, key=lambda o: (counts[o], o))
    n = sum(counts.values())
    return {"n": n, "cnt": counts[top], "top": top, "frac": counts[top] / n if n else 0.0}

def _arrow(before, now):
    if now["n"] == 0:
        return "↓" if before["n"] else ""
    if before["n"] == 0:
        return "↑"
    if before["top"] != now["top"]:
        return "↑" if now["frac"] >= before["frac"] else "↓"
    if abs(now["frac"] - before["frac"]) < 1e-9 and now["cnt"] == before["cnt"]:
        return ""
    if now["frac"] > before["frac"] + 1e-9 or (abs(now["frac"] - before["frac"]) < 1e-9 and now["cnt"] > before["cnt"]):
        return "↑"
    if now["frac"] < before["frac"] - 1e-9 or now["cnt"] < before["cnt"]:
        return "↓"
    return ""

def _chip(side, outcome, summary, addr, holders):
    if summary["n"] == 0:
        return "Exited", ""
    only = next(iter(next(iter(holders.values())))) if summary["n"] == 1 else None
    if summary["n"] == 1 and side == "BUY" and only == addr:
        return "First", ""
    supports = (side == "BUY" and outcome == summary["top"]) or (side == "SELL" and outcome != summary["top"])
    return ("With" if supports else "Against"), f"{summary['cnt']}/{summary['n']}"

def _held_peak(held, events):
    """Peak shares of this outcome in the window, so a partial sell shrinks the bar."""
    sh = held
    for t in reversed(events):
        sh += -t["shares"] if t["side"] == "BUY" else t["shares"]
        if sh < 0:
            sh = 0.0
    peak, cur = max(held, sh), sh
    for t in events:
        cur += t["shares"] if t["side"] == "BUY" else -t["shares"]
        if cur < 0:
            cur = 0.0
        if cur > peak:
            peak = cur
    return max(peak, held)

def build(trades, idx, meta=None, vals=None):
    meta = meta or {}
    vals = vals or {}
    by_cid = {}
    for t in trades:
        by_cid.setdefault(t["cid"], []).append(t)
    cons, arrows = {}, {}
    for cid, evs in by_cid.items():
        state = {}
        for addr, markets in idx.items():
            sides = {o: sh for o, sh in (markets.get(cid) or {}).items() if sh > 0.01}
            if sides:
                state[addr] = dict(sides)
        now_h = _holders(state)
        now = _summary(now_h)
        for t in sorted(evs, key=lambda z: z["ts"], reverse=True):
            sides = state.setdefault(t["a"], {})
            cur = sides.get(t["out"], 0.0)
            cur += -t["shares"] if t["side"] == "BUY" else t["shares"]
            if cur <= 0.01:
                sides.pop(t["out"], None)
            else:
                sides[t["out"]] = cur
            if not sides:
                state.pop(t["a"], None)
        before = _summary(_holders(state))
        cons[cid] = (now, now_h)
        arrows[cid] = _arrow(before, now)
    groups = []
    for t in sorted(trades, key=lambda z: (z["a"], z["cid"], z["side"], z["out"], z["ts"])):
        g = groups[-1] if groups else None
        if g and g["a"] == t["a"] and g["cid"] == t["cid"] and g["side"] == t["side"] and g["out"] == t["out"] and t["ts"] - g["ts"] <= FILL_GAP:
            g["fills"].append(t)
            g["ts"] = t["ts"]
        else:
            groups.append({"a": t["a"], "cid": t["cid"], "side": t["side"], "out": t["out"], "ts": t["ts"], "fills": [t]})
    ev_key = {}
    for t in trades:
        ev_key.setdefault((t["a"], t["cid"], t["out"]), []).append(t)
    for k in ev_key:
        ev_key[k].sort(key=lambda z: z["ts"])
    rows = []
    for g in groups:
        fills = sorted(g["fills"], key=lambda z: z["ts"])
        head = max(fills, key=lambda z: z["ts"])
        usd, shares = sum(f["usd"] for f in fills), sum(f["shares"] for f in fills)
        price = usd / shares if shares else head["price"]
        held = float((idx.get(g["a"], {}).get(g["cid"], {}) or {}).get(g["out"], 0.0) or 0.0)
        if held <= 0.01:
            held = 0.0
        held_usd = float((vals.get(g["a"], {}).get(g["cid"], {}) or {}).get(g["out"], 0.0) or 0.0) if held else 0.0
        peak = _held_peak(held, ev_key.get((g["a"], g["cid"], g["out"]), []))
        now, holders = cons.get(g["cid"], (_summary({}), {}))
        chip, split = _chip(g["side"], g["out"], now, g["a"], holders)
        title, slug, ev, img = head["t"], head["slug"], head["ev"], head["img"]
        fb = meta.get(g["cid"]) or {}
        if title == "Market":
            title = fb.get("t") or title
        slug = slug or fb.get("slug") or ""
        ev = ev or fb.get("ev") or ""
        img = img or fb.get("img") or ""
        rows.append({
            "a": g["a"], "n": head["n"], "avatar": head["avatar"] or "", "t": title, "url": market_url(slug, ev), "img": img or "",
            "cid": g["cid"], "slug": slug or "",
            "side": g["side"], "out": g["out"], "price": round(price, 4), "usd": round(usd, 2),
            "shares": round(shares, 2), "ts": head["ts"], "held": round(held, 2), "heldUsd": round(held_usd, 2), "peak": round(max(peak, held), 2),
            "chip": chip, "split": split, "arrow": arrows.get(g["cid"], ""),
            "fills": [{"ts": f["ts"], "usd": round(f["usd"], 2), "shares": round(f["shares"], 2), "price": round(f["price"], 4)} for f in fills] if len(fills) > 1 else [],
        })
    rows.sort(key=lambda r: -r["ts"])
    rows = [r for r in rows if r["t"] and r["t"] != "Market" and r["url"].startswith("https://polymarket.com/event/")]
    rows = rows[:max(1, LIVE_ROWS)]
    for i, r in enumerate(rows):
        r["id"] = i
    return rows

def publish(wallets, raw_by_addr, path=None, now=None):
    names, addrs = {}, []
    seen = set()
    for w in wallets:
        a = w["wallet"].lower()
        if w.get("name"):
            names.setdefault(a, w["name"])
        if a in seen:
            continue
        seen.add(a)
        addrs.append(a)
    print(f"live trades: {len(addrs)} wallets, last {LIVE_HOURS:g}h")
    t0 = time.time()
    with cf.ThreadPoolExecutor(8) as ex:
        fetched = list(ex.map(lambda a: activity_pages(a, now=now), addrs))
    trades = []
    for addr, rows in zip(addrs, fetched):
        trades += parse_trades(addr, names.get(addr), rows, now=now)
    print(f"  activity rows priced >= ${MIN_TRADE_USD:g}: {len(trades)} in {time.time() - t0:.0f}s")
    idx, meta, vals = pos_index(raw_by_addr)
    rows = build(trades, idx, meta, vals)
    if not rows:
        print("live trades: no rows, keeping previous data/live.json")
        return 0
    path = path or os.path.join(HERE, "live.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    os.replace(tmp, path)
    s = rows[0]
    print(f"live trades: {len(rows)} -> {path}")
    print(f"  newest: {s['n']} {s['side']} {s['out']} ${s['usd']} · {s['chip']} {s['split']} {s['arrow']} · img={'yes' if s['img'] else 'no'} · {s['t'][:70]}")
    return len(rows)

INFLOW_HOURS = 24
INFLOW_PAGES = 20
MIN_INFLOW = 2000.0
WEEK_SECONDS = 7 * 24 * 3600
MIN_WEEK_TRADERS = 3

def activity_since(addr, hours, pages, now=None):
    """TRADE rows newer than `hours`, paging until the window is covered. v2 only."""
    now = time.time() if now is None else now
    cutoff = now - hours * 3600
    rows, cur, ok = [], None, False
    for _ in range(max(1, pages)):
        q = {"user": addr, "limit": 100, "type": "TRADE"}
        if cur:
            q["cursor"] = cur
        d = get(V2 + "activity?" + urllib.parse.urlencode(q))
        if d is None:
            break
        ok = True
        r, cur = rows_of(d)
        rows += r or []
        if not r or not cur:
            break
        if min(norm_ts(x) or cutoff for x in r) < cutoff:
            break
    trades = [x for x in rows if str(F(x, "type", default="TRADE")).upper() == "TRADE"
              and str(F(x, "side", default="")).upper() in ("BUY", "SELL") and norm_ts(x) >= cutoff]
    return trades, ok

def _bucket(outcome):
    o = str(outcome or "").strip().lower()
    if o == "yes":
        return "yes"
    if o == "no":
        return "no"
    return None

def shares_held(raw_by_addr):
    """addr -> condition -> outcome -> shares, including redeemable positions."""
    idx = {}
    for addr, rows in (raw_by_addr or {}).items():
        addr = str(addr or "").lower()
        for p in rows or []:
            try:
                sh = float(F(p, "size", "current_size", default=0) or 0)
            except (TypeError, ValueError):
                continue
            if sh <= 0:
                continue
            cid = F(p, "conditionId", "condition_id")
            if not cid:
                continue
            out = F(p, "outcome") or ("Yes" if str(F(p, "outcome_index", "outcomeIndex")) == "0" else "No")
            slot = idx.setdefault(addr, {}).setdefault(str(cid).lower(), {})
            slot[out] = slot.get(out, 0.0) + sh
    return idx

def _held_shares(held, addr, cid, outcome):
    book = (held or {}).get(str(addr or "").lower()) or {}
    sides = book.get(str(cid or "").lower())
    if sides is None:
        sides = book.get(cid) or {}
    key = str(outcome or "").strip().lower()
    for name, sh in sides.items():
        if str(name).strip().lower() == key:
            try:
                return float(sh or 0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0

def _touch_market(mk, t, bucket):
    m = mk.setdefault(t["cid"], {"cid": t["cid"], "t": t.get("t") or "", "slug": t.get("slug") or "", "ev": t.get("ev") or "",
        "img": t.get("img") or "", "ts": 0, "yes": 0.0, "no": 0.0, "px": None, "who": {}})
    if (t.get("ts") or 0) >= m["ts"]:
        m["ts"] = t.get("ts") or 0
        if t.get("t"):
            m["t"] = t["t"]
        m["slug"] = t.get("slug") or m["slug"]
        m["ev"] = t.get("ev") or m["ev"]
        m["img"] = t.get("img") or m["img"]
        price = t.get("price")
        if price is not None:
            m["px"] = float(price) if bucket == "yes" else 1.0 - float(price)
    who = m["who"].setdefault((t.get("addr") or "", t.get("name") or "?"), {"n": t.get("name") or "?", "addr": t.get("addr") or "", "avatar": "", "yes": 0.0, "no": 0.0})
    if t.get("avatar"):
        who["avatar"] = t["avatar"]
    return m, who

def _trade_shares(t, usd):
    raw = t.get("sh")
    if raw is not None:
        try:
            sh = float(raw)
            if sh > 0:
                return sh
        except (TypeError, ValueError):
            pass
    try:
        price = float(t.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    if price > 0 and usd > 0:
        return usd / price
    return 0.0

def _bump(holder, key, amt):
    holder[key] = holder.get(key, 0.0) + amt

def _px(usd, sh):
    if sh <= 0:
        return None
    return round(usd / sh, 4)

def _side_book(holder, bucket, flow):
    """Inflows: net shares and the average buy. Outflows: shares sold and the average sell."""
    bsh = float(holder.get(bucket + "_bsh") or 0)
    ssh = float(holder.get(bucket + "_ssh") or 0)
    if flow == "out":
        return round(ssh, 2), _px(float(holder.get(bucket) or 0), ssh)
    return round(bsh - ssh, 2), _px(float(holder.get(bucket + "_busd") or 0), bsh)

def _finish(mk, min_net, held=None, exited=False, flow="in"):
    out = []
    for m in mk.values():
        y, n = m["yes"], m["no"]
        net = max(y, 0.0) + max(n, 0.0)
        if net < min_net or not m["t"] or m["t"] == "Market":
            continue
        tr = []
        for w in m["who"].values():
            for side, amt in (("Yes", w["yes"]), ("No", w["no"])):
                if amt <= 0.5:
                    continue
                row = {"n": w["n"], "avatar": w["avatar"], "out": side, "usd": round(amt, 2)}
                sh, avg = _side_book(w, "yes" if side == "Yes" else "no", flow)
                row["sh"] = sh
                if avg is not None:
                    row["avg"] = avg
                if exited:
                    left = _held_shares(held, w.get("addr"), m["cid"], side)
                    row["exited"] = left <= 0.01
                tr.append(row)
        tr.sort(key=lambda z: -z["usd"])
        if not tr:
            continue
        ysh, yavg = _side_book(m, "yes", flow)
        nsh, navg = _side_book(m, "no", flow)
        item = {"cid": m["cid"], "t": m["t"], "url": market_url(m["slug"], m["ev"]), "slug": m["slug"], "img": m["img"],
            "yes": round(y, 2), "no": round(n, 2), "ysh": ysh, "nsh": nsh,
            "px": None if m["px"] is None else round(max(0.0, min(1.0, m["px"])), 4), "tr": tr}
        if yavg is not None:
            item["yavg"] = yavg
        if navg is not None:
            item["navg"] = navg
        out.append(item)
    out.sort(key=lambda z: -(max(z["yes"], 0) + max(z["no"], 0)))
    return out

def aggregate_inflows(trades, min_net=MIN_INFLOW):
    """yes/no are net dollars (buys − sells). net = max(yes,0)+max(no,0). Traders keep positive nets only."""
    mk = {}
    for t in trades or []:
        bucket = _bucket(t.get("out"))
        if not bucket or not t.get("cid"):
            continue
        usd = float(t.get("usd") or 0)
        if usd <= 0:
            continue
        sign = 1.0 if str(t.get("side") or "").upper() == "BUY" else -1.0
        sh = _trade_shares(t, usd)
        m, who = _touch_market(mk, t, bucket)
        m[bucket] += sign * usd
        who[bucket] += sign * usd
        if sign > 0:
            _bump(m, bucket + "_bsh", sh)
            _bump(m, bucket + "_busd", usd)
            _bump(who, bucket + "_bsh", sh)
            _bump(who, bucket + "_busd", usd)
        else:
            _bump(m, bucket + "_ssh", sh)
            _bump(who, bucket + "_ssh", sh)
    return _finish(mk, min_net, flow="in")

def aggregate_outflows(trades, held=None, min_net=MIN_INFLOW):
    """yes/no are dollars sold of YES/NO. Sells at 95c or more, and redemptions, are left out."""
    mk = {}
    for t in trades or []:
        if str(t.get("side") or "").upper() != "SELL" or t.get("redeem"):
            continue
        try:
            price = float(t.get("price") or 0)
        except (TypeError, ValueError):
            price = 0.0
        if price >= 0.95:
            continue
        bucket = _bucket(t.get("out"))
        if not bucket or not t.get("cid"):
            continue
        usd = float(t.get("usd") or 0)
        if usd <= 0:
            continue
        sh = _trade_shares(t, usd)
        m, who = _touch_market(mk, t, bucket)
        m[bucket] += usd
        who[bucket] += usd
        _bump(m, bucket + "_ssh", sh)
        _bump(who, bucket + "_ssh", sh)
    return _finish(mk, min_net, held=held, exited=True, flow="out")

def open_conditions(raw_by_addr):
    """Condition ids a tracked wallet still holds, ignoring redeemed positions."""
    held = set()
    for rows in (raw_by_addr or {}).values():
        for p in rows or []:
            if F(p, "redeemable") in (True, "True", "true", 1):
                continue
            try:
                sh = float(F(p, "size", "current_size", default=0) or 0)
            except (TypeError, ValueError):
                continue
            if sh <= 0.01:
                continue
            cid = F(p, "conditionId", "condition_id")
            if cid:
                held.add(str(cid).lower())
    return held

def keep_flow_market(market, closed, open_cids):
    """A resolved market with nothing left to hold does not belong in Money Flow."""
    cid = str((market or {}).get("cid") or "").lower()
    if cid and cid in closed and cid not in (open_cids or set()):
        return False
    return True

def yes_prices(cids):
    """Current YES price (0-1) from gamma, plus condition ids that have resolved."""
    out, closed = {}, set()
    ids = [c for c in dict.fromkeys(cids) if c]
    for i in range(0, len(ids), 20):
        q = "&".join("condition_ids=" + urllib.parse.quote(c) for c in ids[i:i + 20])
        d = get("https://gamma-api.polymarket.com/markets?limit=50&" + q)
        if not isinstance(d, list):
            continue
        for m in d:
            cid = m.get("conditionId") or m.get("condition_id")
            if not cid:
                continue
            status = str(m.get("umaResolutionStatus") or "").lower()
            if m.get("closed") in (True, "true", "True", 1) or status in ("resolved", "settled"):
                closed.add(str(cid).lower())
            try:
                names = json.loads(m.get("outcomes") or "[]")
                prices = json.loads(m.get("outcomePrices") or "[]")
            except (TypeError, ValueError):
                continue
            px = None
            for name, price in zip(names, prices):
                if str(name).strip().lower() == "yes":
                    try:
                        px = float(price)
                    except (TypeError, ValueError):
                        px = None
                    break
            if px is None and prices:
                try:
                    px = float(prices[0])
                except (TypeError, ValueError):
                    px = None
            if px is not None:
                out[cid] = round(px, 4)
    return out, closed

def inflow_trades(addr, name, rows):
    out = []
    for x in rows or []:
        side = str(F(x, "side", default="")).upper()
        if side not in ("BUY", "SELL"):
            continue
        try:
            usd = F(x, "usdc_size", "usdcSize")
            usd = float(usd) if usd is not None else float(F(x, "size", default=0) or 0) * float(F(x, "price", default=0) or 0)
            price = float(F(x, "price", default=0) or 0)
            size = F(x, "size")
            sh = float(size) if size is not None else 0.0
        except (TypeError, ValueError):
            continue
        if usd <= 0:
            continue
        if sh <= 0 and price > 0:
            sh = usd / price
        cid = F(x, "condition_id", "conditionId") or ""
        if not cid:
            continue
        out.append({"cid": cid, "side": side, "out": F(x, "outcome") or "", "usd": usd, "price": price, "sh": sh,
            "addr": addr.lower(), "redeem": str(F(x, "type", default="TRADE")).upper() != "TRADE",
            "name": name or F(x, "name") or F(x, "pseudonym") or addr[:6],
            "avatar": F(x, "profile_image", "profileImage") or "",
            "t": F(x, "title") or "", "slug": F(x, "slug") or "", "ev": F(x, "event_slug", "eventSlug") or "",
            "img": F(x, "icon", "image") or "", "ts": norm_ts(x)})
    return out

def _entry_ts(p):
    """Unix seconds of the position's first trade. The positions payload carries first_entry_at."""
    t = F(p, "fe", "first_entry_at", "firstEntryAt")
    if t is None:
        return 0
    try:
        t = float(t)
    except (TypeError, ValueError):
        return 0
    if t > 1e11:
        t /= 1000.0
    return int(t)

def _amount(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def aggregate_weekly(raw_by_addr, names=None, now=None):
    """Open holdings whose first entry in that outcome is inside the last 7 days.

    Markets with fewer than 3 distinct new traders are left out. Rank is that
    count, then total current value. Redeemed positions are skipped.
    """
    now = time.time() if now is None else now
    names = {str(k).lower(): v for k, v in (names or {}).items()}
    cutoff = now - WEEK_SECONDS
    mk = {}
    for addr, rows in (raw_by_addr or {}).items():
        addr = str(addr or "").lower()
        name = names.get(addr) or (addr[:6] or "?")
        for p in rows or []:
            if F(p, "redeemable") in (True, "True", "true", 1):
                continue
            sh = _amount(F(p, "size", "current_size"))
            if sh is None or sh <= 0:
                continue
            fe = _entry_ts(p)
            if fe <= 0 or fe < cutoff or fe > now + 120:
                continue
            cid = F(p, "conditionId", "condition_id")
            if not cid:
                continue
            side = str(F(p, "outcome") or "").strip().lower()
            if side == "yes":
                side = "Yes"
            elif side == "no":
                side = "No"
            else:
                continue
            avg = _amount(F(p, "avgPrice", "avg_price"))
            val = _amount(F(p, "currentValue", "current_value"))
            if val is None:
                px = _amount(F(p, "curPrice", "current_price")) or 0.0
                val = sh * px
            m = mk.setdefault(str(cid), {"cid": str(cid), "t": "", "slug": "", "ev": "", "img": "", "tr": {}})
            title = F(p, "title")
            if title:
                m["t"] = title
            m["slug"] = F(p, "slug") or m["slug"]
            m["ev"] = F(p, "eventSlug", "event_slug") or m["ev"]
            m["img"] = F(p, "icon", "image") or m["img"]
            key = (name, side)
            cur = m["tr"].get(key)
            if cur is None:
                m["tr"][key] = {"n": name, "side": side, "sh": sh, "val": val, "fe": fe, "cost": None if avg is None else sh * avg}
            else:
                cur["sh"] += sh
                cur["val"] += val
                cur["fe"] = min(cur["fe"], fe)
                if avg is not None:
                    cur["cost"] = (cur["cost"] or 0.0) + sh * avg
    out = []
    for m in mk.values():
        if not m["t"]:
            continue
        tr = []
        for row in m["tr"].values():
            item = {"n": row["n"], "side": row["side"], "sh": round(row["sh"], 2), "val": round(row["val"], 2), "fe": int(row["fe"])}
            if row["sh"] > 0 and row["cost"] is not None:
                item["avg"] = round(row["cost"] / row["sh"], 4)
            tr.append(item)
        if len({t["n"] for t in tr}) < MIN_WEEK_TRADERS:
            continue
        tr.sort(key=lambda z: -z["val"])
        out.append({"cid": m["cid"], "t": m["t"], "url": market_url(m["slug"], m["ev"]), "slug": m["slug"], "img": m["img"], "ask": None,
            "tr": tr, "_n": len({t["n"] for t in tr}), "_val": sum(t["val"] for t in tr)})
    out.sort(key=lambda z: (-z["_n"], -z["_val"]))
    for m in out:
        m.pop("_n", None)
        m.pop("_val", None)
    return out

def apply_weekly_prices(rows, prices, closed):
    """Drop resolved markets and attach the current YES price as ask."""
    px = {str(k).lower(): v for k, v in (prices or {}).items()}
    done = {str(c).lower() for c in (closed or set())}
    kept = []
    for m in rows or []:
        if str(m.get("cid") or "").lower() in done:
            continue
        item = dict(m)
        item["ask"] = px.get(str(m.get("cid") or "").lower())
        kept.append(item)
    return kept

def publish_inflows(wallets, raw_by_addr=None, path=None, now=None):
    names, addrs = {}, []
    seen = set()
    for w in wallets:
        a = w["wallet"].lower()
        if w.get("name"):
            names.setdefault(a, w["name"])
        if a in seen:
            continue
        seen.add(a)
        addrs.append(a)
    print(f"top inflows: {len(addrs)} wallets, last {INFLOW_HOURS:g}h")
    now_ts = int(now if now is not None else time.time())
    weekly = aggregate_weekly(raw_by_addr, names, now_ts)
    t0 = time.time()
    with cf.ThreadPoolExecutor(8) as ex:
        fetched = list(ex.map(lambda a: activity_since(a, INFLOW_HOURS, INFLOW_PAGES, now=now), addrs))
    raw, ok = [], False
    for addr, (rows, good) in zip(addrs, fetched):
        ok = ok or good
        raw += inflow_trades(addr, names.get(addr), rows)
    print(f"  24h trades: {len(raw)} in {time.time() - t0:.0f}s")
    path = path or os.path.join(HERE, "inflows.json")
    if not ok and not raw:
        wk_px, wk_closed = yes_prices([m["cid"] for m in weekly])
        prev = {}
        if os.path.exists(path):
            try:
                prev = json.load(open(path, encoding="utf-8"))
            except Exception:
                prev = {}
        if not isinstance(prev, dict):
            prev = {}
        prev.setdefault("mk", [])
        prev.setdefault("built", now_ts)
        prev["wk"] = {"built": now_ts, "mk": apply_weekly_prices(weekly, wk_px, wk_closed)}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(prev, f)
        os.replace(tmp, path)
        print(f"top inflows: 24h fetch failed, kept previous book, 7d traders {len(prev['wk']['mk'])}")
        return 0
    held = shares_held(raw_by_addr)
    markets = aggregate_inflows(raw)
    outs = aggregate_outflows(raw, held)
    px, closed = yes_prices([m["cid"] for m in markets + outs + weekly])
    open_cids = open_conditions(raw_by_addr)
    markets = [m for m in markets if keep_flow_market(m, closed, open_cids)]
    outs = [m for m in outs if keep_flow_market(m, closed, open_cids)]
    for m in markets + outs:
        if m["cid"] in px:
            m["px"] = px[m["cid"]]
    weekly_book = apply_weekly_prices(weekly, px, closed)
    payload = {"built": now_ts, "mk": markets, "out": outs, "wk": {"built": now_ts, "mk": weekly_book}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, path)
    print(f"top inflows: {len(markets)} in, {len(outs)} out, {len(weekly_book)} 7d markets, >= ${MIN_INFLOW:.0f} -> {path}")
    if markets:
        top = markets[0]
        net = max(top["yes"], 0) + max(top["no"], 0)
        print(f"  biggest in: ${net:,.0f} · {top['t'][:70]}")
    if outs:
        top = outs[0]
        net = max(top["yes"], 0) + max(top["no"], 0)
        print(f"  biggest out: ${net:,.0f} · {top['t'][:70]}")
    return len(markets)

def fetch_positions(addr):
    """Unfiltered v2 positions (dust included) so the held bar and consensus see every share."""
    out, cur = [], None
    for _ in range(20):
        q = {"user": addr, "limit": 500}
        if cur:
            q["cursor"] = cur
        d = get(V2 + "positions?" + urllib.parse.urlencode(q))
        if d is None:
            break
        rows, cur = rows_of(d)
        for x in rows or []:
            out.append(dict(
                conditionId=x.get("condition_id"), title=x.get("title") or "", slug=x.get("slug") or "",
                eventSlug=x.get("event_slug") or "", icon=x.get("icon") or "", outcome=x.get("outcome") or "",
                size=x.get("current_size") or 0, redeemable=x.get("redeemable"),
            ))
        if not cur or not rows:
            break
    return out

def main():
    W = json.load(open(os.path.join(HERE, "wallets.json"), encoding="utf-8"))
    print(f"positions for {len(W)} wallets", flush=True)
    done = {"n": 0}
    def one(w):
        rows = fetch_positions(w["wallet"])
        done["n"] += 1
        if done["n"] % 8 == 0 or done["n"] == len(W):
            print(f"  positions {done['n']}/{len(W)}", flush=True)
        return rows
    with cf.ThreadPoolExecutor(8) as ex:
        raw_rows = list(ex.map(one, W))
    raw = {w["wallet"].lower(): rows for w, rows in zip(W, raw_rows)}
    n = publish(W, raw)
    if not n:
        sys.exit("No recent trades came back from the Polymarket data API. data/live.json was NOT changed.")

if __name__ == "__main__":
    main()
