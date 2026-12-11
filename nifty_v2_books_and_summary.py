import argparse
import csv
import os
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")

ORDERS_BOOK_FILE = "orders_book_v2.csv"
TRADES_BOOK_FILE = "trades_book_v2.csv"

ORDERS_BOOK_COLUMNS = [
    "timestamp",
    "date",
    "symbol",
    "side",
    "action",
    "price",
    "qty",
    "mode",
    "status",
    "reason",
    "notes",
]

TRADES_BOOK_COLUMNS = [
    "entry_time",
    "exit_time",
    "date",
    "symbol",
    "side",
    "qty",
    "entry_price",
    "exit_price",
    "pnl",
    "pnl_pct",
    "exit_reason",
    "mode",
    "status",
    "notes",
]


def _ensure_csv_headers(file_path: str, columns: list[str]) -> str:
    parent = os.path.dirname(file_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        with open(file_path, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
    return file_path


def _fmt_dt(dt: datetime | None, now_ist: datetime) -> str:
    if dt is None:
        return now_ist.strftime("%Y-%m-%d %H:%M:%S")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    else:
        dt = dt.astimezone(IST)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    lower_map = {c.lower().strip(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    for col in df.columns:
        c_low = col.lower()
        if any(cand.lower() in c_low for cand in candidates):
            return col
    return None


def _filter_by_date(df: pd.DataFrame, date_str: str) -> pd.DataFrame:
    if df.empty:
        return df
    dt_col = _find_col(df, ["date", "timestamp", "time", "entry_time", "exit_time", "created_at"])
    if not dt_col:
        return df
    if dt_col.lower() == "date":
        matched = df[df[dt_col].astype(str).str.strip() == date_str]
    else:
        parsed = pd.to_datetime(df[dt_col], errors="coerce")
        matched = df[parsed.dt.strftime("%Y-%m-%d") == date_str]
    return matched if not matched.empty else df.iloc[0:0]


# =====================================================================
# 1. CSV BOOK INITIALIZATION & HELPERS
# =====================================================================
def init_books(
    orders_csv: str = ORDERS_BOOK_FILE,
    trades_csv: str = TRADES_BOOK_FILE,
) -> tuple[str, str]:
    _ensure_csv_headers(orders_csv, ORDERS_BOOK_COLUMNS)
    _ensure_csv_headers(trades_csv, TRADES_BOOK_COLUMNS)
    return orders_csv, trades_csv


def append_order_row(
    symbol: str,
    side: str,
    action: str,
    price: float,
    qty: int,
    mode: str = "PAPER",
    status: str = "OPEN_PAPER",
    reason: str = "",
    notes: str = "",
    now: datetime | None = None,
    file_path: str = ORDERS_BOOK_FILE,
) -> dict:
    now_ist = (now or datetime.now(IST)).astimezone(IST) if (now and now.tzinfo) else (now or datetime.now(IST)).replace(tzinfo=IST)
    _ensure_csv_headers(file_path, ORDERS_BOOK_COLUMNS)

    row = {
        "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
        "date": now_ist.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "action": str(action).strip().upper(),
        "price": round(float(price), 2) if price is not None else 0.0,
        "qty": int(qty),
        "mode": str(mode).strip().upper(),
        "status": str(status).strip().upper(),
        "reason": str(reason).strip(),
        "notes": str(notes).strip(),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ORDERS_BOOK_COLUMNS)
        writer.writerow(row)
    return row


def record_order_book(
    now: datetime,
    symbol: str,
    side: str,
    action: str,
    price: float,
    qty: int,
    status: str,
    notes: str = "",
    reason: str = "",
    mode: str | None = None,
    file_path: str = ORDERS_BOOK_FILE,
) -> None:
    resolved_mode = (mode or ("PAPER" if globals().get("PAPER_TRADING", True) else "LIVE")).strip().upper()
    append_order_row(
        symbol=symbol,
        side=side,
        action=action,
        price=price,
        qty=qty,
        mode=resolved_mode,
        status=status,
        reason=reason,
        notes=notes,
        now=now,
        file_path=file_path,
    )


def record_trade_book(
    entry_time: datetime,
    exit_time: datetime,
    symbol: str,
    side: str,
    qty: int,
    entry_price: float,
    exit_price: float,
    pnl: float,
    exit_reason: str,
    mode_tag: str = "PAPER",
    status: str = "CLOSED",
    notes: str = "",
    file_path: str = TRADES_BOOK_FILE,
) -> None:
    exit_ist = exit_time.astimezone(IST) if exit_time.tzinfo else exit_time.replace(tzinfo=IST)
    _ensure_csv_headers(file_path, TRADES_BOOK_COLUMNS)

    ep = float(entry_price)
    xp = float(exit_price)
    pnl_pct = ((xp - ep) / ep * 100.0) if ep > 0 else 0.0

    row = {
        "entry_time": _fmt_dt(entry_time, exit_ist),
        "exit_time": _fmt_dt(exit_time, exit_ist),
        "date": exit_ist.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "qty": int(qty),
        "entry_price": round(ep, 2),
        "exit_price": round(xp, 2),
        "pnl": round(float(pnl), 2),
        "pnl_pct": round(pnl_pct, 2),
        "exit_reason": str(exit_reason).strip(),
        "mode": str(mode_tag).strip().upper(),
        "status": str(status).strip().upper(),
        "notes": str(notes).strip(),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS)
        writer.writerow(row)


def load_orders_book(
    target_date: str | None = None,
    file_path: str = ORDERS_BOOK_FILE,
) -> pd.DataFrame:
    _ensure_csv_headers(file_path, ORDERS_BOOK_COLUMNS)
    try:
        df = pd.read_csv(file_path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    if target_date and not df.empty:
        df = _filter_by_date(df, target_date.strip())
    return df.reset_index(drop=True)


# =====================================================================
# 2. EOD SUMMARY & TELEGRAM
# =====================================================================
def send_telegram(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[INFO] TELEGRAM_BOT_TOKEN ya TELEGRAM_CHAT_ID set nahi hai; sirf console print kiya gaya.")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(url, data={"chat_id": chat_id, "text": text}, timeout=15)
        ok = resp.status_code == 200
        print(f"[TG_STATUS] HTTP {resp.status_code} | ok={ok}")
        return ok
    except Exception as exc:
        print(f"[TG_ERROR] {exc}")
        return False


def build_summary(
    orders_csv: str = ORDERS_BOOK_FILE,
    trades_csv: str = TRADES_BOOK_FILE,
    target_date: str | None = None,
) -> str:
    now_ist = datetime.now(IST)
    date_str = target_date or now_ist.strftime("%Y-%m-%d")

    orders_df = pd.DataFrame()
    trades_df = pd.DataFrame()

    if os.path.exists(orders_csv):
        try:
            orders_df = _filter_by_date(pd.read_csv(orders_csv), date_str)
        except Exception as exc:
            print(f"[WARN] {orders_csv} padhne mein error: {exc}")

    if os.path.exists(trades_csv):
        try:
            trades_df = _filter_by_date(pd.read_csv(trades_csv), date_str)
        except Exception as exc:
            print(f"[WARN] {trades_csv} padhne mein error: {exc}")

    rejected_count = 0
    reject_reasons: dict[str, int] = {}
    if not orders_df.empty:
        status_col = _find_col(orders_df, ["status", "order_status", "state"])
        reason_col = _find_col(orders_df, ["reason", "reject_reason", "notes", "remarks", "message"])
        if status_col:
            rej_df = orders_df[orders_df[status_col].astype(str).str.contains("REJECT", case=False, na=False)]
            rejected_count = int(len(rej_df))
            if not rej_df.empty and reason_col:
                reject_reasons = rej_df[reason_col].fillna("UNKNOWN").astype(str).value_counts().to_dict()

    paper_trades_count = 0
    completed_trades_count = 0
    total_pnl = 0.0

    if not trades_df.empty:
        mode_col = _find_col(trades_df, ["mode", "mode_tag", "trade_type", "status", "book_type"])
        pnl_col = _find_col(trades_df, ["pnl", "realized_pnl", "net_pnl", "profit_loss"])

        if mode_col:
            paper_trades_count = int(
                trades_df[mode_col].astype(str).str.contains("PAPER|VIRTUAL|NO_FUND|NOFUND", case=False, na=False).sum()
            )
        else:
            paper_trades_count = int(len(trades_df))

        completed_trades_count = int(len(trades_df))

        if pnl_col:
            pnl_series = pd.to_numeric(trades_df[pnl_col], errors="coerce").dropna()
            if not pnl_series.empty:
                total_pnl = float(pnl_series.sum())

    if not orders_df.empty and completed_trades_count == 0:
        status_col = _find_col(orders_df, ["status", "order_status", "state"])
        mode_col = _find_col(orders_df, ["mode", "mode_tag", "trade_type"])
        pnl_col = _find_col(orders_df, ["pnl", "realized_pnl", "net_pnl"])

        if mode_col:
            paper_trades_count = int(
                orders_df[mode_col].astype(str).str.contains("PAPER|VIRTUAL|NO_FUND|NOFUND", case=False, na=False).sum()
            )
        if status_col:
            completed_trades_count = int(
                orders_df[status_col]
                .astype(str)
                .str.contains("CLOSED|COMPLETE|EXIT|RECORDED|TARGET|SL|SQ_OFF", case=False, na=False)
                .sum()
            )
        if pnl_col:
            pnl_series = pd.to_numeric(orders_df[pnl_col], errors="coerce").dropna()
            if not pnl_series.empty:
                total_pnl = float(pnl_series.sum())

    reason_text = ""
    if reject_reasons:
        reason_text = "\nReject Reasons:\n" + "\n".join(f"  - {k}: {v}" for k, v in reject_reasons.items())

    return (
        f"EOD Summary ({date_str}) | Generated {now_ist.strftime('%H:%M IST')}\n"
        f"----------------------------------------\n"
        f"Paper Trades: {paper_trades_count}\n"
        f"Completed Trades: {completed_trades_count}\n"
        f"Rejected Orders: {rejected_count}{reason_text}\n"
        f"Total PnL: Rs {total_pnl:.2f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Nifty V2 CSV Books & EOD Summary Utility")
    parser.add_argument("--init", action="store_true", help="Initialize CSV headers if missing")
    parser.add_argument("--summary", nargs="?", const="TODAY", default=None, help="Print/send summary (optional YYYY-MM-DD)")
    args = parser.parse_args()

    init_books()

    if args.summary is not None:
        target_date = None if args.summary == "TODAY" else args.summary.strip()
        msg = build_summary(target_date=target_date)
        print(msg)
        send_telegram(msg)
    elif args.init:
        print(f"Initialized {ORDERS_BOOK_FILE} and {TRADES_BOOK_FILE}")
    else:
        msg = build_summary()
        print(msg)
        send_telegram(msg)


if __name__ == "__main__":
    main()
