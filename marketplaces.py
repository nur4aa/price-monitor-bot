"""
Розница: цены на маркетплейсах O!Market и MMarket для НАШИХ товаров.

Для каждого нашего товара (столбец B боевой таблицы, продажная цена G):
  1. ищем его на маркетплейсе по названию;
  2. каждое найденное предложение сопоставляем тем же matcher.py
     (модель, память, цвет, SIM, Wi-Fi/5G…), лишнее отбрасываем;
  3. берём минимальную цену и число предложений (+ отдельно O!Store на O!Market).

O!Market: поиск отдаёт короткие названия («iPhone 17 Pro»), поэтому память/цвет/SIM
берём со страницы товара. Страницы кешируются (omarket_cache.json) — повторно
качаем только изменённые объявления.
MMarket: в названиях уже есть всё нужное («iPhone 17 Pro 256GB Cosmic Orange eSIM»).
"""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from matcher import match

UA = {"User-Agent": "Mozilla/5.0 (price-monitor bot)", "Accept": "application/json"}
OM_API = "https://market.o.kg/api/market-filter/v1/protected/ads/filter/"
OM_WEB = "https://market.o.kg/ru/"
MM_API = "https://m-market.kg/api/aq/search/"
MM_WEB = "https://m-market.kg/product/"
CACHE_FILE = os.getenv("OM_CACHE", "omarket_cache.json")
# ID продавцов O!Store на O!Market (author_id) — через запятую
OSTORE_IDS = {s.strip() for s in (os.getenv("OSTORE_IDS") or "5319046").split(",") if s.strip()}
WORKERS = int(os.getenv("MP_WORKERS", "4"))

_session = threading.local()


def _http():
    if not hasattr(_session, "s"):
        _session.s = requests.Session()
        _session.s.headers.update(UA)
    return _session.s


def _retry(fn, tries=3):
    for i in range(tries):
        try:
            return fn()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


# ─────────── запрос по нашему названию ───────────
HOMO = str.maketrans("РрОоАаЕеСсМмТНКХхВ", "PpOoAaEeCcMmTHKXxB")
COLOR_WORDS = r"(черн|чёрн|бел|син|темно-син|тёмно-син|серебрист|сер|оранжев|золот|розов|лаванд|" \
              r"фиолет|зелен|зелён|бирюз|бургунди|лилов|изумруд|красн|голуб|graphite|black|white|" \
              r"silver|gray|grey|blue|orange|gold|pink|purple|green|red|natural|desert|lavender|" \
              r"sky blue|jet black|space gray|space black|midnight|starlight|rose gold)\w*"


def query_of(name):
    """«iPhone 17 Рrо Мах 256 gb оранжевый eSim» → «iPhone 17 Pro Max 256gb»."""
    q = name
    # латинские слова, набранные кириллицей («Рrо Мах»)
    q = re.sub(r"\b[A-Za-zРрОоАаЕеСсМмТНКХхВ]+\b",
               lambda m: m.group(0).translate(HOMO) if re.search(r"[A-Za-z]", m.group(0)) or
               m.group(0) in ("Мах", "Рro", "Рrо") else m.group(0), q)
    q = re.sub(COLOR_WORDS, " ", q, flags=re.I)
    q = re.sub(r"\b(e-?sim|esim|сим|wi-?fi|wifi)\b", " ", q, flags=re.I)
    q = re.sub(r"(\d+)\s*(гб|gb|g)\b", r"\1gb", q, flags=re.I)
    q = re.sub(r"(\d)\s*(тб|tb)\b", r"\1tb", q, flags=re.I)
    q = re.sub(r"[\"“”]", " ", q)
    return re.sub(r"\s+", " ", q).strip()[:80]


STORAGE_RE = re.compile(r"(\d+)\s*(gb|гб|g|tb|тб)\b|\b(64|128|256|512)\b", re.I)


def _ok(offer_name, ours_item, final=False):
    """Подходит ли предложение маркетплейса к нашему товару (строгое правило matcher).
    final=True: если у нашего товара указана память, у предложения она тоже обязана быть."""
    res = match({"name": offer_name}, [ours_item])
    if not res:
        return None
    if final and STORAGE_RE.search(ours_item["name"]) and not STORAGE_RE.search(offer_name):
        return None
    return res[0][1]   # 'точно' / 'вероятно'


# ─────────── MMarket ───────────
def mm_search(q, pages=2):
    out = []
    for p in range(pages):
        def call():
            r = _http().get(MM_API, params={"query": q, "offset": p * 20}, timeout=30)
            r.raise_for_status()
            return r.json()
        j = _retry(call)
        for x in j.get("results", []):
            price = x.get("discount_price") or x.get("price")
            if not price or not x.get("is_available", True):
                continue
            out.append({"name": x["name"], "price": round(float(price)),
                        "link": MM_WEB + x["slug"] + "/", "id": str(x["id"])})
        if not j.get("next"):
            break
    return out


# ─────────── O!Market ───────────
class OMCache:
    def __init__(self, path=CACHE_FILE):
        self.path, self.lock = path, threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        self.used = set()

    def get(self, uuid, modified):
        with self.lock:
            self.used.add(uuid)
            v = self.data.get(uuid)
            return v if v and v.get("m") == modified else None

    def put(self, uuid, modified, attrs):
        with self.lock:
            self.data[uuid] = {"m": modified, "a": attrs}

    def save(self):
        keep = {k: v for k, v in self.data.items() if k in self.used}   # выкидываем пропавшие
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(keep, f, ensure_ascii=False, separators=(",", ":"))


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


WANT = ("памят", "цвет", "sim", "модел", "диагонал", "объем", "объём", "мощн", "тип")


def om_attrs(url):
    """Характеристики со страницы товара: {'Объем памяти, ГБ': '512 ГБ', 'Цвет': 'синий', ...}."""
    def call():
        r = _http().get(OM_WEB + url, timeout=30, headers={"Accept": "text/html"})
        r.raise_for_status()
        return r.text
    page = _retry(call)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    attrs = {}
    if m:
        data = json.loads(m.group(1))
        prod = data.get("props", {}).get("pageProps", {}).get("product") or data
        for d in _walk(prod):
            if "list_label" in d and "list_value" in d and isinstance(d["list_value"], list):
                label = str(d["list_label"])
                if any(w in label.lower() for w in WANT):
                    attrs[label] = ", ".join(map(str, d["list_value"]))
    return attrs


def om_search(q, pages=5, keep=None):
    """Поиск на O!Market. Выдача глубокая (O!Store бывает на 4-й странице), поэтому
    листаем до `pages` страниц, но останавливаемся после 2 страниц подряд без
    подходящих предложений (keep — функция грубой проверки названия)."""
    out, empty_streak = [], 0
    for p in range(1, pages + 1):
        def call():
            r = _http().post(OM_API, json={"category_filters": [], "page": p, "main_filters": {
                "q": q, "user_ad_filter_type": "partner_ad"}}, timeout=30)
            r.raise_for_status()
            return r.json()["result"]
        res = _retry(call)
        useful = 0
        for x in res.get("results", []):
            if x.get("status") != "active" or x.get("contract_price"):
                continue
            price = x.get("price_som") or x.get("price")
            try:
                price = round(float(price))
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            item = {"title": x["title"], "price": price, "uuid": x["uuid"], "url": x["url"],
                    "modified": x.get("modified_at"), "author": str(x.get("author_id")),
                    "link": OM_WEB + x["url"]}
            if keep is None or keep(item["title"]):
                useful += 1
                out.append(item)
        empty_streak = empty_streak + 1 if useful == 0 else 0
        if not res.get("next") or (p >= 2 and empty_streak >= 2):
            break
    return out


def om_full_name(offer, cache):
    a = cache.get(offer["uuid"], offer["modified"])
    if a is None:
        attrs = om_attrs(offer["url"])
        cache.put(offer["uuid"], offer["modified"], attrs)
    else:
        attrs = a["a"]
    extra = [v for k, v in attrs.items() if "оператив" not in k.lower()]
    return offer["title"] + " " + " ".join(extra)


# ─────────── главный сбор ───────────
def collect(ours, log=print):
    """
    ours: [{"row","sku","name","sale"(G, сом)}]
    → {row: {"om": [предложения], "mm": [предложения]}}, каждое предложение
      {"name","price","link","conf", ["ostore"]}
    """
    cache = OMCache()
    result, done = {}, [0]
    t0 = time.time()

    def one(o):
        q = query_of(o["name"])
        rec = {"om": [], "mm": [], "q": q}
        try:
            for x in mm_search(q):
                conf = _ok(x["name"], o, final=True)
                if conf:
                    rec["mm"].append({**x, "conf": conf})
        except Exception as ex:
            rec["mm_err"] = str(ex)[:120]
        try:
            # грубый фильтр по короткому названию, чтобы не качать лишние страницы товара
            offers = om_search(q, keep=lambda t: bool(_ok(t, o)))
            offers.sort(key=lambda x: (x["author"] not in OSTORE_IDS, x["price"]))
            cand = offers[:20]
            for x in cand:
                full = om_full_name(x, cache)
                conf = _ok(full, o, final=True)
                if conf:
                    rec["om"].append({"name": full, "price": x["price"], "link": x["link"],
                                      "id": x["uuid"], "conf": conf,
                                      "ostore": x["author"] in OSTORE_IDS, "author": x["author"]})
        except Exception as ex:
            rec["om_err"] = str(ex)[:120]
        result[o["row"]] = rec
        done[0] += 1
        if done[0] % 50 == 0:
            log(f"  маркетплейсы: {done[0]}/{len(ours)} за {time.time() - t0:.0f} с")

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, ours))
    cache.save()
    errs = sum(1 for r in result.values() if "om_err" in r or "mm_err" in r)
    log(f"Маркетплейсы: {len(ours)} товаров за {time.time() - t0:.0f} с, ошибок {errs}")
    return result


PRICE_WINDOW = (0.5, 2.0)   # предложение дешевле половины / дороже двойной нашей цены — чехол, подделка, ошибка


def plausible(offers, our_price):
    if not our_price:
        return offers
    lo, hi = PRICE_WINDOW
    return [x for x in offers if lo * our_price <= x["price"] <= hi * our_price]


def summarize(rec, our_price=None):
    """Сводка по одному нашему товару: минимум, число предложений, O!Store.
    Минимум — среди точных совпадений; если таких нет — среди вероятных (тогда «проверить»)."""
    rec = {**rec, "om": plausible(rec["om"], our_price), "mm": plausible(rec["mm"], our_price)}
    sure_flags = []

    def best(offers, pred=lambda x: True):
        xs = [x for x in offers if pred(x)]
        if not xs:
            return None, 0, ""
        exact = [x for x in xs if x["conf"] == "точно"]
        pool = exact or xs
        sure_flags.append(bool(exact))
        b = min(pool, key=lambda x: x["price"])
        return b["price"], len(xs), b["link"]
    om_min, om_n, om_link = best(rec["om"])
    os_min, _, os_link = best(rec["om"], lambda x: x.get("ostore"))
    mm_min, mm_n, mm_link = best(rec["mm"])
    sure = all(sure_flags) if sure_flags else False
    return {"om": om_min, "om_n": om_n, "om_link": om_link, "ostore": os_min, "ostore_link": os_link,
            "mm": mm_min, "mm_n": mm_n, "mm_link": mm_link, "sure": sure}
