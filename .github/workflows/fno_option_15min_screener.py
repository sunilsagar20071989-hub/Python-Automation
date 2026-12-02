name: FnO Option 15M Screener

on:
  workflow_dispatch:
  schedule:
    - cron: '15 3 * * 1-5'    # 08:45 AM IST (Pre-market / Prev close check)
    - cron: '15 6 * * 1-5'    # 11:45 AM IST (Mid-morning scan)
    - cron: '15 9 * * 1-5'    # 02:45 PM IST (Afternoon scan)
    - cron: '15 10 * * 1-5'   # 03:45 PM IST (After-close market data scan)
    - cron: '15 11 * * 1-5'   # 04:45 PM IST (Evening / Post-close scan)

jobs:
  run-fno-option-15m:
    runs-on: ubuntu-latest
    timeout-minutes: 30

    env:
      SMARTAPI_KEY: ${{ secrets.SMARTAPI_KEY || secrets.SMARTAPI_API_KEY || secrets.ANGEL_API_KEY }}
      SMARTAPI_API_KEY: ${{ secrets.SMARTAPI_API_KEY || secrets.SMARTAPI_KEY || secrets.ANGEL_API_KEY }}
      SMARTAPI_CLIENT_CODE: ${{ secrets.SMARTAPI_CLIENT_CODE || secrets.ANGEL_CLIENT_CODE }}
      SMARTAPI_PIN: ${{ secrets.SMARTAPI_PIN || secrets.ANGEL_MPIN }}
      SMARTAPI_TOTP_SECRET: ${{ secrets.SMARTAPI_TOTP_SECRET || secrets.ANGEL_TOTP_SECRET }}
      ANGEL_API_KEY: ${{ secrets.ANGEL_API_KEY || secrets.SMARTAPI_API_KEY || secrets.SMARTAPI_KEY }}
      ANGEL_CLIENT_CODE: ${{ secrets.ANGEL_CLIENT_CODE || secrets.SMARTAPI_CLIENT_CODE }}
      ANGEL_MPIN: ${{ secrets.ANGEL_MPIN || secrets.SMARTAPI_PIN }}
      ANGEL_TOTP_SECRET: ${{ secrets.ANGEL_TOTP_SECRET || secrets.SMARTAPI_TOTP_SECRET }}
      TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
      TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}

    steps:
      - name: Checkout Repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.12'

      - name: Install Dependencies
        run: |
          python -m pip install --upgrade pip
          pip install smartapi-python pyotp pandas requests pytz ta python-dotenv

      - name: Run FnO Option 15M Screener
        run: |
          python3 -u fno_option_15min_screener.py
