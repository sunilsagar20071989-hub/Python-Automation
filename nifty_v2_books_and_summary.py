import csv
import math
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
    "exit_reason",
    "mode",
]


def _safe_float(val, default: float = 0.0) -> float:
    if val is None or pd.isna(val):
        return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _safe_int(val, default: int = 0) -> int:
    if val is None or pd.isna(val):
        return default
    try:
        num = float(val)
        return int(num) if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _to_ist(dt: datetime) -> datetime:
    if getattr(dt, "tzinfo", None) is not None and dt.tzinfo.utcoffset(dt) is not None:
        return dt.astimezone(IST)
    return dt.replace(tzinfo=IST)


def is_after_eod_cutoff(now: datetime | None = None, cutoff_hm: tuple[int, int] = (15, 25)) -> bool:
    ts = _to_ist(now or datetime.now(IST))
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
    ts = _to_ist(now or datetime.now(IST))

    row = {
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ts.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "action": str(action).strip().upper(),
        "price": round(_safe_float(price, 0.0), 2),
        "qty": _safe_int(qty, 0),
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
    ex_ts = _to_ist(exit_time)
    en_ts = _to_ist(entry_time)

    row = {
        "entry_time": en_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "exit_time": ex_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ex_ts.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "qty": _safe_int(qty, 0),
        "entry_price": round(_safe_float(entry_price, 0.0), 2),
        "exit_price": round(_safe_float(exit_price, 0.0), 2),
        "pnl": round(_safe_float(pnl, 0.0), 2),
        "exit_reason": str(exit_reason).strip().replace("\n", " "),
        "mode": str(mode_tag).strip().upper(),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS)
        writer.writerow(row)

    return row


def _read_orders_normalized(file_path: str = ORDERS_BOOK_FILE) -> pd.DataFrame:
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)

    raw_rows: list[dict] = []
    with open(file_path, mode="r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f)
        for idx, parts in enumerate(reader):
            if not parts or all(str(x).strip() == "" for x in parts):
                continue
            first_col = str(parts[0]).strip().lower()
            if idx == 0 and first_col in ("timestamp", "entry_time"):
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
                    "price": _safe_float(parts[5], 0.0),
                    "qty": _safe_int(parts[6], 0),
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
                    "price": _safe_float(parts[4], 0.0),
                    "qty": _safe_int(parts[5], 0),
                    "mode": "PAPER",
                    "status": str(parts[6]).strip(),
                    "reason": "",
                    "notes": ",".join(parts[7:]).strip(),
                })

    if not raw_rows:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    return pd.DataFrame(raw_rows, columns=ORDERS_BOOK_COLUMNS)


def load_orders_book(
    target_date: str | None = None,
    file_path: str = ORDERS_BOOK_FILE,
) -> pd.DataFrame:
    init_orders_book(file_path)
    df = _read_orders_normalized(file_path)
    if df.empty:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
    if target_date:
        df = df[df["date"].astype(str).str.strip() == target_date.strip()]
    return df.reset_index(drop=True)


def compute_session_pnl_from_orders(df_day: pd.DataFrame) -> tuple[float, int, list[str]]:
    """BUY aur SELL_EXIT pairs se realized PnL nikaalta hai (partial fills & NaN-safe)."""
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
        price = _safe_float(r.get("price"), 0.0)
        qty = _safe_int(r.get("qty"), 0)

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
                    m_qty = min(_safe_int(leg["qty"], 0), rem_qty)
                    leg_price = _safe_float(leg["price"], 0.0)
                    pnl = round((price - leg_price) * m_qty, 2)
                    total_pnl = round(total_pnl + pnl, 2)
                    closed_trades += 1
                    details.append(f"{sym} ({side}): {leg_price:.2f} -> {price:.2f} | PnL: Rs {pnl:+.2f}")
                    leg["qty"] = _safe_int(leg["qty"], 0) - m_qty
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

    t_df = pd.DataFrame()
    if os.path.exists(trades_file) and os.path.getsize(trades_file) > 0:
        try:
            t_df = pd.read_csv(trades_file)
        except Exception:
            t_df = pd.DataFrame()

    if df_day.empty and fallback_to_last_active:
        valid_dates: list[str] = []
        if not df_all_orders.empty and "date" in df_all_orders.columns:
            valid_dates.extend(
                d for d in df_all_orders["date"].dropna().astype(str).str.strip() if d
            )
        if not t_df.empty:
            date_col = "date" if "date" in t_df.columns else ("exit_time" if "exit_time" in t_df.columns else None)
            if date_col:
                t_dt = pd.to_datetime(t_df[date_col], format="mixed", errors="coerce")
                valid_dates.extend(t_dt.dropna().dt.strftime("%Y-%m-%d").tolist())
        valid_dates = sorted(set(valid_dates))
        if valid_dates:
            effective_day = valid_dates[-1]
            df_day = load_orders_book(target_date=effective_day, file_path=orders_file)
            showing_fallback = effective_day != requested_day

    all_time_trades = 0
    all_time_pnl = 0.0
    trades_pnl = 0.0
    has_day_trades_file_rows = False
    t_day_df = pd.DataFrame()

    if not t_df.empty and "pnl" in t_df.columns:
        pnl_num = pd.to_numeric(t_df["pnl"], errors="coerce").fillna(0.0)
        all_time_trades = int(len(t_df))
        all_time_pnl = round(float(pnl_num.sum()), 2)
        date_col = "date" if "date" in t_df.columns else ("exit_time" if "exit_time" in t_df.columns else None)
        if date_col:
            t_dt = pd.to_datetime(t_df[date_col], format="mixed", errors="coerce")
            t_day_df = t_df[t_dt.dt.strftime("%Y-%m-%d") == effective_day]
            if not t_day_df.empty:
                has_day_trades_file_rows = True
                trades_pnl = round(float(pd.to_numeric(t_day_df["pnl"], errors="coerce").fillna(0.0).sum()), 2)

    if df_day.empty:
        if has_day_trades_file_rows:
            day_label = f"{effective_day} (Trades Only)"
            return (
                f"EOD Summary ({day_label}) | Generated {now_ist.strftime('%H:%M')} IST\n"
                f"-----------------------------------\n"
                f"Completed Trades (Day): {len(t_day_df)}\n"
                f"Day PnL: Rs {trades_pnl:+.2f} | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
            )
        day_label = f"{requested_day} (No Data)"
        return (
            f"EOD Summary ({day_label}) | Generated {now_ist.strftime('%H:%M')} IST\n"
            f"-----------------------------------\n"
            f"Paper Trades (Day): 0\n"
            f"Completed Trades (Day): 0\n"
            f"Rejected Orders (Day): 0\n"
            f"Day PnL: Rs 0.00 | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
        )

    status_series = df_day["status"].astype(str).str.upper()
    action_series = df_day["action"].astype(str).str.upper()

    rejected_day = int(status_series.str.contains("REJECT", na=False).sum())
    paper_trades_day = int(action_series.eq("BUY").sum())
    completed_trades_day = int(action_series.str.contains("EXIT|SELL", na=False).sum())

    fifo_pnl, fifo_closed, _ = compute_session_pnl_from_orders(df_day)
    day_pnl = trades_pnl if has_day_trades_file_rows else fifo_pnl
    completed_trades_day = max(completed_trades_day, fifo_closed)

    day_label = f"{effective_day} (Last Active)" if showing_fallback else effective_day
    return (
        f"EOD Summary ({day_label}) | Generated {now_ist.strftime('%H:%M')} IST\n"
        f"-----------------------------------\n"
        f"Paper Trades (Day): {paper_trades_day}\n"
        f"Completed Trades (Day): {completed_trades_day}\n"
        f"Rejected Orders (Day): {rejected_day}\n"
        f"Day PnL: Rs {day_pnl:+.2f} | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
    )
