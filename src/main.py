import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

def load_config() -> dict:
    cfg = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config.txt")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip("\"'")
    return cfg


CFG = load_config()


def get(key: str, default=None) -> str:
    # приоритет: переменная окружения (запуск из GitHub) -> config.txt -> значение по умолчанию
    v = os.environ.get(key) or CFG.get(key) or default
    if v is None:
        sys.exit(f"Не задано: {key}. Заполни config.txt")
    return v


CHANNEL = get("CHANNEL").lstrip("@")
FULL_NAME = get("FULL_NAME")
TG_USERNAME = get("TG_USERNAME")
INTERVAL = get("INTERVAL")
LISTEN_MINUTES = int(get("LISTEN_MINUTES", "330"))
LOOKBACK_MINUTES = int(get("LOOKBACK_MINUTES", "30"))
POLL_SECONDS = int(get("POLL_SECONDS", "20"))

URL_RE = re.compile(r"https?://docs\.google\.com/forms/\S+")
INT_RE = re.compile(r"\d{1,2}[:.]\d{2}\s*[-–—−]\s*\d{1,2}[:.]\d{2}")
HEADERS = {"User-Agent": "Mozilla/5.0"}


def norm(s: str) -> str:
    s = re.sub(r"[–—−]", "-", s).replace(".", ":")
    return re.sub(r"\s+", "", s)


def fetch_posts():
    html = requests.get(f"https://t.me/s/{CHANNEL}", headers=HEADERS, timeout=20).text
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    for w in soup.select(".tgme_widget_message"):
        post_id = w.get("data-post")
        text_el = w.select_one(".tgme_widget_message_text")
        if not (post_id and text_el):
            continue
        t = w.select_one(".tgme_widget_message_date time")
        dt = datetime.fromisoformat(t["datetime"]) if t and t.get("datetime") else None
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        for a in text_el.find_all("a"):
            href, label = a.get("href", ""), a.get_text().strip()
            if not label or label.startswith("http"):
                a.replace_with(f" {href} ")
            else:  # ссылка спрятана под текстом, напр. под «17:30-18:30»
                a.replace_with(f" {label} {href} ")
        posts.append((post_id, dt, text_el.get_text()))
    return posts


def extract_links(text: str) -> dict:
    """Возвращает {нормализованный_интервал: ссылка}."""
    items = [(m.start(), "i", norm(m.group())) for m in INT_RE.finditer(text)]
    items += [(m.start(), "u", m.group().rstrip(").,")) for m in URL_RE.finditer(text)]
    items.sort(key=lambda x: (x[0], x[1]))
    result, current = {}, None
    for _, kind, value in items:
        if kind == "i":
            current = value
        elif current:
            result.setdefault(current, value)
            current = None  # ссылка без интервала («Просмотр записей») пропускается
    return result


def form_base(url: str) -> str:
    m = re.search(r"/forms/d/e/([\w-]+)", url)
    if not m:
        raise ValueError(f"Не ссылка формы: {url}")
    return f"https://docs.google.com/forms/d/e/{m.group(1)}"


def get_fields(base: str):
    html = requests.get(base + "/viewform", headers=HEADERS, timeout=20).text
    m = re.search(r"FB_PUBLIC_LOAD_DATA_\s*=\s*(.*?);\s*</script>", html, re.S)
    if not m:
        raise RuntimeError("Не удалось прочитать форму (нужен вход в Google?)")
    data = json.loads(m.group(1))
    return [(q[1] or "", q[4][0][0]) for q in data[1][1] if q[4]]


def submit(url: str) -> bool:
    base = form_base(url)
    fields = get_fields(base)
    name_id = user_id = None
    for title, eid in fields:
        t = title.lower()
        if "фио" in t or "фамил" in t:
            name_id = eid
        elif "ник" in t or "telegram" in t or "телеграм" in t:
            user_id = eid
    if name_id is None or user_id is None:  # запасной вариант: по порядку
        name_id, user_id = fields[0][1], fields[1][1]
    r = requests.post(
        base + "/formResponse",
        data={f"entry.{name_id}": FULL_NAME, f"entry.{user_id}": TG_USERNAME},
        headers=HEADERS,
        timeout=20,
    )
    ok = r.status_code == 200 and any(
        s in r.text
        for s in ("Ваш ответ записан", "Your response has been recorded", "ConfirmationMessage")
    )
    print("submit:", r.status_code, "OK" if ok else "НЕ подтверждено")
    return ok


def main() -> int:
    target = norm(INTERVAL)
    deadline = time.time() + LISTEN_MINUTES * 60
    seen = set()
    print(f"Слежу за t.me/s/{CHANNEL}, интервал {target}", flush=True)
    while time.time() < deadline:
        try:
            for pid, dt, text in fetch_posts():
                if (pid, text) in seen:
                    continue
                seen.add((pid, text))
                if dt and datetime.now(timezone.utc) - dt > timedelta(minutes=LOOKBACK_MINUTES):
                    continue  # старый пост
                url = extract_links(text).get(target)
                if url:
                    print("Нашёл ссылку в", pid, flush=True)
                    if submit(url):
                        return 0
                    print("Отправка не подтверждена, проверь вручную:", url, flush=True)
                    return 2
        except Exception as e:
            print("Ошибка:", e, flush=True)
        time.sleep(POLL_SECONDS)
    print("Время вышло, подходящего поста не было.")
    return 1


sys.exit(main())
