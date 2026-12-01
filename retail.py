"""
Розничный анализ: наша продажная цена (G боевой таблицы, сом) против O!Market и MMarket.

  python retail.py        — собрать цены, обновить файл «Розница…», прислать изменения в группу
  RETAIL_LIMIT=40 …       — проверить только первые N товаров (для теста)

Память между запусками — retail_state.json: минимальные цены на маркетплейсах по нашим товарам.
"""
import html
import json
import os
import sys
from datetime import datetime

import requests

import marketplaces as mp
import sheets
from bot import BISHKEK, send   # та же отправка в группу (учитывает QUIET / DRY_RUN)

STATE = os.getenv("RETAIL_STATE", "retail_state.json")
LIMIT = int(os.getenv("RETAIL_LIMIT", "0"))
LEVEL = 0.03   # ±3% — «на уровне»
MP = (("om", "O!Market"), ("ostore", "O!Store"), ("mm", "MMarket"))


def fmt(n):
    return f"{n:,.0f}".replace(",", " ") + " с"


def status(our, mn):
    if not our or not mn:
        return "", "⚪ нет нашей цены" if mn else "⚪ нет на маркетплейсах"
    pct = (our - mn) / mn
    if pct > LEVEL:
        return round(pct, 3), "🔴 мы дороже"
    if pct < -LEVEL:
        return round(pct, 3), "🟢 мы дешевле"
    return round(pct, 3), "🟡 на уровне"


def build(ours, found):
    cmp_rows, offers_rows, snap = [], [], {}
    for o in ours:
        rec = found.get(o["row"])
        if not rec:
            continue
        s = mp.summarize(rec, o["sale"])
        prices = [(s[k], name) for k, name in (("om", "O!Market"), ("mm", "MMarket")) if s[k]]
        mn = min(p for p, _ in prices) if prices else None
        where = ", ".join(n for p, n in prices if p == mn) if mn else ""
        pct, st = status(o["sale"], mn)
        diff = round(o["sale"] - mn) if (o["sale"] and mn) else ""
        if not prices:
            continue       # товара нет ни на одном маркетплейсе — в сравнение не выводим
        cmp_rows.append([o["name"], o["sku"], o["sale"] or "", s["om"] or "", s["om_n"] or "",
                         s["ostore"] or "", s["mm"] or "", s["mm_n"] or "", mn, diff, pct, st, where,
                         s["om_link"], s["ostore_link"], s["mm_link"],
                         "точно" if s["sure"] else "проверить"])
        snap[str(o["row"])] = {"name": o["name"], "sale": o["sale"],
                               **{k: s[k] for k, _ in MP}, "om_link": s["om_link"],
                               "mm_link": s["mm_link"], "ostore_link": s["ostore_link"]}
        for key, name in (("om", "O!Market"), ("mm", "MMarket")):
            for x in sorted(mp.plausible(rec[key], o["sale"]), key=lambda x: x["price"]):
                offers_rows.append([o["name"], name, x["name"][:120], x["price"],
                                    "O!Store" if x.get("ostore") else (x.get("author") and f"продавец {x['author']}" or ""),
                                    x["conf"], x["link"]])
    cmp_rows.sort(key=lambda r: (r[10] == "", -(r[10] or 0)))
    return cmp_rows, offers_rows, snap


def changes(old, new):
    """Изменения минимальных цен на маркетплейсах по нашим товарам + новые появления."""
    lines = []
    for row, n in new.items():
        p = old.get(row)
        for key, label in MP:
            cur, prev = n.get(key), (p or {}).get(key)
            if p is None or cur == prev:
                continue
            link = n.get(f"{key}_link") or n.get("om_link")
            a = f' <a href="{html.escape(link)}">↗</a>' if link else ""
            ours = f"\n      ↳ <i>у нас {fmt(n['sale'])}" if n.get("sale") else ""
            if ours and cur:
                d = n["sale"] - cur
                ours += (f" — у них дешевле на {fmt(d)}" if d > 0 else
                         f" — мы дешевле на {fmt(-d)}" if d < 0 else " — одинаково") + "</i>"
            elif ours:
                ours += "</i>"
            nm = html.escape(n["name"])
            if prev is None and cur:
                lines.append(f"🆕 {label}: {nm} — {fmt(cur)}{a}{ours}")
            elif cur is None and prev:
                lines.append(f"🗑 {label}: {nm} — пропало (было {fmt(prev)})")
            elif cur and prev:
                icon = "📉" if cur < prev else "📈"
                lines.append(f"{icon} {label}: {nm}: {fmt(prev)} → <b>{fmt(cur)}</b>{a}{ours}")
    return lines


def main():
    test_file = os.getenv("RETAIL_OURS_FILE")      # тест без таблицы: ассортимент из JSON
    if test_file:
        table = json.load(open(test_file, encoding="utf-8"))
    elif not sheets.enabled():
        sys.exit("Нужны SHEETS_URL и SHEETS_KEY")
    else:
        table = sheets.load()
    ours = [o for o in table["ours"] if o.get("sale")]
    if not ours or "sale" not in table["ours"][0]:
        sys.exit("Apps Script не отдаёт продажную цену (столбец I «Optima Market») — обновите код скрипта")
    if LIMIT:
        ours = ours[:LIMIT]
    print(f"Розница: {len(ours)} наших товаров с ценой G")

    found = mp.collect(ours)
    cmp_rows, offer_rows, snap = build(ours, found)
    if test_file:
        for r in cmp_rows:
            print(f"  {r[0][:45]:<45} I={r[2]:>7}  OM={r[3]!s:>7}({r[4]})  MM={r[6]!s:>7}({r[7]})  {r[11]} {r[16]}")
        for o in ours:
            rec = found.get(o["row"], {})
            if rec.get("om_err") or rec.get("mm_err"):
                print("  ОШИБКА", o["name"], rec.get("om_err"), rec.get("mm_err"))
        print("  примеры предложений:")
        for r in offer_rows[:60]:
            print(f"    {r[0][:35]:<35} | {r[1]:<8} | {r[2][:70]:<70} | {r[3]} | {r[5]}")
        return

    try:
        with open(STATE, encoding="utf-8") as f:
            old = json.load(f)
    except FileNotFoundError:
        old = None
    today = datetime.now(BISHKEK).strftime("%d.%m.%Y")
    if old is None:
        send(f"🛒 <b>Розница</b>: начинаю следить за O!Market и MMarket.\n"
             f"Нашёл {len(cmp_rows)} наших товаров на маркетплейсах. Изменения пришлю со следующей проверки.")
    elif not LIMIT:
        lines = changes(old, snap)
        if lines:
            send(f"🛒 <b>Розница — изменения за {today}</b>\n\n" + "\n".join(lines))
    if not LIMIT:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False, indent=1, sort_keys=True)

    # ── запись в файл «Розница» ──
    now = datetime.now(BISHKEK).strftime("%d.%m.%Y %H:%M")
    cnt = {s: sum(1 for r in cmp_rows if r[11].startswith(s)) for s in ("🔴", "🟡", "🟢", "⚪")}
    head = [["Наше наименование", "SKU", "Наша цена I, сом", "O!Market мин, сом", "O!Market предложений",
             "O!Store, сом", "MMarket мин, сом", "MMarket предложений", "Мин. на рынке, сом",
             "Разница, сом", "Разница, %", "Статус", "Где дешевле", "Ссылка O!Market",
             "Ссылка O!Store", "Ссылка MMarket", "Сопоставление"]]
    writes = [
        {"file": "retail", "sheet": "Сравнение", "startRow": 1, "values": [
            ["Розница: наша продажная цена (I «Optima Market») vs O!Market и MMarket"],
            [f"Обновлено {now}. 🔴 мы дороже >3% · 🟡 ±3% · 🟢 мы дешевле >3%. «Мин. на рынке» — самое "
             f"дешёвое предложение на O!Market и MMarket. «проверить» — у предложения не указаны цвет/SIM."]]},
        {"file": "retail", "sheet": "Сравнение", "startRow": 3, "values": head + cmp_rows, "clear": True},
        {"file": "retail", "sheet": "Предложения", "startRow": 1, "clear": True, "values":
            [["Наш товар", "Маркетплейс", "Предложение", "Цена, сом", "Продавец", "Уверенность", "Ссылка"]]
            + offer_rows},
        {"file": "retail", "sheet": "Сводка", "startRow": 1, "values": [
            [f"Розничный анализ — {now}", ""],
            ["Наших товаров с продажной ценой (I)", len(ours)],
            ["Найдены хотя бы на одном маркетплейсе", len(cmp_rows)],
            ["🔴 Мы дороже рынка более чем на 3%", cnt["🔴"]],
            ["🟡 На уровне (±3%)", cnt["🟡"]],
            ["🟢 Мы дешевле более чем на 3%", cnt["🟢"]],
            ["Предложений сопоставлено (O!Market + MMarket)", len(offer_rows)],
            ["", ""],
            ["Где мы дороже всего (топ-10)", ""]]
            + [[f"{r[0]}", f"у нас {fmt(r[2])}, на рынке {fmt(r[8])} ({r[12]}), {r[10]:+.0%}"]
               for r in cmp_rows if r[11].startswith("🔴")][:10]},
    ]
    r = requests.post(sheets.SHEETS_URL, data=json.dumps({"key": sheets.SHEETS_KEY, "writes": writes}),
                      headers={"Content-Type": "application/json"}, timeout=180)
    r.raise_for_status()
    if "error" in r.text[:200]:
        raise RuntimeError(r.text[:300])
    print(f"Файл «Розница» обновлён: {len(cmp_rows)} товаров, {len(offer_rows)} предложений, {cnt}")


if __name__ == "__main__":
    main()
