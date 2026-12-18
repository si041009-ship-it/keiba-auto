import os
import re
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse, parse_qs
import requests
from bs4 import BeautifulSoup

JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

VENUE_CODE_MAP = {
    "01": "札幌",
    "02": "函館",
    "03": "福島",
    "04": "新潟",
    "05": "東京",
    "06": "中山",
    "07": "中京",
    "08": "京都",
    "09": "阪神",
    "10": "小倉",
}

os.makedirs("data", exist_ok=True)


def save_json(filename, payload):
    path = f"data/{filename}"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Saved: {path}")


def fetch_html(url, referer=None):
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    res = requests.get(url, headers=headers, timeout=20)
    print(f"GET {res.status_code} {url}")
    res.raise_for_status()
    raw = res.content
    # netkeiba は EUC-JP が基本。UTF-8 混在時はフォールバック
    encoding = "EUC-JP"
    if res.encoding and "utf" in res.encoding.lower():
        encoding = res.encoding
    try:
        html = raw.decode(encoding, errors="replace")
    except Exception:
        html = raw.decode("cp932", errors="replace")
    return BeautifulSoup(html, "lxml")


def collect_race_ids_for_date(target_date):
    date_str = target_date.strftime("%Y%m%d")
    candidate_urls = [
        f"https://race.netkeiba.com/top/race_list.html?kaisai_date={date_str}",
        f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={date_str}",
    ]
    race_ids = []

    for url in candidate_urls:
        try:
            soup = fetch_html(url, referer="https://race.netkeiba.com/top/")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                m = re.search(r"race_id=(\d{12})", href)
                if m:
                    rid = m.group(1)
                    if rid.startswith(target_date.strftime("%Y")) and rid not in race_ids:
                        race_ids.append(rid)
                else:
                    parsed = urlparse(href)
                    qs = parse_qs(parsed.query)
                    for vals in qs.values():
                        for v in vals:
                            if re.fullmatch(r"\d{12}", v) and v not in race_ids:
                                race_ids.append(v)
            if race_ids:
                break
        except Exception as e:
            print(f"race_list error ({date_str}, {url}): {e}")
        time.sleep(0.7)

    # JRA中央（01〜10）のみに絞る（地方競馬除外）
    jra_race_ids = [rid for rid in race_ids if rid[4:6] in VENUE_CODE_MAP]
    jra_race_ids.sort()
    print(f"[{date_str}] netkeiba race_ids: {len(jra_race_ids)}")
    return jra_race_ids


def parse_race_meta_from_id(race_id):
    year = race_id[0:4]
    venue_code = race_id[4:6]
    kai = int(race_id[6:8])
    day = int(race_id[8:10])
    race_num = int(race_id[10:12])
    venue = VENUE_CODE_MAP.get(venue_code, "")
    kaisai_label = f"{kai}回{venue}{day}日" if venue else ""
    return {
        "year": year,
        "venue": venue,
        "kaisai_kai": kai,
        "kaisai_day": day,
        "kaisai_label": kaisai_label,
        "race_number": race_num,
    }


def parse_shutuba_from_netkeiba(race_id, date_str):
    url = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    soup = fetch_html(url, referer=f"https://race.netkeiba.com/top/race_list.html?kaisai_date={date_str}")

    meta_id = parse_race_meta_from_id(race_id)

    title_el = soup.select_one(".RaceName")
    race_name = title_el.get_text(" ", strip=True) if title_el else ""

    data01 = soup.select_one(".RaceData01")
    d1_text = data01.get_text(" ", strip=True) if data01 else ""

    time_m = re.search(r"(\d{1,2}:\d{2})発走", d1_text)
    post_time = time_m.group(1) if time_m else ""

    dist_m = re.search(r"(芝|ダ|障)(\d{3,4})m", d1_text)
    surface_map = {"芝": "芝", "ダ": "ダート", "障": "障害"}
    surface = surface_map.get(dist_m.group(1), "") if dist_m else ""
    distance = int(dist_m.group(2)) if dist_m else None

    data02 = soup.select_one(".RaceData02")
    d2_text = data02.get_text(" ", strip=True) if data02 else ""
    class_m = re.search(r"(G[1-3]|J\.G[1-3]|オープン|OP|3勝クラス|2勝クラス|1勝クラス|未勝利|新馬)", f"{race_name} {d2_text}")
    race_class = class_m.group(1) if class_m else ""

    entries = []
    waku_confirmed = False

    for tr in soup.select("table.Shutuba_Table tr.HorseList"):
        row_text = tr.get_text(" ", strip=True)
        is_scratched = any(k in row_text for k in ["取消", "除外"])

        waku_el = tr.select_one("td[class^='Waku']")
        umaban_el = tr.select_one("td[class^='Umaban']")

        waku_txt = waku_el.get_text(strip=True) if waku_el else ""
        umaban_txt = umaban_el.get_text(strip=True) if umaban_el else ""

        waku = int(waku_txt) if waku_txt.isdigit() else None
        umaban = int(umaban_txt) if umaban_txt.isdigit() else None
        if waku is not None and umaban is not None:
            waku_confirmed = True

        horse_el = tr.select_one(".HorseName a")
        horse = horse_el.get_text(strip=True) if horse_el else ""

        sex_age_el = tr.select_one(".Barei")
        sex_age = sex_age_el.get_text(strip=True) if sex_age_el else ""

        jockey_el = tr.select_one(".Jockey a")
        jockey = jockey_el.get_text(strip=True) if jockey_el else ""

        trainer_el = tr.select_one(".Trainer a")
        trainer = trainer_el.get_text(strip=True) if trainer_el else ""

        weight = None
        for td in tr.find_all("td"):
            t = td.get_text(strip=True)
            if re.fullmatch(r"\d{2}\.\d", t):
                weight = float(t)
                break