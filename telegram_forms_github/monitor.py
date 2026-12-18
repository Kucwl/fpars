
import json
import re
import time
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup


# ==========================================
# НАСТРОЙКИ
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

CONFIG_FILE = BASE_DIR / "config.json"
SEEN_FILE = BASE_DIR / "seen.json"
SUBMITTED_FILE = BASE_DIR / "submitted.json"

UTC_PLUS_5 = timezone(timedelta(hours=5))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
}


# ==========================================
# РАБОТА С JSON
# ==========================================

def load_json(path, default):
    if not path.exists():
        return default

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


# ==========================================
# ПРОВЕРКА ВРЕМЕННЫХ ИНТЕРВАЛОВ
# ==========================================

def check_interval(dt, intervals):
    if not intervals:
        return True

    current = dt.hour * 60 + dt.minute

    for interval in intervals:
        try:
            start, end = interval.split("-")

            sh, sm = map(int, start.split(":"))
            eh, em = map(int, end.split(":"))

            start_minutes = sh * 60 + sm
            end_minutes = eh * 60 + em

            if start_minutes <= end_minutes:
                if start_minutes <= current <= end_minutes:
                    return True
            else:
                if current >= start_minutes or current <= end_minutes:
                    return True

        except ValueError:
            print("[CONFIG] Неверный интервал:", interval)

    return False


# ==========================================
# ПОИСК ССЫЛОК В TELEGRAM
# ==========================================

def extract_links(element):
    links = []

    for a in element.select("a[href]"):
        url = a.get("href", "")

        if "docs.google.com/forms/" in url:
            links.append(url)

    text = element.get_text(" ", strip=True)

    pattern = (
        r"https?://docs\.google\.com/forms/d/e/"
        r"[A-Za-z0-9_-]+/[^\s<>]+"
    )

    links.extend(re.findall(pattern, text))

    result = []

    for link in links:
        link = link.rstrip(".,;)")
        if link not in result:
            result.append(link)

    return result


def get_posts(channel):
    url = f"https://t.me/s/{channel}"

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=30
    )

    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    posts = []

    for post in soup.select(".tgme_widget_message"):
        content = post.select_one(
            ".tgme_widget_message_text"
        )

        date_element = post.select_one("time")

        if content is None or date_element is None:
            continue

        date_string = date_element.get("datetime")

        try:
            date = datetime.fromisoformat(
                date_string.replace("Z", "+00:00")
            )
        except (ValueError, AttributeError):
            continue

        links = extract_links(content)

        if not links:
            continue

        posts.append({
            "date": date,
            "text": content.get_text(" ", strip=True),
            "links": links
        })

    return posts


def post_hash(post):
    raw = (
        post["date"].isoformat()
        + post["text"]
        + "|".join(post["links"])
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


# ==========================================
# ПРОВЕРКА GOOGLE FORMS
# ==========================================

def get_form_id(url):
    match = re.search(
        r"/forms/d/e/([A-Za-z0-9_-]+)",
        url
    )

    return match.group(1) if match else None


def get_form_fields(soup):
    fields = []

    for element in soup.select(
        'input[name^="entry."], textarea[name^="entry."]'
    ):
        field_name = element.get("name")

        if not field_name:
            continue

        if field_name not in fields:
            fields.append(field_name)

    return fields


# ==========================================
# ОТПРАВКА ФОРМЫ
# ==========================================

def submit_form(form_id, full_name, telegram):
    form_url = (
        f"https://docs.google.com/forms/d/e/"
        f"{form_id}/viewform"
    )

    submit_url = (
        f"https://docs.google.com/forms/d/e/"
        f"{form_id}/formResponse"
    )

    session = requests.Session()

    print("[FORM] Открываю форму:", form_id)

    response = session.get(
        form_url,
        headers=HEADERS,
        timeout=30
    )

    response.raise_for_status()

    soup = BeautifulSoup(
        response.text,
        "html.parser"
    )

    fields = get_form_fields(soup)

    if len(fields) != 2:
        print("[ERROR] Ожидалось два поля.")
        print("[ERROR] Найдено:", fields)
        return False

    payload = {
        fields[0]: full_name,
        fields[1]: telegram,
        "fvv": "1",
        "draftResponse": "[null,null,null]",
        "pageHistory": "0"
    }

    print("[FORM] Найдены два поля.")
    print("[FORM] Отправляю тестовый ответ...")

    result = session.post(
        submit_url,
        data=payload,
        headers={
            **HEADERS,
            "Referer": form_url
        },
        timeout=30
    )

    result.raise_for_status()

    print("[FORM] HTTP:", result.status_code)
    print("[FORM] Запрос отправлен.")
    print("[FORM] Проверь ответ в Google Forms.")

    return True


# ==========================================
# ОСНОВНАЯ ПРОГРАММА
# ==========================================

def main():
    config = load_json(CONFIG_FILE, {})

    channel = config.get("channel", "fgymtes")
    interval = int(config.get("check_interval", 15))
    duration = int(config.get("duration", 120))

    intervals = config.get("time_intervals", [])

    full_name = config.get("full_name", "").strip()
    telegram = config.get("telegram", "").strip()

    allowed_forms = set(
        config.get("allowed_forms", [])
    )

    max_submissions = int(
        config.get("max_test_submissions", 1)
    )

    if not full_name or not telegram:
        raise ValueError(
            "Заполни full_name и telegram в config.json"
        )

    if not allowed_forms:
        raise ValueError(
            "Добавь ID разрешённой формы в allowed_forms"
        )

    seen = set(load_json(SEEN_FILE, []))
    submitted = load_json(SUBMITTED_FILE, [])

    if not isinstance(submitted, list):
        submitted = []

    print("=" * 55)
    print("TELEGRAM GOOGLE FORMS MONITOR")
    print("=" * 55)
    print("Канал:", channel)
    print("ФИО:", full_name)
    print("Telegram:", telegram)
    print("Интервалы:", intervals or "Все")
    print("Интервал проверки:", interval, "сек.")
    print("Продолжительность:", duration, "мин.")
    print("Разрешённые формы:", len(allowed_forms))
    print("Лимит отправок:", max_submissions)
    print("Уже отправлено:", len(submitted))
    print("=" * 55)

    end_time = time.monotonic() + duration * 60

    while time.monotonic() < end_time:

        try:
            posts = get_posts(channel)

            for post in posts:
                identifier = post_hash(post)

                if identifier in seen:
                    continue

                seen.add(identifier)

                local_date = post["date"].astimezone(
                    UTC_PLUS_5
                )

                if not check_interval(
                    local_date,
                    intervals
                ):
                    continue

                print("\n" + "=" * 55)
                print("НАЙДЕНА ПУБЛИКАЦИЯ С ФОРМОЙ")
                print(
                    "Дата:",
                    local_date.strftime("%d.%m.%Y %H:%M:%S")
                )
                print("Текст:", post["text"])

                for link in post["links"]:

                    form_id = get_form_id(link)

                    print("Ссылка:", link)

                    if not form_id:
                        print("[SKIP] Не удалось определить ID.")
                        continue

                    if form_id not in allowed_forms:
                        print("[SKIP] Форма не разрешена.")
                        continue

                    if form_id in submitted:
                        print("[SKIP] Эта форма уже отправлялась.")
                        continue

                    if len(submitted) >= max_submissions:
                        print("[LIMIT] Достигнут лимит отправок.")
                        continue

                    try:
                        success = submit_form(
                            form_id,
                            full_name,
                            telegram
                        )

                        if success:
                            submitted.append(form_id)

                            save_json(
                                SUBMITTED_FILE,
                                submitted
                            )

                            print("[SUCCESS] Ответ отправлен.")

                    except requests.RequestException as error:
                        print("[FORM ERROR]", error)

                    except Exception as error:
                        print("[FORM ERROR]", error)

            save_json(SEEN_FILE, sorted(seen))

        except requests.RequestException as error:
            print("[TELEGRAM ERROR]", error)

        except Exception as error:
            print("[ERROR]", error)

        time.sleep(interval)

    print("\nМониторинг завершён.")


if __name__ == "__main__":
    main()
