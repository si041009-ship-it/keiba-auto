import datetime
import json
import os
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PEDIGREE_CACHE_PATH = DATA_DIR / "pedigree_cache.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://race.netkeiba.com/",
}

JST = datetime.timezone(datetime.timedelta(hours=9))

PLACE_MAP = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉",
}


def now_jst_str() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")


def fetch_html(session: requests.Session, url: str, timeout: int = 20) -> str:
    resp = session.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def load_pedigree_cache() -> dict[str, dict]:
    if PEDIGREE_CACHE_PATH.exists():
        try:
            return json.loads(PEDIGREE_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_pedigree_cache(cache: dict[str, dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PEDIGREE_CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def fetch_pedigree(
    session: requests.Session, horse_id: str, cache: dict[str, dict]
) -> dict:
    if not horse_id:
        return {"sire": "", "dam": "", "broodmare_sire": ""}
    if horse_id in cache:
        return cache[horse_id]

    url = f"https://db.netkeiba.com/horse/ped/{horse_id}/"
    try:
        html = fetch_html(session, url, timeout=15)
        soup = BeautifulSoup(html, "lxml")
        table = soup.select_one("table.blood_table")
        sire = dam = bms = ""
        if table:
            rows = table.select("tr")
            # 血統表の標準配置:
            # 父 = 1行目の最初のtd (rowspan=16)
            # 母 = 17行目の最初のtd (rowspan=16)
            # 母父 = 17行目の2番目のtd (rowspan=8)
            tds_r0 = rows[0].select("td a") if len(rows) > 0 else []
            if tds_r0:
                sire = tds_r0[0].get_text(strip=True)
            if len(rows) > 16:
                tds_r16 = rows[16].select("td")
                if len(tds_r16) >= 1:
                    a = tds_r16[0].select_one("a")
                    dam = a.get_text(strip=True) if a else ""
                if len(tds_r16) >= 2:
                    a = tds_r16[1].select_one("a")
                    bms = a.get_text(strip=True) if a else ""

        result = {"sire": sire, "dam": dam, "broodmare_sire": bms}
        if sire or dam:
            cache[horse_id] = result
        time.sleep(0.25)
        return result
    except Exception as e:
        print(f"[WARN] ped {horse_id}: {e}")
        return {"sire": "", "dam": "", "broodmare_sire": ""}


def get_target_dates() -> list[str]:
    now = datetime.datetime.now(JST)
    offsets = [-2, -1, 0, 1, 2, 3, 4, 5, 6, 7]
    return [(now + datetime.timedelta(days=d)).strftime("%Y%m%d") for d in offsets]


def fetch_race_ids_for_date(session: requests.Session, ymd: str) -> list[str]:
    url = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={ymd}"
    html = fetch_html(session, url)
    ids = re.findall(r"(?<!\d)(\d{12})(?!\d)", html)
    seen = set()
    result = []
    for rid in ids:
        if rid not in seen:
            seen.add(rid)
            result.append(rid)
    return result


def parse_shutuba(
    session: requests.Session,
    race_id: str,
    race_date: str,
    ped_cache: dict[str, dict],
) -> dict | None:
    url = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "lxml")

    # レース名
    title_el = soup.select_one(".RaceName")
    race_name = title_el.get_text(strip=True) if title_el else ""

    # RaceData01: 発走時刻 / 芝ダ / 距離
    data01_el = soup.select_one(".RaceData01")
    data01_text = " ".join(data01_el.get_text(" ", strip=True).split()) if data01_el else ""

    start_m = re.search(r"(\d{1,2}:\d{2})発走", data01_text)
    start_time = start_m.group(1) if start_m else ""

    track_m = re.search(r"(芝|ダ|障)\s*(\d{3,4})m", data01_text)
    surface = track_m.group(1) if track_m else ""
    distance = int(track_m.group(2)) if track_m else None

    # RaceData02: 開催回・競馬場・クラスなど
    data02_spans = [
        sp.get_text(strip=True) for sp in soup.select(".RaceData02 span")
    ]
    kai_info = data02_spans[0] if len(data02_spans) > 0 else ""
    kai_day = data02_spans[2] if len(data02_spans) > 2 else ""
    kaisai_str = f"{kai_info}{kai_day}" if kai_info else ""
    race_class = " ".join(s for s in data02_spans[3:] if s) if len(data02_spans) > 3 else ""

    place_code = race_id[4:6]
    place = PLACE_MAP.get(place_code, "")
    race_no = int(race_id[10:12]) if race_id[10:12].isdigit() else None

    horses = []
    for row in soup.select("tr.HorseList"):
        name_el = row.select_one(".HorseName a")
        if not name_el:
            continue

        horse_href = name_el.get("href", "")
        hid_m = re.search(r"/horse/(\d+)", horse_href)
        horse_id = hid_m.group(1) if hid_m else ""

        waku_el = row.select_one("td[class^='Waku']")
        umaban_el = row.select_one("td[class^='Umaban']")
        barei_el = row.select_one("td.Barei")
        jockey_el = row.select_one(".Jockey a")
        trainer_el = row.select_one(".Trainer a")

        # 斤量 (Jockeyの一つ前の数値tdが一般的だが、classやテキスト正規表現で安全取得)
        weight_text = ""
        for td in row.select("td.Txt_C"):
            t = td.get_text(strip=True)
            if re.fullmatch(r"\d{2}(?:\.\d)?", t):
                weight_text = t
                break

        # 取消・除外フラグ
        row_classes = " ".join(row.get("class", []))
        row_text = row.get_text(" ", strip=True)
        scratched = ("Cancel" in row_classes) or ("取消" in row_text) or ("除外" in row_text)

        ped = fetch_pedigree(session, horse_id, ped_cache)

        horses.append(
            {
                "horse_id": horse_id,
                "waku": waku_el.get_text(strip=True) if waku_el else "",
                "umaban": umaban_el.get_text(strip=True) if umaban_el else "",
                "horse_name": name_el.get_text(strip=True),
                "sex_age": barei_el.get_text(strip=True) if barei_el else "",
                "weight": weight_text,
                "jockey": jockey_el.get_text(strip=True) if jockey_el else "",
                "trainer": trainer_el.get_text(strip=True) if trainer_el else "",
                "sire": ped["sire"],
                "dam": ped["dam"],
                "broodmare_sire": ped["broodmare_sire"],
                "scratched": scratched,
            }
        )

    if not race_name and not horses:
        return None

    waku_confirmed = all(h["waku"].isdigit() for h in horses) if horses else False
    return {
        "race_id": race_id,
        "date": race_date,
        "place": place,
        "kaisai": kaisai_str,
        "race_no": race_no,
        "race_name": race_name,
        "race_class": race_class,
        "surface": surface,
        "distance": distance,
        "start_time": start_time,
        "condition": data01_text,
        "waku_confirmed": waku_confirmed,
        "horses": horses,
    }


def parse_baba_and_result(
    session: requests.Session, race_id: str
) -> tuple[dict | None, dict | None]:
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "lxml")

    data_intro = soup.select_one(".RaceData01")
    intro_text = " ".join(data_intro.get_text(" ", strip=True).split()) if data_intro else ""

    weather_m = re.search(r"天候:([^\s/]+)", intro_text)
    baba_m = re.search(r"馬場:([^\s/]+)", intro_text)
    baba_item = {
        "race_id": race_id,
        "weather": weather_m.group(1) if weather_m else "",
        "condition": baba_m.group(1) if baba_m else "",
        "raw": intro_text,
    } if intro_text else None

    rows = []
    for tr in soup.select("table.race_table_01 tr"):
        cols = [c.get_text(" ", strip=True) for c in tr.select("th, td")]
        if len(cols) >= 4 and cols[0].isdigit():
            rows.append(
                {
                    "rank": cols[0],
                    "waku": cols[1],
                    "umaban": cols[2],
                    "horse_name": cols[3],
                }
            )

    result_item = {"race_id": race_id, "ranking": rows} if rows else None
    return baba_item, result_item


def save_if_non_empty(path: Path, payload_key: str, items: list) -> None:
    if not items:
        print(f"[SKIP] {path.name}: 0 items (no-overwrite protection)")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    doc = {"updated_at": now_jst_str(), payload_key: items}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[SAVED] {path.name}: {len(items)} items")


def resolve_mode() -> str:
    manual = (os.environ.get("MANUAL_MODE") or "").strip().lower()
    if manual in {"shutuba", "baba", "odds", "results", "evening"}:
        return manual
    return "shutuba"


def main() -> None:
    mode = resolve_mode()
    print(f"[START] mode={mode}")

    session = requests.Session()
    ped_cache = load_pedigree_cache()
    race_entries: list[tuple[str, str]] = []
    seen = set()

    for ymd in get_target_dates():
        try:
            ids = fetch_race_ids_for_date(session, ymd)
            print(f"[DATE] {ymd}: {len(ids)} race_ids")
            for rid in ids:
                if rid not in seen:
                    seen.add(rid)
                    race_entries.append((ymd, rid))
            time.sleep(0.4)
        except Exception as e:
            print(f"[WARN] date {ymd}: {e}")

    if not race_entries:
        print("[SKIP] No race_ids found across target dates (no-overwrite protection)")
        return

    shutuba_list = []
    baba_list = []
    results_list = []

    for ymd, rid in race_entries[:120]:
        try:
            if mode in {"shutuba", "odds", "evening"}:
                s = parse_shutuba(session, rid, ymd, ped_cache)
                if s:
                    shutuba_list.append(s)
            if mode in {"baba", "results", "evening"}:
                b, r = parse_baba_and_result(session, rid)
                if b:
                    baba_list.append(b)
                if r:
                    results_list.append(r)
            time.sleep(0.25)
        except Exception as e:
            print(f"[WARN] race {rid}: {e}")

    # 血統キャッシュを保存
    save_pedigree_cache(ped_cache)

    if mode in {"shutuba", "odds", "evening"}:
        save_if_non_empty(DATA_DIR / "shutuba.json", "races", shutuba_list)
    if mode in {"baba", "evening"}:
        save_if_non_empty(DATA_DIR / "baba.json", "races", baba_list)
    if mode in {"results", "evening"}:
        save_if_non_empty(DATA_DIR / "results.json", "races", results_list)


if __name__ == "__main__":
    main()