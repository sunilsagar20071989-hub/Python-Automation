import os, requests
print("TOP_LEVEL_HIT", len(os.getenv("TELEGRAM_BOT_TOKEN", "")), os.getenv("TELEGRAM_CHAT_ID", ""), flush=True)
r = requests.post(f"https://api.telegram.org/bot{os.getenv('TELEGRAM_BOT_TOKEN','')}/sendMessage", data={"chat_id": os.getenv("TELEGRAM_CHAT_ID",""), "text": "TOP_LEVEL_HIT"}, timeout=15)
print("TOP_TG_STATUS", r.status_code, r.text, flush=True)

import csv
import html
import logging
import time
from datetime import datetime, timedelta

import pandas as pd
import pyotp
import pytz
from SmartApi import SmartConnect

IST = pytz.timezone("Asia/Kolkata")


def _load_local_env():
    try:
        from dotenv import load_dotenv

        base_dir = os.path.dirname(os.path.abspath(__file__))
        for env_file in ["secret.env", "secret.env.txt", ".env"]:
            env_path = os.path.join(base_dir, env_file)
            if os.path.exists(env_path):
                load_dotenv(env_path)
                return
    except ImportError:
        pass

    base_dir = os.path.dirname(os.path.abspath(__file__))
    for fname in ["secret.env", "secret.env.txt", ".env"]:
        fpath = os.path.join(base_dir, fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip() and not line.startswith("#") and "=" in line:
                        k, v = line.strip().split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


_load_local_env()

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
})


# =====================================================================
# 1. CONFIGURATION & STRATEGY PARAMETERS
# =====================================================================
API_KEY = os.getenv("ANGEL_API_KEY") or os.getenv("SMARTAPI_API_KEY", "YOUR_API_KEY")
CLIENT_CODE = os.getenv("ANGEL_CLIENT_CODE") or os.getenv("SMARTAPI_CLIENT_CODE", "YOUR_CLIENT_CODE")
MPIN = os.getenv("ANGEL_MPIN") or os.getenv("SMARTAPI_PIN", "YOUR_MPIN")
TOTP_SECRET = os.getenv("ANGEL_TOTP_SECRET") or os.getenv("SMARTAPI_TOTP_SECRET", "YOUR_TOTP_SECRET")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

PAPER_TRADING = True                  # True = Paper/No-fund order-book log, False = Live orders
LOG_TRADE_EVEN_WITHOUT_FUNDS = True   # Fund na ho tab bhi order book / alert show kare
TRACK_REJECTED_IN_TRADES_BOOK = False # True karne par rejected signals trades_book.csv mein bhi likhega
SCAN_INTERVAL_SEC = 30
HEARTBEAT_MINUTES = 30
EXIT_AFTER_MARKET_CLOSE = True        # True = Weekend ya market close ke baad open trade na ho toh clean exit
COOLDOWN_MINUTES = 12                 # Trade exit/entry ke baad repeat entry rokne ka cooldown

ORDERS_BOOK_FILE = "orders_book.csv"
TRADES_BOOK_FILE = "trades_book.csv"

# Nifty & Option Settings (Buyer Only: CE & PE)
NIFTY_SPOT_TOKEN = "99926000"
INDIA_VIX_TOKEN = "99926009"
NIFTY_EXCHANGE = "NSE"
OPTION_EXCHANGE = "NFO"
LOT_QTY = 65
LOTS_PER_TRADE = 1
TARGET_DELTA = 0.60
FALLBACK_ITM_OFFSET = 100

# Timing Rules
ENTRY_START_TIME = (9, 45)            # Trade after 09:45 AM
SQUARE_OFF_TIME = (15, 10)            # Auto square-off at 03:10 PM
MARKET_CLOSE_TIME = (15, 25)          # Market session close cutoff
MAX_HOLD_MINUTES = 45                 # Theta timeout if no target/SL in 45 mins

# Opening & Spike Rules
FLAT_OPEN_PCT = 0.15                  # Within +/-0.15% of prev_close => Flat open
ALLOW_FLAT_OPEN_WITH_CONFIRM = True   # True => Flat open par bhi 15m + RSI confirmation se trade allowed
PULLBACK_EMA_TOL_PCT = 0.30           # Distance tolerance near 21 EMA / prev_close
MAX_CANDLE_RANGE_PCT = 0.75           # Avoid sudden wide spike candles
SIGNAL_TIMEFRAME = "FIVE_MINUTE"      # "FIVE_MINUTE" or "FIFTEEN_MINUTE"

# Indicator & Market Filters
EMA_FAST = 9
EMA_SLOW = 21
RSI_PERIOD = 14
RSI_CE_MIN = 60.0
RSI_PE_MAX = 40.0

VIX_MIN = 10.0
VIX_MAX = 24.0

PCR_CE_MIN = 0.90
PCR_PE_MAX = 1.10

# Per-Trade Risk / Reward & Breakeven (%)
SL_PCT = 0.075                        # 7.5% Stop Loss on premium
TARGET_PCT = 0.215                    # 21.50% Target on premium
BREAKEVEN_TRIGGER_PCT = 0.09          # +9% gain par SL entry price (breakeven) par shift hoga
EXIT_ON_MACRO_FLIP = True             # 15m macro trend opposite hone par exit

# Daily Risk & Circuit Breakers
MAX_DAILY_TRADES = 4
MAX_CONSECUTIVE_LOSSES = 2
MAX_CONSECUTIVE_WINS = 3


# =====================================================================
# 2. LOGGING, ORDER BOOK, TRADE BOOK & TELEGRAM
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("nifty_auto_itm_algo.log", mode="a", encoding="utf-8"),
    ],
)
logger = logging.getLogger("NiftyAutoITMAlgo")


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


def append_csv_row(filepath: str, headers: list[str], row_dict: dict):
    file_exists = os.path.isfile(filepath)
    with open(filepath, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row_dict)


def record_order_book(
    now_ist: datetime,
    symbol: str,
    side: str,
    action: str,
    price: float,
    qty: int,
    status: str,
    notes: str,
):
    headers = [
        "timestamp", "symbol", "side", "action", "price", "qty", "status", "notes"
    ]
    append_csv_row(
        ORDERS_BOOK_FILE,
        headers,
        {
            "timestamp": now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": symbol,
            "side": side,
            "action": action,
            "price": round(price, 2),
            "qty": qty,
            "status": status,
            "notes": notes,
        },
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
    mode_tag: str,
):
    headers = [
        "entry_time", "exit_time", "symbol", "side", "qty",
        "entry_price", "exit_price", "pnl", "exit_reason", "mode_tag"
    ]
    append_csv_row(
        TRADES_BOOK_FILE,
        headers,
        {
            "entry_time": entry_time.strftime("%Y-%m-%d %H:%M:%S"),
            "exit_time": exit_time.strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "entry_price": round(entry_price, 2),
            "exit_price": round(exit_price, 2),
            "pnl": round(pnl, 2),
            "exit_reason": exit_reason,
            "mode_tag": mode_tag,
        },
    )


# =====================================================================
# 3. BROKER, MARKET DATA & OPTION CHAIN HELPERS
# =====================================================================
def connect_smartapi() -> SmartConnect:
    client = SmartConnect(api_key=API_KEY)
    totp_code = pyotp.TOTP(TOTP_SECRET).now()
    session = client.generateSession(CLIENT_CODE, MPIN, totp_code)
    if not session or not session.get("status"):
        raise RuntimeError(f"SmartAPI login failed: {session}")
    logger.info("SmartAPI session active.")
    return client


def get_available_margin(client: SmartConnect) -> float:
    try:
        rms = client.rmsLimit()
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

    res = client.getCandleData({
        "exchange": NIFTY_EXCHANGE,
        "symboltoken": token,
        "interval": interval,
        "fromdate": from_dt,
        "todate": to_dt,
    })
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
    try:
        q = client.ltpData(NIFTY_EXCHANGE, "INDIA VIX", INDIA_VIX_TOKEN)
        val = q.get("data", {}).get("ltp")
        if val and float(val) > 0:
            return float(val)
    except Exception:
        pass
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
            if len(hist) >= 2:
                prev_close = float(hist["Close"].iloc[-2])
                latest = float(hist["Close"].iloc[-1])
                chg_pct = ((latest - prev_close) / prev_close) * 100.0 if prev_close else 0.0
                lines.append(f"• {label}: {latest:.2f} ({chg_pct:+.2f}%)")
            elif len(hist) == 1:
                latest = float(hist["Close"].iloc[-1])
                lines.append(f"• {label}: {latest:.2f}")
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
            oc = client.getOptionChain("NIFTY", "")
            data = oc.get("data") if isinstance(oc, dict) else None
            if isinstance(data, list) and len(data) > 0:
                ce_oi = sum(float(x.get("ce", {}).get("oi", 0) or 0) for x in data)
                pe_oi = sum(float(x.get("pe", {}).get("oi", 0) or 0) for x in data)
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
    if nifty_df.empty:
        return None

    atm = round(spot / 50) * 50
    target_strike = (atm - FALLBACK_ITM_OFFSET) if side == "CE" else (atm + FALLBACK_ITM_OFFSET)
    suffix = "CE" if side == "CE" else "PE"

    nearest_exp = nifty_df["expiry_dt"].iloc[0]
    exp_df = nifty_df[nifty_df["expiry_
