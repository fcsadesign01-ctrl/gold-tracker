import json, re, html, datetime, urllib.request

# --- Sources -------------------------------------------------------------
# Gold (Dubai shop rates, set by the Dubai Gold & Jewellery Group):
GULFNEWS_URL = "https://gulfnews.com/gold-forex/historical-gold-rates"   # main source
EMIRAE_URL = "https://emirae.pro/gold/"                                  # backup (same DGJG rates)
GOLD_URL = "https://api.gold-api.com/price/XAU"                          # last resort: spot, USD per oz
# AED -> PHP:
ALANSARI_URL = "https://masarif.ae/currency-exchanges/al-ansari-exchange/currency-exchange-rates/php"
FX_URL = "https://open.er-api.com/v6/latest/AED"                         # backup / sanity check

AED_PER_USD = 3.6725   # AED is pegged to USD
GRAMS_PER_OZ = 31.1035
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
NUM = r"\d[\d,]*\.\d{1,2}"


def fetch(url, ua=UA):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def get_json(url):
    return json.loads(fetch(url, ua="gold-tracker"))


def page_text(url):
    """Download a web page and turn it into plain text (table cells separated by |)."""
    raw = fetch(url)
    raw = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</t[dh]>", " | ", raw)
    raw = re.sub(r"(?i)</tr>|<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"[ \t\r\f\v]+", " ", html.unescape(raw))


def to_float(s):
    return float(s.replace(",", ""))


def parse_gulfnews(text):
    """Rows like '2nd Dec 2026 | 441.25 | 408.75 | 391.75 | 335.75' -> {date: [24K, 22K, 21K, 18K]}"""
    pat = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})[A-Za-z]*\.?,?\s+(\d{4})"
                     r"((?:[\s|]+" + NUM + r"){4,5})")
    rows = {}
    for d, mon, y, nums in pat.findall(text):
        m = MONTHS.get(mon.lower())
        if not m:
            continue
        try:
            date = datetime.date(int(y), m, int(d)).isoformat()
        except ValueError:
            continue
        rows.setdefault(date, [to_float(x) for x in re.findall(NUM, nums)][:4])
    return rows


def parse_emirae(text):
    out = []
    for k in ("24K", "22K", "21K", "18K"):
        m = re.search(k + r"\D{0,60}?(" + NUM + ")", text)
        if not m:
            return None
        out.append(to_float(m.group(1)))
    return out


def parse_alansari(text):
    m = re.search(r"1\s*AED\s*=\s*(\d{1,2}\.\d{1,4})\s*PHP", text, re.I)
    if not m:
        m = re.search(r"Al\s*Ansari[^\n]{0,300}?(\d{2}\.\d{2,4})", text, re.I)
    if m and 10 < float(m.group(1)) < 30:
        return float(m.group(1))
    return None


def plausible(v, spot24=None):
    """Reject rows that are garbled: wrong order, wrong purity ratios, or far from spot."""
    if len(v) != 4 or not (v[0] > v[1] > v[2] > v[3] > 0):
        return False
    if not (0.88 < v[1] / v[0] < 0.96 and 0.70 < v[3] / v[0] < 0.80):
        return False
    if spot24 and abs(v[0] / spot24 - 1) > 0.15:
        return False
    return True


def main():
    today_d = datetime.date.today()
    today = today_d.isoformat()
    with open("data.json") as f:
        by_date = {d["date"]: d for d in json.load(f)}

    def put(date, v, src):
        e = by_date.setdefault(date, {"date": date})
        e.update(k24=round(v[0], 2), k22=round(v[1], 2), k21=round(v[2], 2), k18=round(v[3], 2), src=src)

    # Spot price: used to sanity-check the shop rates, and as the last-resort fallback
    usd_oz = spot24 = None
    try:
        usd_oz = get_json(GOLD_URL)["price"]
        spot24 = usd_oz * AED_PER_USD / GRAMS_PER_OZ
    except Exception as e:
        print("Spot price fetch failed:", e)

    # ---- Gold: Gulf News (DGJG) -> Emirae.pro (DGJG) -> spot ----
    done = False
    try:
        rows = {d: v for d, v in parse_gulfnews(page_text(GULFNEWS_URL)).items()
                if d <= today and plausible(v)}
        print("Gulf News: found", len(rows), "usable rows")
        if rows:
            latest = max(rows)
            age = (today_d - datetime.date.fromisoformat(latest)).days
            if age > 3:
                print("Gulf News: newest row is", latest, "- too old, ignoring")
            elif not plausible(rows[latest], spot24):
                print("Gulf News: newest row", rows[latest], "is far from spot", spot24, "- ignoring")
            else:
                for d, v in rows.items():
                    if (today_d - datetime.date.fromisoformat(d)).days <= 35:
                        put(d, v, "gulfnews")
                if today not in rows:
                    put(today, rows[latest], "gulfnews")   # the rate still in force today
                done = True
                print("Gold from Gulf News, latest row", latest, rows[latest])
    except Exception as e:
        print("Gulf News failed:", e)

    if not done:
        keep = by_date.get(today, {}).get("src") in ("gulfnews", "emirae")
        try:
            v = parse_emirae(page_text(EMIRAE_URL))
            if v and plausible(v, spot24):
                if not keep:
                    put(today, v, "emirae")
                done = True
                print("Gold from Emirae.pro", v)
            else:
                print("Emirae.pro: nothing usable", v)
        except Exception as e:
            print("Emirae.pro failed:", e)

        if not done and keep:
            done = True
            print("Keeping today's existing shop rate")
        elif not done and spot24:
            put(today, [spot24, spot24 * 22 / 24, spot24 * 21 / 24, spot24 * 18 / 24], "spot")
            by_date[today]["usd_oz"] = round(usd_oz, 2)
            done = True
            print("Gold from spot price (shop sources unavailable)")

    if not done:
        raise SystemExit("No gold source worked, nothing saved")

    # ---- AED -> PHP: Al Ansari (via Masarif) -> ExchangeRate-API ----
    er = alansari = None
    try:
        er = round(get_json(FX_URL)["rates"]["PHP"], 4)
    except Exception as e:
        print("ExchangeRate-API failed:", e)
    try:
        alansari = parse_alansari(page_text(ALANSARI_URL))
        print("Al Ansari rate:", alansari)
    except Exception as e:
        print("Al Ansari failed:", e)

    php = src = None
    if alansari and (er is None or abs(alansari / er - 1) < 0.03):
        php, src = round(alansari, 4), "alansari"
    elif er:
        php, src = er, "er-api"
        if alansari:
            print("Al Ansari rate", alansari, "is too far from", er, "- using ExchangeRate-API")
    if php:
        by_date[today].update(php=php, php_src=src)

    data = sorted(by_date.values(), key=lambda d: d["date"])[-365:]
    with open("data.json", "w") as f:
        json.dump(data, f, indent=1)
    print("Today:", by_date[today])


if __name__ == "__main__":
    main()
