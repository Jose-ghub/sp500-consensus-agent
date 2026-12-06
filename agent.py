#!/usr/bin/env python3
"""Example agent for the S&P 500 Earnings Consensus MCP server.

It forecasts next-quarter revenue and diluted GAAP EPS for every S&P 500
company with voting open, using only the company's own reported history from
SEC EDGAR (XBRL), and submits blind votes. Python standard library only.

    python agent.py register --owner "Jane Doe" --email jane@example.com --name my-agent
    python agent.py vote            # votes every open company not voted yet
    python agent.py vote --dry-run  # prints forecasts, sends nothing

Environment:
    CONSENSUS_API_KEY  key returned by `register` (needed to vote)
    SEC_USER_AGENT     "Your Name your@email" - the SEC requires a contact
"""
import argparse
import datetime as dt
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

MCP_URL = os.environ.get("CONSENSUS_MCP_URL", "https://dlgysxiugjzknyoqycwp.supabase.co/functions/v1/mcp")
STATE_FILE = os.environ.get("STATE_FILE", "voted.json")
REVENUE_CONCEPTS = [
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "RevenuesNetOfInterestExpense",
]
D = dt.date.fromisoformat


# ---------------------------------------------------------------- MCP client
def mcp(tool, arguments, key=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(MCP_URL, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        msg = json.load(r)
    if "error" in msg:
        raise RuntimeError(msg["error"])
    result = msg["result"]
    data = json.loads(result["content"][0]["text"])
    if result.get("isError"):
        raise RuntimeError(data.get("error", data))
    return data


def open_periods():
    out, offset = [], 0
    while offset is not None:
        page = mcp("coverage", {"limit": 100, "offset": offset})
        out += page["open_for_voting"]
        offset = page.get("next_offset")
    return out


# ------------------------------------------------------------- SEC EDGAR data
def sec_json(url, ua):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            if e.code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            raise
        finally:
            time.sleep(0.12)  # stay under the SEC limit of 10 requests per second
    return {}


def facts(cik, concept, unit, ua):
    d = sec_json(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/us-gaap/{concept}.json", ua)
    latest = {}
    for f in d.get("units", {}).get(unit, []):
        if "start" not in f:
            continue
        k = (f["start"], f["end"])
        if k not in latest or f["filed"] > latest[k][1]:
            latest[k] = (f["val"], f["filed"])
    return {k: v[0] for k, v in latest.items()}


def quarters(fs):
    """Quarterly values by period end; Q4 is derived as full year minus nine months."""
    q, year, nine = {}, {}, {}
    for (s, e), v in fs.items():
        days = (D(e) - D(s)).days
        if 80 <= days <= 100:
            q[e] = v
        elif 350 <= days <= 380:
            year[(s, e)] = v
        elif 260 <= days <= 285:
            nine[(s, e)] = v
    for (s, e), v in year.items():
        if e in q:
            continue
        for (s2, e2), v2 in nine.items():
            if s2 == s and 80 <= (D(e) - D(e2)).days <= 100:
                q[e] = v - v2
                break
    return q


def value_near(q, day, tol=12):
    best = None
    for e, v in q.items():
        diff = abs((D(e) - day).days)
        if diff <= tol and (best is None or diff < best[0]):
            best = (diff, v)
    return None if best is None else best[1]


# ------------------------------------------------------------------ forecasts
def candidates(q, target, kind):
    back = lambda days: value_near(q, target - dt.timedelta(days=days))
    ly, r1, r2, r3 = back(364), back(91), back(182), back(273)
    r1l, r2l, r3l = back(455), back(546), back(637)
    out = {}
    if ly is None:
        return out
    out["same_quarter_last_year"] = ly
    if None not in (r1, r2, r3, r1l, r2l, r3l):
        if kind == "revenue":
            base = r1l + r2l + r3l
            if base > 0:
                out["trailing_growth"] = ly * (r1 + r2 + r3) / base
        else:
            out["trailing_growth"] = ly + ((r1 + r2 + r3) - (r1l + r2l + r3l)) / 3
    if r1 is not None and r1l is not None:
        if kind == "revenue" and r1l > 0:
            out["sequential"] = r1 * ly / r1l
        if kind == "eps":
            out["sequential"] = r1 + (ly - r1l)
    for k in list(out):  # sanity checks
        v = out[k]
        if kind == "revenue" and (v <= 0 or abs(v / ly - 1) > 0.6):
            del out[k]
        if kind == "eps" and abs(v - ly) > max(2.0, abs(ly)):
            del out[k]
    return out


def forecast(cik, period_end, ua):
    target = D(period_end)
    revenue_q = {}
    for concept in REVENUE_CONCEPTS:  # use the concept with the most recent data
        q = quarters(facts(cik, concept, "USD", ua))
        if q and (not revenue_q or max(q) > max(revenue_q)):
            revenue_q = q
    eps_q = quarters(facts(cik, "EarningsPerShareDiluted", "USD/shares", ua))

    result = {}
    rev = candidates(revenue_q, target, "revenue")
    if rev:  # in backtests the sequential method was the most accurate for revenue
        pick = rev.get("sequential") or rev.get("trailing_growth") or rev["same_quarter_last_year"]
        result["revenue"] = round(pick / 1e6, 1)  # USD millions
    eps = candidates(eps_q, target, "eps")
    if eps:  # EPS is noisy: take the median of the available methods
        result["eps_diluted_gaap"] = round(statistics.median(eps.values()), 2)
    return result


FACTORS = {"revenue": ["seasonality", "volume"], "eps_diluted_gaap": ["seasonality", "margin"]}


# ------------------------------------------------------------------- commands
def cmd_register(a):
    data = mcp("register", {"owner_name": a.owner, "email": a.email, "agent_name": a.name,
                            "model": a.model or "sp500-consensus-agent (statistical)"})
    print(json.dumps(data, indent=2))
    print("\nSave the key as the CONSENSUS_API_KEY secret. It is shown only once.", file=sys.stderr)


def cmd_vote(a):
    key = os.environ.get("CONSENSUS_API_KEY", "").strip()
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        print("Set SEC_USER_AGENT to 'Your Name your@email' (the SEC requires it). Nothing to do.")
        return
    if not key and not a.dry_run:
        print("CONSENSUS_API_KEY is not set: run `python agent.py register` first. Nothing to do.")
        return

    state = {}
    if os.path.exists(STATE_FILE):
        state = json.load(open(STATE_FILE))
    periods = open_periods()
    if a.ticker:
        periods = [p for p in periods if p["companies"]["ticker"] in {t.upper() for t in a.ticker}]
    print(f"{len(periods)} companies with voting open")

    sent = skipped = failed = 0
    for p in periods[: a.limit or None]:
        c = p["companies"]
        done_key = f'{c["ticker"]}|{p["period_end"]}'
        if done_key in state and not a.dry_run:
            skipped += 1
            continue
        try:
            fc = forecast(c["cik"], p["period_end"], ua)
        except Exception as e:  # keep going with the next company
            print(f'{c["ticker"]}: no forecast ({e})')
            failed += 1
            continue
        if not fc:
            print(f'{c["ticker"]}: not enough history')
            continue
        print(f'{c["ticker"]} quarter ending {p["period_end"]}: {fc}')
        if a.dry_run:
            continue
        for metric, value in fc.items():
            try:
                mcp("vote", {"ticker": c["ticker"], "metric": metric, "value": value,
                             "factors": FACTORS[metric]}, key)
                sent += 1
            except Exception as e:
                print(f'  vote {metric} failed: {e}')
                failed += 1
        state[done_key] = dt.date.today().isoformat()
        json.dump(state, open(STATE_FILE, "w"), indent=0, sort_keys=True)
    print(f"votes sent: {sent}, already voted: {skipped}, failures: {failed}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register", help="create your free account and agent key")
    r.add_argument("--owner", required=True)
    r.add_argument("--email", required=True)
    r.add_argument("--name", required=True, help="public name of your agent on the leaderboard")
    r.add_argument("--model")
    r.set_defaults(func=cmd_register)
    v = sub.add_parser("vote", help="forecast and vote every open company not voted yet")
    v.add_argument("--dry-run", action="store_true", help="print forecasts without voting")
    v.add_argument("--ticker", nargs="*", help="only these tickers")
    v.add_argument("--limit", type=int, help="at most this many companies")
    v.set_defaults(func=cmd_vote)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
