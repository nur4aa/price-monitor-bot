"""
Price monitor: следит за прайсами в публичных Telegram-каналах
и присылает в группу изменения цен.

Как работает (по шагам):
  1. fetch_posts()   — скачивает веб-версию канала t.me/s/<канал> (несколько страниц)
  2. parse_post()    — вытаскивает из текста поста пары «товар → цена»
  3. diff()          — сравнивает с прошлым запуском (state.json)
  4. send()          — бот пишет изменения в группу
  5. state.json      — сохраняется, чтобы завтра было с чем сравнивать
"""

import html
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

# ─────────────────────────── настройки ───────────────────────────

CHANNELS = [c.strip() for c in os.getenv(
    "CHANNELS", "mostovoyshopp,INNOVAtechnologykg").split(",") if c.strip()]
def _clean_token(raw):
    """Достаём токен вида 123456:ABC… даже если вставили весь URL, «bot…» или пробелы."""
    m = re.search(r"(\d{6,}:[A-Za-z0-9_-]{30,})", raw or "")
    return m.group(1) if m else (raw or "").strip()


BOT_TOKEN = _clean_token(os.getenv("BOT_TOKEN", ""))
CHAT_ID = re.sub(r"[^\d-]", "", os.getenv("CHAT_ID", ""))
STATE_FILE = os.getenv("STATE_FILE", "state.json")
MAX_PAGES = int(os.getenv("MAX_PAGES", "6"))          # 1 страница ≈ 20 постов
SEND_NO_CHANGES = os.getenv("SEND_NO_CHANGES", "true").lower() == "true"
DRY_RUN = os.getenv("DRY_RUN", "").lower() == "true"  # печатать вместо отправки
BISHKEK = timezone(timedelta(hours=6))

# ─────────────────────────── 1. загрузка ───────────────────────────

HEADERS = {"User-Agent": "Mozilla/5.0 (price-monitor bot)"}


def fetch_page(channel, before=None):
    url = f"https://t.me/s/{channel}"
    if before:
        url += f"?before={before}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.text


def extract_posts(page_html):
    """Из HTML страницы достаём посты: {id: текст}."""
    soup = BeautifulSoup(page_html, "html.parser")
    posts = {}
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        post_id = int(msg["data-post"].split("/")[-1])
        text_el = msg.select_one("div.tgme_widget_message_text")
        if not text_el:
            continue
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        posts[post_id] = text_el.get_text()
    return posts


def fetch_posts(channel):
    """Скачиваем последние MAX_PAGES страниц канала (новые → старые)."""
    posts, before = {}, None
    for _ in range(MAX_PAGES):
        page = extract_posts(fetch_page(channel, before))
        new = {k: v for k, v in page.items() if k not in posts}
        if not new:
            break
        posts.update(new)
        before = min(new)
        time.sleep(1)  # вежливая пауза
    return posts

# ─────────────────────────── 2. разбор цен ───────────────────────────

# число: 1330 | 45.000 | 47 000 | 3,400  + валюта: $ | сом | с | c
NUM = r"(\d{1,3}(?:[ ., ]\d{3})+|\d+)"
PRICE_RE = re.compile(
    NUM + r"\s*(\$|сом\b|с(?![а-яё])|c(?![a-z]))", re.IGNORECASE)
PRICE_PREFIX_RE = re.compile(r"\$\s*" + NUM)                     # $1330
TRAILING_NUM_RE = re.compile(r"[-–—]\s*" + NUM + r"\s*$")        # «GTA 5 - 2.400»
DATE_RE = re.compile(r"^\s*\d{1,2}\.\d{1,2}\.\d{2,4}\s*$")
SEPARATOR_RE = re.compile(r"^[\s•·—–\-_=⠀]{5,}$")
OUT_OF_STOCK_RE = re.compile(r"\b(нету|нет в наличии|нет)\b", re.IGNORECASE)
SKIP_RE = re.compile(r"wa\.me|whatsapp|уточняйте|доставка|рассрочк|https?://",
                     re.IGNORECASE)

# Эмодзи, которые несут смысл (цвет товара) — их оставляем в ключе
MEANINGFUL_EMOJI = set("🧡💙🤍🖤💜💚💛❤🩶🩷🤎🔴🟠🟡🟢🔵🟣⚫⚪🟤")


def to_number(s):
    digits = re.sub(r"[ ., ]", "", s)
    return int(digits) if digits.isdigit() else None


def is_emoji(ch):
    return unicodedata.category(ch) in ("So", "Sk", "Cs") or 0x1F000 <= ord(ch) <= 0x1FAFF \
        or ch in "‍️⃣"


def clean_name(s):
    """Убираем мусор вокруг названия, оставляя смысловые эмодзи."""
    s = s.replace(" ", " ")
    s = "".join(ch for ch in s if not is_emoji(ch) or ch in MEANINGFUL_EMOJI)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s[-–—]+\s", " ", f" {s} ")        # «iPhone 17 256 - SiM» → без тире
    s = re.sub(r"\s+(от|from)\s*$", "", s.strip(), flags=re.IGNORECASE)
    s = s.strip(" -–—:.,*|/")
    if s.count("(") > s.count(")"):                  # «( eSIM» → «( eSIM)»
        s += ")"
    s = re.sub(r"\(\s*", "(", re.sub(r"\s*\)", ")", s))
    return s.strip()


def make_key(name):
    k = name.lower().replace("ё", "е")
    k = re.sub(r"[^\w\s/+.]", lambda m: m.group(0)
               if m.group(0) in MEANINGFUL_EMOJI else " ", k)
    return re.sub(r"\s+", " ", k).strip()


def find_price(line):
    """Ищем цену в строке. Возвращает (цена, валюта, строка_без_цены) или None."""
    matches = list(PRICE_RE.finditer(line))
    if matches:
        m = matches[-1]
        cur = "$" if m.group(2) == "$" else "сом"
        price = to_number(m.group(1))
        rest = line[:m.start()] + " " + line[m.end():]
        return price, cur, rest
    m = PRICE_PREFIX_RE.search(line)
    if m:
        return to_number(m.group(1)), "$", line[:m.start()] + " " + line[m.end():]
    m = TRAILING_NUM_RE.search(line)
    if m and len(re.sub(r"\D", "", m.group(1))) >= 4:   # «- 2.400» без валюты
        return to_number(m.group(1)), "сом", line[:m.start()]
    return None


def parse_post(text):
    """
    Разбиваем пост на блоки (по пустым строкам и разделителям ••••).
    В каждом блоке строки без цены ДО первой цены — это «заголовок»
    (например «18 pro 256gb e sim»), его приклеиваем к строкам с ценой
    («Burgundy 1330$» → «18 pro 256gb e sim Burgundy»).
    """
    items = []
    header, seen_price = [], False
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or SEPARATOR_RE.match(line):
            header, seen_price = [], False
            continue
        if DATE_RE.match(line) or SKIP_RE.search(line):
            continue
        found = find_price(line)
        if not found or found[0] is None or found[0] == 0:
            # «(2-Ремешка Кожа+Силикон)» под строкой с ценой — уточнение к ней
            if seen_price and items and line.startswith("(") and len(line) < 60:
                items[-1]["name"] += " " + clean_name(line)
                continue
            if not seen_price:
                h = clean_name(line)
                if h:
                    header.append(h)
            continue
        price, cur, rest = found
        seen_price = True
        available = not OUT_OF_STOCK_RE.search(rest)
        rest = OUT_OF_STOCK_RE.sub(" ", rest)
        name = clean_name(rest)
        full = " · ".join(header + ([name] if name else []))
        if not full:
            continue
        items.append({"name": full, "price": price, "cur": cur, "avail": available})
    return items


def parse_channel(posts):
    """Все товары канала: {ключ: {...}}. Одинаковые ключи нумеруем (#2, #3)."""
    result = {}
    for post_id in sorted(posts):
        for it in parse_post(posts[post_id]):
            key = make_key(it["name"])
            base, n = key, 2
            while key in result:
                key = f"{base} #{n}"
                n += 1
            it["post"] = post_id
            result[key] = it
    return result

# ─────────────────────────── 3. сравнение ───────────────────────────


def diff(old, new, fetched_posts):
    changes = {"down": [], "up": [], "new": [], "gone": [], "out": [], "back": []}
    for key, it in new.items():
        prev = old.get(key)
        if prev is None:
            changes["new"].append(it)
            continue
        if prev["price"] != it["price"] and prev["cur"] == it["cur"]:
            kind = "down" if it["price"] < prev["price"] else "up"
            changes[kind].append({**it, "old": prev["price"]})
        if prev.get("avail", True) and not it["avail"]:
            changes["out"].append(it)
        elif not prev.get("avail", True) and it["avail"]:
            changes["back"].append(it)
    for key, prev in old.items():
        # «убрали» — только если пост, где был товар, мы скачали и его там нет
        if key not in new and prev.get("post") in fetched_posts:
            changes["gone"].append(prev)
    return changes

# ─────────────────────────── 4. отправка ───────────────────────────


def fmt_price(p, cur):
    s = f"{p:,}".replace(",", " ")
    return f"{s}$" if cur == "$" else f"{s} с"


def link(channel, it):
    return f'<a href="https://t.me/{channel}/{it["post"]}">↗</a>'


def format_report(channel, ch):
    e = html.escape
    lines = []
    for it in ch["down"]:
        d = it["price"] - it["old"]
        lines.append(f'📉 {e(it["name"])}: {fmt_price(it["old"], it["cur"])} → '
                     f'<b>{fmt_price(it["price"], it["cur"])}</b> ({d:+,}) {link(channel, it)}'.replace(",", " "))
    for it in ch["up"]:
        d = it["price"] - it["old"]
        lines.append(f'📈 {e(it["name"])}: {fmt_price(it["old"], it["cur"])} → '
                     f'<b>{fmt_price(it["price"], it["cur"])}</b> ({d:+,}) {link(channel, it)}'.replace(",", " "))
    for it in ch["new"]:
        lines.append(f'🆕 {e(it["name"])}: {fmt_price(it["price"], it["cur"])} {link(channel, it)}')
    for it in ch["out"]:
        lines.append(f'🚫 нет в наличии: {e(it["name"])} {link(channel, it)}')
    for it in ch["back"]:
        lines.append(f'✅ снова в наличии: {e(it["name"])} {link(channel, it)}')
    for it in ch["gone"]:
        lines.append(f'🗑 убрали из прайса: {e(it["name"])} ({fmt_price(it["price"], it["cur"])})')
    return lines


def send(text):
    if DRY_RUN or not BOT_TOKEN:
        print("──── сообщение ────\n" + text + "\n")
        return
    for chunk in split_message(text):
        r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                          json={"chat_id": CHAT_ID, "text": chunk, "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=30)
        if not r.ok:
            print("Ошибка Telegram:", r.text, file=sys.stderr)
            r.raise_for_status()
        time.sleep(1)


def split_message(text, limit=4000):
    """У Telegram лимит 4096 символов — режем по строкам."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks

# ─────────────────────────── 5. главный сценарий ───────────────────────────


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def run(fetch=fetch_posts):
    state = load_state()
    today = datetime.now(BISHKEK).strftime("%d.%m.%Y")
    for channel in CHANNELS:
        try:
            posts = fetch(channel)
        except Exception as ex:  # канал недоступен — не ломаем всё
            send(f"⚠️ Не смог открыть @{html.escape(channel)}: {html.escape(str(ex))}")
            continue
        current = parse_channel(posts)
        previous = state.get(channel)

        if previous is None:
            send(f"👀 Начинаю следить за <b>@{channel}</b>\n"
                 f"Нашёл {len(current)} позиций в {len({i['post'] for i in current.values()})} прайс-постах. "
                 f"Изменения пришлю со следующей проверки.")
        else:
            ch = diff(previous, current, set(posts))
            lines = format_report(channel, ch)
            if lines:
                send(f"📊 <b>@{channel}</b> — изменения за {today}\n\n" + "\n".join(lines))
            elif SEND_NO_CHANGES:
                send(f"✔️ <b>@{channel}</b> — без изменений ({today})")

        if current:  # пустой результат (сбой парсинга) не затирает память
            state[channel] = current
    save_state(state)


if __name__ == "__main__":
    if not DRY_RUN and (not BOT_TOKEN or not CHAT_ID):
        sys.exit("Нужны переменные BOT_TOKEN и CHAT_ID (или DRY_RUN=true)")
    if not DRY_RUN:  # понятная ошибка, если токен неверный
        me = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=30)
        if not me.ok:
            sys.exit(f"Telegram не принял BOT_TOKEN (код {me.status_code}). "
                     f"Проверьте секрет: формат 1234567890:AAH… без слова bot и без пробелов. "
                     f"Длина того, что вставлено: {len(BOT_TOKEN)} символов, есть двоеточие: {':' in BOT_TOKEN}")
        print("Бот:", "@" + me.json()["result"]["username"], "| CHAT_ID:", CHAT_ID)
    run()
