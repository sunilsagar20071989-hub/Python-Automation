import hashlib
import json
import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
DEDUP_STATE_FILE = ".eod_cli_dedup.json"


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

    # Prefer explicit `date` column first (matches 14-col trades_book_v2.csv)
    if "date" in df.columns:
        exact = df[df["date"].astype(str).str.strip() == date_str]
        return exact.copy()

    dt_col = _find_col(df, ["exit_time", "timestamp", "entry_time", "time", "created_at"])
    if not dt_col:
        return df.iloc[0:0].copy()

    parsed = pd.to_datetime(df[dt_col], format="mixed", errors="coerce")
    return df[parsed.dt.strftime("%Y-%m-%d") == date_str].copy()


def _load_dedup() -> dict:
    if not os.path.exists(DEDUP_STATE_FILE):
        return {}
    try:
        with open(DEDUP_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_dedup(data: dict) -> None:
    try:
        with open(DEDUP_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception:
        pass


def send_telegram(text: str, dedup_window_sec: int = 120) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[INFO] TELEGRAM_BOT_TOKEN ya TELEGRAM_CHAT_ID set nahi hai; sirf console print kiya gaya.")
        return False

    clean_text = text[:3800]
    msg_hash = hashlib.sha256(f"{chat_id}:{clean_text}".encode("utf-8")).hexdigest()[:16]
    now_ts = time.time()

    state = _load_dedup()
    last_ts = float(state.get(msg_hash, 0.0) or 0.0)
    if dedup_window_sec > 0 and (now_ts - last_ts) < dedup_window_sec:
        print("[TG_SKIP] Duplicate message suppressed within dedup window.")
        return True

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(url, data={"chat_id": chat_id, "text": clean_text}, timeout=15)
        ok = resp.status_code == 200
        print(f"[TG_STATUS] HTTP {resp.status_code} | ok={ok}")
        if ok:
            pruned = {k: v for k, v in state.items() if (now_ts - float(v or 0.0)) < 86400}
            pruned[msg_hash] = now_ts
            _save_dedup(pruned)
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
            orders_df = _filter_by_date(pd.read_csv(orders_csv), date_str)
        except Exception as exc:
            orders_df = pd.DataFrame()
            print(f"[WARN] {orders_csv} padhne mein error: {exc}")

    if os.path.exists(trades_csv):
        try:
            trades_df = _filter_by_date(pd.read_csv(trades_csv), date_str)
        except Exception as exc:
            trades_df = pd.DataFrame()
            print(f"[WARN] {trades_csv} padhne mein error: {exc}")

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

    paper_trades_count = 0
    completed_trades_count = 0
    total_pnl = 0.0

    if not trades_df.empty:
        mode_col = _find_col(trades_df, ["mode", "mode_tag", "trade_type", "book_type"])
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

    no_data_tag = " (No Data)" if (orders_df.empty and trades_df.empty) else ""
    summary = (
        f"EOD Summary ({date_str}{no_data_tag}) | Generated {now_ist.strftime('%H:%M IST')}\n"
        f"----------------------------------------\n"
        f"Paper Trades: {paper_trades_count}\n"
        f"Completed Trades: {completed_trades_count}\n"
        f"Rejected Orders: {rejected_count}{reason_text}\n"
        f"Total PnL: Rs {total_pnl:.2f}"
    )
    return summary


if __name__ == "__main__":
    arg_date = sys.argv[1].strip() if len(sys.argv) > 1 else None
    msg = build_summary(target_date=arg_date)
    print(msg)
    send_telegram(msg)
