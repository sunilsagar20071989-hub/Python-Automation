from datetime import datetime, timedelta
import atexit
import csv
import hashlib
import html
import json
import logging
import math
import os
import re
import time

import pandas as pd
import pyotp
import pytz
import requests
from SmartApi import SmartConnect


def _load_local_env():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_candidates = ["secret.env", "secret.env.txt", ".env"]
    try:
        from dotenv import load_dotenv

        for env_file in env_candidates:
            env_path = os.path.join(base_dir, env_file)
            if os.path.exists(env_path):
                load_dotenv(env_path, override=False)
                return
    except ImportError:
        pass

    for fname in env_candidates:
        fpath = os.path.join(base_dir, fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#") and "=" in stripped:
                        k, v = stripped.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


_load_local_env()

def _get_env_clean(*names: str, default: str = "") -> str:
    for name in names:
        val = os.getenv(name)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return default

def _get_env_bool(*names: str, default: bool = False) -> bool:
    raw = _get_env_clean(*names, default="true" if default else "false").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


IST = pytz.timezone("Asia/Kolkata")

# =====================================================================
# 1. CONFIGURATION & STRATEGY PARAMETERS (STRUCTURE SL LOCKED)
# =====================================================================
API_KEY = _get_env_clean("SMARTAPI_API_KEY", "ANGEL_API_KEY", default="YOUR_API_KEY")
CLIENT_CODE = _get_env_clean("SMARTAPI_CLIENT_CODE", "ANGEL_CLIENT_CODE", default="YOUR_CLIENT_CODE")
MPIN = _get_env_clean("SMARTAPI_MPIN", "SMARTAPI_PIN", "ANGEL_MPIN", "MPIN", default="YOUR_MPIN")
_RAW_TOTP = _get_env_clean("SMARTAPI_TOTP_SECRET", "ANGEL_TOTP_SECRET", "TOTP_SECRET", default="YOUR_TOTP_SECRET")
TOTP_SECRET = "".join(str(_RAW_TOTP).split()).replace("-", "").upper()

TELEGRAM_BOT_TOKEN = _get_env_clean("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get_env_clean("TELEGRAM_CHAT_ID")
SEND_STARTUP_PING = False
ENABLE_MORNING_BRIEF = _get_env_bool("ENABLE_MORNING_BRIEF", default=True)
MORNING_BRIEF_TIME = (8, 45)
MORNING_BRIEF_CATCHUP_END = (9, 30)

PAPER_TRADING = _get_env_bool("PAPER_TRADING", default=True)
LOG_TRADE_EVEN_WITHOUT_FUNDS = True
TRACK_REJECTED_IN_TRADES_BOOK = False
USE_CLOSED_SIGNAL_CANDLE = True
USE_OI_PCR_REJECTION = _get_env_bool("USE_OI_PCR_REJECTION", default=True)
REJECT_ON_OC_FALLBACK = _get_env_bool("REJECT_ON_OC_FALLBACK", default=False)
OI_SHADOW_ONLY = _get_env_bool("OI_SHADOW_ONLY", default=True)
OC_MAX_AGE_SEC = float(_get_env_clean("OC_MAX_AGE_SEC", default="300.0"))
OI_SHADOW_LOG_FILE = _get_env_clean("OI_SHADOW_LOG_FILE", default="logs/oi_shadow_decisions.csv")
ALGO_STATE_FILE = _get_env_clean("ALGO_STATE_FILE", default="algo_state_v2.json")
SCAN_INTERVAL_SEC = 30
HEARTBEAT_MINUTES = 30
EXIT_AFTER_MARKET_CLOSE = _get_env_bool("EXIT_AFTER_MARKET_CLOSE", default=True)
COOLDOWN_MINUTES = 20
SAME_STRIKE_COOLDOWN_MIN = COOLDOWN_MINUTES

ORDERS_BOOK_FILE = "orders_book_v2.csv"
TRADES_BOOK_FILE = "trades_book_v2.csv"

TRADES_BOOK_COLUMNS = [
    "entry_time", "exit_time", "date", "symbol", "side", "qty",
    "entry_price", "exit_price", "pnl", "pnl_pct", "exit_reason",
    "mode", "status", "notes",
]

# Nifty Option Buyer Settings (CE & PE ITM Only)
NIFTY_SPOT_TOKEN = "99926000"
INDIA_VIX_TOKEN = _get_env_clean("INDIA_VIX_TOKEN", default="99926009")
NIFTY_EXCHANGE = "NSE"
OPTION_EXCHANGE = "NFO"
LOT_QTY = 65
LOTS_PER_TRADE = 1
TARGET_DELTA = 0.60
FALLBACK_ITM_OFFSET = 100

ITM_MIN_OFFSET = 100
ITM_MAX_OFFSET = 200
ITM_PREFERRED_OFFSET = 150

# Timing Rules
ENTRY_START_TIME = (9, 45)
NO_NEW_ENTRY_TIME = (15, 5)
SQUARE_OFF_TIME = (15, 10)
HARD_SQUARE_OFF_TIME = (15, 15)
MARKET_CLOSE_TIME = (15, 25)
MAX_HOLD_MINUTES = 45

# Opening, Location & Spike Rules
FLAT_OPEN_PCT = 0.15
ALLOW_FLAT_OPEN_WITH_CONFIRM = True
PULLBACK_EMA_TOL_PCT = 0.45
MAX_CANDLE_RANGE_PCT = 0.75
SIGNAL_TIMEFRAME = "FIVE_MINUTE"

# Indicator & Market Filters (Regime-Adjusted RSI/ROC + EMA Merge Block)
EMA_FAST = 9
EMA_SLOW = 21
EMA_MIN_SPREAD_PTS = float(_get_env_clean("EMA_MERGE_MAX_SPREAD_PTS", default="12.0"))
EMA_CLUSTER_RATIO = 0.75
ALLOW_FRESH_CROSS_ON_MERGE = False
STRICT_RSI_ROC_GATES = _get_env_bool("STRICT_RSI_ROC_GATES", default=True)
ROC_MIN_ABS_BUFFER = float(_get_env_clean("ROC_MIN_ABS_BUFFER", default="0.05"))
RSI_PERIOD = 14
ROC_PERIOD = 9
RSI_CE_MIN = 60.0
RSI_PE_MAX = 40.0
ROC_CE_MIN = 0.0
ROC_PE_MAX = 0.0

REGIME_RSI_BANDS = {
    "TREND_STRONG": {
        "ce_min_rsi": 55.0,
        "pe_max_rsi": 45.0,
        "ce_min_roc": 0.05,
        "pe_max_roc": -0.05,
    },
    "PULLBACK_CONTINUATION": {
        "ce_min_rsi": 52.0,
        "pe_max_rsi": 48.0,
        "ce_min_roc": 0.03,
        "pe_max_roc": -0.03,
    },
    "CHOP_MERGED": {
        "ce_min_rsi": 999.0,
        "pe_max_rsi": -999.0,
        "ce_min_roc": 999.0,
        "pe_max_roc": -999.0,
    },
}

VIX_MIN = 10.0
VIX_MAX = 24.0
PCR_CE_MIN = 0.70
PCR_PE_MAX = 1.30

# Risk & Exit Rules (Primary: Pullback Candle Structure SL; Fixed % Disabled)
USE_STRUCTURE_SL = True
USE_FIXED_PCT_SL_EXIT = False
USE_FIXED_INR_TARGETS = False
STRUCTURE_SL_BUFFER_PTS = float(_get_env_clean("STRUCTURE_SL_BUFFER_PTS", default="0.0"))
STRUCTURE_RR_TARGET = float(_get_env_clean("STRUCTURE_RR_TARGET", default="2.0"))
USE_STRUCTURE_RR_TARGET = _get_env_bool("USE_STRUCTURE_RR_TARGET", default=False)

MAX_LOSS_INR = 1000.0
PROFIT_LOCK_INR = 1500.0
PROFIT_LOCK_MIN_PEAK_INR = 1500.0
MAX_TARGET_INR = 2500.0
PROFIT_LOCK_BUFFER_INR = 0.0

BREAKEVEN_TRIGGER_PCT = 0.070
BREAKEVEN_BUFFER_PCT = 0.005
COUNT_BE_AS_LOSS = False
EXIT_ON_MACRO_FLIP = True

# Daily Risk & Circuit Breakers
MAX_DAILY_TRADES = 4
MAX_CONSECUTIVE_LOSSES = 2
MAX_CONSECUTIVE_WINS = 3
FULL_DAY_HALT_ON_CB = False
CB_COOLDOWN_MINUTES = 30

# Sequential EMA Pullback Confirmation Constants (1st: 9 EMA, 2nd+: 21 EMA)
REQUIRE_NEXT_CANDLE_EMA_CONFIRM = _get_env_bool("REQUIRE_NEXT_CANDLE_EMA_CONFIRM", default=True)
EMA_TOUCH_TOL_PTS = float(_get_env_clean("EMA_TOUCH_TOL_PTS", default="15.0"))
MAX_EMA_PULLBACK_TRADES_PER_SIDE = MAX_DAILY_TRADES

# Pending pullback kitni candles tak valid rahega (1 = sirf agli candle)
PENDING_MAX_CANDLES = int(_get_env_clean("PENDING_MAX_CANDLES", default="2"))

# Trading costs (Dec 2026 estimate; broker ke contract note se milao)
BROKERAGE_PER_ORDER = float(_get_env_clean("BROKERAGE_PER_ORDER", default="20"))
STT_SELL_PCT = 0.15
EXCHANGE_TXN_PCT = 0.03553
SEBI_FEE_PCT = 0.0001
STAMP_BUY_PCT = 0.003
GST_PCT = 18.0
SLIPPAGE_PTS_PER_SIDE = float(_get_env_clean("SLIPPAGE_PTS_PER_SIDE", default="0.5"))


def estimate_trade_costs(entry_price: float, exit_price: float, qty: int) -> float:
    """Ek round trip (BUY + SELL) ka andaazan kharcha + slippage, Rs mein."""
    buy_val = float(entry_price) * qty
    sell_val = float(exit_price) * qty
    turnover = buy_val + sell_val
    brokerage = 2 * BROKERAGE_PER_ORDER
    txn = turnover * EXCHANGE_TXN_PCT / 100.0
    sebi = turnover * SEBI_FEE_PCT / 100.0
    stt = sell_val * STT_SELL_PCT / 100.0
    stamp = buy_val * STAMP_BUY_PCT / 100.0
    gst = (brokerage + txn + sebi) * GST_PCT / 100.0
    slippage = 2 * SLIPPAGE_PTS_PER_SIDE * qty
    return round(brokerage + txn + sebi + stt + stamp + gst + slippage, 2)


# Din ka maximum net loss (Rs). Isse zyada hone par nayi entry band
DAILY_MAX_LOSS_INR = float(_get_env_clean("DAILY_MAX_LOSS_INR", default="2500"))
# Signal candle isse purani ho to entry nahi (seconds)
MAX_CANDLE_AGE_SEC = float(_get_env_clean("MAX_CANDLE_AGE_SEC", default="600"))

# NSE F&O weekday holidays 2027 (circular FAOP78112). Har saal update karo.
NSE_HOLIDAYS = {
    "2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14",
    "2027-04-15", "2027-04-19", "2027-05-17", "2027-06-16", "2027-10-29",
}
# Achanak ghoshit holiday: env NSE_EXTRA_HOLIDAYS="2027-01-15,2027-02-01"
NSE_HOLIDAYS |= {d.strip() for d in _get_env_clean("NSE_EXTRA_HOLIDAYS").split(",") if d.strip()}


def is_trading_day(dt: datetime) -> bool:
    return dt.weekday() < 5 and dt.strftime("%Y-%m-%d") not in NSE_HOLIDAYS


def candle_age_sec(df: pd.DataFrame, now_ist: datetime) -> float:
    if df is None or df.empty:
        return float("inf")
    ts = pd.Timestamp(df.iloc[-1]["timestamp"])
    ts = ts.tz_localize(IST) if ts.tzinfo is None else ts.tz_convert(IST)
    return (pd.Timestamp(now_ist) - ts).total_seconds()


def get_rsi_roc_thresholds(regime: str = "TREND_STRONG") -> dict:
    key = (regime or "TREND_STRONG").strip().upper()
    return REGIME_RSI_BANDS.get(
        key,
        {
            "ce_min_rsi": RSI_CE_MIN,
            "pe_max_rsi": RSI_PE_MAX,
            "ce_min_roc": max(ROC_CE_MIN, ROC_MIN_ABS_BUFFER),
            "pe_max_roc": -max(abs(ROC_PE_MAX), ROC_MIN_ABS_BUFFER),
        },
    )

def is_ema_merged_or_flat(ema9: float, ema21: float, ema50: float | None = None) -> tuple[bool, str]:
    if not (math.isfinite(ema9) and math.isfinite(ema21)):
        return True, "EMA_MERGE(non_finite)"
    spread_9_21 = abs(ema9 - ema21)
    if spread_9_21 < EMA_MIN_SPREAD_PTS:
        return True, f"EMA_MERGE(9-21={spread_9_21:.2f}<{EMA_MIN_SPREAD_PTS:.2f})"
    if ema50 is not None and math.isfinite(ema50) and ema50 > 0:
        spread_21_50 = abs(ema21 - ema50)
        cap = EMA_MIN_SPREAD_PTS * EMA_CLUSTER_RATIO
        if spread_9_21 < cap and spread_21_50 < cap:
            return True, f"EMA_CLUSTER(9-21={spread_9_21:.2f},21-50={spread_21_50:.2f})"
    return False, ""

def detect_pullback_candle_structure(df_5m: pd.DataFrame, side: str, ema_col: str = "ema_9") -> dict | None:
    side_norm = str(side).upper().strip()
    if side_norm not in ("CE", "PE") or df_5m is None or len(df_5m) < 3:
        return None
    if ema_col not in df_5m.columns:
        return None

    pullback_row = df_5m.iloc[-2]
    confirm_row = df_5m.iloc[-1]

    pb_high = float(pullback_row["high"])
    pb_low = float(pullback_row["low"])
    pb_ema = float(pullback_row[ema_col])
    cf_close = float(confirm_row["close"])

    if not all(math.isfinite(v) for v in (pb_high, pb_low, pb_ema, cf_close)):
        return None

    touched_ema = (pb_low - EMA_TOUCH_TOL_PTS) <= pb_ema <= (pb_high + EMA_TOUCH_TOL_PTS)
    if not touched_ema:
        return None

    if side_norm == "CE":
        confirmed = cf_close > pb_high
        sl_spot = pb_low - STRUCTURE_SL_BUFFER_PTS
        risk_pts = max(0.0, cf_close - sl_spot)
        target_spot = (cf_close + risk_pts * STRUCTURE_RR_TARGET) if (USE_STRUCTURE_RR_TARGET and risk_pts > 0) else None
    else:
        confirmed = cf_close < pb_low
        sl_spot = pb_high + STRUCTURE_SL_BUFFER_PTS
        risk_pts = max(0.0, sl_spot - cf_close)
        target_spot = (cf_close - risk_pts * STRUCTURE_RR_TARGET) if (USE_STRUCTURE_RR_TARGET and risk_pts > 0) else None

    if not confirmed or risk_pts <= 0:
        return None

    return {
        "side": side_norm,
        "ema_ref": ema_col,
        "pullback_ts": str(pullback_row.get("timestamp", "")),
        "pullback_high": round(pb_high, 2),
        "pullback_low": round(pb_low, 2),
        "structure_sl_spot": round(sl_spot, 2),
        "risk_pts": round(risk_pts, 2),
        "target_spot": round(target_spot, 2) if target_spot is not None else None,
    }

def check_structure_sl_exit(position: dict, spot_ltp: float) -> tuple[bool, str]:
    if not USE_STRUCTURE_SL or not position:
        return False, ""
    sl_spot = position.get("structure_sl_spot")
    if sl_spot is None or not math.isfinite(float(sl_spot)):
        return False, ""

    side_norm = str(position.get("side", "")).upper().strip()
    sl_val = float(sl_spot)
    ltp_val = float(spot_ltp)

    if side_norm == "CE" and ltp_val <= sl_val:
        return True, f"STRUCTURE_SL_CE(spot {ltp_val:.2f} <= pb_low {sl_val:.2f})"
    if side_norm == "PE" and ltp_val >= sl_val:
        return True, f"STRUCTURE_SL_PE(spot {ltp_val:.2f} >= pb_high {sl_val:.2f})"

    target_spot = position.get("structure_target_spot")
    if USE_STRUCTURE_RR_TARGET and target_spot is not None and math.isfinite(float(target_spot)):
        tgt_val = float(target_spot)
        if side_norm == "CE" and ltp_val >= tgt_val:
            return True, f"STRUCTURE_TARGET_CE(spot {ltp_val:.2f} >= {tgt_val:.2f})"
        if side_norm == "PE" and ltp_val <= tgt_val:
            return True, f"STRUCTURE_TARGET_PE(spot {ltp_val:.2f} <= {tgt_val:.2f})"

    return False, ""

def save_algo_state(
    now_ist: datetime,
    trades_today: int,
    consec_wins: int,
    consec_losses: int,
    day_pnl: float,
    halted_reason: str | None = None,
    open_position: dict | None = None,
) -> None:
    dt = now_ist.astimezone(IST) if getattr(now_ist, "tzinfo", None) else IST.localize(now_ist)
    parent = os.path.dirname(ALGO_STATE_FILE)
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = {
        "date": dt.strftime("%Y-%m-%d"),
        "updated_at": dt.strftime("%Y-%m-%d %H:%M:%S"),
        "trades_today": int(trades_today),
        "consec_wins": int(consec_wins),
        "consec_losses": int(consec_losses),
        "day_pnl": round(float(day_pnl), 2),
        "halted_reason": halted_reason,
        "open_position": open_position,
    }
    tmp_path = f"{ALGO_STATE_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, ALGO_STATE_FILE)

def load_algo_state(today_str: str) -> dict:
    if not os.path.exists(ALGO_STATE_FILE):
        return {}
    try:
        with open(ALGO_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or str(data.get("date", "")).strip() != today_str:
            return {}
        return data
    except Exception:
        return {}

def format_square_off_label() -> str:
    hh, mm = SQUARE_OFF_TIME
    return f"{hh:02d}:{mm:02d} Square-off"

# =====================================================================
# 2. LOGGING, BOOK WRAPPERS & TELEGRAM
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("nifty_auto_itm_algo_v2.log", mode="a", encoding="utf-8"),
    ],
)
logger = logging.getLogger("NiftyAutoITMAlgoV2")

def _fallback_is_after_eod_cutoff(now_ist: datetime | None = None) -> bool:
    dt = now_ist or datetime.now(IST)
    return (dt.hour, dt.minute) >= MARKET_CLOSE_TIME


SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})

_TG_SEEN_HASHES: dict[str, float] = {}

def _format_tg_html(msg: str) -> str:
    lines = msg.splitlines()
    if not lines:
        return ""
    formatted = [f"<b>{html.escape(lines[0])}</b>"]
    for line in lines[1:]:
        formatted.append(html.escape(line))
    return "\n".join(formatted)

def send_tg(msg: str, dedup_sec: float = 90.0):
    logger.info(msg.replace("\n", " | "))
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not msg:
        return
    digest = hashlib.sha256(msg.encode("utf-8")).hexdigest()[:16]
    now_mono = time.monotonic()
    if dedup_sec > 0 and (now_mono - _TG_SEEN_HASHES.get(digest, -1e9)) < dedup_sec:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    html_msg = _format_tg_html(msg)
    chunks = [html_msg[i : i + 3500] for i in range(0, len(html_msg), 3500)] or [""]
    sent_any = False
    for chunk in chunks:
        try:
            r = SESSION.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "HTML"}, timeout=10)
            r.raise_for_status()
            sent_any = True
        except requests.RequestException as exc:
            # error message mein URL ke saath token aata hai, use chhupao
            logger.error(f"Telegram send error: {str(exc).replace(TELEGRAM_BOT_TOKEN, '***')}")
    if sent_any:
        _TG_SEEN_HASHES[digest] = now_mono




try:
    from nifty_v2_books_and_summary import (
        init_books as _v2_init_books,
        record_order_book,
        record_trade_book,
        build_summary as _v2_build_summary,
        send_telegram as _v2_send_telegram,
    )
    try:
        from nifty_v2_books_and_summary import is_after_eod_cutoff as _v2_is_after_eod_cutoff
    except ImportError:
        _v2_is_after_eod_cutoff = _fallback_is_after_eod_cutoff

    _v2_init_books()
    _V2_EXIT_SENT = False

    def _v2_on_exit() -> None:
        global _V2_EXIT_SENT
        if _V2_EXIT_SENT:
            return
        try:
            _msg = _v2_build_summary()
            print(_msg, flush=True)
            now_ist = datetime.now(IST)
            if _v2_is_after_eod_cutoff(now_ist) and os.getenv("DISABLE_EXIT_EOD_TG", "1") != "1":
                _v2_send_telegram(_msg)
                _V2_EXIT_SENT = True
        except Exception as _ex_err:
            print(f"[V2_EXIT_SUMMARY_ERR] {_ex_err}", flush=True)

    atexit.register(_v2_on_exit)
except Exception as _v2_mod_err:
    print(f"[V2_BOOKS_MOD_WARN] {_v2_mod_err}", flush=True)

    def record_order_book(now_ist, symbol, side, action, price, qty, status, notes="", mode="PAPER", reason=""):
        exists = os.path.exists(ORDERS_BOOK_FILE) and os.path.getsize(ORDERS_BOOK_FILE) > 0
        row = {
            "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "date": now_ist.strftime("%Y-%m-%d"),
            "symbol": symbol,
            "side": side,
            "action": action,
            "price": price,
            "qty": qty,
            "mode": mode,
            "status": status,
            "reason": reason,
            "notes": str(notes).replace("\n", " ").replace(",", ";"),
        }
        pd.DataFrame([row]).to_csv(
            ORDERS_BOOK_FILE, mode="a", header=not exists, index=False, lineterminator="\n"
        )

    def record_trade_book(entry_time, exit_time, symbol, side, qty, entry_price, exit_price, pnl, exit_reason, mode_tag="PAPER", status="CLOSED", notes=""):
        exists = os.path.exists(TRADES_BOOK_FILE) and os.path.getsize(TRADES_BOOK_FILE) > 0
        ep = float(entry_price)
        xp = float(exit_price)
        pnl_pct = round(((xp - ep) / ep) * 100.0, 2) if ep > 0 else 0.0
        row = {
            "entry_time": entry_time.strftime("%Y-%m-%d %H:%M:%S"),
            "exit_time": exit_time.strftime("%Y-%m-%d %H:%M:%S"),
            "date": exit_time.strftime("%Y-%m-%d"),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "entry_price": ep,
            "exit_price": xp,
            "pnl": round(float(pnl), 2),
            "pnl_pct": pnl_pct,
            "exit_reason": str(exit_reason).replace("\n", " ").replace(",", ";"),
            "mode": mode_tag,
            "status": status,
            "notes": str(notes).replace("\n", " ").replace(",", ";"),
        }
        pd.DataFrame([row], columns=TRADES_BOOK_COLUMNS).to_csv(
            TRADES_BOOK_FILE, mode="a", header=not exists, index=False, lineterminator="\n"
        )

def log_v2_order(now_ist: datetime, symbol: str, side: str, action: str, price: float, qty: int, status: str, notes: str = ""):
    mode = "PAPER" if PAPER_TRADING else "LIVE"
    full_notes = f"[{mode}] {notes}".strip() if notes else f"[{mode}]"
    record_order_book(now_ist, symbol, side, action, price, qty, status, full_notes, mode=mode)

def log_v2_trade(entry_time: datetime, exit_time: datetime, symbol: str, side: str, qty: int, entry_price: float, exit_price: float, pnl: float, exit_reason: str):
    mode_tag = "PAPER" if PAPER_TRADING else "LIVE"
    record_trade_book(entry_time, exit_time, symbol, side, qty, entry_price, exit_price, pnl, exit_reason, mode_tag=mode_tag)


# =====================================================================
# 3. BROKER, MARKET DATA & OPTION CHAIN HELPERS
# =====================================================================

def safe_api_call(fn, *args, retries=3, delay=2.5, **kwargs):
    for attempt in range(retries):
        try:
            res = fn(*args, **kwargs)
            if isinstance(res, dict) and res.get("status") is False:
                msg = str(res.get("message", "")).lower()
                if "exceeding access rate" in msg or "rate" in msg:
                    time.sleep(delay * (attempt + 1))
                    continue
            return res
        except Exception as e:
            err = str(e).lower()
            if "exceeding access rate" in err or "couldn't parse the json" in err:
                time.sleep(delay * (attempt + 1))
            else:
                raise
    return None

def connect_smartapi() -> SmartConnect:
    if not API_KEY or API_KEY == "YOUR_API_KEY":
        raise RuntimeError("Missing API_KEY.")
    if not CLIENT_CODE or CLIENT_CODE == "YOUR_CLIENT_CODE":
        raise RuntimeError("Missing CLIENT_CODE.")
    if not MPIN or MPIN == "YOUR_MPIN":
        raise RuntimeError("Missing MPIN.")
    if not TOTP_SECRET or TOTP_SECRET == "YOUR_TOTP_SECRET" or not re.fullmatch(r"[A-Z2-7]+=*", TOTP_SECRET):
        raise RuntimeError(f"Invalid TOTP_SECRET (len={len(TOTP_SECRET)}).")

    try:
        client = SmartConnect(api_key=API_KEY, timeout=25)
    except TypeError:
        client = SmartConnect(api_key=API_KEY)

    # Network timeout par login dobara try karo (har baar naya TOTP)
    for attempt in range(1, 6):
        try:
            totp_code = pyotp.TOTP(TOTP_SECRET).now()
            session = safe_api_call(client.generateSession, CLIENT_CODE, MPIN, totp_code)
            break
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt == 5:
                raise
            wait_sec = 30 * attempt
            logger.warning(f"Login attempt {attempt}/5 failed: {exc} | retry in {wait_sec}s")
            time.sleep(wait_sec)
    if not session or not session.get("status"):
        raise RuntimeError(f"SmartAPI login failed: {session}")
    verify_smartapi_link(client, session)
    return client

def verify_smartapi_link(smart_obj, session_data=None):
    has_jwt = bool(
        (isinstance(session_data, dict) and session_data.get("data", {}).get("jwtToken"))
        or getattr(smart_obj, "access_token", None)
    )
    print(f"API_LINK_STATUS: {'SESSION_ACTIVE' if has_jwt else 'NOT_CONNECTED'}", flush=True)
    if not has_jwt:
        return False
    try:
        ltp_resp = safe_api_call(smart_obj.ltpData, "NSE", "Nifty 50", "99926000")
        ltp_val = (ltp_resp or {}).get("data", {}).get("ltp")
        if ltp_val is not None:
            print(f"API_DATA_STATUS: OK (Nifty LTP={ltp_val})", flush=True)
            return True
    except Exception as exc:
        print(f"API_DATA_STATUS: ERROR ({exc})", flush=True)
    return False

def get_available_margin(client: SmartConnect) -> float:
    try:
        rms = safe_api_call(client.rmsLimit)
        data = rms.get("data") if isinstance(rms, dict) else None
        if isinstance(data, dict):
            for key in ("availablecash", "net"):
                if key in data and data[key] is not None:
                    return float(data[key])
    except Exception:
        pass
    return -1.0

def load_nifty_options_master() -> pd.DataFrame:
    url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    resp = SESSION.get(url, timeout=30)
    resp.raise_for_status()
    df = pd.DataFrame(resp.json())
    nifty_df = df[(df["name"] == "NIFTY") & (df["instrumenttype"] == "OPTIDX")].copy()
    if "symbol" not in nifty_df.columns and "tradingsymbol" in nifty_df.columns:
        nifty_df["symbol"] = nifty_df["tradingsymbol"]
    nifty_df["strike"] = pd.to_numeric(nifty_df["strike"], errors="coerce")
    nifty_df["expiry_dt"] = pd.to_datetime(nifty_df["expiry"], format="%d%b%Y", errors="coerce")
    today_start = pd.Timestamp(datetime.now(IST).date())
    return nifty_df[nifty_df["expiry_dt"] >= today_start].sort_values("expiry_dt")


_CANDLE_CACHE: dict[tuple[str, str], tuple[datetime, pd.DataFrame]] = {}

def fetch_candles(client: SmartConnect, token: str, interval: str, days: int = 5) -> pd.DataFrame:
    now_ist = datetime.now(IST)
    cache_key = (str(token), str(interval))
    lookback_days = max(int(days), 7 if interval == "FIFTEEN_MINUTE" else 5)

    for attempt, span_days in enumerate((lookback_days, lookback_days + 5)):
        res = safe_api_call(
            client.getCandleData,
            {
                "exchange": NIFTY_EXCHANGE,
                "symboltoken": token,
                "interval": interval,
                "fromdate": (now_ist - timedelta(days=span_days)).strftime("%Y-%m-%d 09:15"),
                "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
            },
        )
        rows = res.get("data") if isinstance(res, dict) else None
        if rows:
            df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
            for col in ["open", "high", "low", "close", "volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
            clean = df.dropna(subset=["timestamp", "close"]).sort_values("timestamp").reset_index(drop=True)
            if not clean.empty:
                _CANDLE_CACHE[cache_key] = (now_ist, clean)
                return clean
        if attempt == 0:
            time.sleep(1.0)

    cached = _CANDLE_CACHE.get(cache_key)
    if cached is not None:
        cached_ts, cached_df = cached
        if (now_ist - cached_ts).total_seconds() <= 900:
            logger.warning(f"Using cached candles for {interval} (age={(now_ist - cached_ts).seconds}s)")
            return cached_df.copy()
    return pd.DataFrame()

def send_previous_day_summary(client: SmartConnect):
    df_15m = fetch_candles(client, NIFTY_SPOT_TOKEN, "FIFTEEN_MINUTE", days=7)
    if df_15m.empty:
        return
    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    prev_df = df_15m[df_15m["timestamp"].dt.strftime("%Y-%m-%d") < today_str].copy()
    if prev_df.empty:
        return
    prev_df["day_str"] = prev_df["timestamp"].dt.strftime("%Y-%m-%d")
    last_day = prev_df["day_str"].iloc[-1]
    day_candles = prev_df[prev_df["day_str"] == last_day]
    day_open = float(day_candles.iloc[0]["open"])
    day_close = float(day_candles.iloc[-1]["close"])
    chg_pts = day_close - day_open
    chg_pct = (chg_pts / day_open) * 100.0 if day_open > 0 else 0.0
    send_tg(
        f"Nifty Previous Day Summary ({last_day})\n"
        f"Open: {day_open:.2f} | High: {float(day_candles['high'].max()):.2f}\n"
        f"Low: {float(day_candles['low'].min()):.2f} | Close: {day_close:.2f} ({chg_pts:+.1f} | {chg_pct:+.2f}%)"
    )

def get_india_vix(client: SmartConnect) -> float:
    for vix_tok in (INDIA_VIX_TOKEN, "99926009"):
        try:
            q = safe_api_call(client.ltpData, NIFTY_EXCHANGE, "INDIA VIX", str(vix_tok))
            val = (q or {}).get("data", {}).get("ltp")
            if val is not None and 5.0 <= float(val) <= 60.0:
                return float(val)
        except Exception:
            pass
    return float("nan")

def _fetch_yahoo_quote(symbol: str) -> tuple[float | None, float | None]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(symbol)}"
    try:
        resp = SESSION.get(url, params={"interval": "1d", "range": "5d"}, timeout=8)
        resp.raise_for_status()
        result = ((resp.json() or {}).get("chart") or {}).get("result") or []
        if not result:
            return None, None
        meta = result[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price is None:
            return None, None
        p_val = float(price)
        if prev_close is not None and float(prev_close) > 0:
            pct = ((p_val - float(prev_close)) / float(prev_close)) * 100.0
            return p_val, pct
        return p_val, None
    except Exception:
        return None, None

def _fmt_quote_line(label: str, symbol: str, unit: str = "") -> str:
    price, pct = _fetch_yahoo_quote(symbol)
    if price is None:
        return f"• {label}: N/A"
    pct_str = f" ({pct:+.2f}%)" if pct is not None else ""
    return f"• {label}: {price:.2f}{unit}{pct_str}"

def build_global_and_metals_snapshot() -> str:
    lines = [
        _fmt_quote_line("S&P 500 (US)", "^GSPC"),
        _fmt_quote_line("Nasdaq (US)", "^IXIC"),
        _fmt_quote_line("Dow Jones (US)", "^DJI"),
        _fmt_quote_line("Nikkei 225 (Japan)", "^N225"),
        _fmt_quote_line("Hang Seng (HK)", "^HSI"),
        _fmt_quote_line("Gold Global ($/oz)", "GC=F"),
        _fmt_quote_line("Silver Global ($/oz)", "SI=F"),
        _fmt_quote_line("Gold BeES (NSE)", "GOLDBEES.NS"),
        _fmt_quote_line("Silver BeES (NSE)", "SILVERBEES.NS"),
        _fmt_quote_line("Brent Crude ($)", "BZ=F"),
        _fmt_quote_line("Dollar Index (DXY)", "DX-Y.NYB"),
        _fmt_quote_line("USD / INR", "INR=X"),
    ]
    return "\n".join(lines)

def send_scheduled_brief_if_due(client: SmartConnect | None, now_ist: datetime, sent_tags: set[str]):
    if not ENABLE_MORNING_BRIEF:
        return
    ist_dt = now_ist.astimezone(IST) if getattr(now_ist, "tzinfo", None) else IST.localize(now_ist)
    if not is_trading_day(ist_dt):
        return

    hm = (ist_dt.hour, ist_dt.minute)
    if not (MORNING_BRIEF_TIME <= hm <= MORNING_BRIEF_CATCHUP_END):
        return

    tag = f"{ist_dt.strftime('%Y-%m-%d')}:0845_BRIEF"
    if tag in sent_tags:
        return

    vix_val = get_india_vix(client) if client is not None else float("nan")
    snap_block = build_global_and_metals_snapshot()
    msg = (
        f"08:45 AM MORNING BRIEF ({ist_dt.strftime('%d-%b-%Y %H:%M IST')})\n"
        f"India VIX: {vix_val:.2f}\n"
        f"-------------------------------------\n"
        f"GLOBAL, GOLD/SILVER & CUES:\n"
        f"{snap_block}"
    )
    send_tg(msg, dedup_sec=3600.0)
    sent_tags.add(tag)

def _append_shadow_oi_log(now_ist: datetime, side: str, status: str, reason: str):
    if not OI_SHADOW_LOG_FILE:
        return
    parent = os.path.dirname(OI_SHADOW_LOG_FILE)
    if parent:
        os.makedirs(parent, exist_ok=True)
    exists = os.path.exists(OI_SHADOW_LOG_FILE) and os.path.getsize(OI_SHADOW_LOG_FILE) > 0
    with open(OI_SHADOW_LOG_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not exists:
            writer.writerow(["timestamp", "side", "status", "reason", "shadow_only", "reject_on_fallback"])
        writer.writerow([now_ist.strftime("%Y-%m-%d %H:%M:%S"), side, status, reason, int(OI_SHADOW_ONLY), int(REJECT_ON_OC_FALLBACK)])

def fetch_normalized_option_chain(client: SmartConnect) -> tuple[list[dict], datetime | None]:
    try:
        if not hasattr(client, "getOptionChain"):
            return [], None
        oc = safe_api_call(client.getOptionChain, "NIFTY", "")
        data = oc.get("data") if isinstance(oc, dict) else None
        if not isinstance(data, list) or not data:
            return [], None

        rows: list[dict] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            strike = item.get("strikePrice") or item.get("strike")
            ce_obj = item.get("ce") or item.get("CE") or {}
            pe_obj = item.get("pe") or item.get("PE") or {}
            if strike is None:
                continue
            rows.append({
                "strike": float(strike),
                "ce_oi": float(ce_obj.get("oi") or ce_obj.get("openInterest") or 0.0),
                "pe_oi": float(pe_obj.get("oi") or pe_obj.get("openInterest") or 0.0),
            })
        return (rows, datetime.now(IST)) if rows else ([], None)
    except Exception as exc:
        logger.debug(f"Normalized option chain fetch failed: {exc}")
        return [], None

def check_oi_and_pcr(client: SmartConnect, side: str, spot: float | None = None) -> tuple[bool, str]:
    side = side.upper()
    now_ist = datetime.now(IST)
    if not USE_OI_PCR_REJECTION:
        return True, "OI_FILTER_DISABLED"

    rows, snap_ts = fetch_normalized_option_chain(client)

    try:
        from pathlib import Path
        from nifty_oi_filter import OIFilterConfig, evaluate_oi_rejection

        if spot is not None and spot > 0:
            cfg = OIFilterConfig(
                max_data_age_sec=OC_MAX_AGE_SEC,
                shadow_only=OI_SHADOW_ONLY,
                fail_closed=REJECT_ON_OC_FALLBACK,
            )
            decision = evaluate_oi_rejection(
                side=side,
                spot=spot,
                rows=rows,
                snapshot_ts=snap_ts,
                now_ts=now_ist,
                cfg=cfg,
                log_csv=Path(OI_SHADOW_LOG_FILE),
            )
            if not decision.allowed and not OI_SHADOW_ONLY:
                return False, f"OI_REJECT:{'|'.join(decision.reasons)}"
            pcr_str = f"{decision.pcr:.2f}" if decision.pcr is not None else "NA"
            tag = "OI_SHADOW" if not decision.allowed else "OI_OK"
            return True, f"{tag}(PCR={pcr_str},src={decision.source})"
    except ImportError:
        pass

    if rows:
        ce_oi = sum(float(r.get("ce_oi") or 0.0) for r in rows)
        pe_oi = sum(float(r.get("pe_oi") or 0.0) for r in rows)
        if ce_oi > 0:
            pcr = pe_oi / ce_oi
            if side == "CE" and pcr < PCR_CE_MIN:
                msg = f"PCR {pcr:.2f} < {PCR_CE_MIN} blocks CE"
                _append_shadow_oi_log(now_ist, side, "BLOCK_CE", msg)
                return (True, f"SHADOW:{msg}") if OI_SHADOW_ONLY else (False, msg)
            if side == "PE" and pcr > PCR_PE_MAX:
                msg = f"PCR {pcr:.2f} > {PCR_PE_MAX} blocks PE"
                _append_shadow_oi_log(now_ist, side, "BLOCK_PE", msg)
                return (True, f"SHADOW:{msg}") if OI_SHADOW_ONLY else (False, msg)
            return True, f"PCR:{pcr:.2f} (CE_OI:{int(ce_oi)}, PE_OI:{int(pe_oi)})"

    _append_shadow_oi_log(now_ist, side, "FALLBACK", "OC_EMPTY_OR_STALE")
    if OI_SHADOW_ONLY or not REJECT_ON_OC_FALLBACK:
        return True, "OI_FALLBACK_ALLOWED"
    return False, "REJECTED_OI_PCR:Fallback_Blocked"

def select_itm_060_contract(nifty_df: pd.DataFrame, spot: float, side: str):
    if nifty_df is None or nifty_df.empty or spot is None or not math.isfinite(float(spot)) or float(spot) <= 0:
        return None

    spot_val = float(spot)
    side_norm = str(side).upper().strip()
    if side_norm not in ("CE", "PE"):
        return None

    if "expiry_dt" not in nifty_df.columns or "strike" not in nifty_df.columns:
        return None

    sym_col = "symbol" if "symbol" in nifty_df.columns else ("tradingsymbol" if "tradingsymbol" in nifty_df.columns else None)
    if sym_col is None:
        return None

    valid_exp = nifty_df.dropna(subset=["expiry_dt", "strike"]).copy()
    if valid_exp.empty:
        return None

    nearest_exp = valid_exp["expiry_dt"].min()
    exp_df = valid_exp[valid_exp["expiry_dt"] == nearest_exp].copy()
    exp_df["strike_pts"] = exp_df["strike"].apply(lambda s: float(s) / 100.0 if float(s) >= 100000 else float(s))

    suffix = "CE" if side_norm == "CE" else "PE"
    side_df = exp_df[exp_df[sym_col].astype(str).str.endswith(suffix)].copy()
    if side_df.empty:
        return None

    if side_norm == "CE":
        side_df["itm_depth_pts"] = spot_val - side_df["strike_pts"]
    else:
        side_df["itm_depth_pts"] = side_df["strike_pts"] - spot_val

    in_band = side_df[(side_df["itm_depth_pts"] >= ITM_MIN_OFFSET) & (side_df["itm_depth_pts"] <= ITM_MAX_OFFSET)].copy()
    pool = in_band if not in_band.empty else side_df[side_df["itm_depth_pts"] > 0].copy()
    if pool.empty:
        return None

    pool["pref_diff"] = (pool["itm_depth_pts"] - ITM_PREFERRED_OFFSET).abs()
    chosen = pool.sort_values(["pref_diff", "strike_pts"]).iloc[0]

    return {
        "symbol": str(chosen[sym_col]),
        "token": str(chosen.get("token", chosen.get("symboltoken", ""))),
        "chosen_strike": int(round(float(chosen["strike_pts"]))),
        "itm_depth_pts": float(chosen["itm_depth_pts"]),
        "expiry": nearest_exp.strftime("%d%b%Y").upper(),
        "lot_size": int(pd.to_numeric(chosen.get("lotsize"), errors="coerce"))
        if pd.notna(pd.to_numeric(chosen.get("lotsize"), errors="coerce")) else 0,
    }    
    
# =====================================================================
# 4. OPENING, 15M MACRO & ENTRY SIGNAL ENGINE (STRICT P2 GATES)
# =====================================================================
REQUIRE_50EMA_ALIGNMENT_15M = True
SOFT_200EMA_SIZE_CAP = True
CHOP_SPREAD_PCT_MIN = 0.08
CHOP_RSI_LOW = 42.0
CHOP_RSI_HIGH = 58.0
CHOP_ROC_FLAT_BAND = 0.10
MIN_BODY_TO_RANGE_RATIO = 0.35
MAX_OPPOSITE_WICK_RATIO = 0.45

_NO_NEW_ENTRY_HM = NO_NEW_ENTRY_TIME
_HARD_SQ_OFF_HM = HARD_SQUARE_OFF_TIME


def _is_finite_num(val) -> bool:
    try:
        return val is not None and math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in ("open", "high", "low", "close"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["close"]).reset_index(drop=True)

    out["ema_9"] = out["close"].ewm(span=EMA_FAST, adjust=False).mean()
    out["ema_21"] = out["close"].ewm(span=EMA_SLOW, adjust=False).mean()
    out["ema_50"] = out["close"].ewm(span=50, adjust=False).mean()
    out["ema_200"] = out["close"].ewm(span=200, adjust=False).mean()

    delta = out["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / RSI_PERIOD, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / RSI_PERIOD, adjust=False).mean()

    rsi_series = pd.Series(50.0, index=out.index, dtype="float64")
    normal_mask = ~((gain == 0) & (loss == 0)) & (loss > 0)
    rsi_series.loc[(loss == 0) & (gain > 0)] = 100.0
    if normal_mask.any():
        rs = gain.loc[normal_mask] / loss.loc[normal_mask]
        rsi_series.loc[normal_mask] = 100.0 - (100.0 / (1.0 + rs))
    out["rsi"] = rsi_series.fillna(50.0)

    prev_roc_base = out["close"].shift(ROC_PERIOD)
    valid_roc = prev_roc_base.notna() & (prev_roc_base != 0)
    roc_series = pd.Series(0.0, index=out.index, dtype="float64")
    if valid_roc.any():
        roc_series.loc[valid_roc] = (
            (out.loc[valid_roc, "close"] - prev_roc_base.loc[valid_roc]) / prev_roc_base.loc[valid_roc]
        ) * 100.0
    out["roc"] = roc_series.fillna(0.0)
    return out


def get_macro_context_15m(df_15m: pd.DataFrame) -> dict:
    if df_15m is None or df_15m.empty or len(df_15m) < 25:
        return {"trend": "NEUTRAL"}
    ind_15m = add_indicators(df_15m)
    if len(ind_15m) < 25:
        return {"trend": "NEUTRAL"}
    idx = -2 if (USE_CLOSED_SIGNAL_CANDLE and len(ind_15m) >= 3) else -1
    row = ind_15m.iloc[idx]
    ema9 = float(row["ema_9"])
    ema21 = float(row["ema_21"])
    ema50 = float(row["ema_50"])
    ema200 = float(row["ema_200"])
    close_15m = float(row["close"])
    rsi_15m = float(row["rsi"])
    roc_15m = float(row["roc"])
    spread_pct = (abs(ema9 - ema21) / max(close_15m, 1e-6)) * 100.0

    if ema9 > ema21:
        trend = "BULLISH"
    elif ema9 < ema21:
        trend = "BEARISH"
    else:
        trend = "NEUTRAL"

    return {
        "trend": trend,
        "close": close_15m,
        "ema9": ema9,
        "ema21": ema21,
        "ema50": ema50,
        "ema200": ema200,
        "rsi": rsi_15m,
        "roc": roc_15m,
        "spread_pct": spread_pct,
        "has_200_history": len(ind_15m) >= 200,
    }


def get_macro_trend_15m(df_15m: pd.DataFrame) -> str:
    return str(get_macro_context_15m(df_15m).get("trend", "NEUTRAL"))


def classify_opening_and_prev_close(df_15m: pd.DataFrame, now_ist: datetime):
    if df_15m is None or df_15m.empty or "timestamp" not in df_15m.columns:
        return "UNKNOWN", None, None
    ts = pd.to_datetime(df_15m["timestamp"], errors="coerce")
    work_df = df_15m.loc[ts.notna()].copy()
    work_df["_ts"] = ts.loc[ts.notna()]
    today_str = now_ist.strftime("%Y-%m-%d")
    today_df = work_df[work_df["_ts"].dt.strftime("%Y-%m-%d") == today_str]
    prev_df = work_df[work_df["_ts"].dt.strftime("%Y-%m-%d") < today_str]
    if today_df.empty or prev_df.empty:
        return "UNKNOWN", None, None
    prev_close = float(prev_df.iloc[-1]["close"])
    day_open = float(today_df.iloc[0]["open"])
    if prev_close <= 0:
        return "UNKNOWN", None, None
    gap_pct = ((day_open - prev_close) / prev_close) * 100.0
    if abs(gap_pct) <= FLAT_OPEN_PCT:
        open_type = "FLAT"
    elif gap_pct > FLAT_OPEN_PCT:
        open_type = "GAP_UP"
    else:
        open_type = "GAP_DOWN"
    return open_type, prev_close, day_open


def _classify_regime_for_entry(macro_15m: str, ema9: float, ema21: float, ema50_15m: float, is_merged: bool) -> str:
    if is_merged:
        return "CHOP_MERGED"
    if macro_15m == "BULLISH" and ema9 > ema21:
        return "TREND_STRONG" if ema21 >= ema50_15m else "PULLBACK_CONTINUATION"
    if macro_15m == "BEARISH" and ema9 < ema21:
        return "TREND_STRONG" if ema21 <= ema50_15m else "PULLBACK_CONTINUATION"
    return "PULLBACK_CONTINUATION"


def evaluate_entry_conditions(
    df_15m: pd.DataFrame,
    df_sig: pd.DataFrame,
    vix: float,
    now_ist: datetime,
    near_support_bounce: bool = False,
    near_resistance_reject: bool = False,
):
    if (df_15m is None or len(df_15m) < 25) or (df_sig is None or len(df_sig) < 25):
        return None, "Insufficient candle history"
    if (now_ist.hour, now_ist.minute) >= _NO_NEW_ENTRY_HM:
        return None, f"Past new-entry cutoff ({_NO_NEW_ENTRY_HM[0]:02d}:{_NO_NEW_ENTRY_HM[1]:02d} IST)"
    if not _is_finite_num(vix):
        return None, "VIX unavailable (non-finite)"
    vix_val = float(vix)
    if not (VIX_MIN <= vix_val <= VIX_MAX):
        return None, f"VIX {vix_val:.2f} outside [{VIX_MIN}, {VIX_MAX}]"

    macro_ctx = get_macro_context_15m(df_15m)
    macro_15m = macro_ctx.get("trend", "NEUTRAL")
    open_type, prev_close, day_open = classify_opening_and_prev_close(df_15m, now_ist)
    if open_type == "FLAT" and not ALLOW_FLAT_OPEN_WITH_CONFIRM:
        return None, f"FLAT OPEN ({day_open:.1f} vs {prev_close:.1f}) -> NO TRADE"
    if open_type == "UNKNOWN" or prev_close is None:
        return None, "Prev close / opening data unavailable"

    rsi_15m = float(macro_ctx.get("rsi", 50.0))
    roc_15m = float(macro_ctx.get("roc", 0.0))
    spread_pct_15m = float(macro_ctx.get("spread_pct", 999.0))
    if (
        spread_pct_15m < CHOP_SPREAD_PCT_MIN
        and (CHOP_RSI_LOW <= rsi_15m <= CHOP_RSI_HIGH)
        and (abs(roc_15m) <= CHOP_ROC_FLAT_BAND)
    ):
        return None, f"15m CHOP blocked (spread={spread_pct_15m:.2f}%, RSI={rsi_15m:.1f}, ROC={roc_15m:+.2f})"

    ind_sig = add_indicators(df_sig)
    min_rows = 3 if USE_CLOSED_SIGNAL_CANDLE else 2
    if len(ind_sig) < min_rows:
        return None, "Insufficient indicator rows"

    curr = ind_sig.iloc[-2] if USE_CLOSED_SIGNAL_CANDLE else ind_sig.iloc[-1]
    prev = ind_sig.iloc[-3] if USE_CLOSED_SIGNAL_CANDLE else ind_sig.iloc[-2]

    open_c = float(curr["open"])
    spot = float(curr["close"])
    high_c = float(curr["high"])
    low_c = float(curr["low"])
    ema9 = float(curr["ema_9"])
    ema21 = float(curr["ema_21"])
    ema50_5m = float(curr["ema_50"]) if _is_finite_num(curr.get("ema_50")) else None
    prev_ema9 = float(prev["ema_9"])
    prev_ema21 = float(prev["ema_21"])
    rsi_val = float(curr["rsi"])
    roc_val = float(curr["roc"])

    candle_rng = max(high_c - low_c, 1e-6)
    candle_range_pct = ((high_c - low_c) / low_c) * 100.0 if low_c > 0 else 0.0
    if candle_range_pct > MAX_CANDLE_RANGE_PCT:
        return None, f"Spike avoided ({candle_range_pct:.2f}%)"

    body_ratio = abs(spot - open_c) / candle_rng
    if body_ratio < MIN_BODY_TO_RANGE_RATIO:
        return None, f"Weak 5m candle body ({body_ratio:.2f} < {MIN_BODY_TO_RANGE_RATIO:.2f})"

    ema_spread = abs(ema9 - ema21)
    bull_cross = (prev_ema9 <= prev_ema21) and (ema9 > ema21)
    bear_cross = (prev_ema9 >= prev_ema21) and (ema9 < ema21)
    is_fresh_cross = bull_cross or bear_cross

    merged, merge_reason = is_ema_merged_or_flat(ema9, ema21, ema50_5m)
    if merged and not (ALLOW_FRESH_CROSS_ON_MERGE and is_fresh_cross):
        return None, f"EMA MERGED/FLAT ({merge_reason})"

    ema50_15m = float(macro_ctx.get("ema50", spot))
    ema200_15m = float(macro_ctx.get("ema200", spot))
    has_200 = bool(macro_ctx.get("has_200_history", False))
    regime = _classify_regime_for_entry(macro_15m, ema9, ema21, ema50_15m, merged)
    bands = get_rsi_roc_thresholds(regime)

    bull_aligned = (ema9 > ema21) and (spot > ema9)
    bear_aligned = (ema9 < ema21) and (spot < ema9)

    near_prev_close = abs((spot - prev_close) / prev_close) * 100.0 <= PULLBACK_EMA_TOL_PCT
    near_21_ema = abs((spot - ema21) / ema21) * 100.0 <= PULLBACK_EMA_TOL_PCT if ema21 > 0 else False
    loc_ok = near_prev_close or near_21_ema or is_fresh_cross
    if not loc_ok:
        return None, f"Waiting near PrevClose/21EMA (Spot:{spot:.1f})"

    loc_desc = (
        f"{open_type} FreshCrossBreakout"
        if (is_fresh_cross and not (near_prev_close or near_21_ema))
        else f"{open_type} EMA/PrevClose"
    )

    upper_wick_ratio = (high_c - max(open_c, spot)) / candle_rng
    lower_wick_ratio = (min(open_c, spot) - low_c) / candle_rng

    if macro_15m == "BULLISH" and (bull_cross or bull_aligned):
        if near_resistance_reject:
            return None, "CE blocked: near resistance rejection"
        if STRICT_RSI_ROC_GATES:
            if rsi_val < bands["ce_min_rsi"]:
                return None, f"CE RSI {rsi_val:.1f} < {bands['ce_min_rsi']:.1f} ({regime})"
            if roc_val < bands["ce_min_roc"]:
                return None, f"CE ROC {roc_val:+.2f} < {bands['ce_min_roc']:+.2f} ({regime})"
        if REQUIRE_50EMA_ALIGNMENT_15M and spot < ema50_15m:
            return None, f"CE blocked: Spot {spot:.1f} < 15m 50EMA {ema50_15m:.1f}"
        if upper_wick_ratio > MAX_OPPOSITE_WICK_RATIO:
            return None, f"CE blocked: upper wick rejection ({upper_wick_ratio:.2f})"
        cap_tag = " | 200EMA_CAP" if (SOFT_200EMA_SIZE_CAP and has_200 and spot < ema200_15m) else ""
        return "CE", (
            f"CE Signal | {loc_desc} | 15m:BULLISH ({regime}) | "
            f"RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f} | Spread:{ema_spread:.1f}{cap_tag}"
        )

    if macro_15m == "BEARISH" and (bear_cross or bear_aligned):
        if near_support_bounce:
            return None, "PE blocked: near support bounce (SUPPORT_TRAP)"
        if STRICT_RSI_ROC_GATES:
            if rsi_val > bands["pe_max_rsi"]:
                return None, f"PE RSI {rsi_val:.1f} > {bands['pe_max_rsi']:.1f} ({regime})"
            if roc_val > bands["pe_max_roc"]:
                return None, f"PE ROC {roc_val:+.2f} > {bands['pe_max_roc']:+.2f} ({regime})"
        if REQUIRE_50EMA_ALIGNMENT_15M and spot > ema50_15m:
            return None, f"PE blocked: Spot {spot:.1f} > 15m 50EMA {ema50_15m:.1f}"
        if lower_wick_ratio > MAX_OPPOSITE_WICK_RATIO:
            return None, f"PE blocked: lower wick rejection ({lower_wick_ratio:.2f})"
        cap_tag = " | 200EMA_CAP" if (SOFT_200EMA_SIZE_CAP and has_200 and spot > ema200_15m) else ""
        return "PE", (
            f"PE Signal | {loc_desc} | 15m:BEARISH ({regime}) | "
            f"RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f} | Spread:{ema_spread:.1f}{cap_tag}"
        )

    return None, f"Scan | Spot:{spot:.1f} 9EMA:{ema9:.1f} 21EMA:{ema21:.1f} | RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f}"


REQUIRE_NEXT_CANDLE_EMA_CONFIRM = True
EMA_TOUCH_TOL_PTS = float(_get_env_clean("EMA_TOUCH_TOL_PTS", default="15.0"))
MAX_EMA_PULLBACK_TRADES_PER_SIDE = MAX_DAILY_TRADES


def _sync_regime_flip_state(
    day_state: dict,
    side_key: str,
    macro_15m: str | None = None,
) -> tuple[dict, bool]:
    for s in ("CE", "PE"):
        s_entry = day_state.setdefault(s, {"trades": 0, "pending": None, "flip_21ema_pending": False})
        s_entry.setdefault("trades", 0)
        s_entry.setdefault("pending", None)
        s_entry.setdefault("flip_21ema_pending", False)

    prev_side = day_state.get("last_side")
    regime_flipped = prev_side in ("CE", "PE") and prev_side != side_key

    if macro_15m:
        m_up = str(macro_15m).upper()
        if side_key == "CE" and "BEAR" in m_up:
            regime_flipped = True
        elif side_key == "PE" and "BULL" in m_up:
            regime_flipped = True

    if regime_flipped:
        opp_side = "PE" if side_key == "CE" else "CE"
        day_state[opp_side]["pending"] = None
        day_state[opp_side]["flip_21ema_pending"] = False
        day_state[side_key]["pending"] = None
        day_state[side_key]["flip_21ema_pending"] = True

    day_state["last_side"] = side_key
    return day_state[side_key], regime_flipped


def evaluate_ema_pullback_confirmation(
    df_sig: pd.DataFrame,
    side: str,
    ema9: float,
    ema21: float,
    state: dict,
    trade_date: str,
    macro_15m: str | None = None,
    commit_trade: bool = False,
) -> tuple[bool, str, float | None]:
    if not REQUIRE_NEXT_CANDLE_EMA_CONFIRM:
        return True, "EMA_CONFIRM_OFF", None

    if df_sig is None or len(df_sig) < 3:
        return False, "Insufficient candles for EMA confirmation", None

    side_key = side.upper()
    if side_key not in ("CE", "PE"):
        return False, "Invalid side", None

    day_state = state.setdefault(
        trade_date,
        {
            "CE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
            "PE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
            "last_side": None,
        },
    )
    s_state, flip_detected = _sync_regime_flip_state(day_state, side_key, macro_15m=macro_15m)

    if s_state["trades"] >= MAX_EMA_PULLBACK_TRADES_PER_SIDE:
        return False, f"{side_key} max {MAX_EMA_PULLBACK_TRADES_PER_SIDE} EMA pullback trades reached", None

    touch_idx = -3 if USE_CLOSED_SIGNAL_CANDLE else -2
    conf_idx = -2 if USE_CLOSED_SIGNAL_CANDLE else -1

    touch_c = df_sig.iloc[touch_idx]
    conf_c = df_sig.iloc[conf_idx]

    t_high = float(touch_c["high"])
    t_low = float(touch_c["low"])
    c_high = float(conf_c["high"])
    c_low = float(conf_c["low"])
    c_close = float(conf_c["close"])

    touch_ts = pd.to_datetime(touch_c["timestamp"])
    conf_ts = pd.to_datetime(conf_c["timestamp"])
    old = s_state.get("pending")
    if old and (conf_ts - old["touch_ts"]) > timedelta(minutes=5 * PENDING_MAX_CANDLES):
        s_state["pending"] = None

    stage = int(s_state["trades"]) + 1
    force_flip_21 = bool(s_state.get("flip_21ema_pending", False))
    use_21_ema = force_flip_21 or (stage > 1)
    target_ema = ema21 if use_21_ema else ema9
    ema_label = "21EMA" if use_21_ema else "9EMA"
    mode_label = "FLIP_21EMA" if force_flip_21 else ("SUBSEQUENT_21EMA" if use_21_ema else "FIRST_9EMA")

    tol = EMA_TOUCH_TOL_PTS * (1.25 if force_flip_21 else 1.0)
    near_ema = (t_low <= target_ema + tol) and (t_high >= target_ema - tol)

    if side_key == "PE":
        pending = s_state.get("pending")
        if pending and pending.get("ema") != ema_label:
            pending = None
            s_state["pending"] = None
        if near_ema:
            pending = {
                "stage": stage,
                "ema": ema_label,
                "mode": mode_label,
                "touch_ts": touch_ts,
                "level_low": t_low,
                "sl_high": t_high,
            }
            s_state["pending"] = pending
        if pending and (c_low < pending["level_low"] or c_close < pending["level_low"]):
            sl_lvl = pending["sl_high"]
            if commit_trade:
                s_state["trades"] = int(s_state["trades"]) + 1
                s_state["pending"] = None
                s_state["flip_21ema_pending"] = False
            flip_tag = " [FLIP_SYNCED]" if flip_detected else ""
            return True, f"PE #{pending['stage']} {pending['ema']} ({mode_label}) confirmed (SL high={sl_lvl:.2f}){flip_tag}", sl_lvl
        return False, f"Waiting PE #{stage} {ema_label} ({mode_label}) next-candle break", None

    if side_key == "CE":
        pending = s_state.get("pending")
        if pending and pending.get("ema") != ema_label:
            pending = None
            s_state["pending"] = None
        if near_ema:
            pending = {
                "stage": stage,
                "ema": ema_label,
                "mode": mode_label,
                "touch_ts": touch_ts,
                "level_high": t_high,
                "sl_low": t_low,
            }
            s_state["pending"] = pending
        if pending and (c_high > pending["level_high"] or c_close > pending["level_high"]):
            sl_lvl = pending["sl_low"]
            if commit_trade:
                s_state["trades"] = int(s_state["trades"]) + 1
                s_state["pending"] = None
                s_state["flip_21ema_pending"] = False
            flip_tag = " [FLIP_SYNCED]" if flip_detected else ""
            return True, f"CE #{pending['stage']} {pending['ema']} ({mode_label}) confirmed (SL low={sl_lvl:.2f}){flip_tag}", sl_lvl
        return False, f"Waiting CE #{stage} {ema_label} ({mode_label}) next-candle break", None

    return False, "Invalid side", None


# =====================================================================
# 5. POSITION, EXIT ENGINE & ORDER SUBMISSION
# =====================================================================
class ActiveOptionTrade:
    def __init__(
        self,
        symbol: str,
        token: str,
        side: str,
        entry_price: float,
        qty: int,
        mode_tag: str,
        entry_time: datetime | None = None,
        structure_sl_spot: float | None = None,
        structure_target_spot: float | None = None,
        pullback_candle_ts: str = "",
    ):
        self.symbol = symbol
        self.token = token
        self.side = side
        self.entry_price = float(entry_price)
        self.qty = max(1, int(qty))
        self.mode_tag = mode_tag
        self.entry_time = entry_time or datetime.now(IST)

        self.structure_sl_spot = float(structure_sl_spot) if structure_sl_spot is not None else None
        self.structure_target_spot = float(structure_target_spot) if structure_target_spot is not None else None
        self.pullback_candle_ts = pullback_candle_ts

        loss_pts = MAX_LOSS_INR / self.qty
        lock_pts = PROFIT_LOCK_INR / self.qty
        lock_buf = globals().get("PROFIT_LOCK_BUFFER_INR", 0.0)
        locked_sl_pts = (PROFIT_LOCK_INR + lock_buf) / self.qty
        target_pts = MAX_TARGET_INR / self.qty

        self.initial_sl_price = round(max(0.05, self.entry_price - loss_pts), 2)
        self.sl_price = self.initial_sl_price
        self.lock_trigger_price = round(self.entry_price + lock_pts, 2)
        self.locked_sl_price = round(max(0.05, self.entry_price + locked_sl_pts), 2)
        self.target_price = round(self.entry_price + target_pts, 2)

        self.profit_locked = False
        self.breakeven_moved = False
        self.lock_alert_pending = False
        self.peak_price = float(self.entry_price)
        self.peak_pnl = 0.0
        self.peak_pct = 0.0
        self.last_ltp: float | None = None

    def to_state_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "token": self.token,
            "side": self.side,
            "entry_price": self.entry_price,
            "qty": self.qty,
            "mode_tag": self.mode_tag,
            "entry_time": self.entry_time.isoformat(),
            "structure_sl_spot": self.structure_sl_spot,
            "structure_target_spot": self.structure_target_spot,
            "pullback_candle_ts": self.pullback_candle_ts,
        }

    def unrealized_pnl(self, ltp: float) -> float:
        return round((float(ltp) - self.entry_price) * self.qty, 2)

    def update_and_check_lock(self, ltp: float) -> bool:
        ltp = float(ltp)
        if ltp > self.peak_price:
            self.peak_price = ltp
        cur_pnl = self.unrealized_pnl(ltp)
        if cur_pnl > self.peak_pnl:
            self.peak_pnl = cur_pnl
        if self.entry_price > 0:
            cur_pct = ((ltp - self.entry_price) / self.entry_price) * 100.0
            if cur_pct > self.peak_pct:
                self.peak_pct = round(cur_pct, 2)
        if not globals().get("USE_FIXED_INR_TARGETS", False):
            return False
        min_lock_peak = globals().get("PROFIT_LOCK_MIN_PEAK_INR", PROFIT_LOCK_INR)
        if not self.profit_locked and ltp >= self.lock_trigger_price and self.peak_pnl >= min_lock_peak:
            self.profit_locked = True
            self.breakeven_moved = True
            self.sl_price = self.locked_sl_price
            self.lock_alert_pending = True
            return True
        return False

    def evaluate_exit(
        self,
        ltp: float,
        now_ist: datetime,
        macro_trend: str = "",
        spot_ltp: float | None = None,
    ) -> tuple[bool, str]:
        ltp = float(ltp)
        self.update_and_check_lock(ltp)

        hard_sq_hm = globals().get("HARD_SQUARE_OFF_TIME", (15, 15))
        if (now_ist.hour, now_ist.minute) >= hard_sq_hm:
            return True, f"EOD Hard Square-Off ({hard_sq_hm[0]:02d}:{hard_sq_hm[1]:02d} IST)"

        if spot_ltp is not None and math.isfinite(float(spot_ltp)):
            hit_struct, struct_reason = check_structure_sl_exit(
                {
                    "side": self.side,
                    "structure_sl_spot": self.structure_sl_spot,
                    "structure_target_spot": self.structure_target_spot,
                },
                float(spot_ltp),
            )
            if hit_struct:
                return True, struct_reason

        if globals().get("USE_FIXED_INR_TARGETS", False):
            if ltp >= self.target_price:
                return True, f"Target Hit ({ltp:.2f} >= {self.target_price:.2f})"
            if self.profit_locked and ltp <= self.sl_price:
                return True, f"Profit Lock Hit ({ltp:.2f} <= {self.sl_price:.2f})"
            if (not self.profit_locked) and (ltp <= self.sl_price):
                return True, f"SL Hit ({ltp:.2f} <= {self.sl_price:.2f})"
        elif globals().get("USE_FIXED_PCT_SL_EXIT", False) and (not self.profit_locked) and (ltp <= self.sl_price):
            return True, f"SL Hit ({ltp:.2f} <= {self.sl_price:.2f})"

        if globals().get("EXIT_ON_MACRO_FLIP", True) and macro_trend:
            if self.side == "CE" and macro_trend == "BEARISH":
                return True, "15m Macro Flipped BEARISH"
            if self.side == "PE" and macro_trend == "BULLISH":
                return True, "15m Macro Flipped BULLISH"

        held_mins = (now_ist - self.entry_time).total_seconds() / 60.0
        if held_mins >= MAX_HOLD_MINUTES:
            return True, f"Max Hold Time Reached ({int(held_mins)}m)"
        return False, ""


def get_ltp(client: SmartConnect, exchange: str, symbol: str, token: str, fallback: float | None) -> float | None:
    try:
        q = safe_api_call(client.ltpData, exchange, symbol, token)
        ltp = (q or {}).get("data", {}).get("ltp")
        if ltp is not None and float(ltp) > 0:
            return float(ltp)
    except Exception:
        pass
    return float(fallback) if fallback is not None else None


def submit_order_with_book_tracking(client, now_ist, symbol, token, side, entry_prem, qty, reason, oi_info):
    req_margin = entry_prem * qty
    avail_margin = get_available_margin(client)
    has_sufficient_funds = True if avail_margin < 0 else (avail_margin >= req_margin)
    margin_note = "" if has_sufficient_funds else f"LOW_MARGIN_WARN(avail={avail_margin:.2f},req={req_margin:.2f})"

    if not PAPER_TRADING:
        order_payload = {
            "variety": "NORMAL",
            "tradingsymbol": symbol,
            "symboltoken": token,
            "transactiontype": "BUY",
            "exchange": OPTION_EXCHANGE,
            "ordertype": "MARKET",
            "producttype": "INTRADAY",
            "duration": "DAY",
            "price": "0",
            "squareoff": "0",
            "stoploss": "0",
            "quantity": str(qty),
        }
        try:
            resp = safe_api_call(client.placeOrder, order_payload)
            resp_str = str(resp).lower()
            order_id = None
            if isinstance(resp, dict):
                order_id = (resp.get("data") or {}).get("orderid") or resp.get("orderid")
            elif isinstance(resp, str) and resp.strip():
                order_id = resp.strip()

            is_margin_reject = any(k in resp_str for k in ("insufficient", "margin", "fund"))
            is_rejected = (
                (isinstance(resp, dict) and resp.get("status") is False)
                or (not order_id)
                or ("reject" in resp_str)
            )
            if is_rejected:
                status_fail = "REJECTED_INSUFFICIENT_FUNDS" if is_margin_reject else "FAILED_LIVE"
                log_v2_order(now_ist, symbol, side, "BUY", entry_prem, qty, status_fail, f"{reason} | {margin_note} | {resp}")
                return False, status_fail
            log_v2_order(now_ist, symbol, side, "BUY", entry_prem, qty, "EXECUTED_LIVE", f"{reason} | {oi_info} | {margin_note}".strip(" |"))
            return True, "EXECUTED_LIVE"
        except Exception as exc:
            err_l = str(exc).lower()
            status_fail = "REJECTED_INSUFFICIENT_FUNDS" if any(k in err_l for k in ("insufficient", "margin", "fund")) else "ORDER_ERROR"
            log_v2_order(now_ist, symbol, side, "BUY", entry_prem, qty, status_fail, f"{exc} | {margin_note}")
            return False, status_fail

    if not has_sufficient_funds and not globals().get("LOG_TRADE_EVEN_WITHOUT_FUNDS", True):
        log_v2_order(now_ist, symbol, side, "BUY", entry_prem, qty, "REJECTED_INSUFFICIENT_FUNDS", f"{reason} | {margin_note}")
        return False, "REJECTED_INSUFFICIENT_FUNDS"

    status_tag = "PAPER_EXECUTED" if has_sufficient_funds else "PAPER_EXECUTED_NO_FUNDS"
    log_v2_order(now_ist, symbol, side, "BUY", entry_prem, qty, status_tag, f"{reason} | {oi_info} | {margin_note}".strip(" |"))
    return True, status_tag


# =====================================================================
# 6. MAIN ALGO LOOP
# =====================================================================
TRANSIENT_NET_ERRORS = (
    ConnectionResetError,
    ConnectionAbortedError,
    BrokenPipeError,
    TimeoutError,
    OSError,
)


def _is_transient_api_error(exc: Exception) -> bool:
    if isinstance(exc, TRANSIENT_NET_ERRORS):
        win_err = getattr(exc, "winerror", None)
        if win_err in (10054, 10053, 10060, 10061, None):
            return True
    err_text = str(exc).lower()
    return any(
        k in err_text
        for k in (
            "10054",
            "10053",
            "connection aborted",
            "connection reset",
            "forcibly closed",
            "read timed out",
            "connecttimeouterror",
            "timed out",
            "max retries exceeded",
            "remote end closed connection",
        )
    )


def _safe_send_tg(msg: str) -> None:
    try:
        send_tg(msg)
    except Exception as tg_exc:
        logger.warning(f"Telegram send skipped after error: {tg_exc}")


def _try_reconnect_smartapi(current_client: SmartConnect | None) -> SmartConnect | None:
    relogin_fn = globals().get("relogin_smartapi")
    if callable(relogin_fn):
        try:
            refreshed = relogin_fn()
            if refreshed is not None:
                logger.info("SmartAPI session refreshed via relogin_smartapi().")
                return refreshed
        except Exception as re_exc:
            logger.warning(f"relogin_smartapi() failed: {re_exc}")

    try:
        refreshed = connect_smartapi()
        if refreshed is not None:
            logger.info("SmartAPI session reconnected via connect_smartapi().")
            return refreshed
    except Exception as conn_exc:
        logger.warning(f"connect_smartapi() reconnect failed: {conn_exc}")

    return current_client


def _read_orders_safe_for_eod(file_path: str) -> pd.DataFrame:
    reader_fn = globals().get("_safe_read_orders_csv")
    if callable(reader_fn):
        return reader_fn(file_path)

    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return pd.DataFrame(columns=["timestamp", "status", "pnl"])

    rows: list[dict] = []
    bad_rows: list[str] = []
    with open(file_path, mode="r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f)
        for idx, parts in enumerate(reader, start=1):
            if not parts or all(str(x).strip() == "" for x in parts):
                continue
            if idx == 1 and str(parts[0]).strip().lower() in ("timestamp", "entry_time"):
                continue
            if len(parts) >= 11:
                rows.append({
                    "timestamp": str(parts[0]).strip(),
                    "status": str(parts[8]).strip().upper(),
                    "pnl": None,
                })
            elif len(parts) >= 7:
                rows.append({
                    "timestamp": str(parts[0]).strip(),
                    "status": str(parts[6]).strip().upper(),
                    "pnl": None,
                })
            else:
                bad_rows.append(f"eod_line_{idx}: {','.join(parts)}")

    if bad_rows:
        try:
            with open(f"{file_path}.quarantine.log", mode="a", encoding="utf-8") as qf:
                qf.write("\n".join(bad_rows) + "\n")
        except Exception:
            pass

    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=["timestamp", "status", "pnl"])


def _eod_state_path() -> str:
    base = globals().get("ALGO_STATE_FILE", "algo_state_v2.json")
    return f"{base}.eod_state.json"


def _load_persisted_eod_state() -> dict[str, str]:
    path = _eod_state_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_persisted_eod_state(state: dict[str, str]) -> None:
    path = _eod_state_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.warning(f"EOD state save skipped: {exc}")


def _send_4pm_eod_summary(
    now: datetime,
    eod_summary_state: dict[str, str],
    rejected_count: int,
    trades_today: int,
    day_pnl: float,
    force_send: bool = False,
):
    now_ist = now.astimezone(IST) if getattr(now, "tzinfo", None) else now.replace(tzinfo=IST)

    if not force_send:
        if not is_trading_day(now_ist):
            return
        cutoff_hm = globals().get("MARKET_CLOSE_TIME", (15, 25))
        if (now_ist.hour, now_ist.minute) < cutoff_hm:
            return

    persisted = _load_persisted_eod_state()
    for k, v in persisted.items():
        eod_summary_state.setdefault(k, v)

    session_date = now_ist.strftime("%Y-%m-%d")
    today_str = session_date
    send_key = f"eod:{session_date}"

    if not force_send and eod_summary_state.get("last_sent_key") == send_key:
        return

    msg = ""
    try:
        from nifty_v2_books_and_summary import build_summary
        msg = (
            build_summary(
                target_date=session_date,
                orders_file=ORDERS_BOOK_FILE,
                trades_file=TRADES_BOOK_FILE,
                fallback_to_last_active=False,
            )
            or ""
        )
    except Exception as exc:
        logger.exception(f"EOD build_summary error: {exc}")
        msg = (
            f"EOD Summary ({session_date}) | Fallback\n"
            f"Trades: {trades_today} | Rejected: {rejected_count} | PnL: Rs {day_pnl:+.2f}"
        )

    if not msg.strip():
        total_rows = open_rows = closed_rows = csv_rejected_rows = 0
        try:
            if os.path.exists(ORDERS_BOOK_FILE):
                df = _read_orders_safe_for_eod(ORDERS_BOOK_FILE)
                if not df.empty:
                    total_rows = len(df)
                    if "status" in df.columns:
                        s_series = df["status"].astype(str)
                        csv_rejected_rows = int(s_series.str.contains("REJECT", case=False, na=False).sum())
                        open_rows = int(s_series.str.contains("OPEN", case=False, na=False).sum())
                        closed_rows = int(
                            s_series.str.contains(
                                "CLOSED|COMPLETE|EXIT|RECORDED|TARGET|SL|SQ_OFF",
                                case=False,
                                na=False,
                            ).sum()
                        )
        except Exception as exc:
            logger.warning(f"4PM summary CSV read warning: {exc}")

        final_rejected = max(rejected_count, csv_rejected_rows)
        safe_pnl = float(day_pnl) if math.isfinite(float(day_pnl)) else 0.0
        msg = (
            f"4:00 PM EOD Summary ({today_str})\n"
            f"Paper/Active Trades Taken: {trades_today} | Open Rows: {open_rows}\n"
            f"Completed/Closed Rows: {closed_rows} | Total Order Rows: {total_rows}\n"
            f"Rejected Orders: {final_rejected}\n"
            f"Session Day PnL: Rs {safe_pnl:+.2f}"
        )

    _safe_send_tg(msg)
    eod_summary_state["last_sent_key"] = send_key
    eod_summary_state["4pm_sent"] = session_date
    _save_persisted_eod_state(eod_summary_state)


def _serialize_open_trade(trade: ActiveOptionTrade | None) -> dict | None:
    if trade is None:
        return None
    if hasattr(trade, "to_state_dict"):
        data = trade.to_state_dict()
        data["sl_price"] = float(trade.sl_price)
        data["target_price"] = float(trade.target_price)
        data["profit_locked"] = bool(trade.profit_locked)
        return data
    return {
        "symbol": trade.symbol,
        "token": str(trade.token),
        "side": trade.side,
        "entry_price": float(trade.entry_price),
        "qty": int(trade.qty),
        "mode_tag": trade.mode_tag,
        "entry_time": trade.entry_time.isoformat(),
        "sl_price": float(trade.sl_price),
        "target_price": float(trade.target_price),
        "profit_locked": bool(trade.profit_locked),
        "structure_sl_spot": getattr(trade, "structure_sl_spot", None),
        "structure_target_spot": getattr(trade, "structure_target_spot", None),
        "pullback_candle_ts": getattr(trade, "pullback_candle_ts", ""),
    }


def _restore_open_trade(saved_pos: dict | None) -> ActiveOptionTrade | None:
    if not isinstance(saved_pos, dict) or not saved_pos.get("symbol"):
        return None
    try:
        entry_raw = saved_pos.get("entry_time")
        entry_dt = datetime.fromisoformat(entry_raw) if entry_raw else datetime.now(IST)
        if getattr(entry_dt, "tzinfo", None) is None:
            entry_dt = IST.localize(entry_dt)
        restored = ActiveOptionTrade(
            symbol=str(saved_pos["symbol"]),
            token=str(saved_pos.get("token", "")),
            side=str(saved_pos.get("side", "CE")),
            entry_price=float(saved_pos.get("entry_price", 0.0)),
            qty=int(saved_pos.get("qty", LOT_QTY)),
            mode_tag=str(saved_pos.get("mode_tag", "PAPER")),
            entry_time=entry_dt,
            structure_sl_spot=saved_pos.get("structure_sl_spot"),
            structure_target_spot=saved_pos.get("structure_target_spot"),
            pullback_candle_ts=str(saved_pos.get("pullback_candle_ts", "")),
        )
        restored.profit_locked = bool(saved_pos.get("profit_locked", False))
        if saved_pos.get("sl_price") is not None:
            restored.sl_price = float(saved_pos["sl_price"])
        if saved_pos.get("target_price") is not None:
            restored.target_price = float(saved_pos["target_price"])
        return restored
    except Exception as exc:
        logger.warning(f"Could not restore open_position from state: {exc}")
        return None


def run_algo():
    base_qty = LOT_QTY * LOTS_PER_TRADE
    start_now = datetime.now(IST)
    today_init_str = start_now.strftime("%Y-%m-%d")
    sent_brief_tags: set[str] = set()
    eod_summary_state: dict[str, str] = _load_persisted_eod_state()
    no_contract_last_alert: dict[str, float] = {}
    no_contract_cooldown_sec = 600.0

    no_new_entry_hm = NO_NEW_ENTRY_TIME
    hard_sq_off_hm = HARD_SQUARE_OFF_TIME
    sq_off_label = format_square_off_label()
    oi_shadow_flag = bool(OI_SHADOW_ONLY)

    sl_mode_label = "Structure SL (Pullback High/Low)" if USE_STRUCTURE_SL else f"Rs -{MAX_LOSS_INR:.0f}"
    risk_line = (
        f"SL: {sl_mode_label} | RR_Target: {USE_STRUCTURE_RR_TARGET} ({STRUCTURE_RR_TARGET}x) | "
        f"Timeout: {MAX_HOLD_MINUTES}m"
    )

    run_time_ist = start_now.strftime("%H:%M IST (%Y-%m-%d)")
    startup_body = (
        f"Nifty Auto ITM Algo V2 Started\n"
        f"Mode: {'PAPER' if PAPER_TRADING else 'LIVE'} | Qty: {base_qty} | OI_Shadow: {oi_shadow_flag}\n"
        f"Start: {ENTRY_START_TIME[0]:02d}:{ENTRY_START_TIME[1]:02d} IST | "
        f"NoEntry: {no_new_entry_hm[0]:02d}:{no_new_entry_hm[1]:02d} IST | "
        f"SqOff: {SQUARE_OFF_TIME[0]:02d}:{SQUARE_OFF_TIME[1]:02d} IST | "
        f"Timeout: {MAX_HOLD_MINUTES}m\n"
        f"Run Time: {run_time_ist}"
    )

    logger.info(f"{startup_body.replace(chr(10), ' | ')} | {risk_line}")
    _safe_send_tg(startup_body)

    client: SmartConnect | None = None
    nifty_df = pd.DataFrame()
    try:
        client = connect_smartapi()
        if is_trading_day(start_now) and (8, 30) <= (start_now.hour, start_now.minute) <= (15, 30):
            send_previous_day_summary(client)
        nifty_df = load_nifty_options_master()
    except Exception as exc:
        err_msg = f"SmartAPI / Master init error: {exc}"
        logger.exception(err_msg)
        _safe_send_tg(err_msg)

    send_scheduled_brief_if_due(client, start_now, sent_brief_tags)

    if client is None:
        logger.error("Exiting with code 1 because SmartAPI client could not be initialized.")
        globals()["_V2_EXIT_SENT"] = True
        raise SystemExit(1)

    saved_state = load_algo_state(today_init_str)
    trade: ActiveOptionTrade | None = _restore_open_trade(saved_state.get("open_position"))
    last_trade_dt: datetime | None = None
    last_sl_symbol: str | None = None
    last_sl_time: datetime | None = None
    ema_pullback_state: dict = {
        today_init_str: {
            "CE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
            "PE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
            "last_side": None,
        }
    }
    last_candle_sl_ref: float | None = None
    last_pullback_ts: str = ""
    cb_cooldown_until: datetime | None = None
    trades_today = int(saved_state.get("trades_today", 0) or 0)
    rejected_count = 0
    consec_losses = int(saved_state.get("consec_losses", 0) or 0)
    consec_wins = int(saved_state.get("consec_wins", 0) or 0)
    raw_pnl = saved_state.get("day_pnl", 0.0)
    day_pnl = float(raw_pnl) if (raw_pnl is not None and math.isfinite(float(raw_pnl))) else 0.0
    halted_reason: str | None = saved_state.get("halted_reason")
    last_hb = datetime.now(IST) - timedelta(minutes=HEARTBEAT_MINUTES)
    last_status = "Initializing..."

    last_error_alert_ts = 0.0
    error_alert_cooldown_sec = 300.0
    consecutive_errors = 0
    base_backoff_sec = 3.0
    max_backoff_sec = 60.0
    max_retries_before_alert = 5
    count_be_as_loss = bool(globals().get("COUNT_BE_AS_LOSS", False))
    log_without_funds = bool(globals().get("LOG_TRADE_EVEN_WITHOUT_FUNDS", True))

    while True:
        now = datetime.now(IST)
        day_key = now.strftime("%Y-%m-%d")
        day_pb_state = ema_pullback_state.setdefault(
            day_key,
            {
                "CE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
                "PE": {"trades": 0, "pending": None, "flip_21ema_pending": False},
                "last_side": None,
            },
        )
        for _side_key in ("CE", "PE"):
            _s_entry = day_pb_state.setdefault(
                _side_key,
                {"trades": 0, "pending": None, "flip_21ema_pending": False},
            )
            _s_entry.setdefault("trades", 0)
            _s_entry.setdefault("pending", None)
            _s_entry.setdefault("flip_21ema_pending", False)
        day_pb_state.setdefault("last_side", None)

        send_scheduled_brief_if_due(client, now, sent_brief_tags)
        _send_4pm_eod_summary(now, eod_summary_state, rejected_count, trades_today, day_pnl, force_send=False)

        m_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
        m_close = now.replace(hour=MARKET_CLOSE_TIME[0], minute=MARKET_CLOSE_TIME[1], second=0, microsecond=0)
        entry_after = now.replace(hour=ENTRY_START_TIME[0], minute=ENTRY_START_TIME[1], second=0, microsecond=0)
        no_entry_dt = now.replace(hour=no_new_entry_hm[0], minute=no_new_entry_hm[1], second=0, microsecond=0)
        sq_off_dt = now.replace(hour=SQUARE_OFF_TIME[0], minute=SQUARE_OFF_TIME[1], second=0, microsecond=0)
        hard_sq_dt = now.replace(hour=hard_sq_off_hm[0], minute=hard_sq_off_hm[1], second=0, microsecond=0)

        is_closed = (not is_trading_day(now)) or not (m_open <= now <= m_close)
        if is_closed:
            _send_4pm_eod_summary(now, eod_summary_state, rejected_count, trades_today, day_pnl, force_send=False)
            save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, _serialize_open_trade(trade))
            if EXIT_AFTER_MARKET_CLOSE and trade is None:
                exit_msg = (
                    f"Nifty Auto ITM Algo V2 Exited Cleanly ({now.strftime('%Y-%m-%d %H:%M:%S')}) | "
                    f"Trades: {trades_today}/{MAX_DAILY_TRADES} | Day PnL: Rs {day_pnl:.2f}"
                )
                logger.info(exit_msg)
                break
            logger.info(f"Market closed ({now.strftime('%Y-%m-%d %H:%M:%S')}).")
            time.sleep(60)
            continue

        try:
            df_15m = fetch_candles(client, NIFTY_SPOT_TOKEN, "FIFTEEN_MINUTE", days=7)
            df_sig = fetch_candles(client, NIFTY_SPOT_TOKEN, SIGNAL_TIMEFRAME, days=5)
            vix = get_india_vix(client)
            macro_15m = get_macro_trend_15m(df_15m)

            spot_fallback = float(df_sig.iloc[-1]["close"]) if (df_sig is not None and not df_sig.empty) else 0.0
            spot_ltp = get_ltp(client, NIFTY_EXCHANGE, "Nifty 50", NIFTY_SPOT_TOKEN, spot_fallback)

            if trade is not None:
                live_ltp = get_ltp(client, OPTION_EXCHANGE, trade.symbol, trade.token, None)
                if live_ltp is not None:
                    trade.last_ltp = live_ltp
                # Exit conditions spot/time par bhi chalti hain, isliye check hamesha hota hai
                ltp = trade.last_ltp if trade.last_ltp is not None else trade.entry_price
                should_exit, eval_reason = trade.evaluate_exit(
                    ltp, now, macro_trend=macro_15m, spot_ltp=spot_ltp
                )

                if trade.lock_alert_pending:
                    trade.lock_alert_pending = False
                    lock_inr_label = f"Rs +{PROFIT_LOCK_INR:.0f}"
                    _safe_send_tg(
                        f"PROFIT LOCK SET ({lock_inr_label}) | {trade.symbol} SL locked at {trade.sl_price:.2f} "
                        f"(Target: {trade.target_price:.2f} | LTP: {ltp:.2f})"
                    )

                exit_reason = None
                outcome = "FLAT"

                if should_exit and eval_reason:
                    exit_reason = eval_reason
                    if "Profit Lock Hit" in eval_reason:
                        outcome = "WIN" if not count_be_as_loss else ("LOSS" if ltp < trade.entry_price else "WIN")
                    elif "Target Hit" in eval_reason or "STRUCTURE_TARGET_" in eval_reason:
                        outcome = "WIN"
                    elif "SL Hit" in eval_reason or "STRUCTURE_SL_" in eval_reason:
                        outcome = "LOSS" if ltp <= trade.entry_price else "WIN"
                    else:
                        outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")
                elif now >= hard_sq_dt:
                    exit_reason = f"Hard EOD Square-off ({hard_sq_off_hm[0]:02d}:{hard_sq_off_hm[1]:02d})"
                    outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")
                elif now >= sq_off_dt:
                    exit_reason = sq_off_label
                    outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")

                if exit_reason and live_ltp is None:
                    # Square-off ke baad aakhri asli LTP chalega; usse pehle agle scan mein retry
                    if now >= sq_off_dt and trade.last_ltp is not None:
                        exit_reason = f"{exit_reason} [STALE_LTP]"
                    else:
                        logger.warning(f"Exit pending ({exit_reason}): no LTP for {trade.symbol}")
                        _safe_send_tg(f"Exit pending, LTP nahi mila: {trade.symbol}\n{exit_reason}")
                        exit_reason = None

                if exit_reason:
                    gross_pnl = trade.unrealized_pnl(ltp)
                    costs = estimate_trade_costs(trade.entry_price, ltp, trade.qty)
                    pnl = round(gross_pnl - costs, 2)
                    outcome = "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "FLAT")
                    pnl_safe = float(pnl) if (pnl is not None and math.isfinite(float(pnl))) else 0.0
                    day_pnl = round(day_pnl + pnl_safe, 2)

                    if "SL Hit" in exit_reason or "STRUCTURE_SL_" in exit_reason:
                        last_sl_symbol = trade.symbol
                        last_sl_time = now

                    if outcome == "LOSS":
                        consec_losses += 1
                        consec_wins = 0
                    elif outcome == "WIN":
                        consec_wins += 1
                        consec_losses = 0

                    if consec_losses >= MAX_CONSECUTIVE_LOSSES:
                        if FULL_DAY_HALT_ON_CB:
                            halted_reason = f"Circuit Breaker: {consec_losses} consecutive SL hits"
                        else:
                            cb_cooldown_until = now + timedelta(minutes=CB_COOLDOWN_MINUTES)
                            consec_losses = 0
                            _safe_send_tg(f"CB Cooldown started for {CB_COOLDOWN_MINUTES}m after consecutive SL hits.")
                    elif consec_wins >= MAX_CONSECUTIVE_WINS:
                        halted_reason = f"Circuit Breaker: {consec_wins} consecutive wins"
                    elif trades_today >= MAX_DAILY_TRADES:
                        halted_reason = f"Max {MAX_DAILY_TRADES} daily trades reached"

                    try:
                        log_v2_order(
                            now, trade.symbol, trade.side, "SELL_EXIT", ltp, trade.qty,
                            status=f"RECORDED_{trade.mode_tag}", notes=f"{exit_reason} | Gross:{gross_pnl:.2f} | Costs:{costs:.2f} | Net:{pnl:.2f}"
                        )
                    except Exception as book_exc:
                        logger.error(f"Exit order book log error: {book_exc}")

                    try:
                        log_v2_trade(
                            trade.entry_time, now, trade.symbol, trade.side, trade.qty,
                            trade.entry_price, ltp, pnl, exit_reason
                        )
                    except Exception as trd_exc:
                        logger.error(f"Exit trade book log error: {trd_exc}")

                    _safe_send_tg(
                        f"EXIT ({trade.side}) {trade.symbol} [{trade.mode_tag}]\n"
                        f"Reason: {exit_reason}\n"
                        f"Entry: {trade.entry_price:.2f} -> Exit: {ltp:.2f}\n"
                        f"Gross: Rs {gross_pnl:.2f} | Costs: Rs {costs:.2f}\n"
                        f"Net PnL: Rs {pnl:.2f} | Day PnL: Rs {day_pnl:.2f}\n"
                        f"Streak: {consec_wins}W / {consec_losses}L | Halted: {halted_reason or 'No'}"
                    )

                    trade = None
                    last_trade_dt = now
                    save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, None)

            else:
                cooldown_rem = (
                    (COOLDOWN_MINUTES * 60.0 - (now - last_trade_dt).total_seconds()) / 60.0
                    if last_trade_dt is not None
                    else 0.0
                )
                cb_rem = (
                    (cb_cooldown_until - now).total_seconds() / 60.0
                    if (cb_cooldown_until is not None and now < cb_cooldown_until)
                    else 0.0
                )

                if not halted_reason and day_pnl <= -DAILY_MAX_LOSS_INR:
                    halted_reason = f"Daily max loss hit (Rs {day_pnl:.2f})"
                    _safe_send_tg(f"Trading halted: {halted_reason}")
                    save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, None)

                data_age = candle_age_sec(df_sig, now)

                if halted_reason:
                    last_status = f"HALTED ({halted_reason})"
                elif cb_rem > 0:
                    last_status = f"CB Cooldown active ({cb_rem:.1f}m left)"
                elif now < entry_after:
                    last_status = f"Waiting till {ENTRY_START_TIME[0]:02d}:{ENTRY_START_TIME[1]:02d} AM"
                elif now >= no_entry_dt:
                    last_status = f"Past {no_new_entry_hm[0]:02d}:{no_new_entry_hm[1]:02d} new-entry cutoff"
                elif now >= sq_off_dt:
                    last_status = f"Past {sq_off_label} cutoff"
                elif cooldown_rem > 0:
                    last_status = f"Cooldown active ({cooldown_rem:.1f}m left)"
                elif trades_today >= MAX_DAILY_TRADES:
                    halted_reason = f"Max {MAX_DAILY_TRADES} daily trades reached"
                    last_status = halted_reason
                elif data_age > MAX_CANDLE_AGE_SEC:
                    last_status = f"Stale candle data ({data_age:.0f}s old), entry skipped"
                else:
                    side, reason = evaluate_entry_conditions(df_15m, df_sig, vix, now)
                    last_status = reason

                    if side in ("CE", "PE"):
                        ind_sig = add_indicators(df_sig)
                        sig_idx = -2 if (USE_CLOSED_SIGNAL_CANDLE and len(ind_sig) >= 2) else -1
                        sig_row = ind_sig.iloc[sig_idx]
                        spot = float(sig_row["close"])
                        ema9_sig = float(sig_row["ema_9"])
                        ema21_sig = float(sig_row["ema_21"])

                        ok_pb, pb_reason, candle_sl_lvl = evaluate_ema_pullback_confirmation(
                            df_sig,
                            side,
                            ema9_sig,
                            ema21_sig,
                            ema_pullback_state,
                            day_key,
                            macro_15m=macro_15m,
                            commit_trade=False,
                        )
                        if not ok_pb:
                            last_status = pb_reason
                            logger.info(last_status)
                            time.sleep(SCAN_INTERVAL_SEC)
                            continue

                        struct_info = detect_pullback_candle_structure(
                            ind_sig.iloc[:-1] if USE_CLOSED_SIGNAL_CANDLE else ind_sig,
                            side,
                            ema_col="ema_21" if "21EMA" in pb_reason else "ema_9",
                        )
                        if struct_info is not None:
                            last_candle_sl_ref = float(struct_info["structure_sl_spot"])
                            last_pullback_ts = str(struct_info.get("pullback_ts", ""))
                        else:
                            last_candle_sl_ref = float(candle_sl_lvl) if candle_sl_lvl is not None else None
                            touch_idx = -3 if USE_CLOSED_SIGNAL_CANDLE else -2
                            last_pullback_ts = str(df_sig.iloc[touch_idx].get("timestamp", "")) if len(df_sig) >= 3 else ""

                        reason = f"{reason} | {pb_reason}"

                        pcr_ok, oi_info = (
                            check_oi_and_pcr(client, side, spot=spot)
                            if USE_OI_PCR_REJECTION
                            else (True, "PCR:Disabled")
                        )
                        if not pcr_ok:
                            rejected_count += 1
                            log_v2_order(
                                now, f"NIFTY_{side}", side, "BUY", 0.0, base_qty,
                                status="REJECTED_OI_PCR", notes=f"{reason} | {oi_info}"
                            )
                            last_status = f"Rejected by OI/PCR ({oi_info})"
                            save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, None)
                        else:
                            trade_qty = LOT_QTY if ("200EMA_CAP" in reason and LOTS_PER_TRADE > 1) else base_qty
                            contract = select_itm_060_contract(nifty_df, spot, side)
                            itm_depth = float(contract.get("itm_depth_pts", -1)) if isinstance(contract, dict) else -1.0

                            if not contract or not (ITM_MIN_OFFSET <= itm_depth <= ITM_MAX_OFFSET):
                                rejected_count += 1
                                log_v2_order(
                                    now, f"NIFTY_{side}", side, "BUY", 0.0, trade_qty,
                                    status="REJECTED_NO_CONTRACT",
                                    notes=f"Spot:{spot:.1f} | ITM_Depth:{itm_depth:.1f} | {reason}"
                                )
                                spot_bucket = int(round(spot / 50.0) * 50)
                                nc_key = f"{side}:{spot_bucket}"
                                now_mono = time.monotonic()
                                if (now_mono - no_contract_last_alert.get(nc_key, -1e9)) >= no_contract_cooldown_sec:
                                    no_contract_last_alert[nc_key] = now_mono
                                    _safe_send_tg(f"Signal {side} at {spot:.1f}, par strict 100-200pt ITM contract nahi mila.")
                            else:
                                lot_size = contract.get("lot_size") or 0
                                if lot_size <= 0:
                                    logger.warning(f"Lot size missing in scrip master, using {LOT_QTY}")
                                    lot_size = LOT_QTY
                                lots = 1 if "200EMA_CAP" in reason else LOTS_PER_TRADE
                                trade_qty = lot_size * lots
                                sym = contract["symbol"]
                                tok = str(contract["token"])
                                cooldown_min = globals().get("SAME_STRIKE_COOLDOWN_MIN", COOLDOWN_MINUTES)
                                same_sl_rem = (
                                    (cooldown_min * 60.0 - (now - last_sl_time).total_seconds()) / 60.0
                                    if (last_sl_time is not None and last_sl_symbol == sym)
                                    else 0.0
                                )
                                if same_sl_rem > 0:
                                    rejected_count += 1
                                    log_v2_order(
                                        now, sym, side, "BUY", 0.0, trade_qty,
                                        status="REJECTED_COOLDOWN",
                                        notes=f"Same-strike SL cooldown ({same_sl_rem:.1f}m left) | {reason}"
                                    )
                                    last_status = f"Same-strike SL cooldown ({same_sl_rem:.1f}m left)"
                                    save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, None)
                                    logger.info(last_status)
                                    time.sleep(SCAN_INTERVAL_SEC)
                                    continue

                                entry_prem = get_ltp(client, OPTION_EXCHANGE, sym, tok, None)
                                if entry_prem is None:
                                    rejected_count += 1
                                    log_v2_order(
                                        now, sym, side, "BUY", 0.0, trade_qty,
                                        status="REJECTED_NO_LTP", notes=f"Option LTP nahi mila | {reason}"
                                    )
                                    logger.warning(f"Entry skipped: no LTP for {sym}")
                                    time.sleep(SCAN_INTERVAL_SEC)
                                    continue

                                accepted, status_tag = submit_order_with_book_tracking(
                                    client, now, sym, tok, side, entry_prem, trade_qty, reason, oi_info
                                )
                                if accepted:
                                    ema_pullback_state[day_key][side]["trades"] += 1
                                    ema_pullback_state[day_key][side]["pending"] = None
                                    ema_pullback_state[day_key][side]["flip_21ema_pending"] = False
                                    ema_pullback_state[day_key]["last_side"] = side

                                    struct_tgt = struct_info.get("target_spot") if struct_info else None
                                    # struct_info na mile tab bhi target SL ki doori se banao
                                    if struct_tgt is None and USE_STRUCTURE_RR_TARGET and last_candle_sl_ref is not None:
                                        direction = 1 if side == "CE" else -1
                                        risk_pts = (spot - last_candle_sl_ref) * direction
                                        if risk_pts > 0:
                                            struct_tgt = round(spot + direction * risk_pts * STRUCTURE_RR_TARGET, 2)
                                    trade = ActiveOptionTrade(
                                        sym,
                                        tok,
                                        side,
                                        entry_prem,
                                        trade_qty,
                                        status_tag,
                                        entry_time=now,
                                        structure_sl_spot=last_candle_sl_ref,
                                        structure_target_spot=struct_tgt,
                                        pullback_candle_ts=last_pullback_ts,
                                    )
                                    last_trade_dt = now
                                    trades_today += 1
                                    save_algo_state(now, trades_today, consec_wins, consec_losses, day_pnl, halted_reason, _serialize_open_trade(trade))
                                    candle_sl_str = f"{last_candle_sl_ref:.2f}" if last_candle_sl_ref is not None else "N/A"
                                    tgt_str = f"{struct_tgt:.2f}" if struct_tgt is not None else "Structure/Macro"
                                    level_summary = (
                                        f"Struct SL (Spot): {candle_sl_str} | Target: {tgt_str} | "
                                        f"MaxTrades: {trades_today}/{MAX_DAILY_TRADES}"
                                    )
                                    _safe_send_tg(
                                        f"ENTRY ({side}) {sym} [{status_tag}]\n"
                                        f"Strike: {contract['chosen_strike']} (ITM:{itm_depth:.0f}pt, Spot:{spot:.1f}) | Prem: {entry_prem:.2f} | Qty: {trade_qty}\n"
                                        f"{level_summary}\n"
                                        f"{reason} | {oi_info}"
                                    )
                                else:
                                    rejected_count += 1
                                    if log_without_funds:
                                        last_status = f"{side} {sym} -> {status_tag} (logged in {ORDERS_BOOK_FILE})"

            consecutive_errors = 0
            logger.info(last_status)

            if (now - last_hb).total_seconds() >= HEARTBEAT_MINUTES * 60:
                pos_str = f"{trade.symbol} @{trade.entry_price:.2f} [{trade.mode_tag}]" if trade else "FLAT"
                _safe_send_tg(
                    f"Heartbeat ({now.strftime('%H:%M')}) | {pos_str} | "
                    f"Trades: {trades_today}/{MAX_DAILY_TRADES} | PnL: Rs {day_pnl:.2f}\n"
                    f"{last_status}"
                )
                last_hb = now

        except Exception as exc:
            consecutive_errors += 1
            now_mono = time.monotonic()

            if _is_transient_api_error(exc):
                backoff_s = min(max_backoff_sec, base_backoff_sec * (2 ** (consecutive_errors - 1)))
                logger.warning(
                    f"Transient API/socket error (#{consecutive_errors}): {exc} | Backing off {backoff_s:.1f}s"
                )
                if consecutive_errors >= 2:
                    client = _try_reconnect_smartapi(client)
                time.sleep(backoff_s)
                continue

            logger.exception(f"Loop error (#{consecutive_errors}): {exc}")
            if consecutive_errors >= max_retries_before_alert and (now_mono - last_error_alert_ts) >= error_alert_cooldown_sec:
                last_error_alert_ts = now_mono
                _safe_send_tg(f"Algo Loop Error (#{consecutive_errors}): {exc}")
            time.sleep(min(max_backoff_sec, base_backoff_sec * consecutive_errors))
            continue

        time.sleep(SCAN_INTERVAL_SEC)


if __name__ == "__main__":
    run_algo()
