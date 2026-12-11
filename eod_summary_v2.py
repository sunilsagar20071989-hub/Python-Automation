import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")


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


def _filter_today(df: pd.DataFrame, date_str: str) -> pd.DataFrame:
    if df.empty:
        return df
    dt_col = _find_col(df, ["timestamp", "time", "date", "entry_time", "exit_time", "created_at"])
    if not dt_col:
        return df
    parsed = pd.to_datetime(df[dt_col], errors="coerce")
    matched = df[parsed.dt.strftime("%Y-%m-%d") == date_str]
    return matched if not matched.empty else df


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
    orders_csv: str = "orders_book_v2.csv",
    trades_csv: str = "trades_book_v2.csv",
    target_date: str | None = None,
) -> str:
    now_ist = datetime.now(IST)
    date_str = target_date or now_ist.strftime("%Y-%m-%d")

    orders_df = pd.DataFrame()
    trades_df = pd.DataFrame()

    if os.path.exists(orders_csv):
        try:
            orders_df = _filter_today(pd.read_csv(orders_csv), date_str)
        except Exception as exc:
            orders_df = pd.DataFrame()
            print(f"[WARN] {orders_csv} padhne mein error: {exc}")

    if os.path.exists(trades_csv):
        try:
            trades_df = _filter_today(pd.read_csv(trades_csv), date_str)
        except Exception as exc:
            trades_df = pd.DataFrame()
            print(f"[WARN] {trades_csv} padhne mein error: {exc}")

    # 1. Rejected Orders from orders_book_v2.csv
    rejected_count = 0
    reject_reasons: dict[str, int] = {}
    if not orders_df.empty:
        status_col = _find_col(orders_df, ["status", "order_status", "state"])
        reason_col = _find_col(orders_df, ["reason", "reject_reason", "notes", "remarks", "message"])
        if status_col:
            rej_mask = orders_df[status_col].astype(str).str.contains("REJECT", case=False, na=False)
            rej_df = orders_df[rej_mask]
            rejected_count = int(len(rej_df))
            if not rej_df.empty and reason_col:
                reject_reasons = rej_df[reason_col].fillna("UNKNOWN").astype(str).value_counts().to_dict()

    # 2. Paper Trades & Completed Trades
    paper_trades_count = 0
    completed_trades_count = 0
    total_pnl = 0.0

    if not trades_df.empty:
        mode_col = _find_col(trades_df, ["mode", "mode_tag", "trade_type", "status", "book_type"])
        pnl_col = _find_col(trades_df, ["pnl", "realized_pnl", "net_pnl", "profit_loss"])

        if mode_col:
            paper_mask = trades_df[mode_col].astype(str).str.contains("PAPER|VIRTUAL|NO_FUND|NOFUND", case=False, na=False)
            paper_trades_count = int(paper_mask.sum())
        else:
            paper_trades_count = int(len(trades_df))

        completed_trades_count = int(len(trades_df))

        if pnl_col:
            pnl_series = pd.to_numeric(trades_df[pnl_col], errors="coerce").dropna()
            if not pnl_series.empty:
                total_pnl = float(pnl_series.sum())

    # Fallback agar trades_book_v2.csv khaali ho par orders_book_v2.csv mein paper/closed rows hon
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

    summary = (
        f"EOD Summary ({date_str}) | Generated {now_ist.strftime('%H:%M IST')}\n"
        f"----------------------------------------\n"
        f"Paper Trades: {paper_trades_count}\n"
        f"Completed Trades: {completed_trades_count}\n"
        f"Rejected Orders: {rejected_count}{reason_text}\n"
        f"Total PnL: Rs {total_pnl:.2f}"
    )
    return summary


if __name__ == "__main__":
    # Optional CLI argument: python eod_summary_v2.py YYYY-MM-DD
    arg_date = sys.argv[1].strip() if len(sys.argv) > 1 else None
    msg = build_summary(target_date=arg_date)
    print(msg)
    send_telegram(msg)
