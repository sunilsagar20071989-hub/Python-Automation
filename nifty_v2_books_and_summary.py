import csv
import json
import math
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
ORDERS_BOOK_FILE = "orders_book_v2.csv"
TRADES_BOOK_FILE = "trades_book_v2.csv"


def _parse_hm_env(name: str, default: tuple[int, int] = (16, 30)) -> tuple[int, int]:
    raw = os.getenv(name, "").strip()
    if ":" in raw:
        try:
            h_str, m_str = raw.split(":", 1)
            h, m = int(h_str), int(m_str)
            if 0 <= h <= 23 and 0 <= m <= 59:
                return (h, m)
        except ValueError:
            pass
    return default


def resolve_eod_state_file(state_file: str | None = None) -> str:
    if state_file and str(state_file).strip():
        return str(state_file).strip()
    base = os.getenv("ALGO_STATE_FILE", "algo_state_v2.json").strip() or "algo_state_v2.json"
    return f"{base}.eod_state.json"


EOD_STATE_FILE = resolve_eod_state_file()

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


def _to_float(val, default: float = 0.0) -> float:
    if val is None:
        return default
    num = pd.to_numeric(val, errors="coerce")
    if pd.isna(num):
        return default
    f = float(num)
    return f if math.isfinite(f) else default


def _to_int(val, default: int = 0) -> int:
    if val is None:
        return default
    num = pd.to_numeric(val, errors="coerce")
    if pd.isna(num):
        return default
    f = float(num)
    return int(f) if math.isfinite(f) else default


def _is_valid_day_str(d: str) -> bool:
    return (
        isinstance(d, str)
        and len(d) == 10
        and d[4] == "-"
        and d[7] == "-"
        and d.replace("-", "").isdigit()
    )


def _normalize_day_str(val: str | None) -> str:
    if not val:
        return ""
    s = str(val).strip()
    dt = pd.to_datetime(s, format="mixed", errors="coerce")
    if pd.notna(dt):
        out = dt.strftime("%Y-%m-%d")
        return out if _is_valid_day_str(out) else ""
    return ""


def _normalize_day_series(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, format="mixed", errors="coerce")
    return dt.dt.strftime("%Y-%m-%d").fillna("")


def _to_ist(dt: datetime | None) -> datetime:
    base = dt or datetime.now(IST)
    if getattr(base, "tzinfo", None):
        return base.astimezone(IST)
    return base.replace(tzinfo=IST)


def is_after_eod_cutoff(
    now: datetime | None = None,
    cutoff_hm: tuple[int, int] | None = None,
) -> bool:
    ts = _to_ist(now)
    eff_cutoff = cutoff_hm or _parse_hm_env("EOD_SUMMARY_TIME", (16, 30))
    return ts.weekday() < 5 and (ts.hour, ts.minute) >= eff_cutoff


def load_eod_state(state_file: str | None = None) -> dict[str, str]:
    path = resolve_eod_state_file(state_file)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_eod_state(state: dict[str, str], state_file: str | None = None) -> None:
    path = resolve_eod_state_file(state_file)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp_path, path)


def can_send_eod_summary(
    now: datetime | None = None,
    cutoff_hm: tuple[int, int] | None = None,
    force_send: bool = False,
    state_file: str | None = None,
) -> tuple[bool, str]:
    ts = _to_ist(now)
    session_date = ts.strftime("%Y-%m-%d")
    send_key = f"eod:{session_date}"
    if force_send:
        return True, send_key
    if not is_after_eod_cutoff(ts, cutoff_hm=cutoff_hm):
        return False, send_key
    state = load_eod_state(state_file)
    if state.get("last_sent_key") == send_key:
        return False, send_key
    return True, send_key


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
    ts = _to_ist(now)

    row = {
        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ts.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "action": str(action).strip().upper(),
        "price": round(_to_float(price, 0.0), 2),
        "qty": _to_int(qty, 0),
        "mode": str(mode).strip().upper() or "PAPER",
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
    status: str = "CLOSED",
    notes: str = "",
    file_path: str = TRADES_BOOK_FILE,
) -> dict:
    init_trades_book(file_path)
    ex_ts = _to_ist(exit_time)
    en_ts = _to_ist(entry_time)
    ep = _to_float(entry_price, 0.0)
    xp = _to_float(exit_price, 0.0)
    # pnl net (kharch ke baad) aata hai, isliye percentage bhi net
    invested = ep * _to_int(qty, 0)
    pnl_pct = round((_to_float(pnl, 0.0) / invested) * 100.0, 2) if invested > 0 else 0.0

    row = {
        "entry_time": en_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "exit_time": ex_ts.strftime("%Y-%m-%d %H:%M:%S"),
        "date": ex_ts.strftime("%Y-%m-%d"),
        "symbol": str(symbol).strip(),
        "side": str(side).strip().upper(),
        "qty": _to_int(qty, 0),
        "entry_price": round(ep, 2),
        "exit_price": round(xp, 2),
        "pnl": round(_to_float(pnl, 0.0), 2),
        "pnl_pct": pnl_pct,
        "exit_reason": str(exit_reason).strip().replace("\n", " "),
        "mode": str(mode_tag).strip().upper() or "PAPER",
        "status": str(status).strip().upper(),
        "notes": str(notes).strip().replace("\n", " "),
    }

    with open(file_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=TRADES_BOOK_COLUMNS)
        writer.writerow(row)

    return row


def _read_orders_normalized(file_path: str = ORDERS_BOOK_FILE) -> pd.DataFrame:
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)

    with open(file_path, mode="r", encoding="utf-8", errors="replace") as f:
        first_line = f.readline().strip()

    has_header = first_line.lower().startswith("timestamp,")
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
            if pd.isna(dt_parsed):
                continue
            date_str = dt_parsed.strftime("%Y-%m-%d")

            if len(parts) >= 11:
                raw_rows.append({
                    "timestamp": ts_str,
                    "date": _normalize_day_str(parts[1]) or date_str,
                    "symbol": str(parts[2]).strip(),
                    "side": str(parts[3]).strip().upper(),
                    "action": str(parts[4]).strip().upper(),
                    "price": _to_float(parts[5], 0.0),
                    "qty": _to_int(parts[6], 0),
                    "mode": str(parts[7]).strip().upper() or "PAPER",
                    "status": str(parts[8]).strip().upper(),
                    "reason": str(parts[9]).strip(),
                    "notes": ",".join(parts[10:]).strip(),
                })
            elif len(parts) >= 7:
                raw_rows.append({
                    "timestamp": ts_str,
                    "date": date_str,
                    "symbol": str(parts[1]).strip(),
                    "side": str(parts[2]).strip().upper(),
                    "action": str(parts[3]).strip().upper(),
                    "price": _to_float(parts[4], 0.0),
                    "qty": _to_int(parts[5], 0),
                    "mode": "PAPER",
                    "status": str(parts[6]).strip().upper(),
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
        target_norm = _normalize_day_str(target_date)
        if not target_norm:
            return pd.DataFrame(columns=ORDERS_BOOK_COLUMNS)
        df = df[_normalize_day_series(df["date"]) == target_norm]
    return df.reset_index(drop=True)


def compute_session_pnl_from_orders(df_day: pd.DataFrame) -> tuple[float, int, list[str]]:
    if df_day is None or df_day.empty:
        return 0.0, 0, []

    open_positions: dict[tuple[str, str, str], list[dict]] = {}
    total_pnl = 0.0
    closed_trades = 0
    details: list[str] = []

    for _, r in df_day.iterrows():
        sym = str(r.get("symbol", "") or "").strip()
        side = str(r.get("side", "") or "").strip().upper()
        mode = str(r.get("mode", "") or "PAPER").strip().upper()
        action = str(r.get("action", "") or "").strip().upper()
        status = str(r.get("status", "") or "").strip().upper()
        price = _to_float(r.get("price", 0.0), 0.0)
        qty = _to_int(r.get("qty", 0), 0)

        if "REJECT" in status or price <= 0 or qty <= 0:
            continue

        key = (sym, side, mode)
        if action == "BUY":
            open_positions.setdefault(key, []).append({"price": price, "qty": qty})
        elif "EXIT" in action or "SELL" in action:
            queue = open_positions.get(key)
            if queue:
                rem_qty = qty
                while queue and rem_qty > 0:
                    leg = queue[0]
                    leg_qty = _to_int(leg.get("qty", 0), 0)
                    leg_price = _to_float(leg.get("price", 0.0), 0.0)
                    m_qty = min(leg_qty, rem_qty)
                    pnl = round((price - leg_price) * m_qty, 2)
                    total_pnl = round(total_pnl + pnl, 2)
                    closed_trades += 1
                    details.append(f"{sym} ({side}/{mode}): {leg_price:.2f} -> {price:.2f} | PnL: Rs {pnl:+.2f}")
                    leg["qty"] = leg_qty - m_qty
                    rem_qty -= m_qty
                    if leg["qty"] <= 0:
                        queue.pop(0)

    return total_pnl, closed_trades, details


def build_summary(
    target_date: str | None = None,
    orders_file: str = ORDERS_BOOK_FILE,
    trades_file: str = TRADES_BOOK_FILE,
    fallback_to_last_active: bool = True,
    market_note: str = "",
) -> str:
    now_ist = datetime.now(IST)
    requested_day = _normalize_day_str(target_date) or now_ist.strftime("%Y-%m-%d")
    df_all_orders = load_orders_book(target_date=None, file_path=orders_file)

    effective_day = requested_day
    df_day = load_orders_book(target_date=requested_day, file_path=orders_file)
    showing_fallback = False

    t_df = pd.DataFrame()
    if os.path.exists(trades_file) and os.path.getsize(trades_file) > 0:
        try:
            t_df = pd.read_csv(trades_file, on_bad_lines="skip")
        except Exception:
            t_df = pd.DataFrame()

    if df_day.empty and fallback_to_last_active:
        valid_dates: list[str] = []
        if not df_all_orders.empty and "date" in df_all_orders.columns:
            valid_dates.extend(
                d for d in _normalize_day_series(df_all_orders["date"]).tolist() if _is_valid_day_str(d)
            )
        if not t_df.empty:
            date_col = "date" if "date" in t_df.columns else ("exit_time" if "exit_time" in t_df.columns else None)
            if date_col:
                valid_dates.extend(
                    d for d in _normalize_day_series(t_df[date_col]).tolist() if _is_valid_day_str(d)
                )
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
            t_day_df = t_df[_normalize_day_series(t_df[date_col]) == effective_day]
            if not t_day_df.empty:
                has_day_trades_file_rows = True
                trades_pnl = round(float(pd.to_numeric(t_day_df["pnl"], errors="coerce").fillna(0.0).sum()), 2)

    footer_note = f"\n{market_note.strip()}" if market_note and market_note.strip() else ""

    if df_day.empty and not has_day_trades_file_rows:
        day_label = f"{requested_day} (No Data)"
        return (
            f"EOD Summary ({day_label}) | Generated {now_ist.strftime('%H:%M')} IST\n"
            f"-----------------------------------\n"
            f"Paper Trades (Day): 0\n"
            f"Completed Trades (Day): 0\n"
            f"Rejected Orders (Day): 0\n"
            f"Day PnL: Rs 0.00 | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
            f"{footer_note}"
        )

    status_series = df_day["status"].astype(str).str.upper() if not df_day.empty else pd.Series(dtype=str)
    action_series = df_day["action"].astype(str).str.upper() if not df_day.empty else pd.Series(dtype=str)

    rejected_mask = status_series.str.contains("REJECT", na=False) if not status_series.empty else pd.Series(dtype=bool)
    rejected_day = int(rejected_mask.sum()) if not rejected_mask.empty else 0
    paper_trades_day = int((action_series.eq("BUY") & (~rejected_mask)).sum()) if not action_series.empty else 0
    completed_trades_day = int((action_series.str.contains("EXIT|SELL", na=False) & (~rejected_mask)).sum()) if not action_series.empty else 0

    fifo_pnl, fifo_closed, _ = compute_session_pnl_from_orders(df_day)
    day_pnl = trades_pnl if has_day_trades_file_rows else fifo_pnl
    completed_trades_day = max(completed_trades_day, fifo_closed, int(len(t_day_df)))

    cost_line = ""
    if has_day_trades_file_rows and {"entry_price", "exit_price", "qty"}.issubset(t_day_df.columns):
        num = t_day_df[["entry_price", "exit_price", "qty"]].apply(pd.to_numeric, errors="coerce").fillna(0.0)
        gross = round(float(((num["exit_price"] - num["entry_price"]) * num["qty"]).sum()), 2)
        cost_line = f"Gross: Rs {gross:+.2f} | Costs+Slippage: Rs {gross - trades_pnl:.2f}\n"

    day_label = f"{effective_day} (Last Active)" if showing_fallback else effective_day
    return (
        f"EOD Summary ({day_label}) | Generated {now_ist.strftime('%H:%M')} IST\n"
        f"-----------------------------------\n"
        f"Paper Trades (Day): {paper_trades_day}\n"
        f"Completed Trades (Day): {completed_trades_day}\n"
        f"Rejected Orders (Day): {rejected_day}\n"
        f"{cost_line}"
        f"Day PnL: Rs {day_pnl:+.2f} | Book All-Time ({all_time_trades} trades): Rs {all_time_pnl:+.2f}"
        f"{footer_note}"
    )
