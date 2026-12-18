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


def parse_shutuba_past(
    session: requests.Session, race_id: str, race_date: str
) -> dict | None:
    url = f"https://race.netkeiba.com/race/shutuba_past.html?race_id={race_id}"
    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one(".RaceName")
    race_name = title_el.get_text(strip=True) if title_el else ""

    data01_el = soup.select_one(".RaceData01")
    data01_text = " ".join(data01_el.get_text(" ", strip=True).split()) if data01_el else ""

    start_m = re.search(r"(\d{1,2}:\d{2})発走", data01_text)
    start_time = start_m.group(1) if start_m else ""

    track_m = re.search(r"(芝|ダ|障)\s*(\d{3,4})m", data01_text)
    surface = track_m.group(1) if track_m else ""
    distance = int(track_m.group(2)) if track_m else None

    data02_spans = [
        sp.get_text(strip=True) for sp in soup.select(".RaceData02 span")
    ]
    kai_info = data02_spans[0] if len(data02_spans) > 0 else ""
    kai_day = data02_spans[2] if len(data02_spans) > 2 else ""
    kaisai_str = f"{kai_info}{kai_day}" if kai_info else ""

    # 頭数・本賞金を除外してクラス文字列を作成
    class_parts = []
    for s in data02_spans[3:]:
        if not s:
            continue
        if re.fullmatch(r"\d+頭", s) or "本賞金" in s:
            continue
        class_parts.append(s)
    race_class = " ".join(class_parts)

    place_code = race_id[4:6]
    place = PLACE_MAP.get(place_code, "")
    race_no = int(race_id[10:12]) if race_id[10:12].isdigit() else None

    horses = []
    seen_horse_ids = set()
    for row in soup.select("tr.HorseList"):
        # 馬名リンク取得（本馬のセルを優先）
        name_el = (
            row.select_one(".Horse02 a")
            or row.select_one(".HorseName a")
            or row.select_one("td.Horse_Info a[href*='/horse/']")
        )
        if not name_el:
            continue

        horse_href = name_el.get("href", "")
        hid_m = re.search(r"/horse/(\d+)", horse_href)
        horse_id = hid_m.group(1) if hid_m else ""
        hname = name_el.get_text(strip=True)

        row_text = " ".join(row.stripped_strings)
        sex_age_m = re.search(r"(牡|牝|セ)\d+", row_text)
        sex_age = sex_age_m.group(0) if sex_age_m else ""

        jockey_el = row.select_one(".Jockey a") or row.select_one("a[href*='/jockey/']")
        trainer_el = row.select_one(".Trainer a") or row.select_one("a[href*='/trainer/']")
        jockey = jockey_el.get_text(strip=True) if jockey_el else ""
        trainer = trainer_el.get_text(strip=True) if trainer_el else ""

        # 余分な行（性齢・騎手・調教師がすべて空）や重複馬を除外
        if not sex_age and not jockey and not trainer:
            continue
        if horse_id and horse_id in seen_horse_ids:
            continue
        if horse_id:
            seen_horse_ids.add(horse_id)

        tds = row.select("td")
        waku_el = row.select_one("td[class^='Waku']")
        waku = waku_el.get_text(strip=True) if waku_el else (tds[0].get_text(strip=True) if len(tds) > 0 else "")

        umaban_el = row.select_one("td[class^='Umaban']")
        umaban = umaban_el.get_text(strip=True) if umaban_el else ""
        if not umaban and len(tds) > 1:
            cand = tds[1].get_text(strip=True)
            if cand.isdigit():
                umaban = cand

        # 血統 (父 / 母 / 母父)
        sire = dam = bms = ""
        horse_td = row.select_one("td.Horse_Info")
        if horse_td:
            items = [x.strip() for x in horse_td.stripped_strings if x.strip()]
            if hname in items:
                idx = items.index(hname)
                if idx > 0:
                    sire = items[idx - 1]
                for after in items[idx + 1:]:
                    if after in {"B", "C", "H", "※"} or len(after) == 1:
                        continue
                    if after.startswith("(") and after.endswith(")"):
                        if not bms:
                            bms = after.strip("()")
                        continue
                    if "・" in after:
                        break
                    if not dam:
                        dam = after

        weight_text = ""
        jockey_td = row.select_one("td.Jockey")
        if jockey_td:
            jt = " ".join(jockey_td.stripped_strings)
            wm = re.search(r"\b(\d{2}\.\d)\b", jt)
            if wm:
                weight_text = wm.group(1)

        interval_m = re.search(r"(連闘|中\d+週|\d+ヶ月半?)", row_text)
        interval = interval_m.group(1) if interval_m else ""

        row_classes = " ".join(row.get("class", []))
        scratched = ("Cancel" in row_classes) or ("取消" in row_text) or ("除外" in row_text)

        horses.append(
            {
                "horse_id": horse_id,
                "waku": waku,
                "umaban": umaban,
                "horse_name": hname,
                "sex_age": sex_age,
                "weight": weight_text,
                "jockey": jockey,
                "trainer": trainer,
                "interval": interval,
                "sire": sire,
                "dam": dam,
                "broodmare_sire": bms,
                "scratched": scratched,
            }
        )

    if not race_name and not horses:
        return None

    waku_confirmed = bool(horses) and all(h["waku"].isdigit() for h in horses)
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
                s = parse_shutuba_past(session, rid, ymd)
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

    if mode in {"shutuba", "odds", "evening"}:
        save_if_non_empty(DATA_DIR / "shutuba.json", "races", shutuba_list)
    if mode in {"baba", "evening"}:
        save_if_non_empty(DATA_DIR / "baba.json", "races", baba_list)
    if mode in {"results", "evening"}:
        save_if_non_empty(DATA_DIR / "results.json", "races", results_list)


if __name__ == "__main__":
    main()