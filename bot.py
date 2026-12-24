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

import repricing
import sheets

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
QUIET = os.getenv("QUIET", "").lower() == "true"      # тестовый запуск: ничего не слать в группу
REPRICE = os.getenv("REPRICE", "true").lower() == "true"  # менять E по правилу при изменении цены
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


LINK_RE = re.compile(r"t\.me/[\w]+/(\d+)")


def extract_posts(page_html, cats=None):
    """
    Из HTML страницы достаём посты: {id: текст}.
    Попутно собираем «оглавление»: ссылки вида t.me/канал/447 с подписью
    «Цены на Apple Watch» → cats[447] = «Apple Watch». Так бот знает категорию поста.
    """
    soup = BeautifulSoup(page_html, "html.parser")
    posts = {}
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        post_id = int(msg["data-post"].split("/")[-1])
        if cats is not None:  # ссылки в тексте и кнопки под постом
            for a in msg.select("a[href]"):
                m = LINK_RE.search(a["href"])
                label = clean_name(a.get_text(" "))
                label = re.sub(r"^(цены|прайс)\s+на\s+", "", label, flags=re.I).strip()
                if m and label and int(m.group(1)) != post_id and len(label) < 40:
                    cats.setdefault(int(m.group(1)), (post_id, label))
                    if cats[int(m.group(1))][0] < post_id:   # свежее оглавление важнее
                        cats[int(m.group(1))] = (post_id, label)
        text_el = msg.select_one("div.tgme_widget_message_text")
        if not text_el:
            continue
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        posts[post_id] = text_el.get_text()
    return posts


def fetch_posts(channel):
    """Скачиваем последние MAX_PAGES страниц канала (новые → старые).
    Возвращает (посты, категории постов)."""
    posts, cats, before = {}, {}, None
    for _ in range(MAX_PAGES):
        page = extract_posts(fetch_page(channel, before), cats)
        new = {k: v for k, v in page.items() if k not in posts}
        if not new:
            break
        posts.update(new)
        before = min(new)
        time.sleep(1)  # вежливая пауза
    return posts, {k: v[1] for k, v in cats.items()}

# ─────────────────────────── 2. разбор цен ───────────────────────────

PARSER_VERSION = 4  # меняется при доработке разбора → база пересчитывается без спама

# Доллары: 1330$ | 1,330$ (пробел как разделитель НЕ допускаем: «AirPods 4 120$» ≠ 4120$)
USD_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+|\d+)\s*\$")
# Сомы: 45.000с | 47 000c | 39.900 сом | 3,400 сом
SOM_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ ., ]\d{3})+|\d+)\s*(сом\b|с(?![а-яё])|c(?![a-z]))",
                    re.IGNORECASE)
NUM = r"(\d{1,3}(?:[ ., ]\d{3})+|\d+)"
PRICE_PREFIX_RE = re.compile(r"\$\s*(\d{1,3}(?:[.,]\d{3})+|\d+)")    # $1330
TRAILING_NUM_RE = re.compile(r"[-–—]\s*" + NUM + r"\s*$")        # «GTA 5 - 2.400»
MIN_PRICE = {"$": 5, "сом": 500}   # ниже — это не цена, а цифры из описания
DATE_RE = re.compile(r"^\s*\d{1,2}\.\d{1,2}\.\d{2,4}\s*$")
SEPARATOR_RE = re.compile(r"^[\s•·—–\-_=⠀]{5,}$")
OUT_OF_STOCK_RE = re.compile(r"\b(нету|нет в наличии|нет)\b", re.IGNORECASE)
SKIP_RE = re.compile(r"wa\.me|whatsapp|уточняйте|доставка|рассрочк|https?://|оригинальн|"
                     r"гаранти|mostovoyshop|innova|актуальн|технологии|под заказ", re.IGNORECASE)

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
    s = re.sub(r"[\u00a0*]", " ", s)
    s = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", " ", s)       # даты «02.11.26» меняются каждый день
    s = "".join(ch for ch in s if not is_emoji(ch) or ch in MEANINGFUL_EMOJI)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s[-–—]+\s", " ", f" {s} ")        # «iPhone 17 256 - SiM» → без тире
    s = re.sub(r"\s+(от|from)\s*$", "", s.strip(), flags=re.IGNORECASE)
    s = s.strip(" -–—:.,*|/·")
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
    matches = [(m, "$") for m in USD_RE.finditer(line)] + \
              [(m, "сом") for m in SOM_RE.finditer(line)]
    if matches:
        m, cur = max(matches, key=lambda x: x[0].end())   # самая правая цена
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


def _standalone(name):
    """«Venu 4 / 41m gold» — самостоятельное название; «Все цвета», «Black» — нет."""
    return bool(re.search(r"\d", name)) and len(name.split()) >= 2


ESIM_RE = re.compile(r"e[\s-]?sim|е[\s-]?сим|esim|электрон")
PHYS_RE = re.compile(r"физ|сим\s*\+\s*[eе]|sim\s*\+\s*e(?!sim\s*\+)|nano")


def parse_post(text):
    """
    Пост делится на блоки пустыми строками. Три уровня контекста:
      • раздел  — строка со стрелкой ⬇️ («Garmin Fenix 8 Pro series ⬇️») или блок
                  без цен («Физическая СИМ + е сим»). Действует до разделителя ••••;
      • заголовок блока — строки без цены в начале блока («18 pro 256gb e sim»);
      • промежуточная строка без цены внутри блока: если следующая цена без модели
        («Все цвета 1600$») — это её заголовок; если с моделью — уточнение
        к предыдущему товару («silver , black»).
    """
    items = []
    section, block_header, pending = [], [], []
    block_items_start = 0
    region_esim = False      # в этой части поста (до разделителя) заголовки были «e sim»

    def end_block():
        nonlocal block_header, pending, section, block_items_start
        if block_header and len(items) == block_items_start:   # блок без цен → раздел
            section = block_header[-2:]
        if pending and len(items) > block_items_start:          # хвост блока → уточнение
            items[-1]["name"] += " " + " ".join(pending)
        block_header, pending = [], []
        block_items_start = len(items)

    for raw in text.split("\n") + [""]:
        line = raw.strip()
        if not line:
            end_block()
            continue
        if SEPARATOR_RE.match(line):
            end_block()
            section = []
            region_esim = False
            continue
        if DATE_RE.match(line) or SKIP_RE.search(line):
            continue
        found = find_price(line)
        if not found or not found[0] or found[0] < MIN_PRICE[found[1]]:
            h = clean_name(line)
            if not h:
                continue
            # раздел по типу SIM («Физическая СИМ + е сим», «ЭЛЕКТРОННАЯ Esim + Esim»):
            # строка без цифр про SIM действует на все блоки ниже — до разделителя ••••/——
            sim_section = not re.search(r"\d", h) and re.search(r"сим|sim", h, re.I)
            if "⬇" in raw or sim_section:                       # явный раздел
                section, block_header, pending = [h], [], []
                continue
            in_block = len(items) > block_items_start
            if in_block and line.startswith("(") and len(line) < 60:
                items[-1]["name"] += " " + h                    # «(2 ремешка …)»
            elif in_block:
                pending.append(h)
            else:
                block_header.append(h)
            continue

        price, cur, rest = found
        available = not OUT_OF_STOCK_RE.search(rest)
        name = clean_name(OUT_OF_STOCK_RE.sub(" ", rest))
        if name.lower() in ("цена", "price", "стоимость"):
            name = ""
        if len(name) > 70:                                      # рекламный текст
            continue
        prefix = []
        if pending:
            if _standalone(name) and len(items) > block_items_start:
                items[-1]["name"] += " " + " ".join(pending)    # уточнение к прошлому
            else:
                prefix = pending
            pending = []
        parts = section + block_header + prefix + ([name] if name else [])
        joined = " ".join(parts).lower()
        if ESIM_RE.search(joined) or PHYS_RE.search(joined):
            region_esim = region_esim or (bool(ESIM_RE.search(" ".join(block_header + section).lower()))
                                          and not PHYS_RE.search(joined))
        elif region_esim and re.search(r"\b1[5-9]\b|duo", joined):
            parts = parts + ["(e sim)"]       # «18 pro 1tb burgundy» среди eSIM-блоков — тоже eSIM
        if not parts:
            continue
        items.append({"name": " · ".join(parts), "price": price, "cur": cur,
                      "avail": available})
    return items


def parse_channel(posts, cats=None):
    """Все товары канала: {ключ: {...}}. Одинаковые ключи нумеруем (#2, #3).
    cats — категория поста из оглавления («Apple Watch»), кладём в поле cat."""
    result, cats = {}, cats or {}
    for post_id in sorted(posts):
        for it in parse_post(posts[post_id]):
            if post_id in cats:
                it["cat"] = cats[post_id]
            key = make_key(it["name"])
            base, n = key, 2
            while key in result:
                key = f"{base} #{n}"
                n += 1
            it["post"] = post_id
            result[key] = it
    return result

# ─────────────────────────── 3. сравнение ───────────────────────────


def _core(name, n):
    """Последние n частей названия: «Физическая СИМ + е сим · 18 PM 256GB Black» → «18 pm 256gb black»."""
    segs = [s for s in name.split(" · ") if not re.fullmatch(r"[\d.]+", s.strip())]
    return make_key(" · ".join(segs[-n:])).replace(" ", "") if len(segs) >= n else None


def pair_renamed(old, new):
    """
    Магазин переоформил пост (поменял/убрал заголовок раздела) → названия у бота
    сменились, хотя товар тот же. Сшиваем «пропавший» и «появившийся» товар,
    если они в одном посте и совпадает ядро названия (без заголовков) — однозначно.
    Возвращает {новый_ключ: старый_ключ}.
    """
    gone = [k for k in old if k not in new]
    born = [k for k in new if k not in old]
    pairs = {}
    for n in (1, 2, 3):
        idx_old, idx_new = {}, {}
        for k in gone:
            if k in pairs.values():
                continue
            c = _core(old[k]["name"], n)
            if c:
                idx_old.setdefault((old[k]["post"], c), []).append(k)
        for k in born:
            if k in pairs:
                continue
            c = _core(new[k]["name"], n)
            if c:
                idx_new.setdefault((new[k]["post"], c), []).append(k)
        # «18 pm 256gb black» без заголовка ↔ «Физическая СИМ + е сим · 18 PM 256GB Black»
        for k in born:
            if k in pairs:
                continue
            full = make_key(" · ".join(s for s in new[k]["name"].split(" · ")
                                       if not re.fullmatch(r"[\d.]+", s.strip()))).replace(" ", "")
            for (post, c), ks in idx_old.items():
                if post == new[k]["post"] and c == full and len(ks) == 1 and ks[0] not in pairs.values():
                    pairs[k] = ks[0]
        for key, ks_new in idx_new.items():
            ks_old = idx_old.get(key, [])
            if len(ks_new) == 1 and len(ks_old) == 1 and ks_new[0] not in pairs \
                    and ks_old[0] not in pairs.values():
                pairs[ks_new[0]] = ks_old[0]
    return pairs


def diff(old, new, fetched_posts):
    changes = {"down": [], "up": [], "new": [], "gone": [], "out": [], "back": []}
    renamed = pair_renamed(old, new)
    for key, it in new.items():
        prev = old.get(key) or old.get(renamed.get(key))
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
        if key not in new and key not in renamed.values() and prev.get("post") in fetched_posts:
            changes["gone"].append(prev)
    return changes

# ─────────────────────────── 4. отправка ───────────────────────────


def fmt_price(p, cur):
    s = f"{p:,}".replace(",", " ")
    return f"{s}$" if cur == "$" else f"{s} с"


def link(channel, it):
    return f'<a href="https://t.me/{channel}/{it["post"]}">↗</a>'


def format_report(channel, ch, note=None):
    """note(item) → строка «у нас …» или None (если таблица не подключена)."""
    e = html.escape

    def tail(it):
        n = note(it) if note else None
        return f"\n      ↳ <i>{e(n)}</i>" if n else ""

    lines = []
    for kind, icon in (("down", "📉"), ("up", "📈")):
        for it in ch[kind]:
            d = it["price"] - it["old"]
            lines.append(f'{icon} {e(it["name"])}: {fmt_price(it["old"], it["cur"])} → '
                         f'<b>{fmt_price(it["price"], it["cur"])}</b> ({d:+,}) {link(channel, it)}'
                         .replace(",", " ") + tail(it))
    for it in ch["new"]:
        lines.append(f'🆕 {e(it["name"])}: {fmt_price(it["price"], it["cur"])} {link(channel, it)}' + tail(it))
    for it in ch["out"]:
        lines.append(f'🚫 нет в наличии: {e(it["name"])} {link(channel, it)}')
    for it in ch["back"]:
        lines.append(f'✅ снова в наличии: {e(it["name"])} {link(channel, it)}' + tail(it))
    for it in ch["gone"]:
        lines.append(f'🗑 убрали из прайса: {e(it["name"])} ({fmt_price(it["price"], it["cur"])})')
    return lines


def send(text):
    if QUIET:
        print("──── (тихий запуск, в группу не отправлено) ────\n" + text + "\n")
        return
    if DRY_RUN or not BOT_TOKEN:
        print("──── сообщение ────\n" + text + "\n")
        return
    for chunk in split_message(text):
        for attempt in range(4):                     # сеть иногда обрывается — пробуем ещё
            try:
                r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                                  json={"chat_id": CHAT_ID, "text": chunk, "parse_mode": "HTML",
                                        "disable_web_page_preview": True}, timeout=30)
                if r.ok:
                    break
                print("Ошибка Telegram:", r.status_code, r.text[:200], file=sys.stderr)
                if r.status_code < 500 and r.status_code != 429:
                    break                            # ошибка в самом сообщении — повтор не поможет
            except requests.RequestException as ex:
                print("Сеть Telegram:", ex, file=sys.stderr)
            time.sleep(3 * (attempt + 1))
        else:
            print("Сообщение так и не отправлено:", chunk[:120], file=sys.stderr)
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
    reparse = state.get("_meta", {}).get("parser") != PARSER_VERSION and \
        any(k != "_meta" for k in state)
    table, all_links, quiet_channels = None, {}, []
    if sheets.enabled():
        try:
            table = sheets.load()
            print(f"Таблица: {len(table['ours'])} наших позиций, ручных привязок: {len(table.get('overrides', {}))}")
        except Exception as ex:
            print("Не смог прочитать Google-таблицу:", ex, file=sys.stderr)
    for channel in CHANNELS:
        try:
            got = fetch(channel)
        except Exception as ex:  # канал недоступен — не ломаем всё
            send(f"⚠️ Не смог открыть @{html.escape(channel)}: {html.escape(str(ex))}")
            continue
        posts, cats = got if isinstance(got, tuple) else (got, {})
        current = parse_channel(posts, cats)
        previous = state.get(channel)
        note = None
        if table:
            links = sheets.link_items({channel: current}, table)
            all_links.update(links)
            key_of = {id(v): k for k, v in current.items()}
            note = lambda it: sheets.ours_note(
                it, links.get((channel, key_of.get(id(it)) or _key_by_name(current, it)), []),
                table.get("rate") or 88)

        if previous is not None and reparse:
            # разбор улучшился → названия поменялись; пересчитываем базу молча,
            # иначе бот прислал бы «всё новое / всё убрали»
            print(f"{channel}: парсер обновлён до v{PARSER_VERSION}, база пересчитана")
        elif previous is None:
            send(f"👀 Начинаю следить за <b>@{channel}</b>\n"
                 f"Нашёл {len(current)} позиций в {len({i['post'] for i in current.values()})} прайс-постах. "
                 f"Изменения пришлю со следующей проверки.")
        else:
            ch = diff(previous, current, set(posts))
            lines = format_report(channel, ch, note)
            if lines:
                send(f"📊 <b>@{channel}</b> — изменения за {today}\n\n" + "\n".join(lines))
            else:
                quiet_channels.append(channel)

        if current:  # пустой результат (сбой парсинга) не затирает память
            state[channel] = current
    if quiet_channels and SEND_NO_CHANGES:   # одно сообщение на все каналы
        send("✔️ Без изменений: " + ", ".join(f"@{c}" for c in quiet_channels) + f" ({today})")
    state["_meta"] = {"parser": PARSER_VERSION}
    done, check = [], []
    if table and REPRICE:
        try:
            done, check = repricing.run(state, table, all_links, send,
                                        quiet=QUIET or DRY_RUN, today=today)
        except Exception as ex:
            send(f"⚠️ Не смог обновить цены E в боевой: {html.escape(str(ex))[:300]}")
    save_state(state)
    if table and (done or check) and not (QUIET or DRY_RUN):
        try:
            now = datetime.now(BISHKEK).strftime("%d.%m.%Y %H:%M")
            sheets.post([{"sheet": "Журнал цен", "append": True, "header": [
                "Дата", "Наш товар", "SKU", "Было E, $", "Стало / по правилу, $", "Поставщик было, $",
                "Поставщик стало, $", "У кого мин.", "Действие"],
                "values": repricing.journal_rows(done, check, now)}])
        except Exception as ex:
            print("Журнал цен не записан:", ex, file=sys.stderr)
    if table:
        try:
            n = sheets.sync({k: v for k, v in state.items() if k in CHANNELS}, table, all_links)
            print(f"Google-таблица обновлена: {n} строк в «Сравнении»")
        except Exception as ex:
            send(f"⚠️ Не смог обновить Google-таблицу: {html.escape(str(ex))[:300]}")


def _key_by_name(items, it):
    """В отчёт попадают копии товаров (с полем old) — ищем ключ по названию и посту."""
    for k, v in items.items():
        if v["name"] == it["name"] and v["post"] == it["post"]:
            return k
    return None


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
