import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
STATE_FILE = BASE_DIR / "seen.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TelegramChannelMonitor/1.0)"
}
FORM_RE = re.compile(
    r"https?://(?:docs\.google\.com/forms/(?:d/e/[^/]+/(?:viewform|formResponse)|d/[^\s\"']+)|forms\.gle/[A-Za-z0-9_-]+)[^\s\"'<>]*",
    re.IGNORECASE,
)
INTERVAL_RE = re.compile(
    r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)\s*[-–—]\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)"
)


def load_json(path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def normalize_interval(text):
    m = INTERVAL_RE.search(text or "")
    if not m:
        return None
    h1, m1, h2, m2 = map(int, m.groups())
    return f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"


def fetch_posts(channel):
    url = f"https://t.me/s/{channel}"
    response = requests.get(url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    found = []

    for node in soup.select(".tgme_widget_message"):
        text_node = node.select_one(".tgme_widget_message_text")
        message_text = text_node.get_text(" ", strip=True) if text_node else ""
        links = [a.get("href", "") for a in node.select("a[href]")]
        links += FORM_RE.findall(message_text)
        forms = list(dict.fromkeys(
            link for link in links
            if "docs.google.com/forms" in link or "forms.gle/" in link
        ))
        date_node = node.select_one("a.tgme_widget_message_date")
        post_url = date_node.get("href", "") if date_node else ""
        if not post_url:
            data_post = node.get("data-post", "")
            post_url = f"https://t.me/{data_post}" if data_post else url
        interval = normalize_interval(message_text)

        for form_url in forms:
            found.append({
                "key": f"{post_url}|{form_url}",
                "post_url": post_url,
                "form_url": form_url,
                "interval": interval,
                "text": message_text,
            })
    return found


def main():
    cfg = load_json(CONFIG_FILE, {})
    channel = str(cfg.get("channel", "")).strip().lstrip("@")
    if not channel:
        raise SystemExit("В config.json не указан channel")

    interval = max(10, int(cfg.get("check_interval_seconds", 20)))
    duration = max(60, int(cfg.get("duration_minutes", 120))) * 60
    allowed = set(cfg.get("time_intervals", []))
    state = load_json(STATE_FILE, {"seen": []})
    seen = set(state.get("seen", []))
    deadline = time.monotonic() + duration
    new_count = 0

    print(f"Мониторинг канала: https://t.me/{channel}", flush=True)
    print(f"Длительность: {duration // 60} минут; интервал: {interval} сек.", flush=True)
    print("Режим: поиск и вывод ссылок; формы не заполняются и не отправляются.", flush=True)

    while time.monotonic() < deadline:
        try:
            posts = fetch_posts(channel)
            for item in posts:
                if item["key"] in seen:
                    continue
                seen.add(item["key"])
                new_count += 1
                print("\n=== НАЙДЕНА НОВАЯ ФОРМА ===", flush=True)
                print("Время UTC:", datetime.now(timezone.utc).isoformat(timespec="seconds"), flush=True)
                print("Ссылка:", item["form_url"], flush=True)
                print("Публикация:", item["post_url"], flush=True)
                print("Интервал:", item["interval"] or "не распознан", flush=True)
                if allowed and item["interval"] and item["interval"] not in allowed:
                    print("Примечание: интервал отсутствует в списке config.json", flush=True)
                print("Текст:", item["text"][:800], flush=True)

            # Keep state bounded so the repository file does not grow forever.
            state["seen"] = list(seen)[-2000:]
            STATE_FILE.write_text(
                json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(
                f"Проверка завершена. Новых ссылок за запуск: {new_count}. "
                f"Осталось примерно {max(0, int(deadline - time.monotonic())) // 60} мин.",
                flush=True,
            )
        except requests.RequestException as exc:
            print(f"[ОШИБКА TELEGRAM] {exc}", flush=True)
        except Exception as exc:
            print(f"[ОШИБКА] {type(exc).__name__}: {exc}", flush=True)

        time.sleep(min(interval, max(1, deadline - time.monotonic())))

    print(f"\nМониторинг завершён. Новых ссылок: {new_count}.", flush=True)


if __name__ == "__main__":
    main()
