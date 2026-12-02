import concurrent.futures
from datetime import datetime, time as dtime, timedelta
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

# Load Environment / Local Secrets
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

API_KEY = os.getenv("SMARTAPI_KEY") or os.getenv("SMARTAPI_API_KEY") or os.getenv("ANGEL_API_KEY")
CLIENT_CODE = os.getenv("SMARTAPI_CLIENT_CODE") or os.getenv("ANGEL_CLIENT_CODE")
PIN = os.getenv("SMARTAPI_PIN") or os.getenv("ANGEL_MPIN")
TOTP_SECRET = os.getenv("SMARTAPI_TOTP_SECRET") or os.getenv("ANGEL_TOTP_SECRET")
TELEGRAM_BOT_TOKEN = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()

BULL_RSI = 60.0
BEAR_RSI = 40.0
MIN_VOL_RATIO = 1.5
MAX_GAP_PCT = 1.2
MAX_WORKERS = 3
REQUEST_DELAY = 0.35

ENFORCE_MARKET_HOURS = False       # False = After close aur off-hours mein bhi chalega
ALLOW_AFTER_CLOSE_DATA = True      # True = 15:30 ke baad 15:30 tak ka closing data lega
MARKET_CLOSE_TIME = dtime(15, 30)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("FnOOption15MScreener")

IST = pytz.timezone("Asia/Kolkata")
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
})


def send_telegram_alert(message, bypass_time_check=True, max_retries=3):
    now_dt = datetime.now(IST)
    logger.info(message.replace("\n", " | "))
    if not bypass_time_check and now_dt.time() > MARKET_CLOSE_TIME:
        return
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("Telegram token/chat_id missing; skipping alert.")
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    chunks = [message[i : i + 3500] for i in range(0, len(message), 3500)] or [""]
    for chunk in chunks:
        for attempt in range(max_retries):
            try:
                r = SESSION.post(
                    url,
                    data={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "HTML"},
                    timeout=10,
                )
                r.raise_for_status()
                break
            except requests.RequestException as exc:
                if attempt == max_retries - 1:
                    logger.error(f"Telegram send error: {exc}")
                time.sleep(1 + attempt)


def get_session_label(now_dt: datetime) -> str:
    if now_dt.weekday() >= 5:
        return "WEEKEND / LAST CLOSE DATA"
    if now_dt.time() > MARKET_CLOSE_TIME:
        return "AFTER-CLOSE DATA"
    if now_dt.time() < dtime(9, 15):
        return "PRE-MARKET / PREV CLOSE DATA"
    return "LIVE MARKET DATA"


def get_effective_todate(now_dt: datetime) -> str:
    if ALLOW_AFTER_CLOSE_DATA and now_dt.time() > MARKET_CLOSE_TIME:
        capped = now_dt.replace(
            hour=MARKET_CLOSE_TIME.hour,
            minute=MARKET_CLOSE_TIME.minute,
            second=0,
            microsecond=0,
        )
        return capped.strftime("%Y-%m-%d %H:%M")
    return now_dt.strftime("%Y-%m-%d %H:%M")


def is_market_open():
    if not ENFORCE_MARKET_HOURS:
        return True
    now = datetime.now(IST).time()
    return dtime(9, 15) <= now <= MARKET_CLOSE_TIME


def fetch_dynamic_fno_universe():
    urls = [
        "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json",
        "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json",
    ]
    for url in urls:
        try:
            r = SESSION.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            r.raise_for_status()
            df = pd.DataFrame(r.json())
            needed = {"exch_seg", "name", "symbol", "token"}
            if not needed.issubset(df.columns):
                continue
            nfo_names = set(df.loc[df["exch_seg"].eq("NFO"), "name"].dropna().astype(str))
            eq = df[
                df["exch_seg"].eq("NSE")
                & df["symbol"].astype(str).str.endswith("-EQ")
                & df["name"].astype(str).isin(nfo_names)
            ].drop_duplicates("symbol")
            return [{"symbol": str(r.symbol), "token": str(r.token)} for r in eq.itertuples()]
        except Exception as exc:
            logger.warning(f"ScripMaster fetch failed from {url}: {exc}")
    return []


def initialize_smartapi():
    if not all([API_KEY, CLIENT_CODE, PIN, TOTP_SECRET]):
        logger.error("Missing SmartAPI credentials.")
        return None
    try:
        api = SmartConnect(api_key=API_KEY)
        data = api.generateSession(CLIENT_CODE, PIN, pyotp.TOTP(TOTP_SECRET).now())
        if data and data.get("status"):
            return api
        logger.error(f"SmartAPI login rejected: {data}")
    except Exception as exc:
        logger.exception(f"Authentication failed: {exc}")
    return None


def fetch_15min_data(api, token, days=12):
    """Fetch enough 15m candles (days=12) for reliable 200 EMA even after holidays/close."""
    now = datetime.now(IST)
    payload = {
        "exchange": "NSE",
        "symboltoken": str(token),
        "interval": "FIFTEEN_MINUTE",
        "fromdate": (now - timedelta(days=days)).strftime("%Y-%m-%d 09:15"),
        "todate": get_effective_todate(now),
    }
    try:
        res = api.getCandleData(payload)
        if not res or not res.get("status") or not res.get("data"):
            return None
        df = pd.DataFrame(res["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        for c in ["open", "high", "low", "close", "volume"]:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df.dropna().sort_values("timestamp")
    except Exception as exc:
        logger.debug(f"15m candle fetch error for token {token}: {exc}")
        return None


def evaluate_realtime_setup(api, stock):
    time.sleep(REQUEST_DELAY)
    df = fetch_15min_data(api, stock["token"])
    if df is None or len(df) < 205:
        return None

    df["rsi"] = ta.momentum.rsi(df["close"], 14)
    df["roc"] = ta.momentum.roc(df["close"], 12)
    df["ema_200"] = ta.trend.ema_indicator(df["close"], 200)
    df["vol_sma"] = df["volume"].rolling(20).mean()
    df["session_date"] = df["timestamp"].dt.date
    df = df.dropna(subset=["rsi", "roc", "ema_200", "vol_sma"])

    if len(df) < 6:
        return None

    curr = df.iloc[-1]
    today_rows = df[df["session_date"] == curr["session_date"]]
    previous_day_rows = df[df["session_date"] < curr["session_date"]]

    if today_rows.empty or previous_day_rows.empty:
        return None

    today_open = float(today_rows.iloc[0]["open"])
    previous_close = float(previous_day_rows.iloc[-1]["close"])
    gap_percent = (today_open - previous_close) / previous_close * 100

    vol_sma_val = float(curr["vol_sma"]) if pd.notna(curr["vol_sma"]) and float(curr["vol_sma"]) > 0 else 1.0
    vol_ratio = float(curr["volume"]) / vol_sma_val

    recent_high = float(df["high"].iloc[-5:-1].max())
    recent_low = float(df["low"].iloc[-5:-1].min())

    bullish = (
        curr["close"] > curr["ema_200"]
        and curr["rsi"] >= BULL_RSI
        and curr["roc"] > 0
        and vol_ratio >= MIN_VOL_RATIO
        and curr["close"] > recent_high
    )
    bearish = (
        curr["close"] < curr["ema_200"]
        and curr["rsi"] <= BEAR_RSI
        and curr["roc"] < 0
        and vol_ratio >= MIN_VOL_RATIO
        and curr["close"] < recent_low
    )

    if abs(gap_percent) > MAX_GAP_PCT or not (bullish or bearish):
        return None

    entry = float(curr["close"])
    stop = float(curr["low"] if bullish else curr["high"])
    risk = abs(entry - stop)
    if risk <= 0:
        return None

    target = entry + risk * 2 if bullish else entry - risk * 2
    clean_sym = str(stock["symbol"]).removesuffix("-EQ")
    return {
        "Symbol": clean_sym,
        "Live_LTP": round(entry, 2),
        "Gap_%": round(gap_percent, 2),
        "RSI_15M": round(float(curr["rsi"]), 2),
        "ROC_15M": round(float(curr["roc"]), 2),
        "VolRatio": round(vol_ratio, 2),
        "SL_Price": round(stop, 2),
        "Target_Price": round(target, 2),
        "Option_Action": "BUY CALL (CE)" if bullish else "BUY PUT (PE)",
    }


def main():
    if not is_market_open():
        logger.info("Market closed.")
        return
    api = initialize_smartapi()
    if not api:
        send_telegram_alert("❌ <b>F&amp;O Option 15M Screener:</b> SmartAPI login failed.")
        return
    universe = fetch_dynamic_fno_universe()
    if not universe:
        send_telegram_alert("❌ <b>F&amp;O Option 15M Screener:</b> Failed to fetch F&amp;O universe.")
        return

    now_dt = datetime.now(IST)
    now_str = now_dt.strftime("%I:%M %p | %d-%b-%Y")
    session_lbl = get_session_label(now_dt)

    send_telegram_alert(
        f"⚡ <b>F&amp;O Option 15M ({html.escape(session_lbl)}):</b> Scanning {len(universe)} F&amp;O stocks at <code>{html.escape(now_str)}</code>..."
    )

    matches = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(evaluate_realtime_setup, api, s) for s in universe]
        for future in concurrent.futures.as_completed(futures):
            try:
                result = future.result()
                if result:
                    matches.append(result)
            except Exception as exc:
                logger.error(f"Worker error: {exc}")

    if matches:
        print(pd.DataFrame(matches).to_string(index=False))
        lines = [
            f"🎯 <b>F&amp;O OPTION 15M REPORT ({html.escape(session_lbl)})</b>\n<code>{html.escape(now_str)}</code>\n"
        ]
        for item in matches:
            lines.append(
                f"<b>Stock:</b> {html.escape(item['Symbol'])} | <b>Action:</b> {html.escape(item['Option_Action'])}\n"
                f"<b>LTP:</b> ₹{item['Live_LTP']} | <b>Gap:</b> {item['Gap_%']}% | <b>Vol:</b> {item['VolRatio']}x\n"
                f"<b>RSI:</b> {item['RSI_15M']} | <b>ROC:</b> {item['ROC_15M']}% | <b>SL:</b> ₹{item['SL_Price']} | <b>Tgt 1:2:</b> ₹{item['Target_Price']}\n"
                f"-----------------------------------"
            )
        send_telegram_alert("\n".join(lines))
    else:
        send_telegram_alert(
            f"📊 <b>F&amp;O Option 15M ({html.escape(session_lbl)}):</b> Scanned {len(universe)} F&amp;O stocks at <code>{html.escape(now_str)}</code>. No strict setup matched."
        )


if __name__ == "__main__":
    main()
