"""TeleOsint Parser — поиск заведений без сайта.

Источник данных: OpenStreetMap (Overpass API). Ключи и регистрация не нужны.
Используется только стандартная библиотека Python.

Важно: отсутствие тега website в OSM — это только первый фильтр.
Окончательное решение «есть ли сайт» принимает site_check.py по нескольким
независимым источникам (OSM, Wikidata, домены, поисковые системы, соцсети).
"""
import concurrent.futures
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import cache

BASE = os.path.dirname(os.path.abspath(__file__))

OVERPASS_URLS = [
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json",
    "Accept-Encoding": "identity",
    "Content-Type": "application/x-www-form-urlencoded",
    "Referer": "https://overpass-turbo.eu/",
    "Origin": "https://overpass-turbo.eu",
}
MAX_ITEMS = 1000
MAX_CANDIDATES = 6000
GEO_TTL = 30 * 86400
OVERPASS_TTL = 40 * 60
OVERPASS_STALE = 30 * 86400

# ------------------------------------------------------------------ города

BY_CITIES = [
    "Барановичи", "Белоозёрск", "Береза", "Березино", "Бобруйск", "Борисов", "Брест",
    "Буда-Кошелёво", "Быхов", "Вилейка", "Витебск", "Волковыск", "Ганцевичи", "Глубокое",
    "Гомель", "Горки", "Гродно", "Дзержинск", "Дрогичин", "Дубровно", "Жабинка",
    "Жлобин", "Жодино", "Заславль", "Иваново", "Ивацевичи", "Калинковичи", "Каменец",
    "Кировск", "Климовичи", "Кличев", "Клецк", "Кобрин", "Копыль", "Костюковичи",
    "Краснополье", "Кричев", "Лепель", "Лида", "Логойск", "Лунинец", "Любань",
    "Малорита", "Марьина Горка", "Минск", "Могилёв", "Мозырь", "Молодечно",
    "Мстиславль", "Мядель", "Наровля", "Несвиж", "Новогрудок", "Новополоцк", "Орша",
    "Осиповичи", "Островец", "Ошмяны", "Петриков", "Пинск", "Полоцк", "Поставы",
    "Пружаны", "Речица", "Рогачёв", "Светлогорск", "Сенно", "Слоним", "Слуцк",
    "Смолевичи", "Сморгонь", "Солигорск", "Столбцы", "Толочин", "Фаниполь", "Хойники",
    "Чаусы", "Червень", "Чериков", "Шклов", "Щучин",
]

RU_CITIES = [
    "Москва", "Санкт-Петербург", "Новосибирск", "Екатеринбург", "Казань",
    "Нижний Новгород", "Челябинск", "Красноярск", "Самара", "Уфа", "Ростов-на-Дону",
    "Омск", "Краснодар", "Воронеж", "Пермь", "Волгоград", "Саратов", "Тюмень",
    "Тольятти", "Ижевск", "Барнаул", "Ульяновск", "Иркутск", "Хабаровск", "Ярославль",
    "Владивосток", "Махачкала", "Томск", "Оренбург", "Кемерово", "Новокузнецк",
    "Рязань", "Астрахань", "Набережные Челны", "Пенза", "Липецк", "Киров",
    "Чебоксары", "Тула", "Калининград", "Балашиха", "Курск", "Севастополь", "Сочи",
    "Ставрополь", "Улан-Удэ", "Тверь", "Магнитогорск", "Иваново", "Брянск", "Белгород",
    "Сургут", "Владимир", "Нижний Тагил", "Архангельск", "Чита", "Калуга", "Смоленск",
    "Волжский", "Череповец", "Орёл", "Курган", "Вологда", "Саранск", "Владикавказ",
    "Якутск", "Подольск", "Грозный", "Старый Оскол", "Петрозаводск", "Кострома",
    "Нижневартовск", "Новороссийск", "Йошкар-Ола", "Химки", "Таганрог",
    "Комсомольск-на-Амуре", "Сыктывкар", "Нальчик", "Нижнекамск", "Шахты", "Дзержинск",
    "Орск", "Братск", "Ангарск", "Благовещенск", "Энгельс", "Королёв",
    "Великий Новгород", "Псков", "Мытищи", "Люберцы", "Южно-Сахалинск", "Армавир",
    "Рыбинск", "Балаково", "Северодвинск", "Абакан", "Норильск", "Сызрань",
    "Каменск-Уральский", "Новочеркасск", "Златоуст", "Уссурийск", "Электросталь",
    "Салават", "Миасс", "Первоуральск", "Находка", "Березники", "Рубцовск",
    "Альметьевск", "Копейск", "Пятигорск", "Новомосковск", "Кисловодск", "Нефтекамск",
    "Нефтеюганск", "Октябрьский", "Димитровград", "Батайск", "Новошахтинск", "Серпухов",
    "Щёлково", "Домодедово", "Одинцово", "Красногорск", "Раменское", "Реутов",
    "Жуковский", "Пушкино", "Ногинск", "Долгопрудный", "Лобня", "Клин", "Дубна",
    "Коломна", "Воскресенск", "Сергиев Посад", "Обнинск", "Новочебоксарск", "Хасавюрт",
    "Черкесск", "Дербент", "Невинномысск", "Кызыл", "Железногорск", "Канск",
    "Волгодонск", "Элиста", "Артём", "Междуреченск", "Ленинск-Кузнецкий", "Ачинск",
    "Северск", "Киселёвск", "Прокопьевск", "Бийск", "Бердск", "Искитим", "Кузнецк",
    "Каменск-Шахтинский", "Азов",
]

KZ_CITIES = [
    "Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Тараз", "Павлодар",
    "Усть-Каменогорск", "Семей", "Атырау", "Костанай", "Кызылорда", "Уральск",
    "Петропавловск", "Актау", "Темиртау", "Туркестан", "Кокшетау", "Талдыкорган",
    "Экибастуз", "Конаев", "Рудный", "Жезказган", "Балхаш", "Кентау", "Сатпаев",
    "Риддер", "Степногорск", "Щучинск", "Жанаозен", "Аксай", "Атбасар", "Сарыагаш",
    "Шу", "Жаркент", "Ушарал", "Талгар", "Есик", "Каскелен", "Аягоз",
]

COUNTRIES = {
    "BY": {
        "name": "Беларусь",
        "cities": BY_CITIES,
        "default_city": "Гродно",
        "tlds": ["by", "com", "site"],
        "phone": "375",
    },
    "RU": {
        "name": "Россия",
        "cities": RU_CITIES,
        "default_city": "Москва",
        "tlds": ["ru", "com", "site"],
        "phone": "7",
    },
    "KZ": {
        "name": "Казахстан",
        "cities": KZ_CITIES,
        "default_city": "Алматы",
        "tlds": ["kz", "com", "site"],
        "phone": "7",
    },
}

CITY_ALIASES = {
    ("BY", "Гродно"): ["Гродно", "Hrodna", "Grodno"],
    ("BY", "Минск"): ["Минск", "Minsk"],
    ("BY", "Брест"): ["Брест", "Brest"],
    ("BY", "Витебск"): ["Витебск", "Vitebsk"],
    ("BY", "Гомель"): ["Гомель", "Gomel"],
    ("BY", "Могилёв"): ["Могилёв", "Могилев", "Mogilev"],
    ("RU", "Москва"): ["Москва", "Moscow"],
    ("RU", "Санкт-Петербург"): ["Санкт-Петербург", "Saint Petersburg", "Петербург"],
    ("RU", "Королёв"): ["Королёв", "Королев", "Korolev"],
    ("RU", "Орёл"): ["Орёл", "Орел", "Orel"],
    ("KZ", "Астана"): ["Астана", "Нур-Султан", "Astana", "Nur-Sultan"],
    ("KZ", "Алматы"): ["Алматы", "Алма-Ата", "Almaty"],
    ("KZ", "Шымкент"): ["Шымкент", "Чимкент", "Shymkent"],
    ("KZ", "Усть-Каменогорск"): ["Усть-Каменогорск", "Oskemen", "Öskemen"],
    ("KZ", "Конаев"): ["Конаев", "Капчагай", "Konaev", "Kapchagay"],
}

AMENITIES = (
    "cafe|restaurant|fast_food|bar|pub|dentist|clinic|doctors|pharmacy|veterinary|"
    "car_wash|cinema|language_school|driving_school|beauty|nightclub|ice_cream|"
    "bank|bureau_de_change|car_rental|car_sharing|childcare|copy|"
    "dry_cleaning|employment_agency|financial|funeral_directors|insurance|"
    "internet_cafe|laundry|marketplace|massage|money_lender|payment_centre|"
    "photo|post_office|travel_agency"
)
LEISURE = "fitness_centre|sports_centre|dance|sauna|bowling_alley|amusement_arcade"
TOURISM = "hotel|hostel|guest_house|apartment|motel|bed_and_breakfast"

# Только коммерческие офисы. Школы, вузы, детские сады, госорганы и
# общественные организации — не «заведения» для этого парсера: у них
# почти всегда есть сайт, и они засоряли выдачу.
OFFICES = (
    "company|it|telecom|lawyer|notary|insurance|financial|financial_advisor|"
    "real_estate|estate_agent|travel_agent|accountant|employment_agency|"
    "coworking|advertising_agency|architect|consulting|tax_advisor|surveyor|"
    "engineer|graphic_design|security|translator|moving_company"
)
HEALTHCARE = (
    "clinic|dentist|doctor|pharmacy|hospital|laboratory|physiotherapist|"
    "optometrist|alternative|sample_collection|vaccination_centre|"
    "birthing_centre|rehabilitation|health_centre"
)

AMENITY_ALLOW = set(AMENITIES.split("|"))
LEISURE_ALLOW = set(LEISURE.split("|"))
TOURISM_ALLOW = set(TOURISM.split("|"))
OFFICE_ALLOW = set(OFFICES.split("|"))
HEALTHCARE_ALLOW = set(HEALTHCARE.split("|"))
BAD_SHOP = {"", "no", "yes", "vacant", "disused", "charity", "religion"}

SITE_FILTER = '[!"website"][!"contact:website"][!"url"][!"contact:url"][!"brand:website"]'
PHONE_FILTER = '[~"^(contact:)?(phone|mobile)$"~"."]'
INSTAGRAM_FILTER = '[~"^(contact:)?instagram$"~"."]'

LABELS = {
    "cafe": "Кофейня / кафе", "restaurant": "Ресторан", "fast_food": "Фастфуд", "bar": "Бар",
    "pub": "Паб", "dentist": "Стоматология", "clinic": "Клиника", "doctors": "Медицинский кабинет",
    "pharmacy": "Аптека", "veterinary": "Ветеринарная клиника", "car_wash": "Автомойка",
    "cinema": "Кинотеатр", "language_school": "Языковая школа", "driving_school": "Автошкола",
    "beauty": "Салон красоты", "nightclub": "Ночной клуб", "ice_cream": "Мороженое",
    "hairdresser": "Парикмахерская / барбершоп", "car_repair": "Автосервис", "car": "Автосалон",
    "clothes": "Магазин одежды", "convenience": "Магазин", "supermarket": "Супермаркет",
    "bakery": "Пекарня", "florist": "Цветочный магазин", "jewelry": "Ювелирный магазин",
    "mobile_phone": "Магазин телефонов", "electronics": "Магазин электроники",
    "furniture": "Мебельный магазин", "pet": "Зоомагазин", "books": "Книжный магазин",
    "cosmetics": "Косметика", "optician": "Оптика", "massage": "Массаж", "tattoo": "Тату-салон",
    "car_parts": "Автозапчасти", "tyres": "Шиномонтаж", "shoes": "Магазин обуви",
    "fitness_centre": "Фитнес-клуб", "sports_centre": "Спортивный центр", "dance": "Танцевальная студия",
    "sauna": "Сауна", "hotel": "Отель", "hostel": "Хостел", "guest_house": "Гостевой дом",
    "apartment": "Апартаменты", "motel": "Мотель", "bank": "Банк",
    "bureau_de_change": "Обменник", "car_rental": "Прокат авто", "childcare": "Детский сад",
    "copy": "Копицентр", "dry_cleaning": "Химчистка", "employment_agency": "Кадровое агентство",
    "financial": "Финансовая компания", "insurance": "Страховая", "internet_cafe": "Интернет-кафе",
    "laundry": "Прачечная", "marketplace": "Рынок", "money_lender": "МФО",
    "photo": "Фотостудия", "travel_agency": "Турагентство", "post_office": "Отделение связи",
    "bowling_alley": "Боулинг", "amusement_arcade": "Игровой клуб",
}

OFFICE_LABELS = {
    "telecom": "Телеком-офис", "company": "Офис компании", "it": "IT-офис",
    "lawyer": "Юридический офис", "insurance": "Страховая", "real_estate": "Агентство недвижимости",
    "estate_agent": "Агентство недвижимости", "travel_agent": "Турагентство",
    "accountant": "Бухгалтерская фирма", "financial": "Финансовая компания",
    "employment_agency": "Кадровое агентство", "educational_institution": "Учебный центр",
    "coworking": "Коворкинг", "advertising_agency": "Рекламное агентство",
    "architect": "Архитектурное бюро", "consulting": "Консалтинг", "tax_advisor": "Налоговый консультант",
    "notary": "Нотариус", "research": "Научный центр",
}

_DAYS = [("Mo", "Пн"), ("Tu", "Вт"), ("We", "Ср"), ("Th", "Чт"), ("Fr", "Пт"), ("Sa", "Сб"), ("Su", "Вс")]


# ------------------------------------------------------------------ публичное

def get_countries():
    out = []
    for code, data in COUNTRIES.items():
        names = sorted(set(data["cities"]), key=lambda s: s.lower().replace("ё", "е"))
        out.append({
            "code": code,
            "name": data["name"],
            "cities": names,
            "default_city": data.get("default_city") or (names[0] if names else ""),
        })
    return out


def get_cities(country="BY"):
    data = COUNTRIES.get((country or "BY").upper())
    if not data:
        return []
    return [{"name": n} for n in sorted(set(data["cities"]), key=lambda s: s.lower().replace("ё", "е"))]


def country_info(country):
    return COUNTRIES.get((country or "BY").upper(), COUNTRIES["BY"])


# ------------------------------------------------------------------ гео

def _name_variants(country, city):
    variants = set()
    city = (city or "").strip()
    if not city:
        return []
    variants.add(city)
    if "ё" in city:
        variants.add(city.replace("ё", "е"))
    if "е" in city:
        variants.add(city.replace("е", "ё"))
    for v in CITY_ALIASES.get((country, city), []):
        variants.add(v)
    return sorted(variants, key=len, reverse=True)


def _rx(variants):
    parts = [re.escape(v) for v in variants if v]
    return "^(" + "|".join(parts) + ")$"


def _geo_from_nominatim(country, city):
    """Быстрый и лёгкий способ найти границы города.

    Overpass для поиска области сканирует всю страну и на больших
    странах (Россия) часто отвечает 504. Nominatim отдаёт тот же
    relation по названию за секунды, поэтому пробуем его первым.
    """
    info = country_info(country)
    variants = {v.lower().replace("ё", "е") for v in _name_variants(country, city)}
    query = urllib.parse.urlencode({
        "q": city,
        "format": "jsonv2",
        "limit": "10",
        "addressdetails": "1",
        "accept-language": "ru",
        "countrycodes": country.lower(),
    })
    req = urllib.request.Request(
        "https://nominatim.openstreetmap.org/search?" + query,
        headers={
            "User-Agent": "TeleOsintParser/3.0 (local)",
            "Accept": "application/json",
            "Accept-Language": "ru",
        },
    )
    with urllib.request.urlopen(req, timeout=14) as r:
        data = json.loads(r.read().decode("utf-8", errors="replace"))
    if not isinstance(data, list):
        return None

    def score(x):
        at = (x.get("addresstype") or "").lower()
        kind = (x.get("type") or "").lower()
        name = (x.get("name") or "").lower().replace("ё", "е")
        s = 0
        if at in ("city", "town", "village", "municipality", "borough"):
            s -= 10
        if kind in ("city", "town", "village"):
            s -= 8
        if at in ("state", "region", "province", "county", "district"):
            s += 6
        if name in variants:
            s -= 5
        if x.get("osm_type") == "relation":
            s -= 3
        return s

    rows = [x for x in data if x.get("osm_type") in ("relation", "node") and x.get("osm_id")]
    if not rows:
        return None
    rows.sort(key=score)
    best = rows[0]
    if score(best) > 2:
        return None
    name = best.get("name") or city
    if best.get("osm_type") == "relation":
        rid = int(best["osm_id"])
        return {
            "kind": "area",
            "id": rid,
            "area_id": 3600000000 + rid,
            "name": name,
            "admin_level": "",
            "source": "nominatim",
        }
    place = (best.get("addresstype") or best.get("type") or "city").lower()
    radius = 30000 if place == "city" else 15000 if place == "town" else 8000
    return {
        "kind": "around",
        "lat": float(best["lat"]),
        "lon": float(best["lon"]),
        "radius": radius,
        "name": name,
        "source": "nominatim",
    }


def resolve_city(country, city, force=False):
    """Возвращает область (relation) или точку (node) для города.

    Результат кэшируется надолго: это самая медленная часть запроса.
    """
    country = (country or "BY").upper()
    city = (city or "").strip()
    if not city:
        raise RuntimeError("Не выбран город.")
    info = country_info(country)
    key = f"{country}|{city.lower().replace('ё', 'е')}"
    if not force:
        cached = cache.get("geo", key, GEO_TTL)
        if cached:
            return cached

    try:
        geo = _geo_from_nominatim(country, city)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        geo = None
    if geo:
        cache.set("geo", key, geo)
        return geo

    variants = _name_variants(country, city)
    rx = _rx(variants)
    name_keys = "^(name|name:ru|name:en|name:kk|official_name|alt_name|old_name)$"
    q = f"""[out:json][timeout:40];
area["ISO3166-1"="{country}"]->.c;
(
  rel(area.c)["boundary"="administrative"][~"{name_keys}"~"{rx}"];
  node(area.c)["place"~"^(city|town|village)$"][~"{name_keys}"~"{rx}"];
);
out center tags 20;"""
    try:
        data = _overpass(q, timeout=45, budget=55)
    except RuntimeError:
        raise RuntimeError("overpass_unavailable")
    elements = data.get("elements") or []
    rels = [e for e in elements if e.get("type") == "relation"]
    nodes = [e for e in elements if e.get("type") == "node"]

    def rel_key(e):
        t = e.get("tags") or {}
        place = t.get("place", "")
        try:
            level = int(t.get("admin_level") or 99)
        except (TypeError, ValueError):
            level = 99
        return (0 if place in ("city", "town") else 1, level)

    if rels:
        rels.sort(key=rel_key)
        rel = rels[0]
        geo = {
            "kind": "area",
            "id": int(rel["id"]),
            "area_id": 3600000000 + int(rel["id"]),
            "name": (rel.get("tags") or {}).get("name") or city,
            "admin_level": (rel.get("tags") or {}).get("admin_level"),
        }
    elif nodes:
        def node_key(e):
            place = (e.get("tags") or {}).get("place", "")
            return (0 if place == "city" else 1 if place == "town" else 2)
        nodes.sort(key=node_key)
        node = nodes[0]
        place = (node.get("tags") or {}).get("place", "city")
        radius = 30000 if place == "city" else 15000 if place == "town" else 8000
        geo = {
            "kind": "around",
            "lat": node.get("lat"),
            "lon": node.get("lon"),
            "radius": radius,
            "name": (node.get("tags") or {}).get("name") or city,
        }
    else:
        raise RuntimeError(
            f"Город «{city}» не найден в {info['name']}. Проверьте название или выберите город из списка."
        )

    cache.set("geo", key, geo)
    return geo


# ------------------------------------------------------------------ Overpass

_overpass_lock = threading.Semaphore(2)
_overpass_lock_boost = threading.Semaphore(5)
_BOOST = False


def set_boost(on):
    """Турбо-режим: больше параллельных частей Overpass.

    Флаг выставляет jobs.Job на время задания; поиск в приложении один,
    поэтому глобального переключателя достаточно.
    """
    global _BOOST
    _BOOST = bool(on)


def _overpass_once(url, body, timeout):
    req = urllib.request.Request(url, data=body, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    data = json.loads(raw.decode("utf-8", errors="replace"))
    remark = (data.get("remark") or "").lower()
    if "runtime error" in remark or "timed out" in remark:
        raise RuntimeError("timeout")
    return data


def _overpass(query, timeout=55, budget=85):
    """Запрос к Overpass с перебором зеркал.

    Жёсткий бюджет времени: даже если все зеркала молчат, поиск не
    зависает на десятки минут. 504/429 и таймауты считаются временными,
    наружу отдаётся короткий код, а понятный текст формирует jobs.py.
    """
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    started = time.time()
    for url in OVERPASS_URLS:
        left = budget - (time.time() - started)
        if left < 8:
            break
        try:
            lock = _overpass_lock_boost if _BOOST else _overpass_lock
            with lock:
                return _overpass_once(url, body, min(timeout, int(left)))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504):
                continue
            time.sleep(0.3)
        except urllib.error.URLError:
            time.sleep(0.2)
        except (json.JSONDecodeError, TimeoutError, OSError, RuntimeError):
            time.sleep(0.2)
    raise RuntimeError("overpass_unavailable")


def _scope(geo):
    if geo.get("kind") == "area":
        return "area.a"
    return f"around:{int(geo.get('radius') or 20000)},{geo['lat']},{geo['lon']}"


def _parts(geo, per_part, instagram=False):
    """Разбивает один большой запрос на 7 маленьких.

    Большой запрос часто падает с 504; по частям Overpass отвечает
    стабильно, а упавшая часть не ломает весь поиск.
    """
    if geo.get("kind") == "area":
        head = f"area({geo['area_id']})->.a;\n"
        scope = "area.a"
    else:
        head = ""
        scope = f"around:{int(geo.get('radius') or 20000)},{geo['lat']},{geo['lon']}"
    tail = '["name"]' + SITE_FILTER
    if instagram:
        tail += INSTAGRAM_FILTER
    n = max(100, min(MAX_CANDIDATES, int(per_part)))

    def q(body):
        return f"[out:json][timeout:50];\n{head}{body}\nout center tags {n};"

    return [
        ("amenity", q(f'nwr({scope})["amenity"~"^({AMENITIES})$"]{tail};')),
        ("shop", q(f'nwr({scope})["shop"]["shop"!~"^(vacant|disused|no|yes|charity|religion)$"]{tail};')),
        ("craft", q(f'nwr({scope})["craft"]["craft"!~"^(no|yes)$"]{tail};')),
        ("office", q(f'nwr({scope})["office"~"^({OFFICES})$"]{tail};')),
        ("healthcare", q(f'nwr({scope})["healthcare"~"^({HEALTHCARE})$"]{tail};')),
        ("leisure", q(f'nwr({scope})["leisure"~"^({LEISURE})$"]{tail};')),
        ("tourism", q(f'nwr({scope})["tourism"~"^({TOURISM})$"]{tail};')),
    ]


def _fetch_elements(geo, candidate_limit, instagram=False, force=False, parts=None):
    """Собирает элементы по частям, переживает 504 и использует старый кэш.

    Части загружаются параллельно (не больше трёх запросов сразу), чтобы
    поиск по большому городу не длился десять минут. Упавшая часть не
    ломает выдачу: берётся прошлый кэш, а если его нет — остальные части.
    parts позволяет сначала запросить только самые массовые категории,
    а редкие добрать вторым проходом.
    """
    per_part = max(100, min(MAX_CANDIDATES, int(candidate_limit)))
    all_parts = _parts(geo, per_part, instagram)
    if parts:
        wanted = set(parts)
        all_parts = [p for p in all_parts if p[0] in wanted]
    parts = all_parts
    geo_key = geo.get("id") or f"{geo.get('lat')},{geo.get('lon')}"

    def load(part):
        name, query = part
        key = f"v3|{geo_key}|{name}|{per_part}|{int(bool(instagram))}"
        data = None if force else cache.get("overpass", key, OVERPASS_TTL)
        if data is None:
            try:
                data = _overpass(query, timeout=55, budget=85)
                cache.set("overpass", key, data)
            except RuntimeError:
                data = cache.get("overpass", key, OVERPASS_STALE)
                if data is None:
                    return name, [], False
        return name, data.get("elements") or [], True

    elements = {}
    failed = []
    workers = 5 if _BOOST else 3
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(load, part) for part in parts]
        for fut in concurrent.futures.as_completed(futures):
            try:
                name, els, ok = fut.result()
            except Exception:  # noqa: BLE001 - часть данных не должна ронять поиск
                failed.append("unknown")
                continue
            if not ok:
                failed.append(name)
                continue
            for el in els:
                elements[(el.get("type"), el.get("id"))] = el
    if not elements and failed:
        raise RuntimeError("overpass_unavailable")
    return list(elements.values()), failed


# ------------------------------------------------------------------ разбор

def norm_phone(raw, country="BY"):
    """Приводит номер к международному виду; иначе возвращает как есть."""
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    country = (country or "BY").upper()
    if digits.startswith("375") and len(digits) == 12:
        return "+" + digits
    if country == "BY":
        if digits.startswith("80") and len(digits) == 11:
            return "+375" + digits[2:]
        if len(digits) == 9:
            return "+375" + digits
    else:
        if digits.startswith("7") and len(digits) == 11:
            return "+" + digits
        if digits.startswith("8") and len(digits) == 11:
            return "+7" + digits[1:]
        if len(digits) == 10:
            return "+7" + digits
        if digits.startswith("375") and len(digits) == 12:
            return "+" + digits
    return ("+" + digits) if len(digits) >= 10 else (raw or "").strip()


def _is_mobile(p, country="BY"):
    if country == "BY":
        return bool(re.match(r"^\+375(25|29|33|44)\d{7}$", p))
    return bool(re.match(r"^\+7(6|7|9)\d{9}$", p))


def _phones(tags, country):
    out = []
    for k in ("phone", "contact:phone", "mobile", "contact:mobile"):
        for part in re.split(r"[;,]", tags.get(k, "")):
            p = norm_phone(part, country)
            if p and p not in out:
                out.append(p)
    out.sort(key=lambda p: 0 if _is_mobile(p, country) else 1)
    return out


def _social(tags, *keys):
    for k in keys:
        v = (tags.get(k) or "").strip()
        if v:
            return v
    return ""


def _schedule(raw):
    if not raw:
        return ""
    if raw.strip() == "24/7":
        return "Круглосуточно"
    s = raw
    for en, ru in _DAYS:
        s = re.sub(rf"\b{en}\b", ru, s)
    s = re.sub(r"\boff\b", "выходной", s)
    s = re.sub(r"\bPH\b", "праздники", s)
    return s.replace("; ", "\n").replace(";", "\n")


def _category(tags):
    office = tags.get("office")
    if office:
        return OFFICE_LABELS.get(office, "Офис")
    for key in ("amenity", "shop", "leisure", "tourism"):
        v = tags.get(key)
        if v in LABELS:
            return LABELS[v]
        if key == "shop" and v:
            return "Магазин"
    if tags.get("craft"):
        return "Мастерская"
    if tags.get("healthcare"):
        return "Медицина"
    return "Заведение"


def _address(tags, city):
    street = tags.get("addr:street") or tags.get("addr:place") or ""
    house = tags.get("addr:housenumber") or ""
    town = tags.get("addr:city") or tags.get("addr:town") or city or ""
    parts = [" ".join(x for x in (street, house) if x), town]
    return ", ".join(p for p in parts if p)


def _website(tags):
    for k in ("website", "contact:website", "url", "contact:url", "brand:website"):
        v = (tags.get(k) or "").strip()
        if v:
            return v
    return ""


# Школы, садики, поликлиники, госорганы. Частные клиники с названием
# «Клиника ...» проходят, а «Поликлиника №33» — нет.
_PUBLIC_NAME = re.compile(
    r"^\s*(?:"
    r"(?:мбоу|гбоу|маоу|сош|оош|сш|гимнази\w*|лице[йя]|школ\w*)\s*(?:№|им\.|имени|\d)|"
    r"(?:детский\s+сад|детсад|ясли|доу|гбдоу)\b|"
    r"(?:городская\s+|детская\s+|районная\s+|стоматологическая\s+)?"
    r"(?:поликлиника|амбулатория|больница|госпиталь|диспансер)\b|"
    r"государственн\w*|госуслуг\w*|"
    r"(?:мфц|собес|управа|администрация|прокуратура|военкомат|загс|"
    r"росреестр|ифнс|фнс|уфмс|миграционн\w*)\b|"
    r"отделени[ея]\s+полиции|станция\s+скорой|пожарн\w*\s+часть"
    r")",
    re.I,
)


def _is_business(tags):
    """Настоящее ли это заведение, а не случайный объект на карте.

    Проверяем сами теги, а не только запрос Overpass: в кэше могли
    остаться водонапорные башни, остановки, урочища и адресные точки
    со старых версий программы. Такие записи не должны попадать в
    выдачу, даже если у них есть имя.
    """
    if not isinstance(tags, dict):
        return False
    # Госучреждения и школы: даже если тег «подходящий», сайт им не нужен.
    if (tags.get("operator:type") or "").lower() in ("government", "public"):
        return False
    if tags.get("government") or (tags.get("office") or "") == "government":
        return False
    if _PUBLIC_NAME.search(tags.get("name:ru") or tags.get("name") or ""):
        return False
    amenity = (tags.get("amenity") or "").strip()
    if amenity in AMENITY_ALLOW:
        return True
    shop = (tags.get("shop") or "").strip()
    if shop and shop not in BAD_SHOP:
        return True
    if (tags.get("craft") or "").strip() not in ("", "no", "yes"):
        return True
    if (tags.get("office") or "").strip() in OFFICE_ALLOW:
        return True
    if (tags.get("healthcare") or "").strip() in HEALTHCARE_ALLOW:
        return True
    if (tags.get("leisure") or "").strip() in LEISURE_ALLOW:
        return True
    if (tags.get("tourism") or "").strip() in TOURISM_ALLOW:
        return True
    return False


def _normalize(el, country, city):
    t = el.get("tags") or {}
    c = el.get("center") or {}
    lat = el.get("lat", c.get("lat"))
    lon = el.get("lon", c.get("lon"))
    name = t.get("name:ru") or t.get("name") or t.get("name:en") or "Без названия"
    desc_bits = [_category(t)]
    if t.get("cuisine"):
        desc_bits.append("кухня: " + t["cuisine"].replace(";", ", ").replace("_", " "))
    extra = t.get("description:ru") or t.get("description") or ""
    text = ". ".join(desc_bits)
    if extra:
        text += ". " + extra
    phones = _phones(t, country)
    logo = t.get("logo") or t.get("brand:logo") or t.get("contact:logo") or ""
    if not logo:
        img = t.get("image") or ""
        if "logo" in img.lower():
            logo = img
    socials = {
        "telegram": _social(t, "contact:telegram", "telegram"),
        "whatsapp": _social(t, "contact:whatsapp", "whatsapp"),
        "viber": _social(t, "contact:viber", "viber"),
        "instagram": _social(t, "contact:instagram", "instagram"),
        "vk": _social(t, "contact:vk", "vk"),
        "facebook": _social(t, "contact:facebook", "facebook"),
    }
    return {
        "id": f"{el.get('type', 'x')}{el.get('id', '')}",
        "name": name,
        "city": city,
        "category": _category(t),
        "description": text,
        "address": _address(t, city),
        "phones": phones,
        "schedule": _schedule(t.get("opening_hours", "")),
        "email": t.get("email") or t.get("contact:email") or "",
        "socials": socials,
        "lat": lat,
        "lon": lon,
        "brand": t.get("brand") or t.get("operator") or "",
        "wikidata": t.get("wikidata") or "",
        "brand_wikidata": t.get("brand:wikidata") or "",
        "operator_wikidata": t.get("operator:wikidata") or "",
        "osm_website": _website(t),
        "osm_logo": logo,
        "has_phone": bool(phones),
        "has_address": bool(_address(t, city)),
        "has_social": any(socials.values()),
        "has_schedule": bool(t.get("opening_hours")),
    }


def _dedupe_key(item):
    name = re.sub(r"[^0-9a-zа-яё]+", " ", (item.get("name") or "").lower().replace("ё", "е")).strip()
    addr = re.sub(r"[^0-9a-zа-яё]+", " ", (item.get("address") or "").lower().replace("ё", "е")).strip()
    if not addr and item.get("lat") is not None and item.get("lon") is not None:
        addr = f"{round(float(item['lat']), 3)},{round(float(item['lon']), 3)}"
    return f"{name}|{addr}"


# публичный псевдоним для jobs.py
dedupe_key = _dedupe_key


def find_candidates(country, city, limit=300, instagram=False, force=False, pool=None, parts=None):
    """Возвращает список кандидатов (ещё без проверки сайта) и метаданные.

    pool — сколько элементов просить у Overpass на каждую часть. jobs.py
    увеличивает пул и делает второй проход, если подходящих заведений
    оказалось меньше, чем выбрал пользователь.
    parts — какие категории запрашивать (amenity/shop/...).
    """
    country = (country or "BY").upper()
    limit = max(1, min(MAX_ITEMS, int(limit or 300)))
    geo = resolve_city(country, city, force=False)
    if pool:
        candidate_limit = max(100, min(MAX_CANDIDATES, int(pool)))
    else:
        candidate_limit = max(100, min(MAX_CANDIDATES, limit * 2))
    elements, failed_parts = _fetch_elements(
        geo, candidate_limit, instagram, force=force, parts=parts
    )

    items = []
    seen = set()
    for el in elements:
        t = el.get("tags") or {}
        if not t.get("name"):
            continue
        if not _is_business(t):
            continue
        try:
            item = _normalize(el, country, city)
        except (TypeError, ValueError, KeyError):
            continue
        if item["osm_website"]:
            continue
        if instagram and not item["socials"].get("instagram"):
            continue
        dk = _dedupe_key(item)
        if dk in seen:
            continue
        seen.add(dk)
        item["dedupe_key"] = dk
        items.append(item)

    items.sort(
        key=lambda i: (
            0 if i["phones"] else 1,
            0 if i["has_social"] else 1,
            0 if i["has_address"] else 1,
            i["name"].lower().replace("ё", "е"),
        )
    )
    meta = {
        "country": country,
        "city": city,
        "geo": geo,
        "candidates": len(items),
        "candidate_limit": candidate_limit,
        "failed_parts": failed_parts,
    }
    return items, meta
