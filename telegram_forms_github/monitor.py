
import json
import re
import time
import hashlib
from pathlib import Path
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup


BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
SEEN_FILE = BASE_DIR / "seen.json"

UTC_PLUS_5 = timezone(timedelta(hours=5))


def load_json(path, default):
    if not path.exists():
        return default

    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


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


def check_interval(dt, intervals):
    if not intervals:
        return True

    minutes = dt.hour * 60 + dt.minute

    for interval in intervals:
        try:
            start, end = interval.split("-")

            sh, sm = map(int, start.split(":"))
            eh, em = map(int, end.split(":"))

            start_minutes = sh * 60 + sm
            end_minutes = eh * 60 + em

            if start_minutes <= end_minutes:
                if start_minutes <= minutes <= end_minutes:
                    return True
            else:
                if minutes >= start_minutes or minutes <= end_minutes:
                    return True

        except ValueError:
            print(f"[CONFIG] Неверный интервал: {interval}")

    return False


def get_posts(channel):
    url = f"https://t.me/s/{channel}"

    response = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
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


def main():
    config = load_json(CONFIG_FILE, {})

    channel = config.get("channel", "fgymtes")
    interval = int(config.get("check_interval", 15))
    duration = int(config.get("duration", 120))
    intervals = config.get("time_intervals", [])

    full_name = config.get("full_name", "")
    telegram = config.get("telegram", "")

    if not full_name or not telegram:
        raise ValueError(
            "Заполни full_name и telegram в config.json"
        )

    seen = set(load_json(SEEN_FILE, []))

    print("=" * 50)
    print("TELEGRAM FORMS MONITOR")
    print("=" * 50)
    print("Канал:", channel)
    print("ФИО:", full_name)
    print("Telegram:", telegram)
    print("Интервалы:", intervals or "Все")
    print("Проверка:", interval, "сек.")
    print("Продолжительность:", duration, "мин.")
    print("Отправка ответов: отключена")
    print("=" * 50)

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

                if not check_interval(local_date, intervals):
                    continue

                print("\n" + "=" * 50)
                print("НОВАЯ ПУБЛИКАЦИЯ С GOOGLE FORM")
                print("Дата:", local_date.strftime(
                    "%d.%m.%Y %H:%M:%S"
                ))
                print("Текст:", post["text"])

                for link in post["links"]:
                    print("Форма:", link)

                print("Статус: ссылка обнаружена, отправка отключена.")

            save_json(SEEN_FILE, sorted(seen))

        except requests.RequestException as error:
            print("[TELEGRAM ERROR]", error)

        except Exception as error:
            print("[ERROR]", error)

        time.sleep(interval)

    print("\nМониторинг завершён.")


if __name__ == "__main__":
    main()
