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
DEFAULT_EXCEL_FILE = "nifty_v2_report.xlsx"
EOD_CUTOFF_HM = (15, 25)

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


def is_after_eod_cutoff(
    now: datetime | None = None,
    cutoff_hm: tuple[int, int] = EOD_CUTOFF_HM,
) -> bool:
    """Check karta hai ki IST samay EOD cutoff (default 15:25) ke baad ka hai ya nahi."""
    ts = _to_ist(now or datetime.now(IST))
    return (ts.hour, ts.minute) >= cutoff_hm


def _to_ist(dt: datetime | None, fallback_ist: datetime | None = None) -> datetime:
    if dt is None:
        return fallback_ist or datetime.now(IST)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _fmt_dt(dt: datetime | None, now_ist: datetime) -> str:
    return _to_ist(dt, now_ist).strftime("%Y-%m-%d %H:%M:%S")


def _ensure_csv_headers(file_path: str, columns: list[str]) -> str:
    parent = os.path.dirname(file_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        with open(file_path, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
    return file_path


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
    return matched.reset_index(drop=True)


def _safe_read_orders_csv(file_path: str) -> pd.DataFrame:
    """11-column aur legacy 7-column orders CSV dono ko safely padhta hai."""
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)

    with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
        first_line = f.readline().strip()

    has_header = first_line.lower().startswith("timestamp,")
    rows: list[dict] = []

    with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        if has_header:
            next(reader, None)
        for parts in reader:
            if not parts or all(str(x).strip() == "" for x in parts):
                continue
            ts_str = str(parts[0]).strip()
            dt_parsed = pd.to_datetime(ts_str, errors="coerce")
            date_str = dt_parsed.strftime("%Y-%m-%d") if pd.notna(dt_parsed) else ts_str[:10]

            if len(parts) >= 11:
                rows.append({
                    "timestamp": ts_str,
                    "date": str(parts[1]).strip() or date_str,
                    "symbol": str(parts[2]).strip(),
                    "side": str(parts[3]).strip().upper(),
                    "action": str(parts[4]).strip().upper(),
                    "price": pd.to_numeric(parts[5], errors="coerce"),
                    "qty": pd.to_numeric(parts[6], errors="coerce"),
                    "mode": str(parts[7]).strip().upper() or "PAPER",
                    "status": str(parts[8]).strip().upper(),
                    "reason": str(parts[9]).strip(),
                    "notes": ",".join(parts[10:]).strip(),
                })
            elif len(parts) >= 7:
                rows.append({
                    "timestamp": ts_str,
                    "date": date_str,
                    "symbol": str(parts[1]).strip(),
                    "side": str(parts[2]).strip().upper(),
                    "action": str(parts[3]).strip().upper(),
                    "price": pd.to_numeric(parts[4], errors="coerce"),
                    "qty": pd.to_numeric(parts[5], errors="coerce"),
                    "mode": "PAPER",
                    "status": str(parts[6]).strip().upper(),
                    "reason": "",
                    "notes": ",".join(parts[7:]).strip(),
                })

    if not rows:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    return pd.DataFrame(rows, columns=ORDERS_BOOK_COLUMNS)


def _safe_read_trades_csv(file_path: str) -> pd.DataFrame:
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=TRADES_BOOK_COLUMNS)
    try:
        df = pd.read_csv(file_path, on_bad_lines="warn", engine="python")
        if df.empty:
            return pd.DataFrame(columns=TRADES_BOOK_COLUMNS)
        return df
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=TRADES_BOOK_COLUMNS)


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
    now_ist = _to_ist(now)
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
        "reason": str(reason).strip().replace("\n", " "),
        "notes": str(notes).strip().replace("\n", " "),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ORDERS_BOOK_COLUMNS)
        writer.writerow(row)
    return row


def record_order_book(
    now_ist: datetime | None = None,
    symbol: str = "",
    side: str = "",
    action: str = "",
    price: float = 0.0,
    qty: int = 0,
    status: str = "",
    notes: str = "",
    reason: str = "",
    mode: str | None = None,
    file_path: str = ORDERS_BOOK_FILE,
    now: datetime | None = None,
) -> dict:
    ts = now if now is not None else now_ist
    resolved_mode = (mode or ("PAPER" if globals().get("PAPER_TRADING", True) else "LIVE")).strip().upper()
    return append_order_row(
        symbol=symbol,
        side=side,
        action=action,
        price=price,
        qty=qty,
        mode=resolved_mode,
        status=status,
        reason=reason,
        notes=notes,
        now=ts,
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
    exit_ist = _to_ist(exit_time)
    entry_ist = _to_ist(entry_time, exit_ist)
    _ensure_csv_headers(file_path, TRADES_BOOK_COLUMNS)

    ep = float(entry_price)
    xp = float(exit_price)
    pnl_pct = ((xp - ep) / ep * 100.0) if ep > 0 else 0.0

    row = {
        "entry_time": _fmt_dt(entry_ist, exit_ist),
        "exit_time": _fmt_dt(exit_ist, exit_ist),
        "date": exit_ist.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "qty": int(qty),
        "entry_price": round(ep, 2),
        "exit_price": round(xp, 2),
        "pnl": round(float(pnl), 2),
        "pnl_pct": round(pnl_pct, 2),
        "exit_reason": str(exit_reason).strip().replace("\n", " "),
        "mode": str(mode_tag).strip().upper(),
        "status": str(status).strip().upper(),
        "notes": str(notes).strip().replace("\n", " "),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS)
        writer.writerow(row)


def load_orders_book(
    target_date: str | None = None,
    file_path: str = ORDERS_BOOK_FILE,
) -> pd.DataFrame:
    _ensure_csv_headers(file_path, ORDERS_BOOK_COLUMNS)
    df = _safe_read_orders_csv(file_path)
    if target_date and not df.empty:
        df = _filter_by_date(df, target_date.strip())
    return df.reset_index(drop=True)


def _pair_orders_pnl(orders_df: pd.DataFrame) -> tuple[float, int, list[dict]]:
    if orders_df.empty:
        return 0.0, 0, []

    open_legs: dict[tuple[str, str], list[dict]] = {}
    total_pnl = 0.0
    paired_count = 0
    trade_rows: list[dict] = []

    for _, r in orders_df.iterrows():
        ts_val = str(r.get("timestamp", "")).strip()
        sym = str(r.get("symbol", "")).strip()
        side = str(r.get("side", "")).strip().upper()
        action = str(r.get("action", "")).strip().upper()
        status = str(r.get("status", "")).strip().upper()
        notes_val = str(r.get("notes", "")).strip()
        price = pd.to_numeric(r.get("price"), errors="coerce")
        qty = pd.to_numeric(r.get("qty"), errors="coerce")

        if "REJECT" in status or pd.isna(price) or pd.isna(qty) or float(price) <= 0 or int(qty) <= 0:
            continue

        p_val = float(price)
        q_val = int(qty)
        key = (sym, side)

        if action == "BUY":
            open_legs.setdefault(key, []).append({"time": ts_val, "price": p_val, "qty": q_val})
        elif "EXIT" in action or "SELL" in action:
            queue = open_legs.get(key)
            if queue:
                leg = queue.pop(0)
                m_qty = min(leg["qty"], q_val)
                leg_pnl = round((p_val - leg["price"]) * m_qty, 2)
                pnl_pct = round(((p_val - leg["price"]) / leg["price"]) * 100.0, 2) if leg["price"] > 0 else 0.0
                total_pnl = round(total_pnl + leg_pnl, 2)
                paired_count += 1
                trade_rows.append({
                    "entry_time": leg["time"],
                    "exit_time": ts_val,
                    "symbol": sym,
                    "side": side,
                    "qty": m_qty,
                    "entry_price": leg["price"],
                    "exit_price": p_val,
                    "pnl": leg_pnl,
                    "pnl_pct": pnl_pct,
                    "exit_reason": notes_val,
                })

    return total_pnl, paired_count, trade_rows


# =====================================================================
# 2. EXCEL EXPORT & TELEGRAM (TEXT + DOCUMENT)
# =====================================================================
def export_excel_report(
    target_date: str | None = None,
    orders_csv: str = ORDERS_BOOK_FILE,
    trades_csv: str = TRADES_BOOK_FILE,
    out_xlsx: str = DEFAULT_EXCEL_FILE,
) -> str:
    now_ist = datetime.now(IST)
    date_str = target_date or now_ist.strftime("%Y-%m-%d")

    orders_all = _safe_read_orders_csv(orders_csv) if os.path.exists(orders_csv) else pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    trades_all = _safe_read_trades_csv(trades_csv) if os.path.exists(trades_csv) else pd.DataFrame(columns=TRADES_BOOK_COLUMNS)

    orders_day = _filter_by_date(orders_all, date_str)
    trades_day = _filter_by_date(trades_all, date_str)

    if trades_day.empty and not orders_day.empty:
        _, _, paired_rows = _pair_orders_pnl(orders_day)
        if paired_rows:
            trades_day = pd.DataFrame(paired_rows)

    summary_rows = [
        {"Metric": "Report Date", "Value": date_str},
        {"Metric": "Generated At (IST)", "Value": now_ist.strftime("%Y-%m-%d %H:%M:%S")},
        {"Metric": "Orders Count (Day)", "Value": int(len(orders_day))},
        {"Metric": "Trades Count (Day)", "Value": int(len(trades_day))},
    ]

    pnl_col = _find_col(trades_day, ["pnl", "realized_pnl", "net_pnl"]) if not trades_day.empty else None
    if pnl_col:
        day_pnl = round(float(pd.to_numeric(trades_day[pnl_col], errors="coerce").fillna(0.0).sum()), 2)
        summary_rows.append({"Metric": "Day Realized PnL (Rs)", "Value": day_pnl})

    parent = os.path.dirname(out_xlsx)
    if parent:
        os.makedirs(parent, exist_ok=True)

    with pd.ExcelWriter(out_xlsx, engine="openpyxl") as writer:
        pd.DataFrame(summary_rows).to_excel(writer, sheet_name="Summary", index=False)
        trades_day.to_excel(writer, sheet_name="Trades_Day", index=False)
        orders_day.to_excel(writer, sheet_name="Orders_Day", index=False)
        orders_all.to_excel(writer, sheet_name="Orders_All", index=False)

    return out_xlsx


def send_telegram(text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[INFO] TELEGRAM_BOT_TOKEN ya TELEGRAM_CHAT_ID set nahi hai; sirf console print kiya gaya.")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(url, data={"chat_id": chat_id, "text": text[:3800]}, timeout=15)
        ok = resp.status_code == 200
        print(f"[TG_STATUS] HTTP {resp.status_code} | ok={ok}")
        return ok
    except Exception as exc:
        print(f"[TG_ERROR] {exc}")
        return False


def send_telegram_document(file_path: str, caption: str = "") -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[INFO] TELEGRAM_BOT_TOKEN ya TELEGRAM_CHAT_ID set nahi hai; file upload skip kiya gaya.")
        return False
    if not file_path or not os.path.exists(file_path):
        print(f"[WARN] File nahi mili: {file_path}")
        return False

    url = f"https://api.telegram.org/bot{token}/sendDocument"
    try:
        with open(file_path, "rb") as f:
            resp = requests.post(
                url,
                data={"chat_id": chat_id, "caption": caption[:1000]},
                files={"document": (os.path.basename(file_path), f)},
                timeout=30,
            )
        ok = resp.status_code == 200
        print(f"[TG_DOC_STATUS] {os.path.basename(file_path)} -> HTTP {resp.status_code} | ok={ok}")
        return ok
    except Exception as exc:
        print(f"[TG_DOC_ERROR] {exc}")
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
            orders_df = _filter_by_date(_safe_read_orders_csv(orders_csv), date_str)
        except Exception as exc:
            print(f"[WARN] {orders_csv} padhne mein error: {exc}")

    if os.path.exists(trades_csv):
        try:
            trades_df = _filter_by_date(_safe_read_trades_csv(trades_csv), date_str)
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
                reject_reasons = rej_df[reason_col].fillna("UNKNOWN").astype(str).value_counts().head(5).to_dict()

    paper_trades_count = 0
    completed_trades_count = 0
    total_pnl = 0.0
    trade_lines: list[str] = []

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
                total_pnl = round(float(pnl_series.sum()), 2)

    if not orders_df.empty:
        status_col = _find_col(orders_df, ["status", "order_status", "state"])
        mode_col = _find_col(orders_df, ["mode", "mode_tag", "trade_type"])
        action_col = _find_col(orders_df, ["action", "side_action"])

        orders_pnl, paired_cnt, paired_rows = _pair_orders_pnl(orders_df)
        trade_lines = [
            f"  - {r['symbol']} ({r['side']}): {r['entry_price']:.2f} -> {r['exit_price']:.2f} | PnL: Rs {r['pnl']:+.2f}"
            for r in paired_rows
        ]

        if mode_col or status_col:
            m_mask = (
                orders_df[mode_col].astype(str).str.contains("PAPER|VIRTUAL|NO_FUND|NOFUND", case=False, na=False)
                if mode_col
                else pd.Series(False, index=orders_df.index)
            )
            s_mask = (
                orders_df[status_col].astype(str).str.contains("PAPER|NO_FUND|NOFUND", case=False, na=False)
                if status_col
                else pd.Series(False, index=orders_df.index)
            )
            if action_col:
                buy_mask = orders_df[action_col].astype(str).str.strip().str.upper() == "BUY"
                paper_orders_buys = int((buy_mask & (m_mask | s_mask)).sum())
            else:
                paper_orders_buys = int((m_mask | s_mask).sum())
            paper_trades_count = max(paper_trades_count, paper_orders_buys)

        if completed_trades_count == 0 and paired_cnt > 0:
            completed_trades_count = paired_cnt
        if abs(total_pnl) == 0.0 and paired_cnt > 0:
            total_pnl = orders_pnl

    reason_text = ""
    if reject_reasons:
        reason_text = "\nReject Reasons:\n" + "\n".join(f"  - {k}: {v}" for k, v in reject_reasons.items())

    trades_text = ("\nTrades:\n" + "\n".join(trade_lines)) if trade_lines else ""

    return (
        f"EOD Summary ({date_str}) | Generated {now_ist.strftime('%H:%M IST')}\n"
        f"----------------------------------------\n"
        f"Paper Trades: {paper_trades_count}\n"
        f"Completed Trades: {completed_trades_count}\n"
        f"Rejected Orders: {rejected_count}{reason_text}{trades_text}\n"
        f"Total PnL: Rs {total_pnl:.2f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Nifty V2 CSV Books, Excel & EOD Summary Utility")
    parser.add_argument("--init", action="store_true", help="Initialize CSV headers if missing")
    parser.add_argument("--summary", nargs="?", const="TODAY", default=None, help="Print/send summary (optional YYYY-MM-DD)")
    parser.add_argument("--send-excel", action="store_true", help="Export .xlsx report and send via Telegram")
    parser.add_argument("--send-csv", action="store_true", help="Send CSV files via Telegram")
    parser.add_argument("--xlsx-file", default=DEFAULT_EXCEL_FILE, help="Output Excel filename")
    args = parser.parse_args()

    init_books()
    target_date = None if (args.summary in (None, "TODAY")) else args.summary.strip()
    date_label = target_date or datetime.now(IST).strftime("%Y-%m-%d")

    if args.init and args.summary is None and not args.send_excel and not args.send_csv:
        print(f"Initialized {ORDERS_BOOK_FILE} and {TRADES_BOOK_FILE}")
        return

    msg = build_summary(target_date=target_date)
    print(msg)
    send_telegram(msg)

    if args.send_excel:
        xlsx_path = export_excel_report(target_date=target_date, out_xlsx=args.xlsx_file)
        send_telegram_document(xlsx_path, caption=f"Nifty V2 Excel Report ({date_label})")

    if args.send_csv:
        send_telegram_document(ORDERS_BOOK_FILE, caption=f"Orders Book CSV ({date_label})")
        if os.path.exists(TRADES_BOOK_FILE) and os.path.getsize(TRADES_BOOK_FILE) > 0:
            send_telegram_document(TRADES_BOOK_FILE, caption=f"Trades Book CSV ({date_label})")


if __name__ == "__main__":
    main()
