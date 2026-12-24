"""Проверка парсера на реальных постах каналов (без интернета).
Запуск: python test_bot.py"""
import json
import os
import tempfile

os.environ["DRY_RUN"] = "true"
os.environ["STATE_FILE"] = os.path.join(tempfile.mkdtemp(), "state.json")
import bot  # noqa: E402

# ── Реальные тексты постов (как они выглядят в веб-версии) ──
MOSTOVOY_447 = """18 pro 256gb e sim
 Burgundy 1400$
 Black 1380$
 Silver 1350$

18 Pro max 256gb e-sim
 Burgundy 1710$
 Black 1600$
 Glacier 1600$
 Silver 1600$

18 Pro max 512gb e-sim
 Burgundy 1890$
 Black 1760$
 Glacier 1750$
 silver 1750$
——————————————

 Физическая СИМ + е сим
18 Pro 256GB Black 1460$
 18 Pro 256GB Burgundy 1470$
18 Pro 256GB Glacier 1420$
18 pro 256Gb silver 1420$

18 PM 1tb black 2350$
18 PM 1tb Glacier 2300$
18pm 1tb silver 2300$
 18 PM 1tb Burgundy 2450$
18 PM 2tb burgundy 3150$"""

MOSTOVOY_444 = """06.10.26

iphone 17e 256gb 720$
Iphone 17 256gb 900$ актив
iPhone 17 256gb 940$ сим
iphone 17 256gb 930$ e sim

📱 электронные сим ( eSIM)
17 pro 256g 1130$ 🧡
17 pro 256g 1140$ 💙
17 pro 256g 1150$ 🤍

17 pro max 1tb 1580$💙
17 pro max 1tb 1630$🤍"""

MOSTOVOY_432 = """05.10.26
Meta Starfire Kylie Edition 2026
 Black - 45.000с
Transition gray - 50.000с

Meta Oakley Vanguard Black / Prizm 24K
S52 (0W8001) -47 000c

Meta Ray•Ban Wayfarer Gen 1
Matte Black - transition graph gray
Размер 50 - 30.000с
Размер 53 - 30.000с"""

INNOVA_351 = """С официальной гарантией ✅

Перед покупкой обязательно уточняйте актуальные цены и наличие товара.
•••••••••••••••••••••••••••••••••••

❗️ЭЛЕКТРОННАЯ Esim + Esim❗️

iPhone 17 256 - 910$ SiM
Цвета : 📱📱📱📱📱

iPhone Air 256GB - 910$📱
iPhone Air 512GB - 1010$📱

17 Pro 256 - 1150$ 📱
17 Pro Max 1TB - 1650$ 📱

•••••••••••••••••••••••••••••••••••

🟣iNNOVA.technology_kg
📱 wa.me/996502200200"""

INNOVA_339 = """⌚️ GARMIN

Garmin Cirqa - 22.500с
(Работает без Подписки)

Venu 4 / 41m Gold - 470$👱🏻‍♀️
( 1-Ремешок Силикон )

Venu 4 / 41m Gold - 500$👱🏻‍♀️
(2-Ремешка Кожа+Силикон)

Зарядка : GARMIN
MARQ GEN 2 - 3,400 сом"""

INNOVA_340 = """PS 5 Slim 1 TB Disc - 67.900с
PS 5 Dual Sense Джойстик - от 5.800с
IT Takes Two - 2.400
Cyberpunk 2077 - 3.700"""

USER_SAMPLE = """02.11.26

18 Pro max 512gb e-sim
Burgundy 1740$
Black 1730$
Glacier 1740$
silver 1730$
——————————————
18 PM 2tb burgundy 3000$ нету
18 PM 2tb Black 2750$ нету

Duo 256gb - 2600$
Duo 512gb 3000$"""


def show(title, text):
    print(f"\n=== {title} ===")
    for it in bot.parse_post(text):
        flag = "" if it["avail"] else "  [нет в наличии]"
        print(f'  {it["name"]:<55} {bot.fmt_price(it["price"], it["cur"])}{flag}')


for t, x in [("MOSTOVOY iPhone 18", MOSTOVOY_447), ("MOSTOVOY iPhone 17", MOSTOVOY_444),
             ("MOSTOVOY Meta очки", MOSTOVOY_432), ("INNOVA iPhone", INNOVA_351),
             ("INNOVA Garmin", INNOVA_339), ("INNOVA PS5", INNOVA_340),
             ("Пример из чата", USER_SAMPLE)]:
    show(t, x)

# ── Симуляция двух дней: вчера → сегодня ──
day1 = {"mostovoyshopp": {447: MOSTOVOY_447, 444: MOSTOVOY_444},
        "INNOVAtechnologykg": {351: INNOVA_351}}
day2 = {"mostovoyshopp": {
            447: MOSTOVOY_447.replace("Black 1600$", "Black 1570$")
                             .replace("18 PM 2tb burgundy 3150$", "18 PM 2tb burgundy 3150$ нету")
                             .replace("18pm 1tb silver 2300$\n", ""),
            444: MOSTOVOY_444.replace("17 pro 256g 1140$ 💙", "17 pro 256g 1160$ 💙")},
        "INNOVAtechnologykg": {351: INNOVA_351 + "\n\n17 Pro Max 2TB - 2100$ 📱"}}

print("\n\n######## ДЕНЬ 1 (первый запуск) ########")
bot.run(fetch=lambda ch: day1[ch])
print("######## ДЕНЬ 2 ########")
bot.run(fetch=lambda ch: day2[ch])
print("######## ДЕНЬ 3 (ничего не поменялось) ########")
bot.run(fetch=lambda ch: day2[ch])

# ── Проверка HTML-разбора на разметке как у t.me ──
html_page = """<div class="tgme_widget_message" data-post="mostovoyshopp/447">
<div class="tgme_widget_message_text js-message_text" dir="auto">18 pro 256gb e sim<br/> Burgundy 1400$<br/> Black <b>1380$</b></div></div>
<div class="tgme_widget_message service_message" data-post="mostovoyshopp/451"></div>"""
posts = bot.extract_posts(html_page)
assert posts == {447: "18 pro 256gb e sim\n Burgundy 1400$\n Black 1380$"}, posts
print("HTML-разбор: OK")


# ── v2: реальные трудные посты ──
GARMIN_M = """05.10.26
⌚️оригинальная продукция Garmin

Venu 4 / 41m - 460$👱🏻‍♀️
silver , black
Venu 4 / 41m 470$ gold
•••••••••••••••••••••••••••••
Garmin Fenix 8 Pro series ⬇️
47m Amoled/Sapphire - 940$
Gray titanium , blk gray

47m Amoled/Sapphire - 1100$
(2-Ремешка Кожа + Силикон)
•••••••••••••••••••••••••••••
⬇️GARMIN MARQ (Gen-2)
Golfer - 1770$"""
AIRPODS_M = """🎧AirPods 4 - 119$

🎧AirPods Max 2 - 470$

🎧Beats
Studio Pro - 220$"""
MAC_M = """Air mac 15.2 m4 16/256gb 1100$
Air mac 15.2 m5 16/512gb
Все цвета 1600$
Air Mac 15.2 m5 16/1tb
все цвета 1900$"""
CANON_I = """Популярная камера
Canon PowerShot G7 X Mark III 📸

Цена - 1220$"""
JUNK_I = """Смартфон работает на новом чипе A19 с 16-ядерным Neural Engine. Он намного быстрее, всё за 19 с"""

def names(t):
    return [(i["name"], i["price"]) for i in bot.parse_post(t)]

g = names(GARMIN_M)
print("\n=== v2 Garmin ===", *g, sep="\n  ")
assert ("Venu 4 / 41m silver , black", 460) in g
assert ("Garmin Fenix 8 Pro series · 47m Amoled/Sapphire (2-Ремешка Кожа + Силикон)", 1100) in g
assert ("GARMIN MARQ (Gen-2) · Golfer", 1770) in g
a = names(AIRPODS_M); print("=== v2 AirPods ===", *a, sep="\n  ")
assert ("AirPods 4", 119) in a and ("AirPods Max 2", 470) in a and ("Beats · Studio Pro", 220) in a
m = names(MAC_M); print("=== v2 Mac ===", *m, sep="\n  ")
assert ("Air mac 15.2 m5 16/512gb · Все цвета", 1600) in m
c = names(CANON_I); print("=== v2 Canon ===", *c, sep="\n  ")
assert c == [("Популярная камера · Canon PowerShot G7 X Mark III", 1220)]
assert names(JUNK_I) == []
# категория из оглавления
cats = {}
bot.extract_posts('<div class="tgme_widget_message" data-post="m/450"><div class="tgme_widget_message_text">'
                  '<a href="https://t.me/mostovoyshopp/438">Цены на Apple Watch</a></div></div>', cats)
assert cats[438][1] == "Apple Watch", cats
print("v2: OK")

# ── v3: пост переоформили (убрали заголовок) — это не «убрали/новый» ──
old = bot.parse_channel({447: "Физическая СИМ + е сим\n\n18 PM 256GB Black 1500$\n18pm 1tb silver 2300$"})
new = bot.parse_channel({447: "18 PM 256GB Black 1480$\n18 PM 1tb silver 2300$"})
ch = bot.diff(old, new, {447})
assert not ch["gone"] and not ch["new"], ch
assert [(i["old"], i["price"]) for i in ch["down"]] == [(1500, 1480)], ch
print("v3 переименования: OK")

# ── v4: SIM-раздел действует на все блоки ниже; одиночные строки среди eSIM — тоже eSIM ──
V4 = """18 pro 256gb e sim
Black 1300$

18 pro 1tb burgundy 1900$
——————————————
Физическая СИМ + е сим
18 Pro 256GB Black 1380$

18 PM 512GB Black 1710$"""
names4 = [i["name"] for i in bot.parse_post(V4)]
assert names4 == ["18 pro 256gb e sim · Black", "18 pro 1tb burgundy · (e sim)",
                  "Физическая СИМ + е сим · 18 Pro 256GB Black", "Физическая СИМ + е сим · 18 PM 512GB Black"], names4
print("v4 разделы SIM: OK")

# ── v5: наушники — цена поставщика как есть, остальное — поставщик + 20$ ──
import repricing  # noqa: E402

HEADPHONES = ["AirPods 4", "AirPods 4 ANC", "AirPods 5", "AirPods 5 ANC", "AirPods Pro 2", "AirPods Pro 3",
              "AirPods Max 2 оранжевый", "Beats Studio Pro black", "Beats Flex", "Marshall Major V Wireless",
              "Sony WH-1000XM 4", "Sony WH-1000XM 5", "Sony WH-1000XM 6", "Sony WH-CH720N",
              "Sony Pulse Elite (PS5, Беспровод, Black) наушники",
              "AirPods Pro 4", "Sony WH-1000XM7", "Sony WH-CH520", "Sony WF-1000XM5", "Sony WF-C700N"]
NOT_HEADPHONES = ["Marshall Acton III Wireless Bluetooth Stereo Speaker - Brown", "Sony ULT Power Sound", "Beats Pill",
                  "Sony Playstation Slim 1TB", "PS 5 Dual Sense белый", "Стиральная машина Hansa WHB10140G",
                  "Whoop 5.0 life", "iPhone 18 Pro 256 gb черный", "Чехол для AirPods Pro 3", "Sony Bravia 65X80L"]
assert [n for n in HEADPHONES if not repricing.is_headphones(n)] == []
assert [n for n in NOT_HEADPHONES if repricing.is_headphones(n)] == []


def target(row, name, e, mn, sure=True):
    return {"row": row, "name": name, "sku": "", "e": e, "min": mn, "who": "INNOVA", "sure": sure}


# ежедневный запуск: поставщик изменил цену
tg = {"a": target(4, "AirPods Pro 3", 205, 210), "i": target(5, "iPhone 18 Pro 256 gb черный", 1390, 1380),
      "s": target(6, "Sony WH-1000XM 6", 325, 325), "m": target(7, "AirPods Max 2 синий", 483, 470, sure=False)}
upd, chk, mem = repricing.plan({"a": 205, "i": 1370, "s": 325, "m": 483}, tg)
assert {u["name"]: u["new_e"] for u in upd} == {"AirPods Pro 3": 210, "iPhone 18 Pro 256 gb черный": 1400}, upd
assert [(c["name"], c["new_e"]) for c in chk] == [("AirPods Max 2 синий", 470)], chk
assert mem == {"a": 210, "i": 1380, "s": 325, "m": 470}

# сообщение в группу и «Журнал цен» показывают те же цены
sent, real_write = [], repricing.write_e
real_targets = repricing.targets
repricing.write_e = lambda ups: {u["row"] for u in ups}
repricing.targets = lambda *a: tg
try:
    done, check = repricing.run({"_reprice": {"a": 205, "i": 1370, "s": 325, "m": 483}}, {"ours": []}, {},
                                sent.append, today="24.12.2026")
finally:
    repricing.write_e, repricing.targets = real_write, real_targets
assert "наушники без наценки" in sent[0] and "AirPods Pro 3: E 205$ → <b>210$</b>" in sent[0], sent
assert "по правилу было бы 470$" in sent[0], sent
assert [(r[1], r[4], r[6]) for r in repricing.journal_rows(done, check, "")] == [
    ("AirPods Pro 3", 210, 210), ("iPhone 18 Pro 256 gb черный", 1400, 1380), ("AirPods Max 2 синий", 470, 470)]


# кнопка «Align prices» в режиме «только показать»
import contextlib  # noqa: E402
import io  # noqa: E402

real = repricing.sheets.load, repricing.sheets.link_items, repricing.targets
repricing.sheets.load, repricing.sheets.link_items = lambda: {}, lambda *a: {}
repricing.targets = lambda *a: {"a": target(4, "AirPods 4", 134, 114), "b": target(5, "AirPods 5", 136, 136),
                                "i": target(6, "iPhone Air 256 gb белый", 900, 900)}
out = io.StringIO()
try:
    with contextlib.redirect_stdout(out):
        repricing.align_all(lambda t: (_ for _ in ()).throw(AssertionError("отправил в группу")), quiet=True)
finally:
    repricing.sheets.load, repricing.sheets.link_items, repricing.targets = real
assert "AirPods 4: 134 → 114\n" in out.getvalue() and "AirPods 5:" not in out.getvalue(), out.getvalue()
assert "iPhone Air 256 gb белый: 900 → 920\n" in out.getvalue(), out.getvalue()
print("v5 наушники без наценки: OK")
