"""Проверка «есть ли у заведения сайт» по нескольким независимым источникам.

Идея: тег website в OSM — только один из источников. Настоящая проверка
складывается из слоёв:

  1. OSM: website / contact:website / url / brand:website.
  2. Wikidata: официальный сайт (P856) у бренда/оператора.
  3. Известные сети (A1, МТС, Евроопт, ...) — у них сайт точно есть.
  4. Домены: транслитерация названия + национальные TLD (.by/.ru/.kz),
     .com, .site. Проверяется DNS и содержимое страницы (название/город),
     чтобы не принять за сайт парковку домена.
  5. Веб-поиск: Bing, DuckDuckGo, Google, Mojeek, SearX. Результаты
     фильтруются от каталогов, соцсетей, маркетплейсов и СМИ. Поисковик
     считается «рабочим», только если выдал релевантные результаты —
     иначе его мусор не влияет на вердикт.
  6. Соцсети: ссылка на сайт в профиле Instagram/VK.

Вердикт «сайта нет» ставится только если ни один слой не нашёл доказательств.
Уверенность:
  high   — сработал хотя бы один поисковик (или несколько) + домены;
  medium — поисковики недоступны, но домены проверены;
  low    — внешние проверки не удались (только OSM/Wikidata).

Абсолютной гарантии не даёт ни один бесплатный метод: сайт может не
индексироваться и не совпадать с названием. Поэтому в интерфейсе есть
кнопка ручной проверки, а источник/уверенность показываются в карточке.
"""
import base64
import concurrent.futures
import hashlib
import html as html_lib
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import cache
from tele_parser import country_info

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HTTP_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
    "Accept-Encoding": "identity",
    "Connection": "close",
}
SITE_TTL = 30 * 86400
SEARCH_TTL = 7 * 86400
WIKIDATA_TTL = 90 * 86400

# ------------------------------------------------------------------ словари

GENERIC = {
    "кафе", "кофейня", "ресторан", "бар", "паб", "фастфуд", "пиццерия", "суши",
    "столовая", "магазин", "супермаркет", "аптека", "клиника", "стоматология",
    "салон", "красоты", "парикмахерская", "барбершоп", "студия", "центр", "фитнес",
    "клуб", "отель", "гостиница", "хостел", "автосервис", "автомойка", "шиномонтаж",
    "автошкола", "школа", "языковая", "массаж", "тату", "оптика", "пекарня",
    "цветы", "цветочный", "ювелирный", "мебельный", "зоомагазин", "книжный",
    "электроника", "одежда", "обувь", "детский", "медицинский", "кабинет", "врач",
    "дантист", "ветеринарная", "ветклиника", "ночной", "кинотеатр", "мороженое",
    "доставка", "офис", "компания", "фирма", "предприятие", "центр", "сервис",
    "услуги", "прокат", "ремонт", "ателье", "фото", "фотостудия", "банк",
    "обменник", "страховая", "турагентство", "агентство", "недвижимости",
    "кабинет", "пункт", "отделение", "филиал", "сеть", "маркет", "рынок",
    "торговый", "комплекс", "гипермаркет", "универмаг", "бутик", "лавка",
    "мини", "маркет", "экспресс", "24", "24/7",
}

LEGAL = {
    "ооо", "ип", "чуп", "уп", "оао", "зао", "пао", "ао", "тоо", "ltd", "llc",
    "inc", "co", "corp", "gmbh", "оао", "одо", "кфх", "нко", "ано", "ано",
}

TRANS = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "ә": "a", "ғ": "g", "қ": "k", "ң": "n", "ө": "o", "ұ": "u", "ү": "u",
    "һ": "h", "і": "i",
}

# Известные сети/бренды: у них сайт есть почти всегда.
# Список намеренно не содержит общих слов («клиника», «ремонт», «лента»),
# чтобы не исключать маленькие заведения с такими названиями.
CHAINS = {
    "a1", "а1", "мтс", "mts", "белтелеком", "beltelecom", "life", "лайф",
    "евроопт", "euroopt", "соседи", "алми", "корона", "санта", "prostore",
    "просторе", "остров чистоты", "21 век", "21vek", "5 элемент", "5element",
    "электросила", "онлайнер", "onliner", "куфар", "kufar", "вайлдберриз",
    "wildberries", "озон", "ozon", "каспи", "kaspi", "магнум", "magnum",
    "галмарт", "galmart", "беларусбанк", "белагропромбанк", "приорбанк",
    "бпс-сбербанк", "бпс-банк", "бпс банк", "втб", "альфа-банк", "альфа банк",
    "сбербанк", "сбер", "сбер банк", "тинькофф", "райффайзен", "райффайзенбанк",
    "мтбанк", "технобанк", "дабрабыт", "банк дабрабыт", "статусбанк",
    "паритетбанк", "бнб-банк", "вэб-банк", "белинвестбанк", "цептер", "megatop", "мегатоп",
    "эльдорадо", "м.видео", "мвидео", "dns", "днс", "связной", "мегафон",
    "билайн", "tele2", "теле2", "yota", "йота", "ростелеком", "пятёрочка",
    "пятерочка", "перекрёсток", "перекресток", "ашан", "дикси", "вкусвилл",
    "fix price", "фикс прайс", "яндекс", "yandex", "halyk", "forte", "jusan",
    "bereke", "отбасы", "air astana", "flyarystan", "qazaq air", "scat",
    "казмунайгаз", "ктж", "самрук", "байтерек", "beeline", "activ", "kcell",
    "altel", "алтел", "билайн казахстан", "лидо", "lido", "vianor", "nokian",
    "michelin", "мишлен", "bridgestone", "goodyear", "continental", "pirelli",
    "shell", "лукойл", "газпромнефть", "роснефть", "татнефть", "bosch", "siemens",
    "philips", "samsung", "lg", "huawei", "xiaomi", "re:store", "re-store",
    "додо", "додо пицца", "dodo", "dodopizza", "kfc", "кфс", "rostics", "ростикс",
    "burger king", "бургер кинг", "mcdonald", "макдональдс", "вкусно и точка",
    "subway", "сабвэй", "sushi wok", "суши вок", "якитория", "тануки",
    "ocean basket", "дикая орхидея", "кофе хауз", "шоколадница", "surf coffee",
    "one price coffee", "coffee point", "кофепойнт", "chicken broilers",
    "береке", "анвар", "anvar", "зеленая аптека", "аптека доброго дня",
    "планета здоровья", "горздрав", "неотложка", "инвитро", "invitro",
    "гемотест", "helix", "хеликс", "ситилинк", "citilink", "технодом",
    "sulpak", "сулпак", "kari", "кари", "zolla", "спортмастер", "sportmaster",
    "декатлон", "decathlon", "adidas", "nike", "белкнига", "белсоюзпечать",
    "дом книги", "буквоед", "bukvoed", "яндекс маркет", "яндекс go",
    "yandex go", "ситимобил", "марк формэль", "mark formelle", "conte", "конте",
    "милавица", "milavitsa", "элема", "elema", "свiтанак", "коммунарка",
    "слодыч", "красный пищевик", "савушкин продукт", "молодечненский",
    "дарида", "darida", "морозпродукт", "ингман", "ingman",
}

BLACKLIST = {
    "google.com", "google.by", "google.ru", "google.kz", "yandex.ru", "yandex.by",
    "yandex.kz", "yandex.com", "bing.com", "duckduckgo.com", "mojeek.com",
    "qwant.com", "brave.com", "ecosia.org", "startpage.com", "dogpile.com",
    "webcrawler.com", "baidu.com", "naver.com", "rambler.ru", "search.mail.ru",
    "2gis.by", "2gis.ru", "2gis.kz", "zoon.by", "zoon.ru", "tripadvisor.com",    "tripadvisor.ru", "foursquare.com", "yelp.com", "flamp.ru", "otzovik.com",
    "irecommend.ru", "yell.ru", "orgpage.ru", "spr.ru", "rusprofile.ru",
    "list-org.com", "checko.ru", "zachestnyibiznes.ru", "sbis.ru", "kontur.ru",
    "audit-it.ru", "spark-interfax.ru", "klerk.ru", "regfile.ru",
    "vk.com", "ok.ru", "instagram.com", "facebook.com", "tiktok.com",
    "youtube.com", "youtu.be", "twitter.com", "x.com", "t.me", "telegram.me",
    "whatsapp.com", "wa.me", "viber.com", "linkedin.com", "pinterest.com",
    "snapchat.com", "threads.net", "reddit.com", "linktr.ee", "taplink.cc",
    "beacons.ai", "linkin.bio", "allmylinks.com",
    "wikipedia.org", "wikidata.org", "wikimedia.org", "fandom.com",
    "avito.ru", "kufar.by", "olx.kz", "satu.kz", "wildberries.by",
    "wildberries.ru", "ozon.ru", "ozon.by", "kaspi.kz", "market.yandex.ru",
    "aliexpress.ru", "ebay.com", "amazon.com",
    "booking.com", "ostrovok.ru", "tvil.ru", "airbnb.com", "trip.com",
    "expedia.com", "agoda.com", "hotels.com",
    "onliner.by", "tut.by", "sb.by", "kp.by", "belta.by", "belsat.eu",
    "reform.by", "zerkalo.io", "dev.by", "abw.by", "realt.by", "domovita.by",
    "ay.by", "deal.by", "21vek.by", "megatop.by", "5element.by", "emall.by",
    "restoran.by", "menu.by", "relax.by", "afisha.by", "kinoafisha.by",
    "kinopoisk.ru", "kuda.by", "tometo.by", "eda.by", "delivery.by",
    "gosuslugi.ru", "gov.by", "gov.ru", "gov.kz", "pravo.by", "nalog.gov.by",
    "rg.ru", "lenta.ru", "ria.ru", "tass.ru", "kommersant.ru", "vedomosti.ru",
    "forbes.ru", "rbc.ru", "kaktus.media", "informburo.kz", "tengrinews.kz",
    "zakon.kz", "nur.kz", "sputnik.by", "sputnik.kz", "bbc.com", "dw.com",
    "euroradio.fm", "svaboda.org", "nashaniva.com", "zviazda.by",
}

MEDIA_LABELS = {
    "news", "gazeta", "gazette", "tv", "radio", "press", "media", "portal",
    "afisha", "kino", "kinopoisk", "otzovik", "review", "reviews",
}

DIR_LABELS = {
    "catalog", "catalogue", "directory", "spravochnik", "map", "maps", "review",
    "otzyv", "afisha", "booking", "classified", "wiki", "pedia", "job", "rabota",
    "realtor", "realty", "board", "forum", "portal", "price", "compare",
    "restaurantguru", "tripadvisor", "tomesto", "zoon", "flamp", "orgpage",
    "yell", "otzovik", "irecommend", "prodoctorov", "napopravku", "docdoc",
    "restoclub", "menu", "eda", "gid", "kudago", "2gis", "zoon",
}

# Городские порталы-справочники, которые не похожи на каталог по имени
# домена (grodno.in выдаёт страницы заведений как «сайт»).
CITY_PORTALS = {
    "grodno.in", "brest.in", "vitebsk.in", "mogilev.in", "gomel.in",
    "minsk.in", "bobruisk.in", "baranovichi.in", "grodno24.com",
    "s13.ru", "westki.info", "grodno.by", "grodnonews.by",
}

PARKING = (
    "domain is for sale", "купить домен", "домен продается", "домен продаётся",
    "parked", "sedoparking", "this domain is parked", "domain parking",
    "afternic", "hugedomains", "dan.com", "сайт-заглушка", "заглушка",
    "default web page", "apache2 debian", "nginx default", "хостинг-провайдер",
    "домен не продлен", "домен не продлён", "сайт временно недоступен",
)

ENGINE_LABELS = {
    "bing": "Bing", "ddg": "DuckDuckGo", "google": "Google",
    "mojeek": "Mojeek", "searx": "SearX",
}

_health = {}
_health_lock = threading.Lock()
_health_ttl = 600

# Турбо-режим задаётся из jobs.Job на время поиска. Он не меняет логику
# проверки, только ускоряет её: короче таймауты, меньше паузы между
# запросами, повтор сбойных запросов и сброс «остывших» движков.
_BOOST = False
_BOOST_LOCK = threading.Lock()


def set_boost(on):
    global _BOOST, _ya_until, _ya_fails
    with _BOOST_LOCK:
        _BOOST = bool(on)
    if not on:
        return
    # Прошлые сбои не должны тормозить новый поиск: пробуем движки снова
    # и снимаем капча-паузу Яндекса.
    with _health_lock:
        _health.clear()
    try:
        with _ya_lock:
            _ya_until = 0.0
            _ya_fails = 0
    except NameError:
        pass


def _gap(base):
    """Пауза между запросами к одному сервису (короче в турбо-режиме)."""
    return base * 0.28 if _BOOST else base


# ------------------------------------------------------------------ утилиты

def _norm(s):
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-яәғқңөұүһі]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _norm_name(s):
    s = _norm(s)
    words = [w for w in s.split() if w not in LEGAL]
    return " ".join(words).strip()


def _brand_tokens(name):
    words = _norm(name).split()
    out = []
    for w in words:
        if w in GENERIC or w in LEGAL:
            continue
        if w.isdigit():
            continue
        if len(w) < 2:
            continue
        out.append(w)
    return out


def _translit(s):
    out = []
    for ch in (s or "").lower():
        if ch in TRANS:
            out.append(TRANS[ch])
        elif ch.isalnum():
            out.append(ch)
    return "".join(out)


def _slugs(name):
    tokens = _brand_tokens(name)
    latin = []
    for t in tokens:
        v = re.sub(r"[^a-z0-9]", "", _translit(t))
        if v:
            latin.append(v)
    variants = []
    if latin:
        variants = ["".join(latin), "-".join(latin)]
    else:
        # Название целиком из общих слов («L'Обувь», «Ателье»): пробуем
        # весь текст как домен, но только если слов несколько или есть
        # латиница — иначе «оптика.ру» слишком легко принять за сайт.
        norm = _norm(name)
        words = [w for w in norm.split() if w not in LEGAL]
        if len(words) >= 2 or re.search(r"[a-z]", norm):
            parts = [re.sub(r"[^a-z0-9]", "", _translit(w)) for w in words]
            parts = [p for p in parts if p]
            if parts:
                variants = ["".join(parts), "-".join(parts)]
    if not variants:
        return []
    # Один короткий токен («grand», «vinil») слишком часто встречается в
    # чужих доменах. Для однословных названий берём его, только если он
    # длинный и похож на бренд, а не на обычное слово.
    if len(latin) == 1 and len(latin[0]) >= 6:
        variants.append(latin[0])
    out = []
    for v in variants:
        if len(v) >= 4 and v not in out:
            out.append(v)
    return out[:4]


def _registrable(url):
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    if not host:
        return ""
    parts = host.split(".")
    multi = {"com.by", "org.by", "net.by", "co.uk", "org.uk", "com.ru", "com.kz",
             "co.kz", "org.kz", "com.ua", "co.ua", "com.tr", "co.il"}
    if len(parts) >= 3 and ".".join(parts[-2:]) in multi:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _is_blacklisted(domain):
    if not domain:
        return True
    for b in BLACKLIST:
        if domain == b or domain.endswith("." + b):
            return True
    return False


def _is_media(domain):
    if not domain:
        return True
    labels = set(domain.split(".")[:-1])
    if labels & MEDIA_LABELS:
        return True
    for b in ("onliner.by", "tut.by", "sb.by", "kp.by", "belta.by", "belsat.eu",
              "reform.by", "zerkalo.io", "dev.by", "abw.by", "rg.ru", "lenta.ru",
              "ria.ru", "tass.ru", "kommersant.ru", "vedomosti.ru", "forbes.ru",
              "rbc.ru", "kaktus.media", "informburo.kz", "tengrinews.kz",
              "zakon.kz", "nur.kz", "sputnik.by", "sputnik.kz", "bbc.com", "dw.com",
              "euroradio.fm", "svaboda.org", "nashaniva.com", "zviazda.by"):
        if domain == b or domain.endswith("." + b):
            return True
    return False


def _looks_directory(domain):
    if domain in CITY_PORTALS:
        return True
    labels = set(domain.split(".")[:-1])
    return bool(labels & DIR_LABELS)


# Школы, садики, госорганы: в картах они часто стоят по тому же адресу
# и с похожим названием («Колобок» — детский сад), но это не наше
# заведение. Домен такого учреждения нельзя отдавать как «сайт».
_INSTITUTION_LABELS = {
    "edu", "edumsko", "eduru", "school", "gimn", "gimnazia", "gymnasium",
    "lyceum", "licey", "dshi", "dmsh", "dou", "detsad", "sadik", "gov",
    "gosuslugi", "mosreg", "admin", "administration", "mfc", "mvd", "gibdd",
    "sud", "prokuratura", "nalog", "pension", "social",
}
_INSTITUTION_SUFFIX = (
    ".gov.ru", ".gov.by", ".gov.kz", ".edu.ru", ".edu.by", ".edu.kz",
    ".mos.ru", ".edumsko.ru", ".msk.ru",
)


def _is_institutional(url):
    """Домен принадлежит школе/садику/госоргану, а не бизнесу."""
    domain = _registrable(url) if "://" in (url or "") else (url or "")
    if not domain:
        return True
    domain = domain.lower()
    if any(domain == s.lstrip(".") or domain.endswith(s) for s in _INSTITUTION_SUFFIX):
        return True
    for label in domain.split(".")[:-1]:
        if label in _INSTITUTION_LABELS:
            return True
        if re.match(r"^(school|gimn|gimnazia|licey|lyceum|detsad|dou|dshi|dmsh)[-_]?\d+$", label):
            return True
    return False


def _is_junk_site(url):
    """Ссылка ведёт на каталог/СМИ/учреждение, а не на сайт заведения."""
    domain = _registrable(url)
    if not domain:
        return True
    if re.search(r"_gos(?:$|[/?#])", (url or "").lower()):
        return True
    return (
        _is_blacklisted(domain)
        or _is_media(domain)
        or _looks_directory(domain)
        or _is_institutional(domain)
        or domain == "max.ru"
        or domain.endswith(".max.ru")
    )


def _is_social(domain):
    for b in ("vk.com", "vk.ru", "ok.ru", "instagram.com", "facebook.com", "tiktok.com",
              "youtube.com", "youtu.be", "twitter.com", "x.com", "t.me", "max.ru",
              "telegram.me", "whatsapp.com", "wa.me", "viber.com", "linkedin.com",
              "pinterest.com", "threads.net", "dzen.ru", "zen.yandex.ru", "rutube.ru",
              "linktr.ee", "taplink.cc",
              "beacons.ai", "linkin.bio", "allmylinks.com"):
        if domain == b or domain.endswith("." + b):
            return True
    return False


def _cached_site(bucket, key, ttl):
    """Сайт из кэша слоя, если он всё ещё проходит текущие фильтры.

    Кэш хранит уже принятые ссылки, а правила (каталоги, школы, соцсети)
    со временем меняются. Поэтому проверяем ссылку заново: иначе старый
    «сайт» детского сада будет вечно считаться сайтом заведения.
    """
    cached = cache.get(bucket, key, ttl)
    if cached is None:
        return None
    site = (cached.get("site") or "").strip()
    if site and _is_junk_site(site):
        return None
    return site or None


# Счётчик сбоев слоёв в текущем потоке. Если карты не ответили, «сайта
# нет» — это не вывод, а недосмотр: такой вердикт нельзя хранить долго.
_fail_local = threading.local()


def _mark_fail():
    _fail_local.count = getattr(_fail_local, "count", 0) + 1


def _take_fails():
    n = getattr(_fail_local, "count", 0)
    _fail_local.count = 0
    return n


def _strip_html(text):
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<style\b.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<noscript\b.*?</noscript>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def _extract(html_text, tag):
    m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", html_text or "", flags=re.S | re.I)
    return _strip_html(m.group(1)) if m else ""


def _http(url, timeout=7, max_bytes=300000, as_json=False):
    # Турбо-режим: короткий таймаут и один автоматический повтор сбойного
    # запроса. Так «медленный» ответ не тормозит весь поиск, а случайный
    # обрыв не превращается в ложное «сайта нет».
    attempts = 2 if _BOOST else 1
    for attempt in range(attempts):
        req = urllib.request.Request(url, headers=HTTP_HEADERS)
        try:
            tmo = min(timeout, 3) if _BOOST else timeout
            with urllib.request.urlopen(req, timeout=tmo) as r:
                if r.status >= 400:
                    return None
                ctype = (r.headers.get("Content-Type") or "").lower()
                if not as_json and not any(x in ctype for x in ("html", "text", "xml", "json")):
                    return None
                raw = r.read(max_bytes)
                charset = r.headers.get_content_charset() or "utf-8"
                try:
                    text = raw.decode(charset, "replace")
                except LookupError:
                    text = raw.decode("utf-8", "replace")
                if as_json:
                    try:
                        return {"url": r.geturl(), "status": r.status, "json": json.loads(text)}
                    except ValueError:
                        return None
                return {"url": r.geturl(), "status": r.status, "ctype": ctype, "text": text}
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
            if attempt + 1 < attempts:
                continue
    return None


def _dns_resolves(domain):
    try:
        socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
        return True
    except OSError:
        return False


def _dns_many(domains, timeout=6):
    if not domains:
        return []
    if _BOOST:
        timeout = min(timeout, 3)
    found = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_dns_resolves, d): d for d in domains}
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=timeout):
                if fut.result():
                    found.add(futs[fut])
        except concurrent.futures.TimeoutError:
            pass
        ex.shutdown(wait=False, cancel_futures=True)
    return [d for d in domains if d in found]


# ------------------------------------------------------------------ Nominatim
#
# Открытые данные OSM содержат не только текущую точку, но и другие
# филиалы/дубли того же заведения — часто уже с сайтом. Nominatim умеет
# искать по названию и отдавать extratags (website), поэтому это ещё один
# независимый способ найти сайт. Соблюдаем лимит 1 запрос в секунду.

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_TTL = 30 * 86400
_nom_lock = threading.Lock()
_nom_last = 0.0
_NOM_GAP = 1.05


def _worth_lookup(name):
    """Стоит ли искать название в Nominatim/Wikidata."""
    tokens = [t for t in _brand_tokens(name) if len(t) >= 4]
    if not tokens:
        return False
    return len(tokens) >= 2 or len(tokens[0]) >= 6


def _same_place_name(a, b):
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) >= 5 and (na in nb or nb in na):
        return True
    tokens = [t for t in _brand_tokens(a) if len(t) >= 3]
    return bool(tokens) and all(t in nb for t in tokens)


def _nominatim_site(item, country="BY"):
    name = (item.get("name") or "").strip()
    if len(name) < 3:
        return None
    city = (item.get("city") or "").strip()
    key = hashlib.sha1(
        f"v5|{country}|{city}|{name}".lower().encode("utf-8")
    ).hexdigest()
    cached = cache.get("nominatim", key, NOMINATIM_TTL)
    if cached is not None:
        return cached.get("site") or None

    global _nom_last
    # Публичный Nominatim просит не чаще 1 запроса в секунду. Задание идёт
    # в 8 потоков, поэтому один запрос берёт «слот», а остальные, чтобы не
    # тормозить поиск, просто пропускают этот слой (их проверит кэш/другие
    # слои). Так общая скорость поиска не падает.
    if not _nom_lock.acquire(timeout=0.2):
        return None
    try:
        wait = _gap(_NOM_GAP) - (time.time() - _nom_last)
        if wait > 0:
            time.sleep(wait)
        _nom_last = time.time()
    finally:
        _nom_lock.release()

    query = urllib.parse.urlencode({
        "q": f"{_deconfuse(name)}, {city}" if city else _deconfuse(name),
        "format": "jsonv2",
        "limit": "8",
        "addressdetails": "1",
        "extratags": "1",
        "accept-language": "ru",
        "countrycodes": (country or "BY").lower(),
    })
    req = urllib.request.Request(
        NOMINATIM_URL + "?" + query,
        headers={
            "User-Agent": "TeleOsintParser/3.0 (local)",
            "Accept": "application/json",
            "Accept-Language": "ru",
        },
    )
    site = ""
    try:
        with urllib.request.urlopen(req, timeout=4 if _BOOST else 12) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        if isinstance(data, list):
            for row in data[:8]:
                if not _same_place_name(name, row.get("name") or ""):
                    continue
                et = row.get("extratags") or {}
                value = (
                    et.get("website") or et.get("contact:website")
                    or et.get("url") or et.get("contact:url")
                    or et.get("brand:website") or ""
                ).strip()
                if value.startswith("http"):
                    site = value
                    break
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError, ValueError, json.JSONDecodeError):
        site = ""
    cache.set("nominatim", key, {"site": site})
    return site or None


def _wikidata_search_site(name):
    """Ищет сущность Wikidata по названию и берёт её официальный сайт."""
    key = hashlib.sha1(f"v3|{name}".lower().encode("utf-8")).hexdigest()
    cached = cache.get("wikidata_search", key, WIKIDATA_TTL)
    if cached is not None:
        return cached.get("site") or None
    query = urllib.parse.urlencode({
        "action": "wbsearchentities",
        "search": name,
        "language": "ru",
        "uselang": "ru",
        "limit": "6",
        "format": "json",
        "formatversion": "2",
    })
    r = _http("https://www.wikidata.org/w/api.php?" + query, timeout=8, as_json=True)
    site = ""
    if r and isinstance(r.get("json"), dict):
        qids = []
        for row in r["json"].get("search") or []:
            label = row.get("label") or ""
            match = (row.get("match") or {}).get("text") or ""
            if _same_place_name(name, label) or _same_place_name(name, match):
                qid = row.get("id") or ""
                if re.match(r"^Q\d+$", qid):
                    qids.append(qid)
        if qids:
            site = _wikidata_site(qids) or ""
    cache.set("wikidata_search", key, {"site": site})
    return site or None



_CONFUSABLES = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K",
    "М": "M", "О": "O", "Р": "P", "Т": "T", "Х": "X", "У": "Y",
    "І": "I", "Ј": "J", "Ѕ": "S",
    "а": "a", "в": "b", "с": "c", "е": "e", "н": "h", "к": "k",
    "м": "m", "о": "o", "р": "p", "т": "t", "х": "x", "у": "y",
    "і": "i", "ј": "j", "ѕ": "s",
})


def _deconfuse(text):
    """Убрать кириллические двойники латиницы в смешанных словах.

    В OSM встречается «Cinema Сity» с кириллической «С». Поисковики
    такое имя не находят, поэтому в словах с латиницей заменяем
    похожие кириллические буквы на латинские.
    """
    def fix(word):
        if re.search(r"[A-Za-z]", word):
            return word.translate(_CONFUSABLES)
        return word
    return re.sub(r"\S+", lambda m: fix(m.group(0)), text or "")


def _squash(s):
    s = _deconfuse((s or "").lower().replace("ё", "е"))
    return re.sub(r"[^a-zа-я0-9]", "", s)


def _addr_bits(text):
    t = (text or "").lower().replace("ё", "е")
    words = re.findall(r"[a-zа-я]{4,}", t)
    nums = re.findall(r"\d+[a-zа-я]?", t)
    return set(words), set(nums)


def _address_match(ours, theirs):
    if not ours or not theirs:
        return False
    wa, na = _addr_bits(ours)
    wb, nb = _addr_bits(theirs)
    # Без номера дома это не адрес, а просто город: подтвердить нечем.
    if not na or not nb:
        return False
    return bool(wa & wb) and bool(na & nb)


def _phone_tail(value):
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else ""


def _phone_match(phones, contacts):
    ours = {_phone_tail(p) for p in (phones or []) if _phone_tail(p)}
    if not ours:
        return False
    for val in contacts or []:
        if _phone_tail(val) in ours:
            return True
    return False


def _distinctive(name):
    """Есть ли в названии что-то, кроме родового слова.

    «Виктория», «Оптика», «Аптека №46» — не отличить от сотни других.
    «Белиссима», «True Burgers», «120 на 80» — уже уникальны.
    """
    rest = []
    for w in _norm(name).split():
        if not w or w in GENERIC or w in LEGAL:
            continue
        rest.append(w)
    squashed = "".join(rest)
    return len(squashed) >= 2


# ------------------------------------------------------------------ 2GIS
#
# У 2ГИС есть открытый поисковый API, которым пользуется их собственный
# сайт. Он отдаёт контакты организации, включая сайт, и покрывает Россию
# и Казахстан. Ключ может смениться — поэтому их несколько и любой сбой
# просто пропускает этот слой.

TWOGIS_KEYS = ("rutnpt3272", "ruxlih0718")
TWOGIS_TTL = 14 * 86400
_twogis_lock = threading.Lock()
_twogis_last = 0.0
_TWOGIS_GAP = 0.12


def _latin(s):
    return _squash(_translit(s))


def _phon(s):
    """Упрощённая фонетика для латиницы/транслита.

    «Сити» и «City», «Джинс» и «Jeans» — одно и то же название,
    записанное разными алфавитами. Приводим похожие согласные к
    общему виду, чтобы сравнивать такие пары.
    """
    v = _latin(s)
    v = v.replace("ph", "f").replace("ck", "k").replace("x", "ks").replace("w", "v")
    v = re.sub(r"c(?=[eiy])", "s", v)
    v = v.replace("c", "k").replace("y", "i").replace("j", "dzh")
    v = re.sub(r"(.)\1+", r"\1", v)
    return v


def _name_match(ours, theirs, loose=False):
    """Насколько хорошо название из 2ГИС совпадает с нашим.

    Названия могут отличаться алфавитом («Белиссима» / «Belissima»),
    порядком слов («Би-Эй-Си» / «Эй Би Си») или уточнением
    («120 на 80» / «120/80, аптека»).
    """
    if not ours or not theirs:
        return 0
    va = {_squash(ours), _latin(ours), _phon(ours)}
    vb = {_squash(theirs), _latin(theirs), _phon(theirs)}
    if va & vb:
        return 2
    for a in va:
        for b in vb:
            if len(a) >= 3 and len(b) >= 3 and (a in b or b in a):
                return 2 if min(len(a), len(b)) >= 6 else 1
    digits = re.findall(r"\d+", _norm(ours))
    blob = _latin(theirs)
    if digits and all(re.search(r"(?<!\d)" + re.escape(d) + r"(?!\d)", blob) for d in digits):
        return 2
    words = [
        w for w in re.findall(r"[a-zа-я0-9]+", _norm(ours))
        if w not in GENERIC and w not in LEGAL
    ]
    tokens = {_latin(w) for w in words}
    tokens = {t for t in tokens if len(t) >= 2}
    if tokens and all(t in blob for t in tokens):
        return 2
    if loose:
        # Частичное совпадение: «AUDI центр Беляево» и «Ац Беляево»
        # совпадают по «Беляево», «City Джинс» и «Сити Dжинс» — по «Джинс».
        # Берём только длинные токены, чтобы не цепляться за предлоги.
        strong = []
        for w in _norm(ours).split():
            if w in GENERIC or w in LEGAL or w.isdigit():
                continue
            t = _latin(w)
            if len(t) >= 5:
                strong.append(t)
        if strong:
            their_ph = _phon(theirs)
            hit = sum(1 for t in strong if t in blob or _phon(t) in their_ph)
            if hit and hit * 2 >= len(strong):
                return 1
    return 0


def _category_match(ours, categories):
    """Совпадает ли рубрика карточки с категорией из OSM."""
    mine = _norm(ours)
    if not mine:
        return False
    for cat in categories or []:
        name = cat.get("name") if isinstance(cat, dict) else str(cat)
        norm = _norm(name)
        if norm and (norm in mine or mine in norm):
            return True
    return False


def _strong_name_tokens(name):
    out = []
    for word in _norm(name).split():
        if word in GENERIC or word in LEGAL or word.isdigit():
            continue
        token = _latin(word)
        if len(token) >= 3:
            out.append(token)
    return out


def _partial_domain_ok(name, title, url):
    """Подтверждает частичное совпадение названия доменом сайта.

    «AUDI центр Беляево» и карточка «Ац Беляево» совпадают только по
    «Беляево», но домен audi-belyaevo.ru содержит оба слова. А
    «Автоцентр Люблино» и «АвтоТехЦентр Любли-но» совпадают лишь по
    району — чужой домен sto-lublino.ru второе слово не содержит.
    """
    tokens = _strong_name_tokens(name)
    if not tokens:
        return False
    title_blob = _latin(title)
    title_ph = _phon(title)
    missing = [t for t in tokens if t not in title_blob and _phon(t) not in title_ph]
    if not missing:
        return True
    domain = _registrable(url) or ""
    domain_blob = _latin(domain)
    domain_ph = _phon(domain)
    return all(t in domain_blob or _phon(t) in domain_ph for t in missing)


def _twogis_site(item, country="RU"):
    name = (item.get("name") or "").strip()
    if len(name) < 2:
        return None
    city = (item.get("city") or "").strip()
    key = hashlib.sha1(
        f"v8|{country}|{city}|{name}".lower().encode("utf-8")
    ).hexdigest()
    cached = _cached_site("twogis", key, TWOGIS_TTL)
    if cached:
        return cached

    global _twogis_last
    if not _twogis_lock.acquire(timeout=0.15 if _BOOST else 0.8):
        return None
    try:
        wait = _gap(_TWOGIS_GAP) - (time.time() - _twogis_last)
        if wait > 0:
            time.sleep(wait)
        _twogis_last = time.time()
    finally:
        _twogis_lock.release()

    query = {"q": f"{_deconfuse(name)}, {city}" if city else _deconfuse(name), "type": "branch",
             "page_size": "10",
             "fields": "items.contact_groups,items.name,items.address,items.address_name,items.adm_div"}
    data = None
    for api_key in TWOGIS_KEYS:
        body = dict(query)
        body["key"] = api_key
        url = "https://catalog.api.2gis.com/3.0/items?" + urllib.parse.urlencode(body)
        r = _http(url, timeout=8, as_json=True)
        if not r or not isinstance(r.get("json"), dict):
            continue
        meta = r["json"].get("meta") or {}
        if meta.get("code") == 200:
            data = r["json"]
            break
        if meta.get("code") in (401, 403):
            continue
        # Нет данных по этому городу (например, Беларусь) — не повторяем.
        data = r["json"]
        break
    if not data:
        # Сеть/API недоступны: пустоту не кэшируем, иначе сайт потеряется.
        _mark_fail()
        return None
    if (data.get("meta") or {}).get("code") != 200 and not data.get("result"):
        cache.set("twogis", key, {"site": ""})
        return None

    strict = not _distinctive(name) and not re.search(r"\d", name)
    best = ""
    best_score = -1
    for entry in ((data.get("result") or {}).get("items") or []):
        inm = entry.get("name") or ""
        if not inm:
            continue
        match = _name_match(name, inm)
        if not match:
            continue
        site = ""
        phones = []
        for group in entry.get("contact_groups") or []:
            for contact in group.get("contacts") or []:
                ctype = contact.get("type") or ""
                if ctype == "website":
                    site = (contact.get("url") or contact.get("print_text")
                            or contact.get("text") or "").strip()
                elif ctype == "phone":
                    phones.append(contact.get("value") or contact.get("text") or "")
        if not site.startswith("http"):
            continue
        if _is_junk_site(site):
            continue
        addr = entry.get("address_name") or ""
        score = match
        if _address_match(item.get("address"), addr):
            score += 3
        if _phone_match(item.get("phones"), phones):
            score += 4
        if strict and score < 3:
            continue
        if score > best_score:
            best_score = score
            best = site
    cache.set("twogis", key, {"site": best})
    return best or None


# ------------------------------------------------------------------ Google Maps
#
# Страница поиска Google Maps с параметром tbm=map отдаёт данные места
# (включая ссылку «Сайт») обычным HTTP-ответом, без браузера и API-ключа.
# Для локального заведения это одно место в ответе, поэтому внешняя
# ссылка из него — и есть кнопка «Сайт» в Google Картах.

GOOGLE_MAPS_TTL = 14 * 86400
_gm_lock = threading.Lock()
_gm_last = 0.0
_GM_GAP = 0.15
_GM_BAD = re.compile(
    r"google|gstatic|schema\.org|w3\.org|googleusercontent|youtube|ytimg|"
    r"doubleclick|googletagmanager|google-analytics|ggpht|gmail|"
    r"facebook\.com/tr|instagram\.com/developer|apple\.com/app",
    re.I,
)


def _google_places(obj):
    """Все карточки мест из ответа Google Maps.

    Карточка — массив, у которого [14] — блок данных места:
    [11] название, [18] адрес, [7][0] ссылка кнопки «Сайт».
    """
    out = []
    seen = set()

    def collect_strings(node, depth=0, acc=None):
        if acc is None:
            acc = []
        if depth > 3:
            return acc
        if isinstance(node, str):
            acc.append(node)
        elif isinstance(node, list):
            for value in node[:40]:
                collect_strings(value, depth + 1, acc)
        elif isinstance(node, dict):
            for value in node.values():
                collect_strings(value, depth + 1, acc)
        return acc

    def walk(node):
        if isinstance(node, list):
            if id(node) in seen:
                return
            seen.add(id(node))
            if len(node) > 14 and isinstance(node[14], list):
                field = node[14]
                title = field[11] if len(field) > 11 and isinstance(field[11], str) else ""
                if title:
                    site = ""
                    if (len(field) > 7 and isinstance(field[7], list) and field[7]
                            and isinstance(field[7][0], str)):
                        site = field[7][0]
                    address = field[18] if len(field) > 18 and isinstance(field[18], str) else ""
                    out.append({
                        "title": title,
                        "address": address,
                        "site": site,
                        "blob": " ".join(collect_strings(field)),
                    })
            for value in node:
                walk(value)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)

    walk(obj)
    unique = []
    seen_places = set()
    for place in out:
        marker = (place["title"], place["address"], place["site"])
        if marker in seen_places:
            continue
        seen_places.add(marker)
        unique.append(place)
    return unique


def _google_website_field(obj):
    """Первый URL из поля «сайт» в данных Google Maps.

    В ответе tbm=map место хранится массивом, где элемент [14][7][0] —
    ссылка кнопки «Сайт». Ищем её по структуре, а не по всему тексту,
    чтобы не принять за сайт ссылку на Википедию или госportal.
    """
    if isinstance(obj, list):
        try:
            field = obj[14]
            if isinstance(field, list) and len(field) > 7:
                site = field[7]
                if isinstance(site, list) and site:
                    url = site[0]
                    if isinstance(url, str) and url.startswith("http"):
                        return url
        except (IndexError, TypeError):
            pass
        for value in obj:
            found = _google_website_field(value)
            if found:
                return found
    elif isinstance(obj, dict):
        for value in obj.values():
            found = _google_website_field(value)
            if found:
                return found
    return ""


def _google_maps_site(item, country="RU"):
    name = (item.get("name") or "").strip()
    if len(name) < 2:
        return None
    city = (item.get("city") or "").strip()
    address = (item.get("address") or "").strip()
    phones = [p for p in (item.get("phones") or []) if p]
    key = hashlib.sha1(
        f"v10|{country}|{city}|{name}".lower().encode("utf-8")
    ).hexdigest()
    cached = _cached_site("google_maps", key, GOOGLE_MAPS_TTL)
    if cached:
        return cached

    global _gm_last
    if not _gm_lock.acquire(timeout=0.15 if _BOOST else 1.0):
        return None
    try:
        wait = _gap(_GM_GAP) - (time.time() - _gm_last)
        if wait > 0:
            time.sleep(wait)
        _gm_last = time.time()
    finally:
        _gm_lock.release()

    strict = not _distinctive(name) and not re.search(r"\d", name)

    def request(query):
        url = (
            "https://www.google.com/search?tbm=map&authuser=0&hl=ru&gl="
            + (country or "RU").lower()
            + "&q=" + urllib.parse.quote(query)
        )
        r = _http(url, timeout=10)
        if not r:
            _mark_fail()
            return None
        raw = (r.get("text") or "").strip()
        if raw.startswith(")]}'"):
            raw = raw.split("\n", 1)[-1]
        try:
            return _google_places(json.loads(raw))
        except (ValueError, TypeError):
            _mark_fail()
            return None

    def pick(places):
        best = ""
        best_score = -1
        for place in places or []:
            site = (place.get("site") or "").strip()
            if not site.startswith("http"):
                continue
            if _GM_BAD.search(_registrable(site) or site) or _is_junk_site(site):
                continue
            theirs = place.get("title") or ""
            their_addr = place.get("address") or ""
            match_score = _name_match(name, theirs, loose=True)
            addr_ok = _address_match(address, their_addr)
            phone_ok = _phone_match(
                phones, re.findall(r"\+?\d[\d\s\-()]{7,}\d", place.get("blob") or "")
            )
            city_ok = bool(city) and _norm(city) in _norm(their_addr)
            # Чужой город с тем же названием (например, мексиканский
            # El Caracol) не должен давать сайт московскому заведению.
            if city and their_addr and not city_ok and not addr_ok:
                continue
            if not match_score and not phone_ok:
                continue
            if not match_score and not (addr_ok or phone_ok):
                continue
            if (match_score < 2 and not addr_ok and not phone_ok
                    and not _partial_domain_ok(name, theirs, site)):
                continue
            if strict and not (addr_ok or phone_ok):
                continue
            score = match_score * 2
            if addr_ok:
                score += 3
            if phone_ok:
                score += 4
            if city_ok:
                score += 1
            if score > best_score:
                best_score = score
                best = site
        return best

    queries = [f"{_deconfuse(name)}, {city}" if city else _deconfuse(name)]
    if address and _squash(address) != _squash(city) and _addr_bits(address)[1]:
        queries.append(f"{_deconfuse(name)}, {_deconfuse(address)}")
    responded = False
    for q in queries:
        places = request(q)
        if places is None:
            continue
        responded = True
        site = pick(places)
        if site:
            cache.set("google_maps", key, {"site": site})
            return site
    if responded:
        cache.set("google_maps", key, {"site": ""})
    return None


# ------------------------------------------------------------------ Яндекс Карты
#
# Страница поиска Яндекс Карт отдаёт server-side состояние в теге
# <script type="application/json" class="state-view">. Там перечислены
# организации с адресом, телефоном и полем urls — это и есть кнопка
# «Сайт» в карточке. Работает и для Беларуси, где 2ГИС нет.

YANDEX_MAPS_TTL = 14 * 86400
_ya_lock = threading.Lock()
_ya_last = 0.0
_YA_GAP = 0.3
_ya_fails = 0
_ya_until = 0.0
_YA_BAD = re.compile(
    r"yandex|yastatic|ya\.ru|yandex\.net|webmoney|money\.yandex|"
    r"2gis\.ru/directions|2gis\.ru/search",
    re.I,
)


def _yandex_items(state):
    """Все карточки организаций из состояния страницы.

    В зависимости от запроса они лежат либо в stack[].results.items,
    либо глубже — stack[].response.items[].businesses.items. Поэтому
    просто обходим дерево и берём объекты с названием и контактами.
    """
    out = []
    seen = set()

    def walk(node):
        if isinstance(node, dict):
            if node.get("title") and (
                "urls" in node or "fullAddress" in node or "phones" in node
            ):
                marker = node.get("id") or id(node)
                if marker not in seen:
                    seen.add(marker)
                    out.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(state)
    return out


def _yandex_html(url, timeout=14):
    """Запросить страницу Яндекс Карт «как браузер».

    Общий _http() отдаёт облегчённую версию без состояния (Яндекс
    реагирует на Accept-Encoding/Connection), поэтому здесь свои заголовки.
    """
    if _BOOST:
        timeout = min(timeout, 3)
    headers = {
        "User-Agent": UA,
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status >= 400:
                return ""
            raw = r.read(1500000)
            charset = r.headers.get_content_charset() or "utf-8"
            try:
                return raw.decode(charset, "replace")
            except LookupError:
                return raw.decode("utf-8", "replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
        return ""


def _yandex_maps_site(item, country="RU"):
    global _ya_last, _ya_fails, _ya_until
    name = (item.get("name") or "").strip()
    if len(name) < 2:
        return None
    if time.time() < _ya_until:
        _mark_fail()
        return None
    city = (item.get("city") or "").strip()
    address = (item.get("address") or "").strip()
    key = hashlib.sha1(
        f"v12|{country}|{city}|{name}|{address}".lower().encode("utf-8")
    ).hexdigest()
    cached = _cached_site("yandex_maps", key, YANDEX_MAPS_TTL)
    if cached:
        return cached

    target_phones = [p for p in (item.get("phones") or []) if p]
    strict = not _distinctive(name) and not re.search(r"\d", name)

    def load(query):
        """Запросить карточки по строке и вернуть список (None при сбое)."""
        global _ya_last, _ya_fails, _ya_until
        if not _ya_lock.acquire(timeout=0.2 if _BOOST else 1.2):
            return None
        try:
            wait = _gap(_YA_GAP) - (time.time() - _ya_last)
            if wait > 0:
                time.sleep(wait)
            _ya_last = time.time()
        finally:
            _ya_lock.release()
        url = "https://yandex.by/maps/?text=" + urllib.parse.quote(query) + "&lang=ru"
        text = _yandex_html(url)
        match = re.search(
            r'<script type="application/json" class="state-view">(.*?)</script>',
            text, re.S,
        )
        if not match:
            # Капча или сбой сети: не кэшируем пустоту, чтобы не потерять сайт.
            _ya_fails += 1
            if _ya_fails >= 3:
                _ya_until = time.time() + _health_ttl
            _mark_fail()
            return None
        _ya_fails = 0
        _ya_until = 0.0
        try:
            state = json.loads(match.group(1))
        except ValueError:
            _mark_fail()
            return None
        return _yandex_items(state)

    def pick(items, require_phone=False):
        best = ""
        best_score = -1
        for entry in items or []:
            title = entry.get("title") or entry.get("shortTitle") or ""
            if not title:
                continue
            match_score = _name_match(name, title, loose=True)
            phones = [
                p.get("value") or p.get("number") or ""
                for p in (entry.get("phones") or [])
                if isinstance(p, dict)
            ]
            phone_ok = _phone_match(target_phones, phones)
            addr_ok = _address_match(address, entry.get("fullAddress") or "")
            cat_ok = _category_match(
                item.get("category") or item.get("description") or "",
                entry.get("categories"),
            )
            # Если у нас есть телефон, а в карточке другой — это чужое
            # заведение, даже если название похоже (но тот же адрес и
            # рубрика считаем подтверждением: телефон могли сменить).
            if (target_phones and any(_phone_tail(p) for p in phones)
                    and not phone_ok and not (addr_ok and cat_ok)
                    and match_score < 2):
                continue
            if require_phone and not phone_ok:
                continue
            # Название может не совпасть («Ац Беляево» вместо «AUDI центр
            # Беляево»), поэтому принимаем телефон, либо точный адрес
            # вместе с той же рубрикой (например, «Автоцентр Люблино»).
            if not require_phone and not match_score and not phone_ok and not (addr_ok and cat_ok):
                continue
            urls = [
                u for u in (entry.get("urls") or [])
                if isinstance(u, str) and u.startswith("http")
                and not _YA_BAD.search(_registrable(u) or u)
                and not _is_junk_site(u)
            ]
            if not urls:
                continue
            # Частичное совпадение названия подтверждаем доменом, иначе
            # легко принять соседнее заведение из того же района.
            if (match_score < 2 and not addr_ok and not phone_ok
                    and not _partial_domain_ok(name, title, urls[0])):
                continue
            score = match_score
            if addr_ok:
                score += 3
            if phone_ok:
                score += 4
            if cat_ok:
                score += 2
            if strict and not require_phone and not (phone_ok or (addr_ok and cat_ok)) and score < 3:
                continue
            if score > best_score:
                best_score = score
                best = urls[0]
        return best

    q = f"{_deconfuse(name)}, {city}" if city else _deconfuse(name)
    items = load(q)
    best = pick(items) if items is not None else ""
    # Если карточка не нашлась по названию, пробуем по телефону: так
    # находятся заведения, которые в Яндексе называются иначе.
    if not best and items is not None and target_phones:
        for phone in target_phones[:2]:
            found = load(_deconfuse(phone))
            if found is None:
                break
            best = pick(found, require_phone=True)
            if best:
                break
    cache.set("yandex_maps", key, {"site": best})
    return best or None


def _parking(text):
    low = (text or "").lower()
    return any(p in low for p in PARKING)


# ------------------------------------------------------------------ движки

def _engine_available(name):
    with _health_lock:
        h = _health.get(name)
        if not h:
            return True
        return time.time() >= h.get("until", 0)


def _engine_mark(name, ok):
    with _health_lock:
        if ok:
            _health[name] = {"fails": 0, "until": 0}
            return
        h = _health.get(name) or {"fails": 0, "until": 0}
        h["fails"] = int(h.get("fails", 0)) + 1
        if h["fails"] >= 2:
            h["until"] = time.time() + _health_ttl
        _health[name] = h


def _decode_bing(url):
    url = html_lib.unescape(url or "")
    m = re.search(r"[?&]u=a1([A-Za-z0-9_\-]+)", url)
    if not m:
        return url
    s = m.group(1)
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return url


def _engine_bing(q):
    url = "https://www.bing.com/search?q=" + urllib.parse.quote(q) + "&setlang=ru&count=20&mkt=ru-RU"
    r = _http(url, timeout=8)
    if not r:
        return None
    h = html_lib.unescape(r["text"])
    low = h.lower()
    if "captcha" in low or "verify you are human" in low:
        return None
    blocks = re.split(r'<li class="b_algo"', h)[1:]
    out = []
    for b in blocks:
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', b, flags=re.S)
        if not m:
            continue
        u = _decode_bing(m.group(1))
        title = _strip_html(m.group(2))
        sm = re.search(r'<p[^>]*class="[^"]*b_lineclamp[^"]*"[^>]*>(.*?)</p>', b, flags=re.S)
        if not sm:
            sm = re.search(r"<p[^>]*>(.*?)</p>", b, flags=re.S)
        snippet = _strip_html(sm.group(1)) if sm else ""
        if u and not u.startswith("https://www.bing.com/ck"):
            out.append({"url": u, "title": title, "snippet": snippet})
    if out:
        return out
    if "b_no" in low or "нет результатов" in low or "no results" in low:
        return []
    return None


def _engine_ddg(q):
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
    r = _http(url, timeout=8)
    if not r:
        return None
    h = r["text"]
    if "anomaly" in h.lower() or "captcha" in h.lower():
        return None
    out = []
    for m in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', h, flags=re.S
    ):
        u = html_lib.unescape(m.group(1))
        if "uddg=" in u:
            try:
                u = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)["uddg"][0])
            except (KeyError, IndexError, ValueError):
                pass
        out.append({"url": u, "title": _strip_html(m.group(2)), "snippet": ""})
    if out:
        # сниппеты отдельным проходом
        snips = re.findall(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', h, flags=re.S)
        for i, s in enumerate(snips[: len(out)]):
            out[i]["snippet"] = _strip_html(s)
        return out
    if "no-results" in h or "ничего не найдено" in h.lower():
        return []
    return None


def _engine_google(q):
    url = "https://www.google.com/search?q=" + urllib.parse.quote(q) + "&num=20&hl=ru&gbv=1"
    r = _http(url, timeout=8)
    if not r:
        return None
    h = r["text"]
    if "captcha" in h.lower() or "enable-javascript" in h.lower():
        return None
    out = []
    for m in re.finditer(r'href="/url\?q=([^"&]+)[^"]*"[^>]*>(.*?)</a>', h, flags=re.S):
        u = urllib.parse.unquote(m.group(1))
        if not u.startswith("http"):
            continue
        out.append({"url": u, "title": _strip_html(m.group(2)), "snippet": ""})
    if not out:
        for m in re.finditer(r'<a[^>]+href="(https?://[^"]+)"[^>]*>\s*<h3[^>]*>(.*?)</h3>', h, flags=re.S):
            out.append({"url": html_lib.unescape(m.group(1)), "title": _strip_html(m.group(2)), "snippet": ""})
    return out if out else None


def _engine_mojeek(q):
    url = "https://www.mojeek.com/search?q=" + urllib.parse.quote(q)
    r = _http(url, timeout=8)
    if not r:
        return None
    h = r["text"]
    if "captcha" in h.lower():
        return None
    out = []
    for m in re.finditer(r'<a[^>]+class="ob"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', h, flags=re.S):
        out.append({"url": html_lib.unescape(m.group(1)), "title": _strip_html(m.group(2)), "snippet": ""})
    if not out:
        for m in re.finditer(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', h, flags=re.S):
            out.append({"url": html_lib.unescape(m.group(1)), "title": _strip_html(m.group(2)), "snippet": ""})
    return out if out else None


def _engine_searx(q):
    instances = [
        "https://searx.be", "https://search.inetol.net", "https://priv.au",
        "https://opnxng.com", "https://search.rhscz.eu", "https://searx.tiekoetter.com",
    ]
    for base in instances:
        if not _engine_available("searx"):
            return None
        url = base + "/search?q=" + urllib.parse.quote(q) + "&format=json&language=ru"
        r = _http(url, timeout=6, as_json=True)
        if r and isinstance(r.get("json"), dict):
            results = r["json"].get("results") or []
            if results:
                return [
                    {"url": x.get("url", ""), "title": x.get("title", ""), "snippet": x.get("content", "")}
                    for x in results[:20] if x.get("url")
                ]
            return []
        # HTML-фолбэк
        r = _http(base + "/search?q=" + urllib.parse.quote(q), timeout=6)
        if r:
            h = r["text"]
            out = []
            for m in re.finditer(
                r'<article[^>]+class="[^"]*result[^"]*".*?<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>',
                h, flags=re.S,
            ):
                out.append({"url": m.group(1), "title": _strip_html(m.group(2)), "snippet": ""})
            if out:
                return out
    return None


ENGINES = {
    "bing": _engine_bing,
    "ddg": _engine_ddg,
    "google": _engine_google,
    "mojeek": _engine_mojeek,
    "searx": _engine_searx,
}


def _run_engines(names, q, timeout=9):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(names) or 1) as ex:
        futs = {ex.submit(ENGINES[n], q): n for n in names if n in ENGINES}
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=timeout):
                name = futs[fut]
                try:
                    out[name] = fut.result()
                except Exception:  # noqa: BLE001 - движок не должен ронять проверку
                    out[name] = None
        except concurrent.futures.TimeoutError:
            for fut, name in futs.items():
                if name not in out:
                    out[name] = None
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def _web_search(name, city, country, force=False):
    key = hashlib.sha1(f"v5|{country}|{city}|{name}".lower().encode("utf-8")).hexdigest()
    if not force:
        cached = cache.get("search", key, SEARCH_TTL)
        if cached:
            return cached
    q = f'"{_deconfuse(name)}" {city}'
    primary = [n for n in ("bing", "ddg", "google") if _engine_available(n)]
    raw = _run_engines(primary, q, timeout=4 if _BOOST else 9) if primary else {}
    if not any(raw.values()):
        fallback = [n for n in ("mojeek", "searx") if _engine_available(n)]
        if fallback:
            raw.update(_run_engines(fallback, q, timeout=4 if _BOOST else 7))

    tokens = _brand_tokens(name)
    full = _norm(name)
    engines = {}
    usable = []
    checked = []
    empty = []
    all_results = []
    for eng, results in raw.items():
        if results is None:
            engines[eng] = {"status": "fail", "results": []}
            _engine_mark(eng, False)
            continue
        if not results:
            # Пустая выдача — не доказательство: движок мог отдать заглушку
            # или не понять запрос. Такой ответ не повышает уверенность.
            engines[eng] = {"status": "empty", "results": []}
            empty.append(eng)
            _engine_mark(eng, True)
            continue
        relevant = False
        for r in results:
            blob = _norm(f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}")
            if full and len(full) >= 4 and full in blob:
                relevant = True
                break
            # Совпадение только по городу — слабый признак: поисковик мог
            # вернуть городские порталы. Считаем движок рабочим, только если
            # он узнал само название заведения.
            if any(t in blob for t in tokens if len(t) >= 4):
                relevant = True
                break
        if relevant:
            engines[eng] = {"status": "ok", "results": results}
            usable.append(eng)
            checked.append(eng)
            all_results.extend(results)
            _engine_mark(eng, True)
        else:
            engines[eng] = {"status": "garbage", "results": results[:3]}
            _engine_mark(eng, False)

    payload = {
        "ok": bool(usable),
        "usable": usable,
        "empty": empty,
        "checked": checked,
        "engines": engines,
        "results": all_results[:60],
    }
    cache.set("search", key, payload)
    return payload


def _search_hit(results, name, slugs):
    for r in results:
        url = (r.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        domain = _registrable(url)
        if not domain or _is_blacklisted(domain) or _is_social(domain):
            continue
        if _is_media(domain) or _looks_directory(domain) or _is_institutional(domain):
            continue
        labels = domain.split(".")
        slug = re.sub(r"[^a-z0-9]", "", "".join(labels[:-1]).lower())
        if any(len(s) >= 4 and s in slug for s in slugs):
            return url
    return None


# ------------------------------------------------------------------ Wikidata

def _wikidata_site(qids):
    for qid in qids[:3]:
        qid = (qid or "").strip()
        if not re.match(r"^Q\d+$", qid):
            continue
        cached = cache.get("wikidata", qid, WIKIDATA_TTL)
        if cached is not None:
            if cached.get("site"):
                return cached["site"]
            continue
        url = (
            "https://www.wikidata.org/w/api.php?action=wbgetentities&ids="
            + qid
            + "&props=claims&format=json&formatversion=2"
        )
        r = _http(url, timeout=8, as_json=True)
        if not r or not isinstance(r.get("json"), dict):
            continue
        ent = (r["json"].get("entities") or {}).get(qid) or {}
        claims = ent.get("claims") or {}
        site = ""
        for claim in claims.get("P856") or []:
            try:
                val = claim["mainsnak"]["datavalue"]["value"]
            except (KeyError, TypeError):
                continue
            if isinstance(val, str) and val.startswith("http"):
                site = val
                break
        cache.set("wikidata", qid, {"site": site})
        if site:
            return site
    return None


# ------------------------------------------------------------------ домены

def _page_match(html_text, final_url, name, slugs, city, generic):
    title = _extract(html_text, "title")
    h1 = _extract(html_text, "h1")
    text = _strip_html(html_text)
    if _parking(title + " " + text[:6000]):
        return False
    full = _norm(name)
    strong = _norm(f"{title} {h1}")
    tokens = _brand_tokens(name)
    domain = _registrable(final_url)
    dslug = re.sub(r"[^a-z0-9]", "", ".".join(domain.split(".")[:-1]).lower())

    if tokens:
        # Название может быть «Кофейня Кредо», а на сайте — просто «Кредо».
        if all(t in strong for t in tokens):
            return True
        if all(t in _norm(text) for t in tokens):
            if any(s in dslug for s in slugs):
                return True
            if city and _norm(city) in _norm(text):
                return True
        return False

    if full and len(full) >= 4 and full in strong:
        return True
    if full and len(full) >= 4 and full in _norm(text):
        if any(s in dslug for s in slugs):
            return True
        if generic and city and _norm(city) in _norm(text):
            return True
    return False


def _name_domain(name):
    """Название само выглядит как домен: «bombo.ru», «SKQ.One»."""
    raw = re.sub(r"\s+", "", (name or "").lower().replace("ё", "е"))
    if re.match(
        r"^[a-z0-9][a-z0-9.-]{1,62}\."
        r"(ru|by|kz|com|net|org|site|one|shop|store|pro|biz|info|online|io|me|co)$",
        raw,
    ):
        return raw
    return ""


def _probe_domains(item, country):
    name = item.get("name", "")
    slugs = _slugs(name)
    name_domain = _name_domain(name)
    if not slugs and not name_domain:
        return None, 0
    tlds = country_info(country).get("tlds") or ["com"]
    domains = []
    if name_domain:
        domains.append(name_domain)
    for s in slugs:
        for t in tlds:
            d = f"{s}.{t}"
            if d not in domains:
                domains.append(d)
    if not domains:
        return None, 0
    resolved = _dns_many(domains, timeout=8)
    if not resolved:
        return None, len(domains)
    generic = not _brand_tokens(name)
    fetched = set()
    for d in resolved[:5]:
        r = _http(f"https://{d}", timeout=7) or _http(f"http://{d}", timeout=6)
        if not r:
            continue
        fetched.add(d)
        final_domain = _registrable(r["url"])
        if (_is_blacklisted(final_domain) or _is_social(final_domain)
                or _looks_directory(final_domain)
                or _is_institutional(final_domain)):
            continue
        if d == name_domain:
            # Для названия-домена достаточно, чтобы страница была про
            # этот бренд: «ru» в слове «bombo.ru» искать бессмысленно.
            label = _norm(d.split(".")[0])
            title = _norm(_extract(r["text"], "title") + " " + _extract(r["text"], "h1"))
            body = _norm(_strip_html(r["text"])[:6000])
            if label and (label in title or label in body):
                return {"url": r["url"], "domain": d}, len(domains)
            continue
        if _page_match(
            r["text"], r["url"], name, slugs,
            item.get("city") or item.get("address") or "", generic,
        ):
            return {"url": r["url"], "domain": d}, len(domains)
    # Если сайт не открылся (VPN/прокси/сервер режет ботов), но домен
    # в национальной зоне, точно совпадающий с названием, существует —
    # считаем, что сайт есть. Это лучше, чем отдать пользователю сеть
    # с сайтом как «без сайта». Для .com проверка слишком шумная.
    country_tld = (country_info(country).get("tlds") or [""])[0]
    for d in resolved:
        if d in fetched:
            continue
        base = d.split(".")[0]
        if d == name_domain:
            return {"url": "https://" + d, "domain": d, "dns_only": True}, len(domains)
        if country_tld and d.endswith("." + country_tld) and len(base) >= 5 and base in slugs:
            return {"url": "https://" + d, "domain": d, "dns_only": True}, len(domains)
    return None, len(domains)


# ------------------------------------------------------------------ соцсети

def _handle(value):
    v = (value or "").strip()
    if not v:
        return ""
    if v.startswith("http"):
        try:
            path = urllib.parse.urlsplit(v).path.strip("/")
        except ValueError:
            return ""
        return path.split("/")[0].lstrip("@")
    return v.split("/")[0].lstrip("@")


def _social_site(item):
    socials = item.get("socials") or {}
    ig = _handle(socials.get("instagram", ""))
    if ig:
        r = _http(f"https://www.instagram.com/{ig}/", timeout=7)
        if r:
            text = r["text"]
            found = ""
            m = re.search(r'"external_url"\s*:\s*"([^"]+)"', text)
            if m:
                found = m.group(1)
            if not found:
                m = re.search(r'"bio_links"\s*:\s*\[.*?"url"\s*:\s*"([^"]+)"', text, flags=re.S)
                if m:
                    found = m.group(1)
            if found:
                dom = _registrable(found)
                if dom and not _is_blacklisted(dom) and not _is_social(dom):
                    return {"url": found, "source": "Instagram"}
    vk = _handle(socials.get("vk", ""))
    if vk:
        r = _http(f"https://vk.com/{vk}", timeout=7)
        if r:
            m = re.search(r'"site"\s*:\s*"(https?://[^"]+)"', r["text"])
            if m:
                dom = _registrable(m.group(1))
                if dom and not _is_blacklisted(dom) and not _is_social(dom):
                    return {"url": m.group(1), "source": "VK"}
    tg = _handle(socials.get("telegram", ""))
    if tg and not tg.isdigit():
        r = _http(f"https://t.me/{tg}", timeout=7)
        if r:
            block = r["text"]
            m = re.search(
                r'<div class="tgme_page_description[^"]*"[^>]*>(.*?)</div>',
                block, flags=re.S | re.I,
            )
            if m:
                block = m.group(1)
            for link in re.findall(r'href="(https?://[^"]+)"', block, flags=re.I):
                link = html_lib.unescape(link)
                dom = _registrable(link)
                if not dom or dom in ("t.me", "telegram.me", "telegram.org"):
                    continue
                if _is_blacklisted(dom) or _is_social(dom):
                    continue
                return {"url": link, "source": "Telegram"}
    return None


# ------------------------------------------------------------------ соцсети и логотип

SOCIAL_HOSTS = ("instagram.com", "t.me", "telegram.me", "vk.com", "facebook.com")
_SOCIAL_SKIP = {
    "p", "share", "explore", "accounts", "login", "search", "hashtag", "stories",
    "reel", "reels", "tv", "directory", "help", "about", "privacy", "terms", "api",
    "embed", "widgets", "developer", "developers", "legal", "s", "joinchat",
    "addstickers", "proxy", "socks", "iv", "share.php", "dialog", "im", "away",
    "catalog", "web", "apps", "bots", "blog", "faq", "support", "policy",
}
_SOCIAL_TTL = 30 * 86400
_LOGO_TTL = 30 * 86400


def _social_key(item, country, kind):
    blob = "|".join([
        "v1", kind, country,
        (item.get("name") or "").lower().replace("ё", "е"),
        (item.get("address") or "").lower().replace("ё", "е"),
    ])
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _brand_slug_set(name):
    out = set(_slugs(name))
    for t in _brand_tokens(name):
        if len(t) >= 3:
            out.add(re.sub(r"[^a-z0-9]", "", _translit(t)))
    return {s for s in out if len(s) >= 3}


def _extract_social_links(text):
    out = set()
    for m in re.finditer(
        r"(?:https?://)?(?:www\.)?"
        r"(instagram\.com|t\.me|telegram\.me|vk\.com|facebook\.com)"
        r"/(\+?[A-Za-z0-9_.\-]{2,64})",
        text or "", flags=re.I,
    ):
        host = m.group(1).lower()
        handle = m.group(2).strip(".-").lower()
        if not handle or handle in _SOCIAL_SKIP:
            continue
        out.add((host, handle))
    return out


def _site_url_for(item):
    if item.get("osm_website"):
        return item["osm_website"]
    sc = item.get("site_check") or {}
    if sc.get("status") == "has_site":
        for e in sc.get("evidence") or []:
            if isinstance(e, str) and e.startswith("http"):
                return e
    return ""


def _social_payload(has, confidence, checked, evidence, search=None):
    return {
        "has_social": bool(has),
        "confidence": confidence,
        "checked": checked,
        "evidence": evidence[:6],
        "search_ok": bool(search.get("ok")) if search else False,
        "checked_at": int(time.time()),
    }


def check_social(item, country="BY", force=False):
    """Есть ли у заведения Instagram/Telegram/VK — не только по тегам OSM."""
    country = (country or "BY").upper()
    key = _social_key(item, country, "social")
    if not force:
        cached = cache.get("social", key, _SOCIAL_TTL)
        if cached:
            return cached

    checked = ["OSM"]
    evidence = []
    socials = item.get("socials") or {}
    for kind in ("instagram", "telegram", "vk", "facebook"):
        v = (socials.get(kind) or "").strip()
        if v:
            evidence.append(f"OSM: {kind} — {v[:60]}")
    if evidence:
        res = _social_payload(True, "high", checked, evidence)
        cache.set("social", key, res)
        return res

    # Ссылки на соцсети с собственного сайта.
    site_url = _site_url_for(item)
    if site_url.startswith("http"):
        checked.append("сайт")
        page = _http(site_url, timeout=7)
        if page:
            links = _extract_social_links(page["text"])
            if links:
                evidence = [f"{h}/{handle}" for h, handle in sorted(links)[:4]]
                res = _social_payload(True, "high", checked, evidence)
                cache.set("social", key, res)
                return res

    # Поиск: находим профили, только если результат явно про это заведение.
    checked.append("поиск")
    name = item.get("name") or ""
    search = _web_search(name, item.get("city") or item.get("address") or "", country) if name else None
    tokens = [t for t in _brand_tokens(name) if len(t) >= 3]
    full = _norm(name)
    links = set()
    if search:
        for r in search.get("results") or []:
            blob = _norm(f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}")
            if full and len(full) >= 4 and full not in blob and not any(t in blob for t in tokens):
                continue
            links |= _extract_social_links(
                f"{r.get('url', '')} {r.get('title', '')} {r.get('snippet', '')}"
            )
    if links:
        evidence = [f"{h}/{handle}" for h, handle in sorted(links)[:4]]
        res = _social_payload(True, "high", checked, evidence, search)
        cache.set("social", key, res)
        return res

    if search and search.get("usable"):
        confidence = "high"
    elif site_url.startswith("http"):
        confidence = "medium"
    else:
        confidence = "low"
    res = _social_payload(False, confidence, checked, [], search)
    cache.set("social", key, res)
    return res


def _wikidata_logo(qids):
    for qid in qids[:3]:
        qid = (qid or "").strip()
        if not re.match(r"^Q\d+$", qid):
            continue
        cached = cache.get("wikidata_logo", qid, WIKIDATA_TTL)
        if cached is not None:
            if cached.get("logo"):
                return cached["logo"]
            continue
        url = (
            "https://www.wikidata.org/w/api.php?action=wbgetentities&ids="
            + qid + "&props=claims&format=json&formatversion=2"
        )
        r = _http(url, timeout=8, as_json=True)
        if not r or not isinstance(r.get("json"), dict):
            continue
        ent = (r["json"].get("entities") or {}).get(qid) or {}
        logo = ""
        for claim in (ent.get("claims") or {}).get("P154") or []:
            try:
                val = claim["mainsnak"]["datavalue"]["value"]
            except (KeyError, TypeError):
                continue
            if isinstance(val, str) and val:
                logo = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(val)
                break
        cache.set("wikidata_logo", qid, {"logo": logo})
        if logo:
            return logo
    return ""


def _page_logo(html_text, final_url):
    if re.search(r'itemprop=["\']logo["\']', html_text, flags=re.I):
        return final_url
    if re.search(r'<[^>]+(?:class|id|alt)=["\'][^"\']*logo[^"\']*["\']', html_text, flags=re.I):
        return final_url
    if re.search(r'<[^>]+src=["\'][^"\']*logo[^"\']*["\']', html_text, flags=re.I):
        return final_url
    if re.search(r'<meta[^>]+property=["\']og:image["\']', html_text, flags=re.I):
        return final_url
    if re.search(r'<link[^>]+rel=["\'][^"\']*icon', html_text, flags=re.I):
        return final_url
    return ""


def check_logo(item, country="BY", force=False):
    """Есть ли у заведения логотип: теги OSM, Wikidata P154, сайт."""
    country = (country or "BY").upper()
    key = _social_key(item, country, "logo")
    if not force:
        cached = cache.get("logo", key, _LOGO_TTL)
        if cached:
            return cached

    checked = ["OSM"]
    if item.get("osm_logo"):
        res = {
            "has_logo": True, "confidence": "high", "checked": checked,
            "evidence": [item["osm_logo"]], "checked_at": int(time.time()),
        }
        cache.set("logo", key, res)
        return res

    qids = [item.get("brand_wikidata"), item.get("wikidata"), item.get("operator_wikidata")]
    qids = [q for q in qids if q]
    if qids:
        checked.append("Wikidata")
        logo = _wikidata_logo(qids)
        if logo:
            res = {
                "has_logo": True, "confidence": "high", "checked": checked,
                "evidence": [logo], "checked_at": int(time.time()),
            }
            cache.set("logo", key, res)
            return res

    site_url = _site_url_for(item)
    if site_url.startswith("http"):
        checked.append("сайт")
        page = _http(site_url, timeout=7)
        if page and _page_logo(page["text"], page["url"]):
            res = {
                "has_logo": True, "confidence": "medium", "checked": checked,
                "evidence": [site_url], "checked_at": int(time.time()),
            }
            cache.set("logo", key, res)
            return res

    sc = item.get("site_check") or {}
    confidence = "high" if sc.get("status") == "no_site" and sc.get("confidence") in ("high", "medium") else "medium"
    res = {
        "has_logo": False, "confidence": confidence, "checked": checked,
        "evidence": [], "checked_at": int(time.time()),
    }
    cache.set("logo", key, res)
    return res


# ------------------------------------------------------------------ вердикт

def _cache_key(item, country):
    blob = "|".join([
        "v20",
        country,
        (item.get("name") or "").lower().replace("ё", "е"),
        (item.get("address") or "").lower().replace("ё", "е"),
    ])
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _result(status, confidence, checked, evidence, search, probes):
    return {
        "status": status,
        "confidence": confidence,
        "checked": checked,
        "evidence": evidence,
        "search_ok": bool(search.get("ok")) if search else False,
        "search_engines": search.get("usable", []) if search else [],
        "domains_checked": probes,
        "checked_at": int(time.time()),
    }


def check_site(item, country="BY", force=False):
    country = (country or "BY").upper()
    key = _cache_key(item, country)
    if not force:
        cached = cache.get("site", key, SITE_TTL)
        if cached and cached.get("status") == "has_site":
            ev = cached.get("evidence") or []
            if ev and str(ev[0]).startswith("http") and _is_junk_site(str(ev[0])):
                cached = None
        expires = (cached or {}).get("expires_at")
        if cached and not (expires and time.time() > expires):
            return cached

    checked = ["OSM"]
    evidence = []
    name = item.get("name") or ""
    brand = item.get("brand") or ""
    _take_fails()  # сбросить счётчик сбоев слоёв для этого потока

    # 1. OSM
    if item.get("osm_website"):
        res = _result("has_site", "high", checked, [item["osm_website"]], None, 0)
        cache.set("site", key, res)
        return res

    # 2. Известная сеть
    norm = _norm_name(name)
    norm_brand = _norm_name(brand)
    for chain in CHAINS:
        c = _norm_name(chain)
        if not c:
            continue
        if norm == c or norm.startswith(c + " ") or (norm_brand and norm_brand == c):
            res = _result("has_site", "high", checked, [f"известная сеть: {chain}"], None, 0)
            cache.set("site", key, res)
            return res

    # 3. Wikidata
    qids = [item.get("brand_wikidata"), item.get("wikidata"), item.get("operator_wikidata")]
    qids = [q for q in qids if q]
    if qids:
        checked.append("Wikidata")
        site = _wikidata_site(qids)
        if site:
            res = _result("has_site", "high", checked, [site], None, 0)
            cache.set("site", key, res)
            return res

    # 4. Google Карты: кнопка «Сайт» у места.
    checked.append("Google Карты")
    site = _google_maps_site(item, country)
    if site:
        res = _result("has_site", "high", checked, [site], None, 0)
        cache.set("site", key, res)
        return res

    # 5. 2ГИС: контакты организации (Россия, Казахстан).
    checked.append("2ГИС")
    site = _twogis_site(item, country)
    if site:
        res = _result("has_site", "high", checked, [site], None, 0)
        cache.set("site", key, res)
        return res

    # 6. Яндекс Карты: карточка организации и её кнопка «Сайт».
    checked.append("Яндекс Карты")
    site = _yandex_maps_site(item, country)
    if site:
        res = _result("has_site", "high", checked, [site], None, 0)
        cache.set("site", key, res)
        return res

    # 7. Nominatim: другие филиалы того же места в OSM часто уже с сайтом.
    if _worth_lookup(name):
        checked.append("Nominatim")
        site = _nominatim_site(item, country)
        if site:
            res = _result("has_site", "high", checked, [site], None, 0)
            cache.set("site", key, res)
            return res

    # 7. Wikidata по названию (когда у объекта нет прямого QID).
    if not qids and _worth_lookup(name):
        checked.append("Wikidata: поиск")
        site = _wikidata_search_site(name)
        if site:
            res = _result("has_site", "high", checked, [site], None, 0)
            cache.set("site", key, res)
            return res

    # 8. Домены
    probes = 0
    hit, probes = _probe_domains(item, country)
    if probes:
        checked.append(f"домены: {probes}")
    if hit:
        evidence.append(hit["url"])
        res = _result("has_site", "high", checked, evidence, None, probes)
        cache.set("site", key, res)
        return res

    # 7. Веб-поиск
    place = item.get("city") or item.get("address") or ""
    search = _web_search(name, place, country) if name else None
    if search:
        if search.get("usable"):
            checked.append("поиск: " + ", ".join(ENGINE_LABELS.get(e, e) for e in search["usable"]))
        elif search.get("empty"):
            checked.append("поиск: пустой ответ")
        else:
            checked.append("поиск недоступен")
        found = _search_hit(search.get("results") or [], name, _slugs(name))
        if found:
            evidence.append(found)
            res = _result("has_site", "high", checked, evidence, search, probes)
            cache.set("site", key, res)
            return res

    # 8. Соцсети
    social = _social_site(item)
    if social:
        evidence.append(social["url"])
        checked.append(social["source"])
        res = _result("has_site", "high", checked, evidence, search, probes)
        cache.set("site", key, res)
        return res

    # Вердикт: сайт не найден. «Нет сайта» — это отсутствие доказательств,
    # поэтому долго храним только уверенный результат: иначе один сбой
    # сети на месяц «похоронит» заведение с настоящим сайтом.
    fails = _take_fails()
    if search and search.get("usable") and not fails:
        confidence = "high"
    elif probes or (search and search.get("usable")):
        confidence = "medium"
    else:
        confidence = "low"
    res = _result("no_site", confidence, checked, [], search, probes)
    # Уверенный вердикт живёт 3 дня, средний — 12 часов, слабый — 2 часа.
    # Если карты не ответили, сбой важнее уверенности: 2 часа.
    ttl = {"high": 3 * 86400, "medium": 12 * 3600}.get(confidence, 2 * 3600)
    if fails:
        ttl = 2 * 3600
    res["expires_at"] = int(time.time() + ttl)
    cache.set("site", key, res)
    return res
