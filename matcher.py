"""
Сопоставление товаров конкурентов с нашим ассортиментом.

Каждое название разбирается на признаки:
  «электронные сим (eSIM) · 17 pro 256g 🧡»   → iphone | 17 | pro | 256gb | orange | esim
  «iPhone 17 Pro 256 гб оранжевый eSim»       → iphone | 17 | pro | 256gb | orange | esim   ✓ совпало

iPhone — строгое правило (модель, вариант, память, цвет, SIM).
Остальное — числа должны совпасть полностью (47m, 256gb, 16/512…), слова — по похожести.
"""
import re

COLORS = {
    "orange": ["оранжев", "orange", "cosmic orange", "🧡"],
    "blue": ["темно-син", "тёмно-син", "deep blue", "dark blue", "синий", "blue", "💙"],
    "skyblue": ["sky blue", "голуб"],
    "silver": ["серебрист", "silver", "🤍"],
    "white": ["бел", "white", "starlight"],
    "black": ["черн", "чёрн", "black", "blk", "midnight", "🖤", "jet black", "space black"],
    "burgundy": ["бургунди", "burgundy", "бордо"],
    "glacier": ["glacier", "глетчер"],
    "gray": ["сер", "gray", "grey", "titan", "графит", "graphite"],
    "gold": ["золот", "gold", "💛", "desert"],
    "pink": ["розов", "pink"],
    "lavender": ["лаванд", "lavender"],
    "purple": ["фиолет", "purple", "лилов", "lilac", "violet", "💜"],
    "red": ["красн", "product red", "(red)", "❤"],
    "beige": ["беж", "beige", "cream", "крем"],
    "green": ["зелен", "зелён", "green", "изумруд", "💚"],
    "turquoise": ["бирюз", "turquoise"],
}
ALL_COLORS_RE = re.compile(r"все\s+цвета|all\s+colors|mix\s+colors", re.I)


def colors_of(text):
    t = text.lower().replace("ё", "е")
    t = re.sub(r"\bwh\b", " white ", t)
    t = re.sub(r"\bblk\b", " black ", t)
    t = re.sub(r"\bred\b", " красн ", t)                 # «red», но не «Redmi»
    found = []
    for c, keys in COLORS.items():
        for k in keys:
            if k in t:
                found.append(c)
                t = t.replace(k, " ")   # «sky blue» не должен дать ещё и «blue»
                break
    if "голуб" in text.lower():          # «голубой» у нас = Glacier у поставщиков (iPhone 18) и Sky Blue (Air)
        found += ["skyblue", "glacier"]
    if "skyblue" in found and "blue" in found:
        found.remove("blue")
    return set(found)


def sim_of(text):
    t = text.lower().replace("ё", "е")
    if re.search(r"e[\s-]?sim\s*\+\s*e[\s-]?sim", t):
        return "esim"
    if re.search(r"физ|(?<![eе])(сим|sim)\s*\+\s*[eе]|2\s*sim|nano", t):
        return "physical"
    if re.search(r"e[\s-]?sim|е[\s-]?сим|электрон", t):
        return "esim"
    if re.search(r"(?<![a-zа-я])(сим|sim)(?![a-zа-я])", t):
        return "physical"
    return None


def storage_of(text):
    t = text.lower()
    m = re.search(r"(\d)\s*(tb|тб|t)\b", t)
    if m:
        return f"{m.group(1)}tb"
    m = re.search(r"(?<![\d/+.])(64|128|256|512)\s*(gb|гб|g|г)?(?![\d])", t)
    return f"{m.group(1)}gb" if m else None


def iphone_sig(text):
    """(модель, вариант, память) или None, если это не iPhone."""
    t = " " + text.lower().replace("ё", "е") + " "
    if re.search(r"ipad|macbook|watch|airpods|galaxy|pixel|xiaomi|redmi|poco|garmin|note|fitbit|"
                 r"magic|клавиатур|keyboard|pencil|samsung|vivo|honor|велосипед", t):
        return None
    explicit = re.search(r"i?phone|айфон", t)
    shorthand = re.search(r"(?:^|[\s·])(1[3-9]e?|air|duo)\s*(pro\s*max|pro|pm|plus)?\s*[-–]?\s*\d+\s*(gb|g|tb|гб|тб)?", t) \
        and storage_of(t)
    if not (explicit or shorthand):
        return None
    t = t.replace("аir", "air").replace("рro", "pro").replace("мах", "max").replace("рrо", "pro")
    if re.search(r"\bduo\b|\bдуо\b", t):                # iPhone Duo — своя модель без номера
        model, variant = "duo", "duo"
    elif re.search(r"\bair\b", t) and not re.search(r"mac", t):
        model, variant = "air", "air"
    else:
        m = re.search(r"(?:iphone\s*|(?<=\s))(1[3-9])(e)?(?=[\s\-a-zа-я])", t)
        if not m:
            return None
        model = m.group(1)
        if m.group(2):
            variant = "e"
        elif re.search(r"pro\s*max|\bpm\b|\d\s*pm\b|promax", t):
            variant = "promax"
        elif re.search(r"\bpro\b", t):
            variant = "pro"
        elif re.search(r"\bplus\b", t):
            variant = "plus"
        else:
            variant = "base"
    if model == "air":
        variant = "air"
    return model, variant, storage_of(t)


# ─────────── общий случай ───────────
STOP = {"все", "цвета", "gb", "гб", "inch", "series", "the", "с", "и", "c", "для", "новый",
        "обновленная", "версия", "год", "года", "оправа", "линзы", "размер", "цена", "смартфон",
        "колонка", "пылесос", "стайлер", "камера", "наушники", "умная", "планшет", "чехол", "сим"}
FAMILY = ["iphone", "ipad", "macbook", "watch", "airpods", "samsung", "garmin", "dyson", "яндекс",
          "meta", "ps5", "dji", "xiaomi", "redmi", "poco", "pixel", "beats", "sony", "pencil", "whoop"]


CONNECTIVITY = {"wifi", "netfiveg", "netfourg", "lte", "cellular"}


def tokens(text):
    t = text.lower().replace("ё", "е")
    t = re.sub(r"\d{1,2}\.\d{1,2}\.\d{2,4}", " ", t)              # даты 21.10.26
    t = re.sub(r"\(([^)]*)\)", lambda m: " " + re.sub(r"\d", " ", m.group(1)) + " ", t)  # (1-ремешок)
    t = re.sub(r"\b20[12]\d\b|\bгод[а]?\b", " ", t)                 # годы
    t = re.sub(r"\b2\s*sim\b|\b2\s*сим\b", " ", t)
    t = re.sub(r"\b[aа](1\d)\s*pro\b", r"a\1", t)                   # чип A18 Pro
    t = re.sub(r"\b(1[3-6])[.,]\d\b", r"\1", t)                     # 13.6″ → 13
    t = re.sub(r"шумоподавлен\w*|noise\s*cancel\w*", " anc ", t)
    t = re.sub(r"co-?anda\s*", "coanda ", t)
    t = re.sub(r"\bhs\s*0?(\d)\b", r"hs0\1", t)
    t = re.sub(r"type[\s-]?c|tybe[\s-]?c|usb[\s-]?c", " typec ", t)
    t = t.replace("galaxy", "galaxy samsung").replace("wi-fi", "wifi")
    t = re.sub(r"\b5\s*g\b", " netfiveg ", t).replace("4g", " netfourg ")  # 5G — связь, не память
    t = re.sub(r"(\d)(m\d)", r"\1 \2", t)                          # 11m5 → 11 m5
    t = re.sub(r"\bm(\d)\s*(pro|max)\b", r"m\1\2", t)               # чип M5 Pro ≠ M5
    t = re.sub(r"(pro|air|max|ultra|se)(\d)", r"\1 \2", t)          # pro11 → pro 11
    t = re.sub(r"(\d+)\s*(mm|мм|m|м)\b", r"\1", t)                  # 47m / 47mm → 47
    t = re.sub(r"(\d+)\s*(gb|гб|g)\b", r"\1gb", t)
    t = re.sub(r"(\d)\s*(tb|тб)\b", r"\1tb", t)
    t = re.sub(r"(\d+)\s*[/+]\s*(\d+)", r"\1 \2", t)               # 16/512, 8+256
    t = t.replace("ps 5", "ps5").replace("playstation 5", "ps5")
    t = t.replace("pro max", "promax").replace("pm ", "promax ")
    toks = set(re.findall(r"[a-zа-я0-9][a-zа-я0-9.]*", t))
    toks = {x.strip(".") for x in toks} - STOP
    toks = {f"{x}gb" if x in {"64", "128", "256", "512"} else x for x in toks}
    return toks


def nums(toks):
    return {x for x in toks if re.search(r"\d", x) and x not in CONNECTIVITY}


VARIANTS = {"pro", "про", "max", "макс", "promax", "plus", "ultra", "mini", "мини", "lite", "лайт",
            "air", "anc", "fold", "flip", "duo", "дуо", "slim", "portal", "fe", "neo", "midi", "миди"}


LINES = {"fenix", "quatix", "tactix", "venu", "forerunner", "epix", "marq", "instinct", "lily",
         "cirqa", "airwrap", "airstrait", "airsmooth", "supersonic", "pocket", "osmo", "mic", "nano",
         "wayfarer", "wayfarar", "skyler", "vanguard", "hstn", "starfire", "quest"}
ACCESSORY = {"keyboard", "клавиатура", "pencil", "mouse", "чехол", "case", "зарядка", "cover",
             "кабель", "ремешок", "сумка", "расческа", "кулер", "station"}


def _storage(toks):
    return {x for x in toks if re.fullmatch(r"\d+gb|\dtb", x)}


def generic_score(comp_text, our_text):
    ca, cb = colors_of(comp_text), colors_of(our_text)
    if ca and cb and not (ca & cb) and not ALL_COLORS_RE.search(comp_text):
        return 0
    a, b = tokens(comp_text), tokens(our_text)
    if (a & VARIANTS) != (b & VARIANTS):
        return 0
    if not a or not b:
        return 0
    if (a & CONNECTIVITY) and (b & CONNECTIVITY) and not (a & b & CONNECTIVITY):
        return 0                                 # Wi-Fi ≠ 5G
    na, nb = nums(a), nums(b)
    if not (na <= nb or nb <= na) or (na != nb and not (na and nb)):
        return 0                                 # числа: одно должно включать другое
    penalty = 1.0 if na == nb else 0.8
    if _storage(a) and _storage(b) and _storage(a) != _storage(b):
        return 0                                 # память — строго
    if (a & LINES) != (b & LINES) and (a & LINES) and (b & LINES):
        return 0                                 # Fenix ≠ Quatix
    if bool(a & ACCESSORY) != bool(b & ACCESSORY):
        return 0                                 # клавиатура ≠ iPad
    fa = {f for f in FAMILY if f in a or any(f in x for x in a)}
    fb = {f for f in FAMILY if f in b or any(f in x for x in b)}
    if fa and fb and not (fa & fb):
        return 0
    words_a = {w for w in a - nums(a) - CONNECTIVITY if not colors_of(w)}
    words_b = {w for w in b - nums(b) - CONNECTIVITY if not colors_of(w)}
    if not words_a or not words_b:
        return 0
    inter = len(words_a & words_b)
    return penalty * inter / len(words_a | words_b) if inter else 0


def match(comp, ours, min_score=0.34):
    """
    comp — {"name", "cat", ...} товар конкурента
    ours — список {"row", "sku", "name", "price"}
    Возвращает список (наш товар, уверенность 'точно'|'вероятно', score).
    """
    text = f'{comp.get("cat", "")} · {comp["name"]}'
    if re.search(r"актив|active|б/у|trade|растаможен", text, re.I):
        return []     # активированные/б.у./другая версия — не то же самое, что новый
    sig = iphone_sig(comp["name"]) or (iphone_sig(text) if "iphone" in text.lower() else None)
    if sig:
        model, variant, storage = sig
        ccol = colors_of(comp["name"]) if not ALL_COLORS_RE.search(comp["name"]) else set()
        csim = sim_of(text)
        res = []
        for o in ours:
            osig = iphone_sig(o["name"])
            if not osig or osig[:2] != (model, variant):
                continue
            if storage and osig[2] != storage:
                continue
            ocol = colors_of(o["name"])
            if variant in ("pro", "promax"):       # у Pro / Pro Max белого нет: «белый» = Silver
                ocol = {"silver" if c == "white" else c for c in ocol}
                ccol_v = {"silver" if c == "white" else c for c in ccol}
            else:
                ccol_v = ccol
            if ccol_v and not (ccol_v & ocol):
                continue
            osim = "esim" if sim_of(o["name"]) == "esim" else "physical"
            if csim and model in ("17", "18") and osim != csim:
                continue
            # цвет не указан (INNOVA: «18 Pro Max 1TB — 2250$») = одна цена на все цвета → тоже точно
            sure = bool(storage) and (csim is not None or model not in ("17", "18"))
            res.append((o, "точно" if sure else "вероятно", 1.0 if sure else 0.7))
        return res
    best = []
    for o in ours:
        if iphone_sig(o["name"]):
            continue
        s = max(generic_score(comp["name"], o["name"]), generic_score(text, o["name"]))
        if s >= min_score:
            best.append((o, s))
    if not best:
        return []
    top = max(s for _, s in best)
    keep = top - 0.25 if ALL_COLORS_RE.search(comp["name"]) else top
    return [(o, "точно" if s >= 0.6 else "вероятно", s) for o, s in best if s >= keep]
