import os
import time
import json
import re
import sqlite3
from datetime import datetime
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
WATCH_URL = os.getenv("WATCH_URL")
INTERVAL = int(os.getenv("INTERVAL_SECONDS") or "60")
FORMAT_FILTER = [x.strip().lower() for x in (os.getenv("FORMAT_FILTER") or "").split(",") if x.strip()]

DB_PATH = "subscribers.db"
STATE_FILE = "state.json"  # состояние по строкам (доступно/места)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/122.0 Safari/537.36"
}

def die(msg: str):
    raise SystemExit(msg)

def tg_api(method: str, payload: dict, timeout=25):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    r = requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()

def send_message(chat_id: int, text: str):
    # Убираем markdown/HTML — просто текст
    try:
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True
        })
    except Exception:
        # если юзер заблокировал бота/ошибка — просто молчим
        pass

def init_db():
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS subscribers (
                chat_id INTEGER PRIMARY KEY,
                added_at TEXT NOT NULL
            )
        """)
        con.commit()

def add_subscriber(chat_id: int):
    with sqlite3.connect(DB_PATH) as con:
        con.execute(
            "INSERT OR IGNORE INTO subscribers(chat_id, added_at) VALUES (?, ?)",
            (chat_id, datetime.now().isoformat(timespec="seconds"))
        )
        con.commit()

def remove_subscriber(chat_id: int):
    with sqlite3.connect(DB_PATH) as con:
        con.execute("DELETE FROM subscribers WHERE chat_id = ?", (chat_id,))
        con.commit()

def list_subscribers() -> list[int]:
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("SELECT chat_id FROM subscribers").fetchall()
        return [r[0] for r in rows]

def fetch_updates(offset: int | None):
    # long polling
    payload = {"timeout": 40}
    if offset is not None:
        payload["offset"] = offset
    return tg_api("getUpdates", payload, timeout=55)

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
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state: dict):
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

def broadcast(text: str):
    subs = list_subscribers()
    for cid in subs:
        send_message(cid, text)
        time.sleep(0.2)  # анти-спам пауза

def handle_command(chat_id: int, text: str):
    t = (text or "").strip().lower()

    if t.startswith("/start"):
        add_subscriber(chat_id)
        msg = (
            "🤖 CISIA Watcher активирован ✅\n\n"
            f"🔁 Проверка: каждые {INTERVAL} сек\n"
            f"📡 Формат: {', '.join(FORMAT_FILTER) if FORMAT_FILTER else 'Все'}\n\n"
            "Я напишу, когда ОТКРОЮТСЯ МЕСТА (POSTI DISPONIBILI / AVAILABLE SEATS).\n"
            "Чтобы отключить уведомления: /stop\n"
            "Проверить статус: /status"
        )
        send_message(chat_id, msg)

    elif t.startswith("/stop"):
        remove_subscriber(chat_id)
        send_message(chat_id, "🔕 Ок, отключил уведомления. Если снова нужно — /start")

    elif t.startswith("/status"):
        subs = list_subscribers()
        send_message(chat_id, f"📌 Подписчиков сейчас: {len(subs)}\nURL: {WATCH_URL}")

    else:
        # можно не отвечать, чтобы не засорять
        pass

def main():
    if not BOT_TOKEN:
        die("TELEGRAM_BOT_TOKEN пустой")
    if not WATCH_URL:
        die("WATCH_URL пустой")

    init_db()

    # стартовое объявление (только тебе не нужно, но можно всем не слать)
    print("Service started:", datetime.now().isoformat(timespec="seconds"))
    print("WATCH_URL:", WATCH_URL)
    print("FORMAT_FILTER:", FORMAT_FILTER)

    offset = None
    prev = load_state()

    last_check = 0.0

    while True:
        # 1) читаем команды
        try:
            data = fetch_updates(offset)
            if data.get("ok") and data.get("result"):
                for upd in data["result"]:
                    offset = upd["update_id"] + 1
                    msg = upd.get("message") or upd.get("edited_message")
                    if not msg:
                        continue
                    chat = msg.get("chat", {})
                    chat_id = chat.get("id")
                    text = msg.get("text", "")
                    if isinstance(chat_id, int) and text:
                        handle_command(chat_id, text)
        except Exception:
            # если Telegram временно глючит — просто продолжим
            pass

        # 2) мониторим CISIA по таймеру
        now = time.time()
        if now - last_check >= INTERVAL:
            last_check = now
            try:
                html = fetch_html(WATCH_URL)
                rows = extract_rows(html)

                cur = {}
                opened_messages = []

                for r in rows:
                    key = r["key"]
                    cur[key] = {"available": r["available"], "seats": r["seats"]}

                    old = prev.get(key, {"available": False, "seats": 0})
                    old_avail = bool(old.get("available", False))
                    old_seats = int(old.get("seats", 0))

                    opened = False
                    diff = 0

                    if (not old_avail) and r["available"]:
                        opened = True
                        diff = r["seats"] if r["seats"] > 0 else 0
                    elif old_avail and r["available"] and r["seats"] > old_seats:
                        opened = True
                        diff = r["seats"] - old_seats

                    if opened:
                        plus = f" (+{diff})" if diff > 0 else ""
                        opened_messages.append(
                            "🎟️ ОТКРЫЛИСЬ МЕСТА!\n\n"
                            f"📍 Город: {r['city']}\n"
                            f"🏛️ Университет: {r['university']}\n"
                            f"🧾 Формат: {r['format']}\n"
                            f"📅 Дата: {r['date']}\n"
                            f"✅ Мест (SEATS/POSTI): {r['seats_raw']}{plus}\n\n"
                            f"🔗 {WATCH_URL}\n"
                            "⚡ Заходи и бронируй сразу!"
                        )

                if opened_messages:
                    # отправим все события
                    for m in opened_messages:
                        broadcast(m)

                prev = cur
                save_state(prev)

            except Exception:
                # Не спамим ошибками всем — лучше молча
                pass

        time.sleep(0.2)

if __name__ == "__main__":
    main()