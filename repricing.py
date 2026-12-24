"""
Автообновление нашей цены E в боевой таблице: E = минимальная цена поставщика (Mostovoy / INNOVA) + 20$.
Исключение — наушники: E = минимальная цена поставщика как есть, без наценки (см. is_headphones).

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
import re
from datetime import datetime

import requests

import sheets

MARKUP = float(os.getenv("MARKUP_USD", "20"))     # наценка к цене поставщика, $
MAX_JUMP = 0.30                                   # больше — не меняем, просим проверить
CH = sheets.CH

# Наушники узнаём по названию из столбца B: линейки, которые продаём, и их будущие модели.
# Колонки (Marshall Acton, Sony ULT Power Sound, Beats Pill) сюда не входят.
HEADPHONES_RE = re.compile(
    r"наушник|headphone|earbuds|airpods|earpods"
    r"|\bbeats\b(?!\s+pill)"
    r"|\bsony\s+w[hf]-?\s?(?:ch?)?\d"             # Sony WH-1000XM 6, WH-CH720N, WF-1000XM5, WF-C700N
    r"|\bmarshall\s+(?:major|minor|monitor|motif|mid)\b"
    r"|\bpulse\s+(?:elite|explore|3d)\b", re.I)
# Аксессуар к наушникам — не наушники, на него наценка остаётся
HEADPHONES_ACCESSORY_RE = re.compile(r"чехол|амбушюр|кабель|переходник|подставк|\bcover\b", re.I)
RULE = f"E = поставщик + {MARKUP:g}$, наушники без наценки"


def is_headphones(name):
    return bool(HEADPHONES_RE.search(name)) and not HEADPHONES_ACCESSORY_RE.search(name)


def price_by_rule(name, supplier_min):
    """Наша цена E по правилу: поставщик + наценка, а для наушников — цена поставщика как есть."""
    return round(supplier_min + (0 if is_headphones(name) else MARKUP))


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
        new_e = price_by_rule(t["name"], t["min"])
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
        send(f"💲 <b>Цены в боевой ({RULE})</b> — {today}\n\n" + "\n".join(lines))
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


# ─────────── разовое выравнивание: все точные сопоставления → E по правилу ───────────
def align_all(send, quiet=False):
    """Запуск вручную (кнопка «Align prices» в GitHub Actions): привести E к правилу сразу,
    а не только при изменении у поставщика. Сомнительные и скачки > 30% не трогает."""
    from bot import CHANNELS, load_state, BISHKEK
    state = load_state()
    data = sheets.load()
    links = sheets.link_items({k: v for k, v in state.items() if k in CHANNELS}, data)
    tg = targets(state, data, links)
    updates, skipped = [], 0
    for t in tg.values():
        new_e = price_by_rule(t["name"], t["min"])
        if not t["sure"]:
            skipped += 1
            continue
        if t["e"] and abs(new_e - t["e"]) / t["e"] > MAX_JUMP:
            skipped += 1
            continue
        if t["e"] != new_e:
            updates.append({**t, "old_min": t["min"], "new_e": new_e})
    print(f"Выравнивание: менять {len(updates)}, пропущено (проверить/скачок) {skipped}")
    if not quiet:   # текущие минимумы — новая точка отсчёта для ежедневной переоценки
        from bot import save_state
        state["_reprice"] = {k: t["min"] for k, t in tg.items()}
        save_state(state)
    if quiet or not updates:
        for u in updates:
            print(f"  {u['name']}: {u['e']} → {u['new_e']}")
        return
    applied = write_e(updates)
    done = [u for u in updates if u["row"] in applied]
    missed = [u for u in updates if u["row"] not in applied]
    now = datetime.now(BISHKEK).strftime("%d.%m.%Y %H:%M")
    sheets.post([{"sheet": "Журнал цен", "append": True, "header": [
        "Дата", "Наш товар", "SKU", "Было E, $", "Стало / по правилу, $", "Поставщик было, $",
        "Поставщик стало, $", "У кого мин.", "Действие"],
        "values": [[now, u["name"], u["sku"], round(u["e"]) if u["e"] else "", u["new_e"], u["min"],
                    u["min"], u["who"], "выравнивание"] for u in done]}])
    e = html.escape
    up = [u for u in done if (u["e"] or 0) < u["new_e"]]
    down = [u for u in done if u["e"] and u["e"] > u["new_e"]]
    lines = [f"💲 <b>Выравнивание цен: {RULE}</b> — {now}",
             f"Изменено {len(done)}: ⬆️ {len(up)}, ⬇️ {len(down)}. Ячейки E отмечены оранжевым, "
             f"старые цены — в «Журнале цен».", ""]
    for u in sorted(done, key=lambda u: u["name"]):
        old = fmt(u["e"]) if u["e"] else "пусто"
        lines.append(f"{'⬆️' if (u['e'] or 0) < u['new_e'] else '⬇️'} {e(u['name'])}: {old} → "
                     f"<b>{fmt(u['new_e'])}</b> ({e(u['who'])} {fmt(u['min'])})")
    for u in missed:
        lines.append(f"⚠️ {e(u['name'])}: не записал — название в строке не совпало")
    lines.append(f"\n❓ Не тронул {skipped} позиций с неоднозначным сопоставлением (в основном iPhone: "
                 f"у поставщика не указан тип SIM). Их можно привязать вручную в «Позициях конкурентов», столбец I.")
    send("\n".join(lines))
    print(f"Записано {len(done)}, не записано {len(missed)}")


if __name__ == "__main__" and "--align" in __import__("sys").argv:
    from bot import send, QUIET
    align_all(send, quiet=QUIET)
