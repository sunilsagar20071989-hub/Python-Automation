from datetime import datetime as dt, time as dtime, timedelta
import html
import logging
import os
import time

import pandas as pd
import pyotp
import pytz
import requests
import ta
from SmartApi import SmartConnect

# ---------------------------------------------------------
# 1. Load Environment / Secrets (Same pattern as working screener)
# ---------------------------------------------------------
try:
    from dotenv import load_dotenv

    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    for env_file in ["secret.env", "secret.env.txt", ".env"]:
        env_path = os.path.join(BASE_DIR, env_file)
        if os.path.exists(env_path):
            load_dotenv(env_path)
            break
except ImportError:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    for fname in ["secret.env", "secret.env.txt", ".env"]:
        fpath = os.path.join(BASE_DIR, fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip() and not line.startswith("#") and "=" in line:
                        k, v = line.strip().split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            break

TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()

API_KEY = (
    os.getenv("SMARTAPI_KEY")
    or os.getenv("SMARTAPI_API_KEY")
    or os.getenv("ANGEL_API_KEY")
    or ""
).strip()
CLIENT_CODE = (os.getenv("SMARTAPI_CLIENT_CODE") or os.getenv("ANGEL_CLIENT_CODE") or "").strip()
PIN = (os.getenv("SMARTAPI_PIN") or os.getenv("ANGEL_MPIN") or "").strip()
TOTP_SECRET = (os.getenv("SMARTAPI_TOTP_SECRET") or os.getenv("ANGEL_TOTP_SECRET") or "").strip()

# ---------------------------------------------------------
# 2. Logging & Nifty Option-Buyer Parameters
# ---------------------------------------------------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("NiftyAlgoV2")

IST = pytz.timezone("Asia/Kolkata")
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
})

NIFTY_SPOT_TOKEN = (os.getenv("NIFTY_SPOT_TOKEN") or "99926000").strip()
NIFTY_STRIKE_STEP = int(os.getenv("NIFTY_STRIKE_STEP", "50"))
ITM_OFFSET_POINTS = int(os.getenv("ITM_OFFSET_POINTS", "200"))
SL_PREMIUM_PCT = float(os.getenv("SL_PREMIUM_PCT", "7.0"))
TARGET_PREMIUM_PCT = float(os.getenv("TARGET_PREMIUM_PCT", "16.0"))
ALLOW_OFF_MARKET_TEST = os.getenv("ALLOW_OFF_MARKET_TEST", "true").lower() in ("1", "true", "yes")


def send_telegram(message: str, max_retries: int = 3) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        msg = "V2_TG_STATUS | MISSING_CREDENTIALS"
        print(msg)
        logger.warning(msg)
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    chunks = [message[i : i + 3500] for i in range(0, len(message), 3500)] or [""]
    any_sent = False

    for chunk in chunks:
        sent_chunk = False
        for attempt in range(max_retries):
            try:
                r = SESSION.post(
                    url,
                    data={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "HTML"},
                    timeout=10,
                )
                status_line = f"V2_TG_STATUS | HTTP {r.status_code}"
                print(status_line)
                logger.info(status_line)
                r.raise_for_status()
                sent_chunk = True
                any_sent = True
                break
            except requests.RequestException as exc:
                err_line = f"V2_TG_STATUS | ERROR attempt={attempt + 1} err={exc}"
                print(err_line)
                logger.error(err_line)
                if attempt < max_retries - 1:
                    time.sleep(1 + attempt)
        if not sent_chunk:
            return False

    return any_sent


def initialize_smartapi():
    if not all([API_KEY, CLIENT_CODE, PIN, TOTP_SECRET]):
        logger.warning("SmartAPI credentials incomplete; running in alert/diagnostic check mode.")
        return None
    try:
        api = SmartConnect(api_key=API_KEY)
        totp = pyotp.TOTP(TOTP_SECRET).now()
        data = api.generateSession(CLIENT_CODE, PIN, totp)
        if data and data.get("status"):
            logger.info("SmartAPI session generated successfully.")
            return api
        logger.error(f"SmartAPI session failed: {data}")
        return None
    except Exception as exc:
        logger.exception(f"SmartAPI authentication exception: {exc}")
        return None


def fetch_candles(api, token: str, interval: str, days: int = 7) -> pd.DataFrame:
    if api is None:
        return pd.DataFrame()
    now_ist = dt.now(IST)
    payload = {
        "exchange": "NSE",
        "symboltoken": str(token),
        "interval": interval,
        "fromdate": (now_ist - timedelta(days=days)).strftime("%Y-%m-%d 09:15"),
        "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
    }
    try:
        res = api.getCandleData(payload)
        if not res or not res.get("status") or not res.get("data"):
            return pd.DataFrame()
        df = pd.DataFrame(res["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        return df.dropna().sort_values("timestamp").reset_index(drop=True)
    except Exception as exc:
        logger.error(f"Candle fetch failed ({interval}): {exc}")
        return pd.DataFrame()


def add_ema_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ema_9"] = ta.trend.ema_indicator(out["close"], window=9)
    out["ema_21"] = ta.trend.ema_indicator(out["close"], window=21)
    return out.dropna().reset_index(drop=True)


def get_itm_strike(spot_price: float, option_type: str, itm_points: int = ITM_OFFSET_POINTS, step: int = NIFTY_STRIKE_STEP) -> int:
    atm = int(round(spot_price / step) * step)
    if option_type == "CE":
        return atm - itm_points
    return atm + itm_points


def reject_by_option_chain(option_type: str, strike: int) -> tuple[bool, str]:
    """
    Option Chain is used ONLY to reject trades (never as a primary entry trigger).
    Customize with live chain/spread/liquidity checks if needed.
    """
    return False, "OC filter passed"


def evaluate_nifty_itm_setup(df_15m: pd.DataFrame, df_5m: pd.DataFrame):
    if df_15m.empty or len(df_15m) < 25 or df_5m.empty or len(df_5m) < 25:
        return None

    t15 = add_ema_features(df_15m)
    e5 = add_ema_features(df_5m)
    if len(t15) < 2 or len(e5) < 2:
        return None

    c15 = t15.iloc[-1]
    c5, p5 = e5.iloc[-1], e5.iloc[-2]

    trend_bullish = float(c15["close"]) > float(c15["ema_9"]) and float(c15["ema_9"]) > float(c15["ema_21"])
    trend_bearish = float(c15["close"]) < float(c15["ema_9"]) and float(c15["ema_9"]) < float(c15["ema_21"])

    entry_5m_ce = (
        float(c5["close"]) > float(c5["ema_9"])
        and float(c5["close"]) > float(c5["ema_21"])
        and (float(p5["ema_9"]) <= float(p5["ema_21"]) or float(p5["close"]) <= float(p5["ema_9"]))
    )
    entry_5m_pe = (
        float(c5["close"]) < float(c5["ema_9"])
        and float(c5["close"]) < float(c5["ema_21"])
        and (float(p5["ema_9"]) >= float(p5["ema_21"]) or float(p5["close"]) >= float(p5["ema_9"]))
    )

    spot = float(c5["close"])
    if trend_bullish and entry_5m_ce:
        strike = get_itm_strike(spot, "CE")
        return {"direction": "BUY CALL (CE)", "strike": strike, "spot": round(spot, 2)}
    if trend_bearish and entry_5m_pe:
        strike = get_itm_strike(spot, "PE")
        return {"direction": "BUY PUT (PE)", "strike": strike, "spot": round(spot, 2)}
    return None


def is_within_market_hours(now_ist: dt) -> bool:
    current_t = now_ist.time()
    return now_ist.weekday() < 5 and dtime(9, 15) <= current_t <= dtime(15, 30)


def execute_nifty_v2():
    top_hit = "V2_TOP_LEVEL_HIT | nifty_algo_v2.py started"
    print(top_hit)
    logger.info(top_hit)

    now_ist = dt.now(IST)
    now_str = now_ist.strftime("%I:%M %p | %d-%b-%Y")

    if not is_within_market_hours(now_ist) and not ALLOW_OFF_MARKET_TEST:
        logger.info("Outside market hours and ALLOW_OFF_MARKET_TEST is false.")
        return

    send_telegram(
        f"⚡ <b>Nifty Algo V2 Active</b>\n"
        f"<code>{html.escape(now_str)}</code>\n"
        f"Mode: <b>ITM Option Buyer ({ITM_OFFSET_POINTS} pts)</b> | 15m Trend + 5m Entry/Exit\n"
        f"Risk/Reward (Premium): <b>SL {SL_PREMIUM_PCT}%</b> | <b>Target {TARGET_PREMIUM_PCT}%</b>"
    )

    api = initialize_smartapi()
    df_15m = fetch_candles(api, NIFTY_SPOT_TOKEN, "FIFTEEN_MINUTE", days=7)
    df_5m = fetch_candles(api, NIFTY_SPOT_TOKEN, "FIVE_MINUTE", days=5)

    signal = evaluate_nifty_itm_setup(df_15m, df_5m)
    if not signal:
        send_telegram(
            f"📊 <b>Nifty Algo V2 Status:</b> No fresh ITM CE/PE setup at <code>{html.escape(now_str)}</code>."
        )
        return

    rejected, reason = reject_by_option_chain(signal["direction"], signal["strike"])
    if rejected:
        send_telegram(
            f"⛔ <b>Nifty Setup Rejected by OC:</b> {html.escape(signal['direction'])} "
            f"Strike <code>{signal['strike']}</code> | Reason: {html.escape(reason)}"
        )
        return

    send_telegram(
        f"🎯 <b>NIFTY ITM OPTION SIGNAL</b>\n"
        f"<code>{html.escape(now_str)}</code>\n"
        f"<b>Action:</b> {html.escape(signal['direction'])}\n"
        f"<b>ITM Strike:</b> <code>{signal['strike']}</code> | <b>Spot:</b> {signal['spot']}\n"
        f"<b>Premium SL:</b> -{SL_PREMIUM_PCT}% | <b>Premium Target:</b> +{TARGET_PREMIUM_PCT}%"
    )


if __name__ == "__main__":
    execute_nifty_v2()
