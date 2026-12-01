import csv
import html
import logging
import os
import time
from datetime import datetime, timedelta

import pandas as pd
import pyotp
import pytz
import requests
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
# 0. STARTUP TELEGRAM DIAGNOSTIC CHECK (15-LINE CHECK)
# =====================================================================
def run_telegram_startup_check():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")

    print(f"CHECK START | Time: {now_str} | Token len: {len(token)} | Chat ID: {chat_id}", flush=True)

    if not token or not chat_id:
        print("TG RESPONSE | SKIPPED | Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID", flush=True)
        return

    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": f"15-line GitHub Actions check passed at {now_str}"},
            timeout=20,
        )
        print(f"TG RESPONSE | HTTP {r.status_code} | Body: {r.text}", flush=True)
    except Exception as exc:
        print(f"TG RESPONSE | ERROR | {exc}", flush=True)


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
            for key in ("availablecash
