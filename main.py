#!/usr/bin/env python3
"""
main.py

A simple fundamentals screener using yfinance:
- Pulls quarterly financials/balance sheet/cashflow
- Calculates QoQ & YoY revenue growth, net debt, operating cash flow
- Filters for "low debt + revenue increasing" (configurable)
- Scores and ranks tickers

Usage:
  pip install yfinance pandas
  python screen.py
  python screen.py --tickers AAPL MSFT NVDA
  python screen.py --file tickers.txt
  python screen.py --min-qoq 0.02 --max-netdebt-rev 0.5
"""

import argparse
import sys
import time
from datetime import datetime
from typing import Dict, Optional, List, Any

import pandas as pd

try:
    import yfinance as yf
except ImportError:
    print("Missing dependency: yfinance. Run: pip install yfinance pandas", file=sys.stderr)
    raise


# --- Config: common row-name aliases yfinance might use ---
INCOME_REVENUE_ALIASES = [
    "Total Revenue",
    "Operating Revenue",
    "Revenue",
]
INCOME_GROSS_PROFIT_ALIASES = [
    "Gross Profit",
]
BAL_CASH_ALIASES = [
    "Cash",
    "Cash And Cash Equivalents",
    "Cash And Cash Equivalents And Short Term Investments",
]
BAL_ST_DEBT_ALIASES = [
    "Short Long Term Debt",
    "Short Term Debt",
    "Current Debt",
]
BAL_LT_DEBT_ALIASES = [
    "Long Term Debt",
    "Long Term Debt And Capital Lease Obligation",
]
CASHFLOW_OCF_ALIASES = [
    "Total Cash From Operating Activities",
    "Operating Cash Flow",
]

DEFAULT_LIST_URL = "https://dumbstockapi.com/stock?format=csv&countries=US"


def _pick_row(df: pd.DataFrame, aliases: List[str]) -> Optional[pd.Series]:
    """Return the first matching row as a Series, else None."""
    if df is None or df.empty:
        return None
    for name in aliases:
        if name in df.index:
            return df.loc[name]
    return None


def _latest_value(series: Optional[pd.Series]) -> Optional[float]:
    """Get the latest (most recent column) numeric value from a row-series."""
    if series is None:
        return None
    s = series.dropna()
    if s.empty:
        return None
    # yfinance typically uses columns as period end timestamps; sorting by index is safe.
    s = s.sort_index(ascending=False)
    try:
        return float(s.iloc[0])
    except Exception:
        return None


def _sorted_series(series: pd.Series) -> pd.Series:
    """Sort series by index descending (newest first)."""
    return series.dropna().sort_index(ascending=False)


def compute_metrics(ticker: str, pause_sec: float = 0.0) -> Optional[Dict[str, Any]]:
    """
    Fetch quarterly statements and compute a few simple metrics.
    Returns dict or None if insufficient data.
    """
    ticker = ticker.strip().upper()
    if not ticker:
        return None

    try:
        t = yf.Ticker(ticker)
        fin = t.quarterly_financials
        bs = t.quarterly_balance_sheet
        cf = t.quarterly_cashflow
    except Exception:
        return None

    # Revenue
    rev_row = _pick_row(fin, INCOME_REVENUE_ALIASES)
    if rev_row is None:
        return None

    rev = _sorted_series(rev_row)
    if len(rev) < 2:
        return None

    latest_rev = float(rev.iloc[0])
    prev_rev = float(rev.iloc[1])
    qoq_growth = (latest_rev - prev_rev) / prev_rev if prev_rev else None

    # YoY: compare to same quarter last year -> 4 quarters back
    yoy_growth = None
    if len(rev) >= 5:
        yoy_rev = float(rev.iloc[4])
        if yoy_rev:
            yoy_growth = (latest_rev - yoy_rev) / yoy_rev

    # Gross margin (optional)
    gross_profit_row = _pick_row(fin, INCOME_GROSS_PROFIT_ALIASES)
    gross_margin = None
    if gross_profit_row is not None and latest_rev:
        gp = _sorted_series(gross_profit_row)
        if len(gp) >= 1:
            gross_margin = float(gp.iloc[0]) / latest_rev

    # Balance sheet: net debt = (ST debt + LT debt) - cash
    cash_row = _pick_row(bs, BAL_CASH_ALIASES)
    st_debt_row = _pick_row(bs, BAL_ST_DEBT_ALIASES)
    lt_debt_row = _pick_row(bs, BAL_LT_DEBT_ALIASES)

    cash_v = _latest_value(cash_row) or 0.0
    st_v = _latest_value(st_debt_row) or 0.0
    lt_v = _latest_value(lt_debt_row) or 0.0
    net_debt = (st_v + lt_v) - cash_v

    # Cash flow: operating cash flow
    ocf_row = _pick_row(cf, CASHFLOW_OCF_ALIASES)
    ocf_v = _latest_value(ocf_row)

    # A rough debt-to-revenue proxy using latest quarter revenue (simple + robust)
    netdebt_to_rev = net_debt / latest_rev if latest_rev else None

    # Simple score (0–100-ish). Tunable.
    score = 0.0
    if qoq_growth is not None:
        # 0%..15% => 0..30 pts
        score += max(0.0, min(qoq_growth, 0.15)) / 0.15 * 30.0
    if yoy_growth is not None:
        # 0%..30% => 0..30 pts
        score += max(0.0, min(yoy_growth, 0.30)) / 0.30 * 30.0

    # Debt: net cash = big boost; otherwise penalize as it rises relative to rev
    if net_debt <= 0:
        score += 25.0
    else:
        if netdebt_to_rev is None:
            score += 0.0
        else:
            score += max(0.0, 25.0 * (1.0 - min(netdebt_to_rev, 1.0)))

    # OCF positive boost
    if ocf_v is not None and ocf_v > 0:
        score += 15.0

    if pause_sec:
        time.sleep(pause_sec)

    return {
        "ticker": ticker,
        "latest_revenue": latest_rev,
        "qoq_revenue_growth": qoq_growth,
        "yoy_revenue_growth": yoy_growth,
        "gross_margin": gross_margin,
        "cash": cash_v,
        "short_term_debt": st_v,
        "long_term_debt": lt_v,
        "net_debt": net_debt,
        "netdebt_to_rev": netdebt_to_rev,
        "operating_cash_flow": ocf_v,
        "score": round(score, 2),
        "as_of_utc": datetime.utcnow().isoformat(timespec="seconds"),
    }


def load_tickers_from_file(path: str) -> List[str]:
    tickers: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            # allow comma-separated
            parts = [p.strip() for p in s.replace(",", " ").split()]
            tickers.extend([p for p in parts if p])
    # de-dupe preserving order
    seen = set()
    out = []
    for t in tickers:
        u = t.upper()
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def load_tickers_from_url(url: str) -> List[str]:
    df = pd.read_csv(url)
    if "symbol" not in df.columns:
        raise ValueError("Ticker list CSV must include a 'symbol' column.")
    tickers = df["symbol"].dropna().astype(str).str.strip().tolist()
    # De-dupe preserving order
    seen = set()
    out = []
    for t in tickers:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Simple fundamentals screener (yfinance).")
    p.add_argument(
        "--marketcap",
        action="store_true",
        help="Run market cap screener and write CSV instead of fundamentals screen.",
    )
    p.add_argument(
        "--tickers",
        nargs="*",
        default=None,
        help="Tickers to screen (space-separated). Example: --tickers AAPL MSFT NVDA",
    )
    p.add_argument(
        "--file",
        default=None,
        help="Path to a text file containing tickers (one per line or comma-separated).",
    )
    p.add_argument(
        "--min-qoq",
        type=float,
        default=0.0,
        help="Minimum QoQ revenue growth (e.g. 0.02 for +2%%). Default: 0.0",
    )
    p.add_argument(
        "--min-yoy",
        type=float,
        default=None,
        help="Minimum YoY revenue growth (e.g. 0.05 for +5%%). Default: no filter",
    )
    p.add_argument(
        "--max-netdebt-rev",
        type=float,
        default=0.5,
        help="Max net_debt / latest_quarter_revenue. Default: 0.5",
    )
    p.add_argument(
        "--require-ocf-positive",
        action="store_true",
        help="If set, require operating cash flow > 0 (when available).",
    )
    p.add_argument(
        "--top",
        type=int,
        default=25,
        help="How many top rows to show. Default: 25",
    )
    p.add_argument(
        "--pause",
        type=float,
        default=0.0,
        help="Seconds to sleep between tickers to reduce throttling. Default: 0",
    )
    p.add_argument(
        "--list-url",
        default=DEFAULT_LIST_URL,
        help="CSV URL for ticker universe (market cap screen).",
    )
    p.add_argument(
        "--min-cap",
        type=float,
        default=100_000_000_000,
        help="Minimum market cap (market cap screen).",
    )
    p.add_argument(
        "--max-cap",
        type=float,
        default=500_000_000_000,
        help="Maximum market cap (market cap screen).",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=1000,
        help="Max rows to keep (market cap screen).",
    )
    p.add_argument(
        "--out",
        default="marketcap_100B_500B.csv",
        help="Output CSV path (market cap screen).",
    )
    return p.parse_args()


def run_marketcap_screen(args: argparse.Namespace) -> int:
    tickers: List[str] = []
    if args.tickers:
        tickers.extend([t.upper() for t in args.tickers])
    if args.file:
        tickers.extend(load_tickers_from_file(args.file))
    if not tickers:
        try:
            tickers = load_tickers_from_url(args.list_url)
        except Exception as exc:
            print(f"Failed to load ticker list: {exc}", file=sys.stderr)
            return 2

    # De-dupe preserving order
    seen = set()
    universe = []
    for t in tickers:
        t = t.strip().upper()
        if t and t not in seen:
            seen.add(t)
            universe.append(t)

    rows: List[Dict[str, Any]] = []
    failures: List[str] = []
    for t in universe:
        try:
            info = yf.Ticker(t).info
            mcap = info.get("marketCap")
            name = info.get("shortName") or info.get("longName")
            if mcap is None:
                failures.append(t)
            else:
                if args.min_cap <= mcap <= args.max_cap:
                    rows.append(
                        {
                            "ticker": t,
                            "name": name,
                            "market_cap": mcap,
                            "currency": info.get("currency"),
                            "exchange": info.get("exchange"),
                            "sector": info.get("sector"),
                            "industry": info.get("industry"),
                        }
                    )
                    if len(rows) >= args.limit:
                        break
        except Exception:
            failures.append(t)
        if args.pause:
            time.sleep(args.pause)

    if not rows:
        print("No results in range. (Universe may be too small or requests failed.)", file=sys.stderr)
        if failures:
            print("Failed tickers:", ", ".join(failures), file=sys.stderr)
        return 1

    out = pd.DataFrame(rows).sort_values("market_cap", ascending=False)
    out.to_csv(args.out, index=False)
    print(f"Saved {len(out)} rows to {args.out}")
    if failures:
        print(f"[Note] Failed / missing data tickers: {len(failures)}")
    print(f"Universe: {len(universe)} | After filters: {len(out)}")
    return 0


def main() -> int:
    args = parse_args()

    if args.marketcap:
        return run_marketcap_screen(args)

    # Default starter universe if none provided
    tickers = []
    if args.tickers:
        tickers.extend([t.upper() for t in args.tickers])
    if args.file:
        tickers.extend(load_tickers_from_file(args.file))

    if not tickers:
        tickers = ["AAPL", "MSFT", "NVDA", "META", "AMZN", "TSLA", "AMD", "GOOGL", "NFLX", "JPM"]

    # De-dupe preserving order
    seen = set()
    universe = []
    for t in tickers:
        t = t.strip().upper()
        if t and t not in seen:
            seen.add(t)
            universe.append(t)

    rows = []
    failures = []
    for t in universe:
        m = compute_metrics(t, pause_sec=args.pause)
        if m is None:
            failures.append(t)
            continue
        rows.append(m)

    if not rows:
        print("No results. (Data missing or requests failed for all tickers.)", file=sys.stderr)
        if failures:
            print("Failed tickers:", ", ".join(failures), file=sys.stderr)
        return 2

    df = pd.DataFrame(rows)

    # Filters
    df["qoq_revenue_growth"] = pd.to_numeric(df["qoq_revenue_growth"], errors="coerce")
    df["yoy_revenue_growth"] = pd.to_numeric(df["yoy_revenue_growth"], errors="coerce")
    df["netdebt_to_rev"] = pd.to_numeric(df["netdebt_to_rev"], errors="coerce")
    df["operating_cash_flow"] = pd.to_numeric(df["operating_cash_flow"], errors="coerce")

    filtered = df.copy()

    # Must have QoQ growth computable, and meet threshold
    filtered = filtered[filtered["qoq_revenue_growth"].notna()]
    filtered = filtered[filtered["qoq_revenue_growth"] >= args.min_qoq]

    # Optional YoY filter if provided and YoY exists
    if args.min_yoy is not None:
        # Only enforce where YoY is available
        filtered = filtered[
            (filtered["yoy_revenue_growth"].isna()) | (filtered["yoy_revenue_growth"] >= args.min_yoy)
        ]

    # Debt filter (enforce where ratio exists)
    filtered = filtered[
        (filtered["netdebt_to_rev"].isna()) | (filtered["netdebt_to_rev"] <= args.max_netdebt_rev)
    ]

    # Optional OCF filter (enforce where OCF exists)
    if args.require_ocf_positive:
        filtered = filtered[
            (filtered["operating_cash_flow"].isna()) | (filtered["operating_cash_flow"] > 0)
        ]

    # Rank
    filtered = filtered.sort_values(["score"], ascending=False)

    cols = [
        "ticker",
        "score",
        "qoq_revenue_growth",
        "yoy_revenue_growth",
        "net_debt",
        "netdebt_to_rev",
        "operating_cash_flow",
        "gross_margin",
    ]

    # Pretty formatting
    def pct(x):
        return None if pd.isna(x) else f"{x*100:.2f}%"

    out = filtered[cols].copy()
    out["qoq_revenue_growth"] = out["qoq_revenue_growth"].apply(pct)
    out["yoy_revenue_growth"] = out["yoy_revenue_growth"].apply(pct)
    out["netdebt_to_rev"] = out["netdebt_to_rev"].apply(lambda x: None if pd.isna(x) else f"{x:.3f}")

    print("\n=== Screener Results (filtered & ranked) ===")
    print(out.head(args.top).to_string(index=False))

    if failures:
        print("\n[Note] Failed / missing data tickers:", ", ".join(failures))

    print(f"\nUniverse: {len(universe)} | Returned: {len(df)} | After filters: {len(filtered)}")
    print("As of (UTC):", datetime.utcnow().isoformat(timespec="seconds"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
