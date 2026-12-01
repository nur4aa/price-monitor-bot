"""
Связь бота с Google Таблицами (через Apps Script, см. apps_script.gs).

  load()            — наш ассортимент (B, E боевой таблицы) + ручные привязки
  link_items()      — какие наши товары соответствуют товарам конкурентов
  ours_note()       — строка «у нас 1 180$ — они дешевле на 50$» для отчёта
  sync()            — переписать листы «Позиции конкурентов», «Сравнение», цифры «Сводки»
"""
import collections
import json
import os
import re
from datetime import datetime, timedelta, timezone

import requests

from matcher import match

SHEETS_URL = os.getenv("SHEETS_URL", "").strip()
SHEETS_KEY = os.getenv("SHEETS_KEY", "").strip()
CH = {"mostovoyshopp": "Mostovoy", "INNOVAtechnologykg": "INNOVA"}
BISHKEK = timezone(timedelta(hours=6))


def enabled():
    return bool(SHEETS_URL and SHEETS_KEY)


def load():
    r = requests.get(SHEETS_URL, params={"key": SHEETS_KEY}, timeout=60)
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError:
        import re as _re
        title = _re.search(r"<title>(.*?)</title>", r.text, _re.S)
        raise RuntimeError(
            f"ответ не JSON: HTTP {r.status_code}, адрес {r.url.split('?')[0][:60]}…, "
            f"заголовок страницы: {title.group(1).strip()[:80] if title else r.text[:120]!r}; "
            f"сообщение скрипта: {_err_text(r.text)}; "
            f"URL кончается на /exec: {SHEETS_URL.rstrip('/').endswith('/exec')}, длина URL {len(SHEETS_URL)}")
    if "error" in data:
        raise RuntimeError(f"Apps Script: {data['error']}")
    return data


def _err_text(page):
    """Достаём текст ошибки со страницы Google «Error»."""
    import re as _re
    m = _re.search(r'class="errorMessage"[^>]*>(.*?)</div>', page, _re.S)
    body = m.group(1) if m else page.split("</style>")[-1]
    txt = _re.sub(r"<[^>]+>", " ", body)
    return _re.sub(r"\s+", " ", txt).strip()[:400]


def post(writes):
    """Записать листы через Apps Script (writes — как в sync)."""
    r = requests.post(SHEETS_URL, data=json.dumps({"key": SHEETS_KEY, "writes": writes}),
                      headers={"Content-Type": "application/json"}, timeout=120)
    r.raise_for_status()
    if "error" in r.text[:200]:
        raise RuntimeError(r.text[:200])


def usd(it, rate):
    return it["price"] if it["cur"] == "$" else round(it["price"] / rate)


def link_items(state, data):
    """{(канал, ключ): [(наш товар, уверенность), ...]} с учётом ручных привязок."""
    ours, overrides = data["ours"], data.get("overrides", {})
    by_name = {o["name"].lower(): o for o in ours}
    links = {}
    for ch, items in state.items():
        if ch.startswith("_"):
            continue
        for key, it in items.items():
            manual = overrides.get(f"{ch}|{key}")
            if manual:
                if manual.strip() in ("-", "—", "нет"):
                    links[(ch, key)] = []
                else:
                    names = [n.strip().lower() for n in manual.split("|")]
                    links[(ch, key)] = [(by_name[n], "вручную") for n in names if n in by_name]
                continue
            links[(ch, key)] = [(o, conf) for o, conf, _ in match(it, ours)]
    return links


def ours_note(it, linked, rate):
    """Короткая приписка к строке отчёта: сравнение с нашей ценой E."""
    if not linked:
        return "у нас: нет в ассортименте"
    with_price = [o for o, _ in linked if o.get("price")]
    if not with_price:
        return "у нас: есть, но без цены в E"
    their = usd(it, rate)
    parts = []
    for o in with_price[:2]:
        d = round(o["price"] - their)
        verdict = "они дешевле на" if d > 0 else ("мы дешевле на" if d < 0 else "одинаково")
        tail = f" {abs(d)}$" if d else ""
        name = o["name"] if len(with_price) > 1 else ""
        parts.append(f"{name + ': ' if name else ''}у нас {o['price']:,.0f}$ — {verdict}{tail}".replace(",", " "))
    more = f" (+ещё {len(with_price) - 2})" if len(with_price) > 2 else ""
    return "; ".join(parts) + more


def _short(n):
    parts = [p for p in n.split(" · ") if not re.fullmatch(r"[\d.]+", p.strip())]
    s = " · ".join(parts[-2:])
    return s if len(s) <= 60 else "…" + s[-58:]


def sync(state, data, links):
    rate = data.get("rate") or 88
    today = datetime.now(BISHKEK).strftime("%d.%m.%Y %H:%M")

    # ── «Позиции конкурентов»: всё, что есть у конкурентов ──
    pos = [["Канал", "Категория", "Товар у конкурента", "Цена", "Валюта", "Цена, $", "В наличии",
            "Наш товар (авто)", "Наш товар — ВРУЧНУЮ (точное название из столбца B боевой; «-» = не наш)",
            "Уверенность", "Ссылка", "ключ"]]
    rows = []
    for ch, items in state.items():
        if ch.startswith("_"):
            continue
        for key, it in items.items():
            linked = links.get((ch, key), [])
            auto = " | ".join(o["name"] for o, _ in linked)
            conf = ", ".join(sorted({c for _, c in linked}))
            manual = data.get("overrides", {}).get(f"{ch}|{key}", "")
            rows.append([CH.get(ch, ch), it.get("cat", ""), it["name"], it["price"], it["cur"],
                         usd(it, rate), "да" if it["avail"] else "нет", auto, manual, conf,
                         f"https://t.me/{ch}/{it['post']}", f"{ch}|{key}"])
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    # ручная привязка (столбец I) едет вместе со своим товаром — её прочитали в load()

    # ── «Сравнение»: наша цена E против минимума конкурентов ──
    best = collections.defaultdict(dict)
    cands = collections.defaultdict(lambda: collections.defaultdict(set))
    for (ch, key), linked in links.items():
        it = state[ch][key]
        for o, conf in linked:
            k = (conf in ("точно", "вручную"), -usd(it, rate))
            if it["avail"]:
                cands[o["row"]][ch].add(usd(it, rate))
            cur = best[o["row"]].get(ch)
            if cur is None or k > cur[0]:
                best[o["row"]][ch] = (k, it, conf, o)
    cmp_rows, counts = [], collections.Counter()
    for row, chans in best.items():
        o = next(iter(chans.values()))[3]
        e = o.get("price")
        vals = {ch: (usd(v[1], rate) if v[1]["avail"] else None) for ch, v in chans.items()}
        prices = [p for p in vals.values() if p is not None]
        mn = min(prices) if prices else None
        pct = round((e - mn) / mn, 3) if (e and mn) else ""
        if pct == "":
            status = "⚪ нет нашей цены" if mn else "⚪ нет в наличии у них"
        elif pct > 0.03:
            status = "🔴 мы дороже"
        elif pct < -0.03:
            status = "🟢 мы дешевле"
        else:
            status = "🟡 на уровне"
        counts[status[:1]] += 1
        conf = "точно" if all(v[2] in ("точно", "вручную") for v in chans.values()) else "проверить"
        notes = [f"{CH[c]}: несколько вариантов {min(s)}–{max(s)}$" for c, s in cands[row].items() if len(s) > 1]
        if notes:
            conf = "проверить — " + "; ".join(notes)
        g = lambda ch: chans.get(ch, (None, None, None, None))
        cmp_rows.append([o["name"], o["sku"], e or "", vals.get("mostovoyshopp", "") or "",
                         vals.get("INNOVAtechnologykg", "") or "", mn or "",
                         round(e - mn) if (e and mn) else "", pct, status, conf,
                         _short(g("mostovoyshopp")[1]["name"]) if g("mostovoyshopp")[1] else "",
                         _short(g("INNOVAtechnologykg")[1]["name"]) if g("INNOVAtechnologykg")[1] else ""])
    cmp_rows.sort(key=lambda r: (r[7] == "", -(r[7] or 0)))
    matched = sum(1 for v in links.values() if v)
    total = len(links)

    writes = [
        {"sheet": "Позиции конкурентов", "startRow": 1, "values": pos + rows, "clear": True},
        {"sheet": "Сравнение", "startRow": 2, "values": [[
            f"Обновлено {today}. Цены в сомах переведены в $ по курсу {rate:g}. 🔴 мы дороже >3% · "
            f"🟡 ±3% · 🟢 мы дешевле >3%. «проверить» — сопоставление неоднозначное."]]},
        {"sheet": "Сравнение", "startRow": 4, "values": cmp_rows, "clear": True},
        {"sheet": "Сводка", "startRow": 5, "col": 2, "values": [
            [total], [matched], [len(cmp_rows)], [counts["🔴"]], [counts["🟡"]], [counts["🟢"]],
            [counts["⚪"]], [sum(1 for r in cmp_rows if str(r[9]).startswith("проверить"))]]},
    ]
    r = requests.post(SHEETS_URL, data=json.dumps({"key": SHEETS_KEY, "writes": writes}),
                      headers={"Content-Type": "application/json"}, timeout=120)
    r.raise_for_status()
    if "error" in r.text:
        raise RuntimeError(r.text[:200])
    return len(cmp_rows)
