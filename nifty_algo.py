import os
from datetime import datetime
import pytz
import requests

IST = pytz.timezone("Asia/Kolkata")
token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")

print(f"CHECK START | Time: {now_str} | Token len: {len(token)} | Chat ID: {chat_id}", flush=True)

r = requests.post(
    f"https://api.telegram.org/bot{token}/sendMessage",
    json={"chat_id": chat_id, "text": f"15-line GitHub Actions check passed at {now_str}"},
    timeout=20,
)
print(f"TG RESPONSE | HTTP {r.status_code} | Body: {r.text}", flush=True)
