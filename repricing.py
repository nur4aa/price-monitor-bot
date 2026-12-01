"""
Автообновление нашей цены E в боевой таблице: E = минимальная цена поставщика (Mostovoy / INNOVA) + 20$.

Когда срабатывает: только если у поставщиков ИЗМЕНИЛАСЬ минимальная цена по нашему товару
(по сравнению с прошлым запуском). Первый запуск лишь запоминает текущие минимумы.

Не меняем, а присылаем в группу на ручную проверку, если:
  • сопоставление неоднозначное («проверить»: нет типа SIM, несколько вариантов цены);
  • новая цена отличается от текущей E больше чем на 30% (похоже на ошибку разбора).

Пишет в боевую через Apps Script: только столбец E и только если название в B совпало.
Каждое изменение — в лист «Журнал цен» файла «Цены конкурентов» и в группу.
"""
import collections
import html
import json
import os
from datetime import datetime

import requests

import sheets

MARKUP = float(os.getenv("MARKUP_USD", "20"))     # наценка к цене поставщика, $
MAX_JUMP = 0.30                                   # больше — не меняем, просим проверить
CH = sheets.CH


def _key(o):
    return f'{o["sku"]}|{o["name"]}'


def targets(state, data, links):
    """По каждой нашей строке: минимальная цена поставщиков и надёжность сопоставления."""
    rate = data.get("rate") or 88
    per_row = collections.defaultdict(lambda: collections.defaultdict(list))
    ours_by_row = {}
    for (ch, key), linked in links.items():
        it = state.get(ch, {}).get(key)
        if not it:
            continue
        for o, conf in linked:
            ours_by_row[o["row"]] = o
            per_row[o["row"]][ch].append((sheets.usd(it, rate), conf, it))
    out = {}
    for row, chans in per_row.items():
        o = ours_by_row[row]
        avail = {ch: [x for x in xs if x[2]["avail"]] for ch, xs in chans.items()}
        prices = [p for xs in avail.values() for p, _, _ in xs]
        if not prices:
            continue
        mn = min(prices)
        who = sorted({CH.get(ch, ch) for ch, xs in avail.items() for p, _, _ in xs if p == mn})
        sure = all(c in ("точно", "вручную") for xs in chans.values() for _, c, _ in xs) and \
            all(len({p for p, _, _ in xs}) <= 1 for xs in avail.values())
        out[_key(o)] = {"row": row, "name": o["name"], "sku": o["sku"], "e": o.get("price"),
                        "min": mn, "who": ", ".join(who), "sure": sure}
    return out


def plan(prev, tg):
    """Что менять: (обновления, на проверку, новая память минимумов)."""
    updates, check, memory = [], [], dict(prev)
    for k, t in tg.items():
        old_min = prev.get(k)
        memory[k] = t["min"]
        if old_min is None or old_min == t["min"]:
            continue                                   # поставщик не менял цену — не трогаем
        new_e = round(t["min"] + MARKUP)
        info = {**t, "old_min": old_min, "new_e": new_e}
        if not t["sure"]:
            check.append({**info, "why": "сопоставление неоднозначное"})
        elif t["e"] and abs(new_e - t["e"]) / t["e"] > MAX_JUMP:
            check.append({**info, "why": f"скачок больше {MAX_JUMP:.0%}"})
        elif t["e"] != new_e:
            updates.append(info)
    return updates, check, memory


def write_e(updates):
    """Записать E в боевую через Apps Script. Возвращает список реально записанных строк."""
    body = {"key": sheets.SHEETS_KEY,
            "setE": [{"row": u["row"], "name": u["name"], "value": u["new_e"]} for u in updates]}
    r = requests.post(sheets.SHEETS_URL, data=json.dumps(body),
                      headers={"Content-Type": "application/json"}, timeout=120)
    r.raise_for_status()
    res = r.json()
    if "error" in res:
        raise RuntimeError(f"Apps Script: {res['error']}")
    if "applied" not in res:
        raise RuntimeError("скрипт таблицы не умеет записывать E — обновите код Apps Script")
    return set(res["applied"])


def fmt(x):
    return f"{x:,.0f}$".replace(",", " ")


def run(state, data, links, send, quiet=False, today=""):
    tg = targets(state, data, links)
    prev = state.get("_reprice", {})
    updates, check, memory = plan(prev, tg)
    first = not prev
    applied = set()
    if updates and not quiet:
        applied = write_e(updates)
        for u in updates:                               # чтобы «Сравнение» сразу видело новую E
            if u["row"] in applied:
                for o in data["ours"]:
                    if o["row"] == u["row"]:
                        o["price"] = u["new_e"]
    elif updates:
        print("(тихий запуск: E не записываю)")
    done = [u for u in updates if u["row"] in applied]
    missed = [u for u in updates if u["row"] not in applied]

    e = html.escape
    lines = []
    for u in done:
        lines.append(f'✏️ {e(u["name"])}: E {fmt(u["e"] or 0)} → <b>{fmt(u["new_e"])}</b> '
                     f'(поставщик {fmt(u["old_min"])} → {fmt(u["min"])}, {e(u["who"])})')
    for u in missed if not quiet else []:
        lines.append(f'⚠️ {e(u["name"])}: не записал — строка в таблице сдвинулась или название изменилось '
                     f'(хотел {fmt(u["new_e"])})')
    for c in check:
        lines.append(f'❓ {e(c["name"])}: поставщик {fmt(c["old_min"])} → {fmt(c["min"])} ({e(c["who"])}), '
                     f'по правилу было бы {fmt(c["new_e"])}, сейчас E {fmt(c["e"] or 0)} — '
                     f'<i>не менял: {c["why"]}</i>')
    if lines:
        send(f"💲 <b>Цены в боевой (E = поставщик + {MARKUP:g}$)</b> — {today}\n\n" + "\n".join(lines))
    print(f"Переоценка: {'первый запуск, запомнил минимумы' if first else ''} "
          f"изменено {len(done)}, на проверку {len(check)}, не записано {len(missed)}")
    if not quiet or first:      # базу минимумов можно запомнить и в тихом запуске — она ничего не меняет
        state["_reprice"] = memory
    return done, check


def journal_rows(done, check, now):
    rows = [[now, u["name"], u["sku"], round(u["e"]) if u["e"] else "", u["new_e"], u["old_min"], u["min"], u["who"],
             "изменено"] for u in done]
    rows += [[now, c["name"], c["sku"], round(c["e"]) if c["e"] else "", c["new_e"], c["old_min"], c["min"], c["who"],
              "не менял: " + c["why"]] for c in check]
    return rows
