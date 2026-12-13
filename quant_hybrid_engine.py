from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime as dt
import html
import logging
import os
import re
import time
import pandas as pd
import pytz
import requests
import ta
import yfinance as yf

# Load Environment / Secrets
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
                        os.environ[k.strip()] = v.strip().strip('"').strip("'")
            break

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

logging.getLogger("yfinance").setLevel(logging.CRITICAL)
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("MomentumQuantScreener")

IST = pytz.timezone("Asia/Kolkata")
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
})

# Technical & Scan Settings
MAX_STOCKS = int(os.getenv("FULL_MARKET_MAX_STOCKS", "0"))
BATCH_SIZE = max(25, int(os.getenv("SCREENER_BATCH_SIZE", "150")))
MIN_AVG_VOLUME_20D = float(os.getenv("MIN_AVG_VOLUME_20D", "100000"))
MIN_PRICE = float(os.getenv("MIN_STOCK_PRICE", "50.0"))
MIN_VOL_RATIO = float(os.getenv("MIN_VOL_RATIO", "1.2"))
MAX_REPORT_STOCKS = max(0, int(os.getenv("MAX_REPORT_STOCKS", "30")))

# Swing-Specific Technical Settings
REQUIRE_ABOVE_200EMA = os.getenv("REQUIRE_ABOVE_200EMA", "true").strip().lower() in {"1", "true", "yes", "on"}
MAX_DIST_FROM_52W_HIGH_PCT = float(os.getenv("MAX_DIST_FROM_52W_HIGH_PCT", "20.0"))
MAX_STRETCH_ABOVE_EMA9_PCT = float(os.getenv("MAX_STRETCH_ABOVE_EMA9_PCT", "6.0"))
ENFORCE_STRETCH_FILTER = os.getenv("ENFORCE_STRETCH_FILTER", "false").strip().lower() in {"1", "true", "yes", "on"}

# Fundamental Filter Settings
MIN_MCAP_CR = float(os.getenv("MIN_MCAP_CR", "10000.0"))          # Market Cap > 10,000 Cr
MIN_PE = float(os.getenv("MIN_PE", "20.0"))                        # Stock P/E > 20
MIN_ROCE_OR_ROE = float(os.getenv("MIN_ROCE_OR_ROE", "15.0"))      # ROCE > 15% OR ROE > 15%
MAX_DEBT_TO_EQUITY = float(os.getenv("MAX_DEBT_TO_EQUITY", "0.01"))  # Debt to Equity <= 0.01
FUNDAMENTAL_WORKERS = max(2, int(os.getenv("FUNDAMENTAL_WORKERS", "8")))

NON_EQUITY_PATTERN = re.compile(
    r"(BEES|ETF|LIQUID|IETF|GOLD|SILVER|GILT|NIFTY|BANK|CONSUM|MOM50|MID150|SML250|ITETF|FINI)",
    re.IGNORECASE,
)


def send_telegram(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not message:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    blocks = message.split("\n-----------------------------------\n")
    chunks = []
    current = ""

    for idx, block in enumerate(blocks):
        piece = block if idx == len(blocks) - 1 else f"{block}\n-----------------------------------"
        if len(piece) > 3500:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(piece), 3500):
                chunks.append(piece[i : i + 3500])
            continue

        if len(current) + len(piece) + 1 > 3500:
            chunks.append(current)
            current = piece
        else:
            current = f"{current}\n{piece}" if current else piece

    if current:
        chunks.append(current)

    for chunk in chunks:
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "HTML"}
        try:
            r = SESSION.post(url, data=payload, timeout=15)
            r.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("Telegram sendMessage failed: %s", exc)


def send_telegram_document(file_path, caption=""):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID or not os.path.exists(file_path):
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
    try:
        with open(file_path, "rb") as doc:
            files = {"document": doc}
            data = {"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000], "parse_mode": "HTML"}
            r = SESSION.post(url, data=data, files=files, timeout=30)
            r.raise_for_status()
    except Exception as exc:
        logger.warning("Telegram sendDocument failed: %s", exc)


def fetch_clean_nse_universe():
    url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    try:
        r = SESSION.get(url, timeout=30)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, list) or not data:
            logger.warning("Empty or invalid scrip master payload.")
            return []

        df = pd.DataFrame(data)
        if not {"exch_seg", "symbol"}.issubset(df.columns):
            logger.warning("Missing expected columns in scrip master.")
            return []

        eq = df[
            df["exch_seg"].astype(str).eq("NSE")
            & df["symbol"].astype(str).str.endswith("-EQ")
            & ~df["symbol"].astype(str).str.contains(r"\$|TEST|NIFTY|BANKNIFTY", regex=True, case=False)
            & ~df["symbol"].astype(str).str.endswith(("-BE", "-BZ", "-SM", "-ST"))
        ].copy()

        eq = eq.drop_duplicates(subset=["symbol"]).sort_values("symbol")
        clean_symbols = []
        for row in eq.itertuples():
            sym = str(row.symbol).removesuffix("-EQ").strip()
            name = str(getattr(row, "name", "") or "").strip()
            if NON_EQUITY_PATTERN.search(sym) or (name and NON_EQUITY_PATTERN.search(name)):
                continue
            clean_symbols.append(sym)

        if MAX_STOCKS > 0:
            clean_symbols = clean_symbols[:MAX_STOCKS]

        return clean_symbols
    except Exception as exc:
        logger.warning("Failed to fetch NSE universe: %s", exc)
        return []


def _extract_symbol_df(batch_data, yf_symbol, is_single_ticker):
    if batch_data is None or batch_data.empty:
        return pd.DataFrame()

    if is_single_ticker:
        df = batch_data.copy()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]
        return df

    if isinstance(batch_data.columns, pd.MultiIndex):
        lvl0 = batch_data.columns.get_level_values(0)
        lvl1 = batch_data.columns.get_level_values(1)
        if yf_symbol in lvl0:
            return batch_data[yf_symbol].copy()
        if yf_symbol in lvl1:
            return batch_data.xs(yf_symbol, level=1, axis=1).copy()
        return pd.DataFrame()

    return batch_data.copy()


def _normalize_ohlcv(df):
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = [str(col[0]).strip().lower() for col in out.columns]
    else:
        out.columns = [str(col).strip().lower() for col in out.columns]

    required = {"close", "high", "volume"}
    if not required.issubset(out.columns):
        return pd.DataFrame()

    for col in ["open", "high", "low", "close", "volume"]:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["close", "high", "volume"])
    if "low" in out.columns:
        out = out.dropna(subset=["low"])
    return out


def _evaluate_technical(symbol, df):
    min_bars = 205 if REQUIRE_ABOVE_200EMA else 55
    if df.empty or len(df) < min_bars:
        return None

    avg_vol_20 = float(df["volume"].tail(20).mean())
    if avg_vol_20 < MIN_AVG_VOLUME_20D:
        return None

    df = df.copy()
    df["rsi"] = ta.momentum.rsi(df["close"], window=14)
    df["roc"] = ta.momentum.roc(df["close"], window=12)
    df["ema_9"] = ta.trend.ema_indicator(df["close"], window=9)
    df["ema_21"] = ta.trend.ema_indicator(df["close"], window=21)
    df["ema_50"] = ta.trend.ema_indicator(df["close"], window=50)
    df["ema_200"] = ta.trend.ema_indicator(df["close"], window=200)
    df["vol_sma"] = df["volume"].rolling(20).mean()

    df = df.dropna(subset=["close", "high", "volume", "rsi", "roc", "ema_9", "ema_21", "ema_50", "ema_200", "vol_sma"])
    if len(df) < 2:
        return None

    c = df.iloc[-1]
    p = df.iloc[-2]

    ltp = float(c["close"])
    if ltp < MIN_PRICE:
        return None

    ema_9_c, ema_21_c, ema_50_c, ema_200_c = (
        float(c["ema_9"]),
        float(c["ema_21"]),
        float(c["ema_50"]),
        float(c["ema_200"]),
    )
    ema_9_p, ema_21_p = float(p["ema_9"]), float(p["ema_21"])

    # Swing trend filter: above 200 EMA when enabled
    if REQUIRE_ABOVE_200EMA and ltp <= ema_200_c:
        return None

    # 52-week (~252 trading sessions) high proximity check
    high_window = df["high"].tail(252)
    high_52w = float(high_window.max()) if not high_window.empty else ltp
    dist_52w_pct = ((high_52w - ltp) / high_52w * 100.0) if high_52w > 0 else 0.0
    if dist_52w_pct > MAX_DIST_FROM_52W_HIGH_PCT:
        return None

    stretch_ema9_pct = ((ltp - ema_9_c) / ema_9_c * 100.0) if ema_9_c > 0 else 0.0
    prev_high = float(p["high"])
    is_fresh_breakout = ltp > prev_high

    if ENFORCE_STRETCH_FILTER and (not is_fresh_breakout) and stretch_ema9_pct > MAX_STRETCH_ABOVE_EMA9_PCT:
        return None

    rsi = float(c["rsi"])
    roc = float(c["roc"])
    vol = int(float(c["volume"]))
    vol_sma = max(float(c["vol_sma"]), 1.0)
    vol_ratio = vol / vol_sma

    if vol_ratio < MIN_VOL_RATIO:
        return None

    good_quality = (
        ltp > ema_50_c
        and ema_21_c >= ema_50_c
        and 60.0 <= rsi <= 78.0
        and roc >= 2.0
    )

    movement_reasons = []
    if roc > 0.0 and rsi <= 82.0:
        if is_fresh_breakout and vol_ratio >= 1.5 and rsi >= 60.0:
            movement_reasons.append("🔥 High Conviction Breakout")
        elif is_fresh_breakout and vol_ratio >= MIN_VOL_RATIO and rsi >= 58.0:
            movement_reasons.append("📈 Breakout Continuation")

        if ema_9_p <= ema_21_p and ema_9_c > ema_21_c and rsi >= 56.0:
            movement_reasons.append("⚡ 9/21 EMA Crossover")

        if vol_ratio >= 2.0 and ltp > ema_21_c and roc >= 3.0:
            movement_reasons.append("💥 Volume Surge")

    if not good_quality and not movement_reasons:
        return None

    categories = []
    if good_quality:
        categories.append("🏆 Good Quality")
    if movement_reasons:
        categories.append("⚡ Movement")

    detail_parts = list(movement_reasons)
    if good_quality:
        detail_parts.append("Trend above 50EMA")
    if REQUIRE_ABOVE_200EMA:
        detail_parts.append("Above 200EMA")
    if dist_52w_pct <= 5.0:
        detail_parts.append("Near 52W High")
    elif (not is_fresh_breakout) and abs(stretch_ema9_pct) <= 2.5:
        detail_parts.append("Near 9EMA Pullback")

    return {
        "Symbol": symbol,
        "Category": " + ".join(categories),
        "LTP": round(ltp, 2),
        "Dist_52WH_%": round(dist_52w_pct, 1),
        "Setups": ", ".join(detail_parts),
        "RSI": round(rsi, 1),
        "ROC_%": round(roc, 1),
        "Vol_Ratio": round(vol_ratio, 2),
        "Volume": vol,
    }


def _pick_statement_value(df, candidate_keys):
    if df is None or df.empty:
        return None
    normalized_map = {str(idx).strip().lower().replace(" ", ""): idx for idx in df.index}
    for key in candidate_keys:
        clean_key = key.strip().lower().replace(" ", "")
        if clean_key in normalized_map:
            series = df.loc[normalized_map[clean_key]].dropna()
            if not series.empty:
                try:
                    return float(series.iloc[0])
                except (TypeError, ValueError):
                    continue
    return None


def _fetch_and_check_fundamentals(tech_item):
    symbol = tech_item["Symbol"]
    yf_symbol = f"{symbol}.NS"
    try:
        ticker = yf.Ticker(yf_symbol)
        info = ticker.info or {}

        # 1. Market Cap > 10,000 Cr (1 Cr = 1e7 INR)
        mcap_raw = info.get("marketCap")
        if mcap_raw is None:
            return None
        mcap_cr = float(mcap_raw) / 1e7
        if mcap_cr <= MIN_MCAP_CR:
            return None

        # 2. Stock P/E > 20
        pe_raw = info.get("trailingPE")
        if pe_raw is None:
            return None
        pe_val = float(pe_raw)
        if pe_val <= MIN_PE:
            return None

        # 3. Debt to Equity <= 0.01 (Yahoo returns D/E in %, e.g., 1.0 = 0.01 ratio)
        de_raw = info.get("debtToEquity")
        total_debt = info.get("totalDebt")
        if de_raw is not None:
            de_val = float(de_raw)
            de_ratio = 0.0 if de_val == 0.0 else (de_val / 100.0)
        elif total_debt is not None and float(total_debt) == 0.0:
            de_ratio = 0.0
        else:
            return None

        if de_ratio > MAX_DEBT_TO_EQUITY:
            return None

        # 4. ROCE > 15% OR ROE > 15%
        roe_raw = info.get("returnOnEquity")
        roe_pct = float(roe_raw) * 100.0 if roe_raw is not None else None

        roce_raw = info.get("returnOnCapitalEmployed")
        roce_pct = float(roce_raw) * 100.0 if roce_raw is not None else None

        if roce_pct is None:
            try:
                fin = ticker.financials
                bs = ticker.balance_sheet
                ebit = _pick_statement_value(fin, ["EBIT", "Operating Income"])
                tot_assets = _pick_statement_value(bs, ["Total Assets"])
                curr_liab = _pick_statement_value(bs, ["Current Liabilities", "Total Current Liabilities"])
                curr_liab = curr_liab if curr_liab is not None else 0.0
                if ebit is not None and tot_assets is not None and (tot_assets - curr_liab) > 0:
                    roce_pct = (ebit / (tot_assets - curr_liab)) * 100.0
            except Exception:
                pass

        pass_roce = (roce_pct is not None) and (roce_pct > MIN_ROCE_OR_ROE)
        pass_roe = (roe_pct is not None) and (roe_pct > MIN_ROCE_OR_ROE)
        if not (pass_roce or pass_roe):
            return None

        enriched = dict(tech_item)
        enriched["MCap_Cr"] = round(mcap_cr, 1)
        enriched["PE"] = round(pe_val, 1)
        enriched["ROCE_%"] = round(roce_pct, 1) if roce_pct is not None else "N/A"
        enriched["ROE_%"] = round(roe_pct, 1) if roe_pct is not None else "N/A"
        enriched["D_E"] = round(de_ratio, 4)
        return enriched
    except Exception as exc:
        logger.warning("Fundamental check failed for %s: %s", symbol, exc)
        return None


def execute_master_scan():
    symbols = fetch_clean_nse_universe()
    if not symbols:
        logger.warning("No NSE symbols fetched; aborting scan.")
        return

    now_dt = dt.now(IST)
    now_str = now_dt.strftime("%I:%M %p | %d-%b-%Y")

    send_telegram(
        f"⚡ <b>Engine Active:</b> Scanning {len(symbols)} NSE equity stocks in batches of {BATCH_SIZE} "
        f"at <code>{html.escape(now_str)}</code>..."
    )

    tech_candidates = []
    total_batches = (len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE
    download_period = "400d" if REQUIRE_ABOVE_200EMA else "150d"

    for batch_idx in range(total_batches):
        batch_syms = symbols[batch_idx * BATCH_SIZE : (batch_idx + 1) * BATCH_SIZE]
        yf_tickers = [f"{s}.NS" for s in batch_syms]
        is_single = len(yf_tickers) == 1

        try:
            batch_data = yf.download(
                yf_tickers,
                period=download_period,
                interval="1d",
                group_by="ticker",
                progress=False,
                threads=True,
                auto_adjust=False,
            )
        except Exception as exc:
            logger.warning("Batch %d/%d download failed: %s", batch_idx + 1, total_batches, exc)
            continue

        for symbol in batch_syms:
            try:
                yf_symbol = f"{symbol}.NS"
                raw_df = _extract_symbol_df(batch_data, yf_symbol, is_single)
                clean_df = _normalize_ohlcv(raw_df)
                result = _evaluate_technical(symbol, clean_df)
                if result:
                    tech_candidates.append(result)
            except Exception as exc:
                logger.warning("Error evaluating %s: %s", symbol, exc)
                continue

        if batch_idx < total_batches - 1:
            time.sleep(0.5)

    logger.info("Technical candidates found: %d. Checking fundamentals...", len(tech_candidates))

    matches = []
    if tech_candidates:
        with ThreadPoolExecutor(max_workers=FUNDAMENTAL_WORKERS) as executor:
            futures = [executor.submit(_fetch_and_check_fundamentals, item) for item in tech_candidates]
            for fut in as_completed(futures):
                res = fut.result()
                if res:
                    matches.append(res)

    if not matches:
        send_telegram(
            f"ℹ️ <b>Scan Complete:</b> Checked {len(tech_candidates)} technical hits; "
            f"0 stocks passed Fundamental Filters (MCap > {MIN_MCAP_CR:,.0f} Cr, P/E > {MIN_PE}, "
            f"ROCE/ROE > {MIN_ROCE_OR_ROE}%, D/E <= {MAX_DEBT_TO_EQUITY}) at <code>{html.escape(now_str)}</code>."
        )
        return

    def _rank(item):
        cat = item["Category"]
        if "Good Quality" in cat and "Movement" in cat:
            return (0, -item["Vol_Ratio"])
        if "Movement" in cat:
            return (1, -item["Vol_Ratio"])
        return (2, -item["RSI"])

    matches.sort(key=_rank)
    total_found = len(matches)
    report_matches = matches[:MAX_REPORT_STOCKS] if MAX_REPORT_STOCKS > 0 else matches

    lines = [
        f"📊 <b>TECH + FUNDAMENTAL SCAN REPORT</b> (Showing {len(report_matches)} of {total_found})\n"
        f"<code>{html.escape(now_str)}</code>\n"
    ]
    for m in report_matches:
        lines.append(
            f"<b>Stock:</b> {html.escape(m['Symbol'])} | <b>LTP:</b> ₹{m['LTP']} | <b>MCap:</b> ₹{m['MCap_Cr']:,.0f} Cr\n"
            f"<b>Bucket:</b> {html.escape(m['Category'])}\n"
            f"<b>Signal:</b> {html.escape(m['Setups'])}\n"
            f"<b>52W High Gap:</b> {m['Dist_52WH_%']}% | <b>P/E:</b> {m['PE']} | <b>ROCE:</b> {m['ROCE_%']}% | <b>ROE:</b> {m['ROE_%']}% | <b>D/E:</b> {m['D_E']}\n"
            f"<b>RSI:</b> {m['RSI']} | <b>ROC:</b> {m['ROC_%']}% | <b>Volx:</b> {m['Vol_Ratio']}x | <b>Vol:</b> {m['Volume']:,}\n"
            f"-----------------------------------"
        )
    send_telegram("\n".join(lines))

    excel_filename = f"Quant_Screener_{now_dt.strftime('%Y%m%d_%H%M%S')}.xlsx"
    try:
        cols = [
            "Symbol", "Category", "LTP", "Dist_52WH_%", "MCap_Cr", "PE", "ROCE_%", "ROE_%", "D_E",
            "Setups", "RSI", "ROC_%", "Vol_Ratio", "Volume"
        ]
        report_df = pd.DataFrame(matches)[cols]
        report_df.to_excel(excel_filename, index=False)
        send_telegram_document(excel_filename, caption=f"📁 <b>Excel Report ({total_found} stocks):</b> ({now_str})")
    except Exception as exc:
        logger.warning("Excel report generation/upload failed: %s", exc)
    finally:
        if os.path.exists(excel_filename):
            try:
                os.remove(excel_filename)
            except OSError:
                pass


if __name__ == "__main__":
    execute_master_scan()
