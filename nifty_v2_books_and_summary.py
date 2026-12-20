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
EXCEL_REPORT_FILE = "nifty_v2_report.xlsx"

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
    "exit_reason",
    "mode",
]


def is_after_eod_cutoff(now: datetime | None = None, cutoff_hm: tuple[int, int] = (15, 25)) -> bool:
    ts = (now or datetime.now(IST)).astimezone(IST)
    return (ts.hour, ts.minute) >= cutoff_hm


def send_telegram(msg: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or not msg:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": msg[:3800]},
            timeout=10,
        )
        return r.ok
    except Exception:
        return False


def send_telegram_document(file_path: str, caption: str = "") -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or not os.path.exists(file_path):
        return False
    try:
        with open(file_path, "rb") as fh:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendDocument",
                data={"chat_id": chat_id, "caption": caption[:1000]},
                files={"document": (os.path.basename(file_path), fh)},
                timeout=20,
            )
        return r.ok
    except Exception:
        return False


def init_orders_book(file_path: str = ORDERS_BOOK_FILE) -> str:
    parent_dir = os.path.dirname(file_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        with open(file_path, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=ORDERS_BOOK_COLUMNS)
            writer.writeheader()
    return file_path


def init_trades_book(file_path: str = TRADES_BOOK_FILE) -> str:
    parent_dir = os.path.dirname(file_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        with open(file_path, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS)
            writer.writeheader()
    return file_path


def init_books(
    orders_path: str = ORDERS_BOOK_FILE,
    trades_path: str = TRADES_BOOK_FILE,
) -> tuple[str, str]:
    return init_orders_book(orders_path), init_trades_book(trades_path)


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
    init_orders_book(file_path)
    ts = (now or datetime.now(IST)).astimezone(IST)
    row = {
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ts.strftime("%Y-%m-%d"),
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
        csv.DictWriter(f, fieldnames=ORDERS_BOOK_COLUMNS).writerow(row)
    return row


def record_order_book(
    now_ist: datetime,
    symbol: str,
    side: str,
    action: str,
    price: float,
    qty: int,
    status: str,
    notes: str = "",
    mode: str = "PAPER",
    reason: str = "",
    file_path: str = ORDERS_BOOK_FILE,
) -> dict:
    return append_order_row(
        symbol=symbol,
        side=side,
        action=action,
        price=price,
        qty=qty,
        mode=mode,
        status=status,
        reason=reason,
        notes=notes,
        now=now_ist,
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
    file_path: str = TRADES_BOOK_FILE,
) -> dict:
    init_trades_book(file_path)
    ex_ts = exit_time.astimezone(IST) if getattr(exit_time, "tzinfo", None) else exit_time
    en_ts = entry_time.astimezone(IST) if getattr(entry_time, "tzinfo", None) else entry_time
    row = {
        "entry_time": en_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "exit_time": ex_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ex_ts.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "qty": int(qty),
        "entry_price": round(float(entry_price), 2),
        "exit_price": round(float(exit_price), 2),
        "pnl": round(float(pnl), 2),
        "exit_reason": str(exit_reason).strip().replace("\n", " "),
        "mode": str(mode_tag).strip().upper(),
    }
    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS).writerow(row)
    return row


def _read_orders_normalized(file_path: str = ORDERS_BOOK_FILE) -> pd.DataFrame:
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)

    with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
        first_line = f.readline().strip()

    has_header = first_line.startswith("timestamp,")
    raw_rows: list[dict] = []

    with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        if has_header:
            next(reader, None)
        for parts in reader:
            if not parts:
                continue
            ts_str = str(parts[0]).strip()
            dt_parsed = pd.to_datetime(ts_str, format="mixed", errors="coerce")
            date_str = dt_parsed.strftime("%Y-%m-%d") if pd.notna(dt_parsed) else ts_str[:10]

            if len(parts) >= 11:
                raw_rows.append({
                    "timestamp": ts_str,
                    "date": str(parts[1]).strip() or date_str,
                    "symbol": str(parts[2]).strip(),
                    "side": str(parts[3]).strip(),
                    "action": str(parts[4]).strip(),
                    "price": pd.to_numeric(parts[5], errors="coerce"),
                    "qty": pd.to_numeric(parts[6], errors="coerce"),
                    "mode": str(parts[7]).strip(),
                    "status": str(parts[8]).strip(),
                    "reason": str(parts[9]).strip(),
                    "notes": ",".join(parts[10:]).strip(),
                })
            elif len(parts) >= 7:
                raw_rows.append({
                    "timestamp": ts_str,
                    "date": date_str,
                    "symbol": str(parts[1]).strip(),
                    "side": str(parts[2]).strip(),
                    "action": str(parts[3]).strip(),
                    "price": pd.to_numeric(parts[4], errors="coerce"),
                    "qty": pd.to_numeric(parts[5], errors="coerce"),
                    "mode": "PAPER",
                    "status": str(parts[6]).strip(),
                    "reason": "",
                    "notes": ",".join(parts[7:]).strip(),
                })

    if not raw_rows:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    return pd.DataFrame(raw_rows, columns=ORDERS_BOOK_COLUMNS)


def load_orders_book(target_date: str | None = None, file_path: str = ORDERS_BOOK_FILE) -> pd.DataFrame:
    init_orders_book(file_path)
    df = _read_orders_normalized(file_path)
    if df.empty:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    if target_date:
        df = df[df["date"].astype(str).str.strip() == target_date.strip()]
    return df.reset_index(drop=True)


def compute_session_pnl_from_orders(df_day: pd.DataFrame) -> tuple[float, int, list[str]]:
    if df_day is None or df_day.empty:
        return 0.0, 0, []

    open_positions: dict[tuple[str, str], list[dict]] = {}
    total_pnl = 0.0
    closed_trades = 0
    details: list[str] = []

    for _, r in df_day.iterrows():
        sym = str(r.get("symbol", "")).strip()
        side = str(r.get("side", "")).strip().upper()
        action = str(r.get("action", "")).strip().upper()
        status = str(r.get("status", "")).strip().upper()
        price = float(r.get("price", 0.0) or 0.0)
        qty = int(r.get("qty", 0) or 0)

        if "REJECT" in status or price <= 0 or qty <= 0:
            continue

        key = (sym, side)
        if action == "BUY":
            open_positions.setdefault(key, []).append({"price": price, "qty": qty})
        elif "EXIT" in action or "SELL" in action:
            queue = open_positions.get(key)
            if queue:
                rem_qty = qty
                while queue and rem_qty > 0:
                    leg = queue[0]
                    m_qty = min(int(leg["qty"]), rem_qty)
                    pnl = round((price - float(leg["price"])) * m_qty, 2)
                    total_pnl = round(total_pnl + pnl, 2)
                    closed_trades += 1
                    details.append(f"{sym} ({side}): {float(leg['price']):.2f} -> {price:.2f} | PnL: Rs {pnl:+.2f}")
                    leg["qty"] = int(leg["qty"]) - m_qty
                    rem_qty -= m_qty
                    if leg["qty"] <= 0:
                        queue.pop(0)

    return total_pnl, closed_trades, details


def build_summary(
    target_date: str | None = None,
    orders_file: str = ORDERS_BOOK_FILE,
    trades_file: str = TRADES_BOOK_FILE,
    fallback_to_last_active: bool = True,
) -> str:
    now_ist = datetime.now(IST)
    requested_day = target_date or now_ist.strftime("%Y-%m-%d")
    df_all_orders = load_orders_book(target_date=None, file_path=orders_file)

    effective_day = requested_day
    df_day = load_orders_book(target_date=requested_day, file_path=orders_file)
    showing_fallback = False

    if df_day.empty and fallback_to_last_active and not df_all_orders.empty and "date" in df_all_orders.columns:
        valid_dates = sorted(d for d in df_all_orders["date"].dropna().astype(str).str.strip() if d)
        if valid_dates:
            effective_day = valid_dates[-1]
            df_day = load_orders_book(target_date=effective_day, file_path=orders_file)
            showing_fallback = True

    all_time_trades = 0
    all_time_pnl = 0.0
    trades_day_pnl = 0.0

    if os.path.exists(trades_file) and os.path.getsize(trades_file) > 0:
        try:
            t_df = pd.read_csv(trades_file)
            if not t_df.empty and "pnl" in t_df.columns:
                pnl_num = pd.to_numeric(t_df["pnl"], errors="coerce").fillna(0.0)
                all_time_trades = int(len(t_df))
                all_time_pnl = round(float(pnl_num.sum()), 2)
                if "exit_time" in t_df.columns:
                    t_dt = pd.to_datetime(t_df["exit_time"], format="mixed", errors="coerce")
                    t_day_df = t_df[t_dt.dt.strftime("%Y-%m-%d") == effective_day]
                    if not t_day_df.empty:
                        trades_day_pnl = round(
                            float(pd.to_numeric(t_day_df["pnl"], errors="coerce").fillna(0.0).sum()),
                            2,
                        )
        except Exception:
            pass

    if df_day.empty:
        return (
            f"EOD Summary ({requested_day}) | Generated {now_ist.strftime('%H:%M')} IST\n"
            f"-----------------------------------\n"
            f"Paper Trades (Day): 0\n"
            f"Completed Trades (Day): 0\n"
            f"Rejected Orders (Day): 0\n"
            f"Day PnL: Rs 0.00 | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
        )

    status_s = df_day["status"].astype(str).str.upper()
    action_s = df_day["action"].astype(str).str.upper()

    exec_buys = int(((action_s == "BUY") & (~status_s.str.contains("REJECT"))).sum())
    exec_exits = int((action_s.str.contains("EXIT|SELL") & (~status_s.str.contains("REJECT"))).sum())
    rejected_cnt = int(status_s.str.contains("REJECT").sum())

    orders_day_pnl, paired_cnt, trade_lines = compute_session_pnl_from_orders(df_day)
    final_day_pnl = trades_day_pnl if abs(trades_day_pnl) > 0 or paired_cnt == 0 else orders_day_pnl

    if all_time_trades == 0 and not df_all_orders.empty:
        all_pnl, all_cnt, _ = compute_session_pnl_from_orders(df_all_orders)
        all_time_trades = all_cnt
        all_time_pnl = all_pnl

    header_day = f"{effective_day} (Last Active)" if showing_fallback else effective_day
    lines = [
        f"EOD Summary ({header_day}) | Generated {now_ist.strftime('%H:%M')} IST",
        "-----------------------------------",
        f"Paper Trades (Day): {exec_buys}",
        f"Completed Trades (Day): {paired_cnt if paired_cnt else exec_exits}",
        f"Rejected Orders (Day): {rejected_cnt}",
        f"Day PnL: Rs {final_day_pnl:+.2f} | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}",
    ]
    lines.extend(trade_lines)
    return "\n".join(lines)


def export_excel_report(
    orders_file: str = ORDERS_BOOK_FILE,
    trades_file: str = TRADES_BOOK_FILE,
    out_file: str = EXCEL_REPORT_FILE,
) -> str:
    orders_df = _read_orders_normalized(orders_file)
    trades_df = (
        pd.read_csv(trades_file)
        if (os.path.exists(trades_file) and os.path.getsize(trades_file) > 0)
        else pd.DataFrame(columns=TRADES_BOOK_COLUMNS)
    )
    with pd.ExcelWriter(out_file, engine="openpyxl") as writer:
        orders_df.to_excel(writer, sheet_name="Orders", index=False)
        trades_df.to_excel(writer, sheet_name="Trades", index=False)
    return out_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Nifty V2 Books & Summary CLI")
    parser.add_argument("--init", action="store_true", help="Initialize CSV books")
    parser.add_argument("--date", type=str, default=None, help="Target date YYYY-MM-DD")
    parser.add_argument("--send-excel", action="store_true", help="Export and send Excel report to Telegram")
    parser.add_argument("--send-csv", action="store_true", help="Send CSV books to Telegram")
    args = parser.parse_args()

    init_books()
    if args.init and not (args.send_excel or args.send_csv):
        print("V2 CSV books initialized.")
        return

    summary = build_summary(target_date=args.date)
    print(summary)

    if args.send_excel:
        xlsx_path = export_excel_report()
        send_telegram_document(xlsx_path, caption=summary)
    if args.send_csv:
        for path in (ORDERS_BOOK_FILE, TRADES_BOOK_FILE):
            if os.path.exists(path):
                send_telegram_document(path, caption=f"Nifty V2 {path}")


if __name__ == "__main__":
    main()
