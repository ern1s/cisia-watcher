import os
import time
import re
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
WATCH_URL = os.getenv("WATCH_URL")
KEYWORDS = [k.strip() for k in (os.getenv("KEYWORDS") or "").split(",") if k.strip()]
INTERVAL = int(os.getenv("INTERVAL_SECONDS") or "60")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0 Safari/537.36"
    )
}

def die(msg: str):
    raise SystemExit(msg)

def send_telegram(text: str):
    if not BOT_TOKEN or not CHAT_ID:
        die("Ошибка: не заполнены TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID в .env")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True}
    r = requests.post(url, json=payload, timeout=20)
    r.raise_for_status()

def fetch_html(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.text

def extract_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(separator="\n")
    lines = [ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)

def find_keyword_hits(text: str):
    hits = []
    low = text.lower()
    for kw in KEYWORDS:
        if kw.lower() in low:
            hits.append(kw)
    return hits

def extract_available_seats(text: str):
    """
    Пытаемся вытащить число мест рядом с AVAILABLE SEATS / POSTI DISPONIBILI.
    Если не найдём число — вернём None.
    """
    patterns = [
        r"AVAILABLE\s+SEATS\D*(\d+)",
        r"POSTI\s+DISPONIBILI\D*(\d+)",
    ]
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                return None
    return None

def main():
    if not WATCH_URL:
        die("Ошибка: не заполнен WATCH_URL в .env (вставь ссылку на страницу со слотами)")

    print("✅ CISIA watcher запущен")
    print("URL:", WATCH_URL)
    print("Keywords:", KEYWORDS if KEYWORDS else "(нет)")
    print("Interval:", INTERVAL, "сек.")
    print("Нажми Ctrl+C чтобы остановить.\n")

    last_state = None  # будем хранить состояние "есть места / нет мест"
    last_notified_at = 0  # защита от спама

    # стартовое сообщение
    send_telegram("✅ Мониторинг CISIA (CEnT@HOME/CASA) запущен. Сообщу, когда появятся места.")

    while True:
        try:
            html = fetch_html(WATCH_URL)
            text = extract_text(html)
            low = text.lower()

            # Проверяем, что это именно CEnT@HOME / CEnT@CASA (чтобы не ловить CEnT@UNI)
            is_home = ("cent@home" in low) or ("cent@casa" in low)

            # Ловим ключевые слова "места доступны"
            hits = find_keyword_hits(text) if KEYWORDS else []

            # Пытаемся вытащить конкретное число мест
            seats = extract_available_seats(text)

            # Считаем текущее состояние:
            # "available" если есть home и найден триггер, и (если удалось) seats > 0
            if is_home and hits:
                if seats is None:
                    state = "available_unknown_count"
                else:
                    state = "available" if seats > 0 else "not_available"
            else:
                state = "not_available"

            # Уведомляем только при переходе в "available..."
            if state.startswith("available") and last_state != state:
                now = time.time()
                # антиспам: не чаще 1 сообщения в 120 секунд
                if now - last_notified_at >= 120:
                    msg = [
                        "🚨 Появились места для CEnT@HOME / CEnT@CASA!",
                        f"🔎 Триггер: {', '.join(hits)}",
                    ]
                    if seats is not None:
                        msg.append(f"🎟️ Мест: {seats}")
                    msg.append(f"Ссылка: {WATCH_URL}")
                    send_telegram("\n".join(msg))
                    last_notified_at = now

            last_state = state

        except requests.HTTPError as e:
            # 403/429 → увеличь интервал
            try:
                send_telegram(f"⚠️ HTTP ошибка: {e}\nЕсли это 429/403 — увеличь INTERVAL_SECONDS.\nURL: {WATCH_URL}")
            except Exception:
                pass
        except Exception as e:
            try:
                send_telegram(f"⚠️ Ошибка мониторинга: {type(e).__name__}: {e}")
            except Exception:
                pass

        time.sleep(INTERVAL)

if __name__ == "__main__":
    main()