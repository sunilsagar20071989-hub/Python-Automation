from datetime import datetime, timedelta
import atexit
import html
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


_TOKEN = _get_env_clean("TELEGRAM_BOT_TOKEN")
_CHAT_ID = _get_env_clean("TELEGRAM_CHAT_ID")

print(f"V2_TOP_LEVEL_HIT | token_len={len(_TOKEN)} | chat_id={_CHAT_ID}", flush=True)
if _TOKEN and _CHAT_ID:
    try:
        _r = requests.post(
            f"https://api.telegram.org/bot{_TOKEN}/sendMessage",
            data={"chat_id": _CHAT_ID, "text": "V2_TOP_LEVEL_HIT: nifty_algo_v2.py started"},
            timeout=15,
        )
        print(f"V2_TG_STATUS | HTTP {_r.status_code} | {_r.text}", flush=True)
    except Exception as _exc:
        print(f"V2_TG_ERROR | {_exc}", flush=True)
else:
    print("V2_TG_SKIPPED | Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID", flush=True)

IST = pytz.timezone("Asia/Kolkata")

# =====================================================================
# 1. CONFIGURATION & STRATEGY PARAMETERS (CHART-CALIBRATED)
# =====================================================================
API_KEY = _get_env_clean("SMARTAPI_API_KEY", "ANGEL_API_KEY", default="YOUR_API_KEY")
CLIENT_CODE = _get_env_clean("SMARTAPI_CLIENT_CODE", "ANGEL_CLIENT_CODE", default="YOUR_CLIENT_CODE")
MPIN = _get_env_clean("SMARTAPI_MPIN", "SMARTAPI_PIN", "ANGEL_MPIN", "MPIN", default="YOUR_MPIN")
_RAW_TOTP = _get_env_clean("SMARTAPI_TOTP_SECRET", "ANGEL_TOTP_SECRET", "TOTP_SECRET", default="YOUR_TOTP_SECRET")
TOTP_SECRET = "".join(str(_RAW_TOTP).split()).replace("-", "").upper()

TELEGRAM_BOT_TOKEN = _TOKEN
TELEGRAM_CHAT_ID = _CHAT_ID

PAPER_TRADING = True                   # True = 1-week real paper trade logging, False = Live orders
LOG_TRADE_EVEN_WITHOUT_FUNDS = True    # Fund na ho tab bhi paper order book / alert show kare
TRACK_REJECTED_IN_TRADES_BOOK = False  # True karne par rejected signals trades_book_v2.csv mein bhi likhega
USE_CLOSED_SIGNAL_CANDLE = True        # True = Closed candle (-2) par signal taaki forming candle loop na bane
USE_OI_PCR_REJECTION = True            # True = Option Chain PCR filter entry se pehle active rahe
SCAN_INTERVAL_SEC = 30
HEARTBEAT_MINUTES = 30
EXIT_AFTER_MARKET_CLOSE = True         # True = Market close ke baad open trade na ho toh clean exit
COOLDOWN_MINUTES = 12                  # Trade ke baad repeat entry rokne ka cooldown

ORDERS_BOOK_FILE = "orders_book_v2.csv"
TRADES_BOOK_FILE = "trades_book_v2.csv"

# Nifty & Option Settings (Buyer Only: CE & PE)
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
ENTRY_START_TIME = (9, 45)             # Trade after 09:45 AM
SQUARE_OFF_TIME = (15, 10)             # Auto square-off at 03:10 PM
MARKET_CLOSE_TIME = (15, 25)           # Market session close cutoff
MAX_HOLD_MINUTES = 45                  # Theta timeout if no target/SL in 45 mins

# Opening, Location & Spike Rules (10-Day Nifty Chart Tuned)
FLAT_OPEN_PCT = 0.15                   # Within +/-0.15% of prev_close => Flat open
ALLOW_FLAT_OPEN_WITH_CONFIRM = True    # Flat open par 15m + EMA/RSI/ROC confirmation se trade allowed
PULLBACK_EMA_TOL_PCT = 0.45            # Strong trend moves capture karne ke liye pullback tolerance
MAX_CANDLE_RANGE_PCT = 0.75            # Avoid sudden wide spike candles
SIGNAL_TIMEFRAME = "FIVE_MINUTE"       # "FIVE_MINUTE" or "FIFTEEN_MINUTE"

# Indicator & Market Filters (Chart-Matched: EMA 9/21, RSI 14, ROC 9)
EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14
ROC_PERIOD = 9
RSI_CE_MIN = 55.0
RSI_PE_MAX = 45.0
ROC_CE_MIN = 0.0
ROC_PE_MAX = 0.0

VIX_MIN = 10.0
VIX_MAX = 24.0
PCR_CE_MIN = 0.70
PCR_PE_MAX = 1.30

# Per-Trade Monetary Risk / Profit Lock / Target (INR for LOT_QTY * LOTS_PER_TRADE)
USE_FIXED_INR_TARGETS = True           # True = Fixed INR levels (for 1 lot = 65 qty -> Rs -1000 / +1500 / +2500)
MAX_LOSS_INR = 1000.0                  # Max loss per trade: Rs -1,000 (~15.38 pts on 65 qty)
PROFIT_LOCK_INR = 1500.0               # Profit lock level: Rs +1,500 (~23.08 pts on 65 qty)
MAX_TARGET_INR = 2500.0                # Max target per trade: Rs +2,500 (~38.46 pts on 65 qty)
PROFIT_LOCK_BUFFER_INR = 0.0           # Optional INR adjustment above/below +1,500 lock level

# Fallback % values (used when USE_FIXED_INR_TARGETS = False)
SL_PCT = 0.075                         # 7.5% Stop Loss on premium
TARGET_PCT = 0.160                     # 16.00% Target on premium
BREAKEVEN_TRIGGER_PCT = 0.070          # +7.0% gain par SL breakeven/buffer par shift hoga
BREAKEVEN_BUFFER_PCT = 0.005           # +0.5% slippage buffer taaki BE exit loss mein na badle
COUNT_BE_AS_LOSS = False               # Breakeven / profit-lock exit ko full SL loss (1L) nahi ginenge
EXIT_ON_MACRO_FLIP = True              # 15m macro trend opposite hone par exit

# Daily Risk & Circuit Breakers
MAX_DAILY_TRADES = 4
MAX_CONSECUTIVE_LOSSES = 2
MAX_CONSECUTIVE_WINS = 3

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
    return (dt.hour, dt.minute) >= (15, 25)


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

    def _v2_on_exit() -> None:
        try:
            _msg = _v2_build_summary()
            print(_msg, flush=True)
            if _v2_is_after_eod_cutoff():
                _v2_send_telegram(_msg)
        except Exception as _ex_err:
            print(f"[V2_EXIT_SUMMARY_ERR] {_ex_err}", flush=True)

    atexit.register(_v2_on_exit)
except Exception as _v2_mod_err:
    print(f"[V2_BOOKS_MOD_WARN] {_v2_mod_err}", flush=True)

    def record_order_book(now_ist, symbol, side, action, price, qty, status, notes=""):
        exists = os.path.exists(ORDERS_BOOK_FILE)
        row = {
            "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": symbol,
            "side": side,
            "action": action,
            "price": price,
            "qty": qty,
            "status": status,
            "notes": str(notes).replace("\n", " ").replace(",", ";"),
        }
        pd.DataFrame([row]).to_csv(ORDERS_BOOK_FILE, mode="a", header=not exists, index=False)

    def record_trade_book(entry_time, exit_time, symbol, side, qty, entry_price, exit_price, pnl, exit_reason, mode_tag):
        exists = os.path.exists(TRADES_BOOK_FILE)
        row = {
            "entry_time": entry_time.strftime("%Y-%m-%d %H:%M:%S"),
            "exit_time": exit_time.strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "pnl": round(float(pnl), 2),
            "exit_reason": str(exit_reason).replace("\n", " ").replace(",", ";"),
            "mode": mode_tag,
        }
        pd.DataFrame([row]).to_csv(TRADES_BOOK_FILE, mode="a", header=not exists, index=False)


def log_v2_order(
    now_ist: datetime,
    symbol: str,
    side: str,
    action: str,
    price: float,
    qty: int,
    status: str,
    notes: str = "",
):
    mode = "PAPER" if PAPER_TRADING else "LIVE"
    full_notes = f"[{mode}] {notes}".strip() if notes else f"[{mode}]"
    record_order_book(
        now_ist=now_ist,
        symbol=symbol,
        side=side,
        action=action,
        price=price,
        qty=qty,
        status=status,
        notes=full_notes,
    )


def log_v2_trade(
    entry_time: datetime,
    exit_time: datetime,
    symbol: str,
    side: str,
    qty: int,
    entry_price: float,
    exit_price: float,
    pnl: float,
    exit_reason: str,
):
    mode_tag = "PAPER" if PAPER_TRADING else "LIVE"
    record_trade_book(
        entry_time=entry_time,
        exit_time=exit_time,
        symbol=symbol,
        side=side,
        qty=qty,
        entry_price=entry_price,
        exit_price=exit_price,
        pnl=pnl,
        exit_reason=exit_reason,
        mode_tag=mode_tag,
    )


SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
})


def _format_tg_html(msg: str) -> str:
    lines = msg.splitlines()
    if not lines:
        return ""
    formatted = [f"<b>{html.escape(lines[0])}</b>"]
    for line in lines[1:]:
        formatted.append(html.escape(line))
    return "\n".join(formatted)


def send_tg(msg: str):
    logger.info(msg.replace("\n", " | "))
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    html_msg = _format_tg_html(msg)
    chunks = [html_msg[i : i + 3500] for i in range(0, len(html_msg), 3500)] or [""]
    for chunk in chunks:
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "HTML"}
        try:
            r = SESSION.post(url, data=payload, timeout=10)
            r.raise_for_status()
        except requests.RequestException as exc:
            logger.error(f"Telegram send error: {exc}")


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
        raise RuntimeError("Missing API_KEY. Check SMARTAPI_API_KEY / ANGEL_API_KEY.")
    if not CLIENT_CODE or CLIENT_CODE == "YOUR_CLIENT_CODE":
        raise RuntimeError("Missing CLIENT_CODE. Check SMARTAPI_CLIENT_CODE / ANGEL_CLIENT_CODE.")
    if not MPIN or MPIN == "YOUR_MPIN":
        raise RuntimeError("Missing MPIN. Check SMARTAPI_MPIN / SMARTAPI_PIN / ANGEL_MPIN.")
    if not TOTP_SECRET or TOTP_SECRET == "YOUR_TOTP_SECRET":
        raise RuntimeError(
            f"Missing TOTP_SECRET (len={len(TOTP_SECRET)}). Check SMARTAPI_TOTP_SECRET / ANGEL_TOTP_SECRET."
        )
    if not re.fullmatch(r"[A-Z2-7]+=*", TOTP_SECRET):
        raise RuntimeError(
            f"Invalid Base32 TOTP_SECRET (len={len(TOTP_SECRET)}). Use only A-Z and 2-7 without 0, 1, 8, 9 or spaces."
        )

    try:
        client = SmartConnect(api_key=API_KEY, timeout=25)
    except TypeError:
        client = SmartConnect(api_key=API_KEY)
        if getattr(client, "timeout", None) is not None:
            client.timeout = 25

    try:
        totp_code = pyotp.TOTP(TOTP_SECRET).now()
    except Exception as exc:
        raise RuntimeError(f"pyotp TOTP error (len={len(TOTP_SECRET)}): {exc}") from exc

    session = safe_api_call(client.generateSession, CLIENT_CODE, MPIN, totp_code)
    if not session or not session.get("status"):
        raise RuntimeError(f"SmartAPI login failed (mpin_len={len(MPIN)}): {session}")
    logger.info("SmartAPI session active.")
    verify_smartapi_link(client, session)
    return client


def verify_smartapi_link(smart_obj, session_data=None):
    has_jwt = bool(
        (isinstance(session_data, dict) and session_data.get("data", {}).get("jwtToken"))
        or getattr(smart_obj, "access_token", None)
    )
    if not has_jwt:
        print("API_LINK_STATUS: NOT_CONNECTED (no active jwtToken)", flush=True)
        return False

    print("API_LINK_STATUS: SESSION_ACTIVE (jwtToken present)", flush=True)

    try:
        ltp_resp = safe_api_call(smart_obj.ltpData, "NSE", "Nifty 50", "99926000")
        ltp_val = (ltp_resp or {}).get("data", {}).get("ltp")
        if ltp_val is not None:
            print(f"API_DATA_STATUS: OK (Nifty LTP={ltp_val})", flush=True)
            return True
        msg = (ltp_resp or {}).get("message") or "empty LTP response"
        print(f"API_DATA_STATUS: PARTIAL/ISSUE ({msg})", flush=True)
    except Exception as exc:
        print(f"API_DATA_STATUS: ERROR ({type(exc).__name__}: {exc})", flush=True)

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
    nifty_df["strike"] = pd.to_numeric(nifty_df["strike"], errors="coerce")
    nifty_df["expiry_dt"] = pd.to_datetime(nifty_df["expiry"], format="%d%b%Y", errors="coerce")
    today_start = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    nifty_df = nifty_df[nifty_df["expiry_dt"] >= today_start].sort_values("expiry_dt")
    return nifty_df


def fetch_candles(client: SmartConnect, token: str, interval: str, days: int = 5) -> pd.DataFrame:
    now_ist = datetime.now(IST)
    from_dt = (now_ist - timedelta(days=days)).strftime("%Y-%m-%d 09:15")
    to_dt = now_ist.strftime("%Y-%m-%d %H:%M")

    res = safe_api_call(
        client.getCandleData,
        {
            "exchange": NIFTY_EXCHANGE,
            "symboltoken": token,
            "interval": interval,
            "fromdate": from_dt,
            "todate": to_dt,
        },
    )
    rows = res.get("data") if isinstance(res, dict) else None
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df.dropna(subset=["close"]).sort_values("timestamp").reset_index(drop=True)


def send_previous_day_summary(client: SmartConnect):
    df_15m = fetch_candles(client, NIFTY_SPOT_TOKEN, "FIFTEEN_MINUTE", days=7)
    if df_15m.empty:
        send_tg("Previous Day Data Check: Candle data nahi mila.")
        return

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    prev_df = df_15m[df_15m["timestamp"].dt.strftime("%Y-%m-%d") < today_str].copy()

    if prev_df.empty:
        send_tg("Previous Day Data Check: Pichle din ka data available nahi hai.")
        return

    prev_df["day_str"] = prev_df["timestamp"].dt.strftime("%Y-%m-%d")
    last_day = prev_df["day_str"].iloc[-1]
    day_candles = prev_df[prev_df["day_str"] == last_day]

    day_open = float(day_candles.iloc[0]["open"])
    day_high = float(day_candles["high"].max())
    day_low = float(day_candles["low"].min())
    day_close = float(day_candles.iloc[-1]["close"])

    chg_pts = day_close - day_open
    chg_pct = (chg_pts / day_open) * 100.0 if day_open > 0 else 0.0

    if abs(chg_pct) < 0.25:
        trend_tag = "SIDEWAYS"
    elif chg_pct >= 0.25:
        trend_tag = "UP"
    else:
        trend_tag = "DOWN"

    msg = (
        f"Nifty Previous Day Summary ({last_day})\n"
        f"Trend: {trend_tag} ({chg_pts:+.1f} pts | {chg_pct:+.2f}%)\n"
        f"Open: {day_open:.2f} | High: {day_high:.2f}\n"
        f"Low: {day_low:.2f} | Close: {day_close:.2f}"
    )
    send_tg(msg)


def get_india_vix(client: SmartConnect) -> float:
    for vix_tok in (INDIA_VIX_TOKEN, "99926009"):
        try:
            q = safe_api_call(client.ltpData, NIFTY_EXCHANGE, "INDIA VIX", str(vix_tok))
            val = (q or {}).get("data", {}).get("ltp")
            if val is not None:
                vix_val = float(val)
                if 5.0 <= vix_val <= 60.0:
                    return vix_val
                logger.warning(f"Abnormal VIX value ignored ({vix_tok}): {vix_val}")
        except Exception as exc:
            logger.debug(f"VIX fetch fallback ({vix_tok}): {exc}")
    return 15.0


def build_global_and_metals_snapshot() -> str:
    tickers = {
        "S&P 500 (US)": "^GSPC",
        "Nasdaq (US)": "^IXIC",
        "Dow Jones (US)": "^DJI",
        "Nikkei 225 (Japan)": "^N225",
        "Hang Seng (HK)": "^HSI",
        "Gold Global ($/oz)": "GC=F",
        "Silver Global ($/oz)": "SI=F",
        "Gold BeES (NSE)": "GOLDBEES.NS",
        "Silver BeES (NSE)": "SILVERBEES.NS",
        "Brent Crude ($)": "BZ=F",
        "Dollar Index (DXY)": "DX-Y.NYB",
        "USD / INR": "INR=X",
    }
    try:
        import yfinance as yf
    except Exception:
        return "Global/Metals snapshot unavailable (yfinance not installed)"

    lines = []
    for label, sym in tickers.items():
        try:
            hist = yf.Ticker(sym).history(period="5d")
            closes = hist["Close"].dropna() if (hist is not None and not hist.empty and "Close" in hist) else pd.Series(dtype=float)

            if len(closes) >= 2:
                prev_close = float(closes.iloc[-2])
                latest = float(closes.iloc[-1])
                if math.isfinite(latest) and math.isfinite(prev_close) and prev_close != 0:
                    chg_pct = ((latest - prev_close) / prev_close) * 100.0
                    lines.append(f"• {label}: {latest:.2f} ({chg_pct:+.2f}%)")
                elif math.isfinite(latest):
                    lines.append(f"• {label}: {latest:.2f}")
                else:
                    lines.append(f"• {label}: N/A")
            elif len(closes) == 1:
                latest = float(closes.iloc[-1])
                if math.isfinite(latest):
                    lines.append(f"• {label}: {latest:.2f}")
                else:
                    lines.append(f"• {label}: N/A")
            else:
                lines.append(f"• {label}: N/A")
        except Exception:
            lines.append(f"• {label}: N/A")
    return "\n".join(lines)


def send_scheduled_brief_if_due(client: SmartConnect | None, now_ist: datetime, sent_tags: set[str]):
    mins_from_0845 = (now_ist.hour * 60 + now_ist.minute) - (8 * 60 + 45)
    mins_from_1645 = (now_ist.hour * 60 + now_ist.minute) - (16 * 60 + 45)

    tag = None
    if 0 <= mins_from_0845 <= 20:
        tag = f"MORNING_0845_{now_ist.strftime('%Y-%m-%d')}"
    elif 0 <= mins_from_1645 <= 20:
        tag = f"EVENING_1645_{now_ist.strftime('%Y-%m-%d')}"

    if not tag or tag in sent_tags:
        return

    sent_tags.add(tag)
    session_label = "08:45 AM MORNING BRIEF" if "MORNING" in tag else "04:45 PM EVENING BRIEF"
    vix_str = "N/A"
    if client is not None:
        try:
            vix_str = f"{get_india_vix(client):.2f}"
        except Exception:
            vix_str = "N/A"

    global_info = build_global_and_metals_snapshot()

    msg = (
        f"{session_label} ({now_ist.strftime('%d-%b-%Y %I:%M %p IST')})\n"
        f"India VIX: {vix_str}\n"
        f"----------------------------------\n"
        f"GLOBAL, GOLD/SILVER & CUES:\n"
        f"{global_info}"
    )
    send_tg(msg)


def check_oi_and_pcr(client: SmartConnect, side: str) -> tuple[bool, str]:
    try:
        if hasattr(client, "getOptionChain"):
            oc = safe_api_call(client.getOptionChain, "NIFTY", "")
            data = oc.get("data") if isinstance(oc, dict) else None
            if isinstance(data, list) and len(data) > 0:
                ce_oi = sum(float((x.get("ce") or {}).get("oi", 0) or 0) for x in data)
                pe_oi = sum(float((x.get("pe") or {}).get("oi", 0) or 0) for x in data)
                if ce_oi > 0:
                    pcr = pe_oi / ce_oi
                    if side == "CE" and pcr < PCR_CE_MIN:
                        return False, f"PCR {pcr:.2f} < {PCR_CE_MIN} blocks CE"
                    if side == "PE" and pcr > PCR_PE_MAX:
                        return False, f"PCR {pcr:.2f} > {PCR_PE_MAX} blocks PE"
                    return True, f"PCR:{pcr:.2f} (CE_OI:{int(ce_oi)}, PE_OI:{int(pe_oi)})"
    except Exception as exc:
        logger.debug(f"Option chain OI check fallback: {exc}")
    return True, "PCR/OI:Fallback_OK"


def select_itm_060_contract(nifty_df: pd.DataFrame, spot: float, side: str):
    if nifty_df is None or nifty_df.empty or spot <= 0:
        return None

    side = side.upper()
    if side not in ("CE", "PE"):
        return None

    suffix = "CE" if side == "CE" else "PE"
    nearest_exp = nifty_df["expiry_dt"].iloc[0]
    exp_df = nifty_df[
        (nifty_df["expiry_dt"] == nearest_exp)
        & (nifty_df["symbol"].str.endswith(suffix))
    ].copy()

    if exp_df.empty:
        return None

    raw_strikes = pd.to_numeric(exp_df["strike"], errors="coerce").dropna()
    if raw_strikes.empty:
        return None

    scale = 100.0 if raw_strikes.median() > spot * 10 else 1.0
    exp_df["strike_pts"] = exp_df["strike"] / scale

    if side == "CE":
        itm_df = exp_df[
            (exp_df["strike_pts"] <= spot - ITM_MIN_OFFSET)
            & (exp_df["strike_pts"] >= spot - ITM_MAX_OFFSET)
        ].copy()
        ideal_strike = round((spot - ITM_PREFERRED_OFFSET) / 50) * 50
    else:
        itm_df = exp_df[
            (exp_df["strike_pts"] >= spot + ITM_MIN_OFFSET)
            & (exp_df["strike_pts"] <= spot + ITM_MAX_OFFSET)
        ].copy()
        ideal_strike = round((spot + ITM_PREFERRED_OFFSET) / 50) * 50

    if itm_df.empty:
        return None

    itm_df["dist_from_ideal"] = (itm_df["strike_pts"] - ideal_strike).abs()
    itm_df = itm_df.sort_values(["dist_from_ideal", "strike_pts"])

    best_row = itm_df.iloc[0]
    chosen_st = int(round(float(best_row["strike_pts"])))

    itm_depth = (spot - chosen_st) if side == "CE" else (chosen_st - spot)
    if not (ITM_MIN_OFFSET <= itm_depth <= ITM_MAX_OFFSET):
        return None

    row = best_row.to_dict()
    row["chosen_strike"] = chosen_st
    row["itm_depth_pts"] = round(itm_depth, 1)
    row["target_delta"] = TARGET_DELTA
    return row  
    
# =====================================================================
# 4. OPENING, 15M MACRO & ENTRY SIGNAL ENGINE (CHART-MATCHED)
# =====================================================================
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ema_9"] = out["close"].ewm(span=EMA_FAST, adjust=False).mean()
    out["ema_21"] = out["close"].ewm(span=EMA_SLOW, adjust=False).mean()

    delta = out["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / RSI_PERIOD, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / RSI_PERIOD, adjust=False).mean()

    rsi_series = pd.Series(50.0, index=out.index, dtype="float64")
    both_zero = (gain == 0) & (loss == 0)
    loss_zero_gain_pos = (loss == 0) & (gain > 0)
    normal_mask = ~(both_zero | loss_zero_gain_pos)

    rsi_series.loc[both_zero] = 50.0
    rsi_series.loc[loss_zero_gain_pos] = 100.0
    if normal_mask.any():
        rs = gain.loc[normal_mask] / loss.loc[normal_mask]
        rsi_series.loc[normal_mask] = 100.0 - (100.0 / (1.0 + rs))

    out["rsi"] = rsi_series.fillna(50.0)

    # Chart-matched ROC(9) percentage change vs 9 candles ago
    prev_roc_base = out["close"].shift(ROC_PERIOD)
    valid_roc = prev_roc_base.notna() & (prev_roc_base != 0)
    roc_series = pd.Series(0.0, index=out.index, dtype="float64")
    if valid_roc.any():
        roc_series.loc[valid_roc] = (
            (out.loc[valid_roc, "close"] - prev_roc_base.loc[valid_roc]) / prev_roc_base.loc[valid_roc]
        ) * 100.0
    out["roc"] = roc_series.fillna(0.0)
    return out


def get_macro_trend_15m(df_15m: pd.DataFrame) -> str:
    if df_15m is None or df_15m.empty or len(df_15m) < 25:
        return "NEUTRAL"
    ind_15m = add_indicators(df_15m)
    # 15m macro par closed candle (-2) use karenge taaki forming candle ka flicker na aaye
    idx = -2 if (USE_CLOSED_SIGNAL_CANDLE and len(ind_15m) >= 3) else -1
    last_15m = ind_15m.iloc[idx]
    ema9_15m = float(last_15m["ema_9"])
    ema21_15m = float(last_15m["ema_21"])
    if ema9_15m > ema21_15m:
        return "BULLISH"
    if ema9_15m < ema21_15m:
        return "BEARISH"
    return "NEUTRAL"


def classify_opening_and_prev_close(df_15m: pd.DataFrame, now_ist: datetime):
    if df_15m is None or df_15m.empty or "timestamp" not in df_15m.columns:
        return "UNKNOWN", None, None

    ts = pd.to_datetime(df_15m["timestamp"], errors="coerce")
    valid_mask = ts.notna()
    if not valid_mask.any():
        return "UNKNOWN", None, None

    work_df = df_15m.loc[valid_mask].copy()
    work_df["_ts"] = ts.loc[valid_mask]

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


def evaluate_entry_conditions(
    df_15m: pd.DataFrame,
    df_sig: pd.DataFrame,
    vix: float,
    now_ist: datetime,
):
    n_15m = 0 if df_15m is None or df_15m.empty else len(df_15m)
    n_sig = 0 if df_sig is None or df_sig.empty else len(df_sig)
    if n_15m < 25 or n_sig < 25:
        return None, f"Insufficient candle history (15m={n_15m}, sig={n_sig})"

    if not (VIX_MIN <= vix <= VIX_MAX):
        return None, f"VIX {vix:.2f} outside [{VIX_MIN}, {VIX_MAX}]"

    macro_15m = get_macro_trend_15m(df_15m)
    open_type, prev_close, day_open = classify_opening_and_prev_close(df_15m, now_ist)

    if open_type == "FLAT" and not ALLOW_FLAT_OPEN_WITH_CONFIRM:
        return None, f"FLAT OPEN ({day_open:.1f} vs prev close {prev_close:.1f}) -> NO TRADE"
    if open_type == "UNKNOWN" or prev_close is None:
        return None, "Prev close / opening data unavailable"

    ind_sig = add_indicators(df_sig)
    min_rows = 3 if USE_CLOSED_SIGNAL_CANDLE else 2
    if ind_sig is None or len(ind_sig) < min_rows:
        return None, "Insufficient indicator rows"

    # Closed signal candle (-2 vs -3) taaki intra-candle forming noise se fake trigger na aaye
    curr = ind_sig.iloc[-2] if USE_CLOSED_SIGNAL_CANDLE else ind_sig.iloc[-1]
    prev = ind_sig.iloc[-3] if USE_CLOSED_SIGNAL_CANDLE else ind_sig.iloc[-2]

    spot = float(curr["close"])
    high_c = float(curr["high"])
    low_c = float(curr["low"])
    ema9 = float(curr["ema_9"])
    ema21 = float(curr["ema_21"])
    prev_ema9 = float(prev["ema_9"])
    prev_ema21 = float(prev["ema_21"])
    rsi_val = float(curr["rsi"])
    roc_val = float(curr["roc"])

    candle_range_pct = ((high_c - low_c) / low_c) * 100.0 if low_c > 0 else 0.0
    if candle_range_pct > MAX_CANDLE_RANGE_PCT:
        return None, f"Spike avoided (candle range {candle_range_pct:.2f}% > {MAX_CANDLE_RANGE_PCT}%)"

    bull_cross = (prev_ema9 <= prev_ema21) and (ema9 > ema21)
    bear_cross = (prev_ema9 >= prev_ema21) and (ema9 < ema21)
    bull_aligned = (ema9 > ema21) and (spot > ema9)
    bear_aligned = (ema9 < ema21) and (spot < ema9)

    near_prev_close = abs((spot - prev_close) / prev_close) * 100.0 <= PULLBACK_EMA_TOL_PCT
    near_21_ema = abs((spot - ema21) / ema21) * 100.0 <= PULLBACK_EMA_TOL_PCT if ema21 > 0 else False

    # Fresh 9x21 crossover par distance tolerance bypass hogi (strong breakout days ke liye)
    is_fresh_cross = bull_cross or bear_cross
    loc_ok = near_prev_close or near_21_ema or is_fresh_cross

    if is_fresh_cross and not (near_prev_close or near_21_ema):
        loc_desc = f"{open_type} FreshCrossBreakout"
    elif near_prev_close and near_21_ema:
        loc_desc = f"{open_type} near PrevClose & 21EMA"
    elif near_prev_close:
        loc_desc = f"{open_type} near PrevClose"
    else:
        loc_desc = f"{open_type} near 21EMA"

    if not loc_ok:
        return None, (
            f"{open_type} waiting near PrevClose ({prev_close:.1f}) or 21EMA ({ema21:.1f}) | "
            f"Spot:{spot:.1f} | ROC:{roc_val:+.2f}"
        )

    if (
        macro_15m == "BULLISH"
        and (bull_cross or bull_aligned)
        and rsi_val >= RSI_CE_MIN
        and roc_val > ROC_CE_MIN
    ):
        mode_trig = "9x21 FreshCrossUp" if bull_cross else "9/21 BullPullback"
        return "CE", (
            f"CE Signal | {loc_desc} | 15m:BULLISH | {mode_trig} | "
            f"RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f} | VIX:{vix:.2f}"
        )

    if (
        macro_15m == "BEARISH"
        and (bear_cross or bear_aligned)
        and rsi_val <= RSI_PE_MAX
        and roc_val < ROC_PE_MAX
    ):
        mode_trig = "9x21 FreshCrossDn" if bear_cross else "9/21 BearPullback"
        return "PE", (
            f"PE Signal | {loc_desc} | 15m:BEARISH | {mode_trig} | "
            f"RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f} | VIX:{vix:.2f}"
        )

    return None, (
        f"Scan | Open:{open_type} Spot:{spot:.1f} 9EMA:{ema9:.1f} 21EMA:{ema21:.1f} | "
        f"15m:{macro_15m} | RSI:{rsi_val:.1f} | ROC:{roc_val:+.2f} | VIX:{vix:.2f}"
    )


# =====================================================================
# 5. ORDER SUBMISSION, POSITION & DAILY CIRCUIT BREAKERS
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
    ):
        self.symbol = symbol
        self.token = token
        self.side = side
        self.entry_price = float(entry_price)
        self.qty = max(1, int(qty))
        self.mode_tag = mode_tag
        self.entry_time = entry_time or datetime.now(IST)

        if USE_FIXED_INR_TARGETS:
            loss_pts = MAX_LOSS_INR / self.qty
            lock_pts = PROFIT_LOCK_INR / self.qty
            locked_sl_pts = (PROFIT_LOCK_INR + PROFIT_LOCK_BUFFER_INR) / self.qty
            target_pts = MAX_TARGET_INR / self.qty
        else:
            loss_pts = self.entry_price * SL_PCT
            lock_pts = self.entry_price * BREAKEVEN_TRIGGER_PCT
            locked_sl_pts = self.entry_price * (BREAKEVEN_TRIGGER_PCT + BREAKEVEN_BUFFER_PCT)
            target_pts = self.entry_price * TARGET_PCT

        self.initial_sl_price = round(max(0.05, self.entry_price - loss_pts), 2)
        self.sl_price = self.initial_sl_price
        self.lock_trigger_price = round(self.entry_price + lock_pts, 2)
        self.locked_sl_price = round(max(0.05, self.entry_price + locked_sl_pts), 2)
        self.target_price = round(self.entry_price + target_pts, 2)

        self.profit_locked = False
        self.breakeven_moved = False  # Backward compatibility alias
        self.lock_alert_pending = False
        self.peak_price = float(self.entry_price)
        self.peak_pct = 0.0

    def unrealized_pnl(self, ltp: float) -> float:
        return round((float(ltp) - self.entry_price) * self.qty, 2)

    def update_and_check_lock(self, ltp: float) -> bool:
        ltp = float(ltp)
        if ltp > self.peak_price:
            self.peak_price = ltp
        if self.entry_price > 0:
            cur_pct = ((ltp - self.entry_price) / self.entry_price) * 100.0
            if cur_pct > self.peak_pct:
                self.peak_pct = round(cur_pct, 2)

        if not self.profit_locked and ltp >= self.lock_trigger_price:
            self.profit_locked = True
            self.breakeven_moved = True
            self.sl_price = self.locked_sl_price
            self.lock_alert_pending = True
            return True
        return False

    def evaluate_exit(self, ltp: float, now_ist: datetime, macro_trend: str = "") -> tuple[bool, str]:
        ltp = float(ltp)
        self.update_and_check_lock(ltp)

        # 1. Max Profit Target (+Rs 2,500 on 65 qty)
        if ltp >= self.target_price:
            return True, f"Target Hit ({ltp:.2f} >= {self.target_price:.2f})"

        # 2. Profit Lock Hit (+Rs 1,500 locked SL once triggered)
        if self.profit_locked and ltp <= self.sl_price:
            return True, f"Profit Lock Hit ({ltp:.2f} <= {self.sl_price:.2f})"

        # 3. Initial Max Loss SL (-Rs 1,000 on 65 qty before profit lock)
        if (not self.profit_locked) and (ltp <= self.sl_price):
            return True, f"SL Hit ({ltp:.2f} <= {self.sl_price:.2f})"

        # 4. 15m Macro Flip Exit
        if EXIT_ON_MACRO_FLIP and macro_trend:
            if self.side == "CE" and macro_trend == "BEARISH":
                return True, "15m Macro Flipped BEARISH"
            if self.side == "PE" and macro_trend == "BULLISH":
                return True, "15m Macro Flipped BULLISH"

        # 5. Theta / Max Hold Time Exit
        held_mins = (now_ist - self.entry_time).total_seconds() / 60.0
        if held_mins >= MAX_HOLD_MINUTES:
            return True, f"Max Hold Time Reached ({int(held_mins)}m >= {MAX_HOLD_MINUTES}m)"

        return False, ""


def get_ltp(client: SmartConnect, exchange: str, symbol: str, token: str, fallback: float) -> float:
    try:
        q = safe_api_call(client.ltpData, exchange, symbol, token)
        ltp = (q or {}).get("data", {}).get("ltp")
        if ltp is not None and float(ltp) > 0:
            return float(ltp)
    except Exception:
        pass
    return float(fallback)


def submit_order_with_book_tracking(
    client: SmartConnect,
    now_ist: datetime,
    symbol: str,
    token: str,
    side: str,
    entry_prem: float,
    qty: int,
    reason: str,
    oi_info: str,
) -> tuple[bool, str]:
    req_margin = entry_prem * qty
    avail_margin = get_available_margin(client)
    has_sufficient_funds = True if avail_margin < 0 else (avail_margin >= req_margin)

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
            logger.info(f"Broker placeOrder response: {resp}")
            resp_str = str(resp).lower()
            is_rejected = (
                isinstance(resp, dict) and not resp.get("status", True)
            ) or any(k in resp_str for k in ("reject", "insufficient", "margin", "fund"))

            if is_rejected or not has_sufficient_funds:
                status_tag = "REJECTED_INSUFFICIENT_FUNDS"
                log_v2_order(
                    now_ist, symbol, side, "BUY", entry_prem, qty,
                    status=status_tag,
                    notes=f"Rejected due to funds | Req:{req_margin:.0f}, Avail:{avail_margin:.0f} | Resp:{resp} | {reason}"
                )
                if TRACK_REJECTED_IN_TRADES_BOOK:
                    log_v2_trade(
                        now_ist, now_ist, symbol, side, qty, entry_prem, entry_prem,
                        0.0, "REJECTED_INSUFFICIENT_FUNDS"
                    )
                send_tg(
                    f"ORDER REJECTED (NO FUNDS) | {side} {symbol}\n"
                    f"Req: Rs {req_margin:.0f} | Avail: Rs {avail_margin:.0f}\n"
                    f"Order Book: {status_tag}\n"
                    f"Resp: {resp}"
                )
                return False, status_tag

            status_tag = "EXECUTED_LIVE"
            log_v2_order(
                now_ist, symbol, side, "BUY", entry_prem, qty,
                status=status_tag,
                notes=f"{reason} | {oi_info} | Resp:{resp}"
            )
            return True, status_tag

        except Exception as exc:
            status_tag = "REJECTED_INSUFFICIENT_FUNDS"
            log_v2_order(
                now_ist, symbol, side, "BUY", entry_prem, qty,
                status=status_tag,
                notes=f"Rejected/error (check funds): {exc} | {reason}"
            )
            if TRACK_REJECTED_IN_TRADES_BOOK:
                log_v2_trade(
                    now_ist, now_ist, symbol, side, qty, entry_prem, entry_prem,
                    0.0, "REJECTED_INSUFFICIENT_FUNDS"
                )
            send_tg(
                f"ORDER REJECTED (NO FUNDS/ERR) | {side} {symbol}\n"
                f"Error: {exc}\n"
                f"Order Book: {status_tag}"
            )
            return False, status_tag

    if not has_sufficient_funds and not LOG_TRADE_EVEN_WITHOUT_FUNDS:
        status_tag = "REJECTED_INSUFFICIENT_FUNDS"
        log_v2_order(
            now_ist, symbol, side, "BUY", entry_prem, qty,
            status=status_tag,
            notes=f"Paper no-fund check | Req:{req_margin:.0f}, Avail:{avail_margin:.0f} | {reason}"
        )
        if TRACK_REJECTED_IN_TRADES_BOOK:
            log_v2_trade(
                now_ist, now_ist, symbol, side, qty, entry_prem, entry_prem,
                0.0, "REJECTED_INSUFFICIENT_FUNDS"
            )
        send_tg(
            f"ORDER REJECTED (NO FUNDS - PAPER) | {side} {symbol}\n"
            f"Req: Rs {req_margin:.0f} | Avail: Rs {avail_margin:.0f}\n"
            f"Order Book: {status_tag}"
        )
        return False, status_tag

    status_tag = "PAPER_EXECUTED" if has_sufficient_funds else "PAPER_EXECUTED_NO_FUNDS"
    log_v2_order(
        now_ist, symbol, side, "BUY", entry_prem, qty,
        status=status_tag,
        notes=f"{reason} | {oi_info} | Req:{req_margin:.0f}, Avail:{avail_margin:.0f}"
    )
    return True, status_tag   
    
# =====================================================================
# 6. MAIN ALGO LOOP
# =====================================================================
def _send_4pm_eod_summary(
    now: datetime,
    eod_summary_state: dict[str, str],
    rejected_count: int,
    trades_today: int,
    day_pnl: float,
):
    today_str = now.strftime("%Y-%m-%d")
    if (now.hour, now.minute) < (16, 0):
        return
    if eod_summary_state.get("4pm_sent") == today_str:
        return

    total_rows = 0
    open_rows = 0
    closed_rows = 0
    csv_rejected_rows = 0
    csv_pnl = day_pnl

    try:
        if os.path.exists(ORDERS_BOOK_FILE):
            df = pd.read_csv(ORDERS_BOOK_FILE, on_bad_lines="warn", engine="python")
            if not df.empty:
                if "timestamp" in df.columns:
                    ts_series = pd.to_datetime(df["timestamp"], errors="coerce")
                    today_mask = ts_series.dt.strftime("%Y-%m-%d") == today_str
                    if today_mask.any():
                        df = df.loc[today_mask].copy()

                total_rows = len(df)
                status_col = "status" if "status" in df.columns else None
                pnl_col = next((c for c in ("pnl", "realized_pnl") if c in df.columns), None)

                if status_col:
                    s_series = df[status_col].astype(str)
                    csv_rejected_rows = int(s_series.str.contains("REJECT", case=False, na=False).sum())
                    open_rows = int(s_series.str.contains("OPEN", case=False, na=False).sum())
                    closed_rows = int(
                        s_series.str.contains(
                            "CLOSED|COMPLETE|EXIT|RECORDED|TARGET|SL|SQ_OFF|PAPER_EXECUTED",
                            case=False,
                            na=False,
                        ).sum()
                    )
                if pnl_col:
                    parsed_pnl = pd.to_numeric(df[pnl_col], errors="coerce").dropna()
                    if not parsed_pnl.empty:
                        csv_pnl = round(float(parsed_pnl.sum()), 2)
    except Exception as exc:
        logger.warning(f"4PM summary CSV read warning: {exc}")

    final_rejected = max(rejected_count, csv_rejected_rows)

    msg = (
        f"4:00 PM EOD Summary ({today_str})\n"
        f"Paper/Active Trades Taken: {trades_today} | Open Rows: {open_rows}\n"
        f"Completed/Closed Rows: {closed_rows} | Total Order Rows: {total_rows}\n"
        f"Rejected Orders: {final_rejected}\n"
        f"Day PnL: Rs {day_pnl:.2f} | Book PnL: Rs {csv_pnl:.2f}"
    )
    send_tg(msg)
    eod_summary_state["4pm_sent"] = today_str


def run_algo():
    qty = LOT_QTY * LOTS_PER_TRADE
    start_now = datetime.now(IST)
    sent_brief_tags: set[str] = set()
    eod_summary_state: dict[str, str] = {}

    send_tg(
        f"Nifty Auto ITM Algo V2 Started\n"
        f"Mode: {'PAPER' if PAPER_TRADING else 'LIVE'} | NoFundShow: {LOG_TRADE_EVEN_WITHOUT_FUNDS}\n"
        f"Start: {ENTRY_START_TIME[0]:02d}:{ENTRY_START_TIME[1]:02d} | SqOff: {SQUARE_OFF_TIME[0]:02d}:{SQUARE_OFF_TIME[1]:02d}\n"
        f"SL: {SL_PCT*100:.1f}% | Target: {TARGET_PCT*100:.2f}% | BE: +{BREAKEVEN_TRIGGER_PCT*100:.1f}% | Timeout: {MAX_HOLD_MINUTES}m"
    )

    client: SmartConnect | None = None
    nifty_df = pd.DataFrame()
    try:
        client = connect_smartapi()
        send_previous_day_summary(client)
        nifty_df = load_nifty_options_master()
    except Exception as exc:
        err_msg = f"SmartAPI / Master init error: {exc}"
        logger.exception(err_msg)
        send_tg(err_msg)

    send_scheduled_brief_if_due(client, start_now, sent_brief_tags)

    if client is None:
        logger.warning("Exiting because SmartAPI client could not be initialized.")
        return

    trade: ActiveOptionTrade | None = None
    last_trade_dt: datetime | None = None
    trades_today = 0
    rejected_count = 0
    consec_losses = 0
    consec_wins = 0
    day_pnl = 0.0
    halted_reason: str | None = None
    last_hb = datetime.now(IST) - timedelta(minutes=HEARTBEAT_MINUTES)
    last_status = "Initializing..."

    while True:
        now = datetime.now(IST)
        send_scheduled_brief_if_due(client, now, sent_brief_tags)
        _send_4pm_eod_summary(now, eod_summary_state, rejected_count, trades_today, day_pnl)

        m_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
        m_close = now.replace(hour=MARKET_CLOSE_TIME[0], minute=MARKET_CLOSE_TIME[1], second=0, microsecond=0)
        entry_after = now.replace(hour=ENTRY_START_TIME[0], minute=ENTRY_START_TIME[1], second=0, microsecond=0)
        sq_off_dt = now.replace(hour=SQUARE_OFF_TIME[0], minute=SQUARE_OFF_TIME[1], second=0, microsecond=0)

        is_closed = (now.weekday() >= 5) or not (m_open <= now <= m_close)
        if is_closed:
            _send_4pm_eod_summary(now, eod_summary_state, rejected_count, trades_today, day_pnl)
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

            if trade is not None:
                ltp = get_ltp(client, OPTION_EXCHANGE, trade.symbol, trade.token, trade.entry_price)
                elapsed_mins = (now - trade.entry_time).total_seconds() / 60.0
                gain_pct = ((ltp - trade.entry_price) / trade.entry_price) if trade.entry_price > 0 else 0.0
                trade.peak_pct = max(trade.peak_pct, gain_pct)

                if not trade.breakeven_moved and gain_pct >= BREAKEVEN_TRIGGER_PCT:
                    be_sl = round(trade.entry_price * (1.0 + BREAKEVEN_BUFFER_PCT), 2)
                    trade.sl_price = max(trade.sl_price, be_sl)
                    trade.breakeven_moved = True
                    try:
                        send_tg(
                            f"BREAKEVEN SL SET | {trade.symbol} SL moved to {trade.sl_price:.2f} "
                            f"(+{BREAKEVEN_BUFFER_PCT*100:.1f}% buf | LTP: {ltp:.2f})"
                        )
                    except Exception as tg_exc:
                        logger.warning(f"BE alert error: {tg_exc}")

                macro_flipped = (
                    EXIT_ON_MACRO_FLIP
                    and (
                        (trade.side == "CE" and macro_15m == "BEARISH")
                        or (trade.side == "PE" and macro_15m == "BULLISH")
                    )
                )

                exit_reason = None
                outcome = "FLAT"

                if ltp <= trade.sl_price:
                    is_be_exit = bool(trade.breakeven_moved and trade.sl_price >= trade.entry_price)
                    exit_reason = (
                        "Breakeven SL Hit" if is_be_exit else "SL Hit"
                    ) + f" ({ltp:.2f} <= {trade.sl_price:.2f})"
                    if is_be_exit and not COUNT_BE_AS_LOSS:
                        outcome = "WIN" if ltp >= trade.entry_price else "FLAT"
                    else:
                        outcome = "LOSS" if ltp < trade.entry_price else ("WIN" if ltp > trade.entry_price else "FLAT")
                elif ltp >= trade.target_price:
                    exit_reason = f"Target Hit ({ltp:.2f} >= {trade.target_price:.2f})"
                    outcome = "WIN"
                elif macro_flipped:
                    exit_reason = f"15m Macro Flipped to {macro_15m}"
                    outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")
                elif elapsed_mins >= MAX_HOLD_MINUTES:
                    exit_reason = f"45-Min Timeout ({elapsed_mins:.1f}m)"
                    outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")
                elif now >= sq_off_dt:
                    exit_reason = "03:10 PM Square-off"
                    outcome = "WIN" if ltp > trade.entry_price else ("LOSS" if ltp < trade.entry_price else "FLAT")

                if exit_reason:
                    pnl = round((ltp - trade.entry_price) * trade.qty, 2)
                    day_pnl = round(day_pnl + pnl, 2)

                    if outcome == "LOSS":
                        consec_losses += 1
                        consec_wins = 0
                    elif outcome == "WIN":
                        consec_wins += 1
                        consec_losses = 0

                    if consec_losses >= MAX_CONSECUTIVE_LOSSES:
                        halted_reason = f"Circuit Breaker: {consec_losses} consecutive SL hits"
                    elif consec_wins >= MAX_CONSECUTIVE_WINS:
                        halted_reason = f"Circuit Breaker: {consec_wins} consecutive wins"
                    elif trades_today >= MAX_DAILY_TRADES:
                        halted_reason = f"Max {MAX_DAILY_TRADES} daily trades reached"

                    try:
                        log_v2_order(
                            now, trade.symbol, trade.side, "SELL_EXIT", ltp, trade.qty,
                            status=f"RECORDED_{trade.mode_tag}", notes=f"{exit_reason} | PnL:{pnl:.2f}"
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

                    try:
                        send_tg(
                            f"EXIT ({trade.side}) {trade.symbol} [{trade.mode_tag}]\n"
                            f"Reason: {exit_reason}\n"
                            f"Entry: {trade.entry_price:.2f} -> Exit: {ltp:.2f}\n"
                            f"PnL: Rs {pnl:.2f} | Day PnL: Rs {day_pnl:.2f}\n"
                            f"Streak: {consec_wins}W / {consec_losses}L | Halted: {halted_reason or 'No'}"
                        )
                    except Exception as tg_exc:
                        logger.error(f"Exit Telegram alert error: {tg_exc}")

                    trade = None
                    last_trade_dt = now

            else:
                cooldown_rem = (
                    (COOLDOWN_MINUTES * 60.0 - (now - last_trade_dt).total_seconds()) / 60.0
                    if last_trade_dt is not None
                    else 0.0
                )

                if halted_reason:
                    last_status = f"HALTED ({halted_reason})"
                elif now < entry_after:
                    last_status = f"Waiting till {ENTRY_START_TIME[0]:02d}:{ENTRY_START_TIME[1]:02d} AM"
                elif now >= sq_off_dt:
                    last_status = "Past 03:10 PM square-off cutoff"
                elif cooldown_rem > 0:
                    last_status = f"Cooldown active ({cooldown_rem:.1f}m left)"
                elif trades_today >= MAX_DAILY_TRADES:
                    halted_reason = f"Max {MAX_DAILY_TRADES} daily trades reached"
                    last_status = halted_reason
                else:
                    side, reason = evaluate_entry_conditions(df_15m, df_sig, vix, now)
                    last_status = reason

                    if side in ("CE", "PE"):
                        pcr_ok, oi_info = (
                            check_oi_and_pcr(client, side)
                            if USE_OI_PCR_REJECTION
                            else (True, "PCR:Disabled")
                        )
                        if not pcr_ok:
                            rejected_count += 1
                            log_v2_order(
                                now, f"NIFTY_{side}", side, "BUY", 0.0, qty,
                                status="REJECTED_OI_PCR", notes=f"{reason} | {oi_info}"
                            )
                            last_status = f"Rejected by OI/PCR ({oi_info})"
                            time.sleep(SCAN_INTERVAL_SEC)
                            continue

                        sig_idx = -2 if (USE_CLOSED_SIGNAL_CANDLE and len(df_sig) >= 2) else -1
                        spot = float(df_sig.iloc[sig_idx]["close"])
                        contract = select_itm_060_contract(nifty_df, spot, side)
                        itm_depth = float(contract.get("itm_depth_pts", -1)) if isinstance(contract, dict) else -1.0

                        if not contract or not (ITM_MIN_OFFSET <= itm_depth <= ITM_MAX_OFFSET):
                            rejected_count += 1
                            log_v2_order(
                                now, f"NIFTY_{side}", side, "BUY", 0.0, qty,
                                status="REJECTED_NO_CONTRACT",
                                notes=f"Spot:{spot:.1f} | ITM_Depth:{itm_depth:.1f} | {reason}"
                            )
                            send_tg(f"Signal {side} at {spot:.1f}, par strict 100-200pt ITM contract nahi mila.")
                        else:
                            sym = contract["symbol"]
                            tok = str(contract["token"])
                            fallback_prem = 165.0 if side == "CE" else 160.0
                            entry_prem = get_ltp(client, OPTION_EXCHANGE, sym, tok, fallback_prem)

                            accepted, status_tag = submit_order_with_book_tracking(
                                client, now, sym, tok, side, entry_prem, qty, reason, oi_info
                            )
                            if accepted:
                                trade = ActiveOptionTrade(
                                    sym, tok, side, entry_prem, qty, status_tag, entry_time=now
                                )
                                last_trade_dt = now
                                trades_today += 1
                                send_tg(
                                    f"ENTRY ({side}) {sym} [{status_tag}]\n"
                                    f"Strike: {contract['chosen_strike']} (ITM:{itm_depth:.0f}pt) | Prem: {entry_prem:.2f} | Qty: {qty}\n"
                                    f"SL: {trade.sl_price:.2f} (-{SL_PCT*100:.1f}%) | Target: {trade.target_price:.2f} (+{TARGET_PCT*100:.2f}%)\n"
                                    f"{reason} | {oi_info}"
                                )
                            else:
                                rejected_count += 1
                                if LOG_TRADE_EVEN_WITHOUT_FUNDS:
                                    last_status = f"{side} {sym} -> {status_tag} (logged in {ORDERS_BOOK_FILE})"

            logger.info(last_status)

            if (now - last_hb).total_seconds() >= HEARTBEAT_MINUTES * 60:
                pos_str = f"{trade.symbol} @{trade.entry_price:.2f} [{trade.mode_tag}]" if trade else "FLAT"
                send_tg(
                    f"Heartbeat ({now.strftime('%H:%M')}) | {pos_str} | "
                    f"Trades: {trades_today}/{MAX_DAILY_TRADES} | PnL: Rs {day_pnl:.2f}\n"
                    f"{last_status}"
                )
                last_hb = now

        except Exception as exc:
            err_text = str(exc)
            if any(
                k in err_text
                for k in (
                    "Read timed out",
                    "ConnectTimeoutError",
                    "timed out",
                    "Max retries exceeded",
                )
            ):
                logger.warning(f"API timeout skipped cleanly: {err_text}")
                time.sleep(5)
                continue

            err_msg = f"Algo error: {exc}"
            logger.exception(err_msg)
            send_tg(err_msg)

        time.sleep(SCAN_INTERVAL_SEC)


if __name__ == "__main__":
    run_algo()
