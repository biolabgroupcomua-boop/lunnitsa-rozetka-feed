# -*- coding: utf-8 -*-
"""Фід Розетки для Lunnitsa з білими фото. Запускає GitHub Actions щогодини (.github/workflows/feed.yml).
1. Бере фід Розетки, який Horoshop генерує щоночі: категорії, назви, описи.
2. З API Horoshop бере актуальні кількість, наявність, звичайну ціну, назви й описи UA/RU і характеристики (<param>). Знижки сайту на Розетку не
   передаємо (З 14.12.2026 ЗАМІНЕНО: Olena — ціни і знижки у фіді такі самі, як на сайті, див. site_discount. Було, Olena 19.10: «Розетка дає свої знижки»): price = ціна сайту без знижок, price_old прибираємо. Виняток — затверджені
   Olena знижки для Розетки з discounts.json: у їхній період price_old = ціна сайту, price = ціна зі знижкою.
3. Ставить фото з site/img (photos.json; набори — photos_sets.json, білий фон зроблено в KIE з фото сайту): перше на білому.
   Товари без білих фото лишаються з фото сайту.
4. Пише site/rozetka.xml і site/status.json. Якщо щось не вдалося — падає, і на Pages лишається попередній фід.
Змінні середовища: HOROSHOP_DOMAIN, HOROSHOP_LOGIN, HOROSHOP_PASSWORD, BASE_URL (адреса фіду, зі слешем у кінці),
OUT_DIR (куди писати rozetka.xml і status.json; за замовчуванням site/ — сервер на Railway пише в чернетку і публікує після перевірки)."""
import os, re, sys, json, time, datetime, requests
import rozetka_rules as R
import rozetka_params as RP

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.abspath(__file__))
D = os.environ.get('HOROSHOP_DOMAIN', 'https://lunnitsa.com').rstrip('/')
BASE = os.environ.get('BASE_URL', 'https://biolabgroupcomua-boop.github.io/lunnitsa-rozetka-feed/')
OUT = os.environ.get('OUT_DIR') or os.path.join(ROOT, 'site')
FEED = D + '/marketplace-integration/rozetka-feed/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36'
MAX_QTY = 999  # як у фіді Horoshop
# артикул → id категорії Розетки (categories.json): від категорії залежать назви характеристик
CATS = {a: c['id'] for c in json.load(open(os.path.join(ROOT, 'categories.json'), encoding='utf-8'))['categories'] for a in c['items']}
PROMOS = json.load(open(os.path.join(ROOT, 'discounts.json'), encoding='utf-8'))['promos']


def kyiv_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo('Europe/Kyiv'))
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc)


def discount(key, price, now):
    """(стара ціна, ціна зі знижкою) за discounts.json, якщо зараз період знижки і ціна сайту = затверджена стара; інакше None.
    now — київський час без зони, рядок 'YYYY-MM-DD HH:MM'."""
    for pr in PROMOS:
        if pr['from'] <= now <= pr['to'] and key in pr['items']:
            if price != pr['items'][key]:
                return 'skip'
            # ціна зі знижкою — ціла гривня, 0,5 вгору (Olena 11.11: «копійки округляємо»)
            return price, int(price * (100 - pr['percent']) / 100 + 0.5)
    return None


def site_discount(p):
    """(стара ціна, ціна зі знижкою) як на сайті (Olena 14.12.2026: «у фіді такі самі ціни і знижки, як у нас на сайті»).
    На сайті знижка буває двох видів: відсоток у полі discount (ціна = price мінус відсоток, ціла гривня) або пара price / price_old."""
    price, old, pct = float(p.get('price') or 0), float(p.get('price_old') or 0), float(p.get('discount') or 0)
    if old > price:   # знижка вже в парі цін (L341: 820 і 1365, відсоток 40 у картці — той самий, вдруге не рахуємо)
        return old, price
    if 0 < pct < 100:
        return price, int(price * (100 - pct) / 100 + 0.5)
    return None


def api_offers(xml, stock, st):
    """Товари, які показані на сайті й мають категорію Розетки (categories.json), але яких Horoshop не віддає у свій файл
    для Розетки (розділи «Набори косметики», «Здоров'я», «Аксесуари»), додаємо з API. Решту полів доповнює offer() нижче.
    Показані на сайті товари без категорії Розетки — у status.json → site_not_in_feed."""
    have = {a.strip() for a in re.findall(r'<offer id="([^"]+)"', xml)}
    add, st['from_api'], st['site_not_in_feed'] = [], [], []
    for key, p in sorted(stock.items()):
        if key in have or not p.get('display_in_showcase'):
            continue
        if key not in CATS or not p.get('link') or not p.get('images'):
            st['site_not_in_feed'].append(key)
            continue
        pics = ''.join('\n\t\t\t\t<picture>%s</picture>' % esc(u) for u in p['images'][:10])
        add.append('\t\t\t<offer id="%s" available="true">\n\t\t\t\t<url>%s</url>\n\t\t\t\t<price>%g</price>\n\t\t\t\t<currencyId>UAH</currencyId>'
                   '\n\t\t\t\t<categoryId>0</categoryId>%s\n\t\t\t\t<stock_quantity>0</stock_quantity>\n\t\t\t</offer>\n'
                   % (key, esc(p['link']), float(p.get('price') or 0), pics))
        st['from_api'].append(key)
    if add:
        i = xml.rindex('</offers>')
        i = xml.rfind('\n', 0, i) + 1
        xml = xml[:i] + ''.join(add) + xml[i:]
    return xml


def get_feed():
    """Сайт спершу віддає скрипт захисту від ботів, який ставить куку challenge_passed: беремо її з відповіді."""
    s = requests.Session(); s.headers['User-Agent'] = UA
    for _ in range(3):
        r = s.get(FEED, timeout=120)
        r.encoding = 'utf-8'
        if r.status_code == 200 and '<yml_catalog' in r.text:
            return r.text
        m = re.search(r'defaultHash\s*=\s*"([0-9a-f]+)"', r.text)
        if not m:
            raise SystemExit('фід Horoshop: %s, не XML і не перевірка ботів' % r.status_code)
        s.cookies.set('challenge_passed', m.group(1), domain=D.split('//')[1], path='/')
        time.sleep(2)
    raise SystemExit('фід Horoshop: не пройшли перевірку ботів')


def get_products():
    s = requests.Session(); s.headers['User-Agent'] = UA
    tok = s.post(D + '/api/auth', json={'login': os.environ['HOROSHOP_LOGIN'], 'password': os.environ['HOROSHOP_PASSWORD']}, timeout=60).json()['response']['token']
    out, off = {}, 0
    while True:
        r = s.post(D + '/api/catalog/export/', json={'token': tok, 'offset': off, 'limit': 500}, timeout=180).json()['response']['products']
        for p in r:
            out[p['article'].strip()] = p   # ключ без пробілів: у Horoshop були 'L300 ', 'L304 ' (21.10.2026), фід ночі й API можуть розходитись
        if len(r) < 500:
            return out
        off += 500


def esc(t):
    return (t or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;').replace("'", '&apos;')


def cval(v, lang='ru'):
    """Значення характеристики Horoshop: {'value': {'ru':…}} / {'ru':…} / список."""
    if isinstance(v, dict) and 'value' in v:
        v = v['value']
    if isinstance(v, dict):
        return (v.get(lang) or v.get('ru') or v.get('ua') or '').strip()
    if isinstance(v, list):
        return '; '.join(filter(None, (cval(x, lang) for x in v)))
    return str(v or '').strip()


# тип волосся: на сайті такої характеристики немає, беремо з hair_types.json (визначено з назв і описів)
HAIR_TYPES = {k: v for k, v in json.load(open(os.path.join(ROOT, 'hair_types.json'), encoding='utf-8')).items() if not k.startswith('_')}


def params(p, cat, title_ua):
    """Характеристики з назвами й значеннями Розетки для категорії товару (rozetka_params.py): Pricecreator зіставляє
    лише точні назви. Значення ≤ 500 знаків; кілька значень — через кому (типи List/CheckBoxGroup, довідка p398)."""
    ch = p.get('characteristics') or {}
    art = (p.get('article') or '').strip()
    vol = cval(ch.get('ves')) or cval(ch.get('vid')).split(',')[-1].strip()
    m_vol = re.search(r'[\d.,]+\s*(мл|л)\b', vol)
    m_w = re.search(r'[\d.,]+\s*(г|кг|гр)\b', vol)
    comp = cval(ch.get('processor'), 'ua')
    if len(comp) > 500:  # склад: обрізаємо по останній комі, повний склад є в описі
        comp = comp[:497].rsplit(',', 1)[0] + '…'
    extra = {'country': cval(ch.get('country')), 'volume': m_vol.group(0) if m_vol else '',
             'weight': m_w.group(0).replace('гр', 'г') if m_w and not m_vol else '', 'hair': HAIR_TYPES.get(art, ''),
             'composition': comp, 'ean': (p.get('gtin') or '').strip()}
    src = {'skin': cval(ch.get('tipKozhi')), 'action': cval(ch.get('deystvie'))}
    return ['<param name="%s">%s</param>' % (esc(n), esc(v)) for n, v in RP.params(cat, title_ua, src, extra)]


def categories(xml, st):
    """Категорії Розетки замість категорій Horoshop (categories.json): id = rz_id = ID кінцевої категорії на rozetka.com.ua.
    Товар без запису в categories.json у фід НЕ йде (status.json → no_category): без категорії Розетки в нього немає
    характеристик, перевірка p210 валила весь фід, і ціни та залишки решти товарів переставали оновлюватися (14.12.2026, L063)."""
    cats = json.load(open(os.path.join(ROOT, 'categories.json'), encoding='utf-8'))['categories']
    where = {art: c['id'] for c in cats for art in c['items']}
    st['no_category'] = []
    used = set()

    def offer(m):
        o = m.group(0)
        art = re.search(r'<offer id="([^"]+)"', o).group(1)
        if art in where:
            o = re.sub(r'<categoryId>[^<]*</categoryId>', '<categoryId>%s</categoryId>' % where[art], o, count=1)
        else:
            st['no_category'].append(art)
            return ''
        used.add(re.search(r'<categoryId>([^<]+)</categoryId>', o).group(1).strip())
        return o

    xml = re.sub(r'<offer\b.*?</offer>', offer, xml, flags=re.S)
    m = re.search(r'([ \t]*)<categories>(.*?)</categories>', xml, re.S)
    ind = m.group(1) + '\t'
    # категорії Horoshop лишаються лише для товарів без запису в categories.json
    old = [c for c in re.findall(r'<category\b[^>]*>[^<]*</category>', m.group(2)) if re.search(r'id="([^"]+)"', c).group(1) in used]
    # rz_id: автоматична прив'язка до категорії Розетки (p185)
    ours = ['<category id="%s" rz_id="%s">%s</category>' % (c['id'], c['id'], esc(c['name'])) for c in cats if c['id'] in used]
    block = '%s<categories>\n%s\n%s</categories>' % (m.group(1), '\n'.join(ind + c for c in ours + old), m.group(1))
    return xml[:m.start()] + block + xml[m.end():]


def main():
    xml = get_feed()
    stock = get_products()
    photos = json.load(open(os.path.join(ROOT, 'photos.json'), encoding='utf-8'))
    sets_path = os.path.join(ROOT, 'photos_sets.json')  # набори: біле фото з KIE + решта фото сайту (URL)
    if os.path.exists(sets_path):
        photos.update(json.load(open(sets_path, encoding='utf-8')))
    st = {'white_photos': 0, 'site_photos': [], 'stock_updated': 0, 'not_in_api': [], 'discounts': 0, 'discount_skipped': []}
    now_k = kyiv_now().strftime('%Y-%m-%d %H:%M')

    xml = api_offers(xml, stock, st)

    def offer(m):
        o = m.group(0)
        art = re.search(r'<offer id="([^"]+)"', o).group(1)
        key = art.strip()
        if key in stock:
            p = stock[key]
            q, pres, price = int(float(p.get('quantity') or 0)), (p.get('presence') or {}).get('id'), float(p.get('price') or 0)
            avail = 'true' if pres == 1 and q > 0 else 'false'
            o = re.sub(r'available="\w+"', 'available="%s"' % avail, o, count=1)
            o = re.sub(r'<stock_quantity>[^<]*</stock_quantity>', '<stock_quantity>%d</stock_quantity>' % max(0, min(q, MAX_QTY)), o, count=1)
            o = re.sub(r'\s*<price_(?:old|promo)>[^<]*</price_(?:old|promo)>', '', o)
            if price > 0:
                # товар зі знижкою на сайті (API: price = зі знижкою, price_old = звичайна): затверджену знижку Розетки
                # звіряємо зі звичайною ціною, як у build_meloni.py (14.12.2026, EPSOM L332: сайт 350, стара 500)
                base = max(price, float(p.get('price_old') or 0))
                dc = discount(key, base, now_k)
                if dc == 'skip':
                    st['discount_skipped'].append(key)
                    dc = None
                if not dc:
                    dc = site_discount(p)
                o = re.sub(r'<price>[^<]*</price>', '<price>%s</price>' % ('%g' % (dc[1] if dc else price)), o, count=1)
                if dc:
                    o = o.replace('</price>', '</price>\n\t\t\t\t<price_old>%g</price_old>' % dc[0], 1)
                    st['discounts'] += 1
            # назва й опис: name/description російською, name_ua/description_ua українською (вимога YML Розетки)
            rt, md = p.get('rozetka_title') or {}, p.get('marketplace_description') or {}
            # назва за формулою Розетки (p217), опис з HTML-розміткою (p212): rozetka_rules.py
            names = {L: R.name((rt.get(L) or (p.get('title') or {}).get(L) or '').strip(), key) for L in ('ru', 'ua')}
            descs = {L: R.html((md.get(L) or '').replace(']]>', ']] >').strip()) for L in ('ru', 'ua')}
            ean_horoshop = (re.search(r'<param name="EAN">([^<]+)</param>', o) or [None, ''])[1].strip()  # штрихкод із картки, якого немає в API
            if ean_horoshop and not (p.get('gtin') or '').strip():
                p = dict(p, gtin=ean_horoshop)
            o = re.sub(r'\s*<(name|name_ua|description|description_ua|param)\b[^>]*>.*?</\1>', '', o, flags=re.S)
            block = ['<name>%s</name>' % esc(names['ru'] or names['ua']), '<name_ua>%s</name_ua>' % esc(names['ua'] or names['ru']),
                     '<description><![CDATA[%s]]></description>' % (descs['ru'] or descs['ua']),
                     '<description_ua><![CDATA[%s]]></description_ua>' % (descs['ua'] or descs['ru'])] + params(p, CATS.get(key, ''), (rt.get('ua') or (p.get('title') or {}).get('ua') or ''))
            o = re.sub(r'\s*</offer>$', '', o) + '\n' + ''.join('\t\t\t\t%s\n' % x for x in block) + '\t\t\t</offer>'
            o = re.sub(r'<offer id="([^"]+)"', lambda m: '<offer id="%s"' % re.sub(r'[^A-Za-z0-9]', '', m.group(1)), o, count=1)
            # бренд у <vendor> = бренд у назві (p217); у Horoshop у двох товарів LELYA стоїть «promo»
            o = re.sub(r'\s*<vendor>[^<]*</vendor>', '', o)
            o = o.replace('<stock_quantity>', '<vendor>Lunnitsa</vendor>\n\t\t\t\t<article>%s</article>\n\t\t\t\t<stock_quantity>' % esc(key), 1)
            st['stock_updated'] += 1
            st['params'] = st.get('params', 0) + len(block) - 4
        else:
            st['not_in_api'].append(key)
        if key in photos:
            pics = ''.join('<picture>%s</picture>' % (f if f.startswith('http') else BASE + 'img/' + f) for f in photos[key])
            o = re.sub(r'(\s*<picture>[^<]*</picture>)+', '\n\t\t\t\t' + pics.replace('</picture><picture>', '</picture>\n\t\t\t\t<picture>'), o, count=1)
            st['white_photos'] += 1
        else:
            st['site_photos'].append(key)
        return o

    xml, n = re.subn(r'<offer\b.*?</offer>', offer, xml, flags=re.S)
    if n == 0:
        raise SystemExit('у фіді Horoshop немає товарів')
    xml = categories(xml, st)
    n -= len(st['no_category'])   # товари без категорії Розетки у фід не йдуть
    # p185: date = час генерації або зміни файлу; Horoshop ставить час нічного фіду, а ми оновлюємо щогодини
    st['horoshop_feed_date'] = (re.search(r'yml_catalog date="([^"]+)"', xml) or [None, ''])[1]
    now = kyiv_now()
    xml = re.sub(r'yml_catalog date="[^"]*"', 'yml_catalog date="%s"' % now.strftime('%Y-%m-%d %H:%M'), xml, count=1)
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, 'rozetka.xml'), 'w', encoding='utf-8').write(xml)
    st.update({'offers': n, 'built_utc': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M')})
    json.dump(st, open(os.path.join(OUT, 'status.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    import subprocess
    chk = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'check_feed.py'), os.path.join(OUT, 'rozetka.xml')], capture_output=True, text=True, encoding='utf-8')
    print(chk.stdout.strip())
    if chk.returncode:
        raise SystemExit('фід не пройшов перевірку правил Розетки')
    print('товарів %d | білі фото %d | фото сайту %d | кількість з API %d | немає в API %d | знижки %d | знижку не поставлено %s' % (
        n, st['white_photos'], len(st['site_photos']), st['stock_updated'], len(st['not_in_api']), st['discounts'], st['discount_skipped']))


if __name__ == '__main__':
    main()
