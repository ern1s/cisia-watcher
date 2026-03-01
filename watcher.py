import os
import time
import json
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
WATCH_URL = os.getenv("WATCH_URL")
INTERVAL = int(os.getenv("INTERVAL_SECONDS") or "60")

FORMAT_FILTER = [x.strip().lower() for x in (os.getenv("FORMAT_FILTER") or "").split(",") if x.strip()]

STATE_FILE = "state.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0 Safari/537.36"
}

def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True}, timeout=20)

def fetch_html(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=25, allow_redirects=True)
    r.raise_for_status()
    return r.text

def parse_int_safe(x: str) -> int:
    m = re.search(r"\d+", x or "")
    return int(m.group()) if m else 0

def is_available(state_text: str) -> bool:
    s = (state_text or "").lower()
    return ("available seats" in s) or ("posti disponibili" in s)

def make_key(fmt, uni, city, date, deadline):
    return " | ".join([fmt.strip(), uni.strip(), city.strip(), date.strip(), deadline.strip()])

def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def extract_rows(html: str):
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    if not table:
        return []

    rows = []
    for tr in table.find_all("tr"):
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(tds) < 8:
            continue

        fmt, uni, region, city, deadline, seats_raw, state_txt, date = tds[:8]

        if FORMAT_FILTER and fmt.strip().lower() not in FORMAT_FILTER:
            continue

        rows.append({
            "format": fmt,
            "university": uni,
            "city": city,
            "deadline": deadline,
            "seats_raw": seats_raw,
            "seats": parse_int_safe(seats_raw),
            "state": state_txt,
            "date": date,
            "available": is_available(state_txt),
            "key": make_key(fmt, uni, city, date, deadline),
        })

    return rows

def main():
    print("CISIA watcher started")

    start_time = datetime.now().strftime("%H:%M:%S")

    send_telegram(
        f"🤖 CISIA Watcher запущен\n\n"
        f"🕒 Время: {start_time}\n"
        f"🔁 Проверка: каждые {INTERVAL} сек\n"
        f"📡 Формат: {', '.join(FORMAT_FILTER) if FORMAT_FILTER else 'Все'}\n\n"
        f"Сообщу, как только ОТКРОЮТСЯ МЕСТА."
    )

    prev = load_state()

    while True:
        try:
            html = fetch_html(WATCH_URL)
            rows = extract_rows(html)

            now = {}

            for r in rows:
                key = r["key"]
                now[key] = {"available": r["available"], "seats": r["seats"]}

                old = prev.get(key, {"available": False, "seats": 0})

                opened = False
                diff = 0

                if not old["available"] and r["available"]:
                    opened = True
                    diff = r["seats"]

                elif old["available"] and r["available"] and r["seats"] > old["seats"]:
                    opened = True
                    diff = r["seats"] - old["seats"]

                if opened:
                    send_telegram(
                        "🎟️ ОТКРЫЛИСЬ МЕСТА!\n\n"
                        f"📍 {r['city']}\n"
                        f"🏛️ {r['university']}\n"
                        f"🧾 {r['format']}\n"
                        f"📅 {r['date']}\n"
                        f"🎟️ Мест: {r['seats_raw']} (+{diff})\n\n"
                        f"{WATCH_URL}"
                    )

            prev = now
            save_state(prev)

        except Exception as e:
            send_telegram(f"⚠️ Ошибка: {e}")

        time.sleep(INTERVAL)

if __name__ == "__main__":
    main()