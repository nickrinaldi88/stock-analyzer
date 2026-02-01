#!/usr/bin/env python3
"""
marketcap_screen.py

Fetch a ticker universe and filter by market cap using yfinance, then write CSV.

Example:
  .venv\Scripts\python.exe marketcap_screen.py --min-cap 100000000000 --max-cap 500000000000 --limit 1000
"""

import argparse
import sys
import time
from typing import List, Dict, Any

import pandas as pd

try:
    import yfinance as yf
except ImportError:
    print("Missing dependency: yfinance. Run: pip install yfinance pandas", file=sys.stderr)
    raise


DEFAULT_LIST_URL = "https://dumbstockapi.com/stock?format=csv&countries=US"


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


def load_tickers_from_file(path: str) -> List[str]:
    tickers: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = [p.strip() for p in s.replace(",", " ").split()]
            tickers.extend([p for p in parts if p])
    seen = set()
    out = []
    for t in tickers:
        u = t.upper()
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Market cap screener (yfinance).")
    p.add_argument("--tickers", nargs="*", default=None, help="Tickers to screen (space-separated).")
    p.add_argument("--file", default=None, help="Path to ticker list file.")
    p.add_argument("--list-url", default=DEFAULT_LIST_URL, help="CSV URL for ticker universe.")
    p.add_argument("--min-cap", type=float, default=100_000_000_000, help="Minimum market cap.")
    p.add_argument("--max-cap", type=float, default=500_000_000_000, help="Maximum market cap.")
    p.add_argument("--limit", type=int, default=1000, help="Max rows to keep.")
    p.add_argument("--pause", type=float, default=0.2, help="Seconds to sleep between tickers.")
    p.add_argument("--out", default="marketcap_100B_500B.csv", help="Output CSV path.")
    return p.parse_args()


def main() -> int:
    args = parse_args()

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


if __name__ == "__main__":
    raise SystemExit(main())
