import datetime
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin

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


def now_jst_str() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")


def fetch_html(session: requests.Session, url: str, timeout: int = 20) -> str:
    resp = session.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def get_target_dates() -> list[str]:
    now = datetime.datetime.now(JST)
    # 直近〜翌週までの土日月（3連休や前日公開もカバー）
    offsets = [-2, -1, 0, 1, 2, 3, 4, 5, 6, 7]
    dates = []
    for d in offsets:
        ymd = (now + datetime.timedelta(days=d)).strftime("%Y%m%d")
        if ymd not in dates:
            dates.append(ymd)
    return dates


def fetch_race_ids_for_date(session: requests.Session, ymd: str) -> list[str]:
    url = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={ymd}"
    html = fetch_html(session, url)
    ids = re.findall(r"(?<!\d)(\d{12})(?!\d)", html)
    # 重複排除しつつ順序維持
    seen = set()
    result = []
    for rid in ids:
        if rid not in seen:
            seen.add(rid)
            result.append(rid)
    return result


def parse_shutuba(session: requests.Session, race_id: str) -> dict | None:
    url = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one(".RaceName")
    race_name = title_el.get_text(strip=True) if title_el else ""

    data_intro = soup.select_one(".RaceData01")
    intro_text = " ".join(data_intro.get_text(" ", strip=True).split()) if data_intro else ""

    horses = []
    for row in soup.select("tr.HorseList"):
        waku_el = row.select_one("td[class^='Waku']")
        umaban_el = row.select_one("td[class^='Umaban']")
        name_el = row.select_one(".HorseName a")
        jockey_el = row.select_one(".Jockey a")
        if not name_el:
            continue
        horses.append(
            {
                "waku": waku_el.get_text(strip=True) if waku_el else "",
                "umaban": umaban_el.get_text(strip=True) if umaban_el else "",
                "horse_name": name_el.get_text(strip=True),
                "jockey": jockey_el.get_text(strip=True) if jockey_el else "",
            }
        )

    if not race_name and not horses:
        return None

    waku_confirmed = all(h["waku"].isdigit() for h in horses) if horses else False
    return {
        "race_id": race_id,
        "race_name": race_name,
        "condition": intro_text,
        "waku_confirmed": waku_confirmed,
        "horses": horses,
    }


def parse_baba_and_result(session: requests.Session, race_id: str) -> tuple[dict | None, dict | None]:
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


def save_if_non_empty(path: Path, payload_key: str, items: list, extra: dict | None = None) -> None:
    if not items:
        print(f"[SKIP] {path.name}: 0 items (no-overwrite protection)")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    doc = {"updated_at": now_jst_str(), payload_key: items}
    if extra:
        doc.update(extra)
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
    race_ids: list[str] = []
    seen = set()

    for ymd in get_target_dates():
        try:
            ids = fetch_race_ids_for_date(session, ymd)
            print(f"[DATE] {ymd}: {len(ids)} race_ids")
            for rid in ids:
                if rid not in seen:
                    seen.add(rid)
                    race_ids.append(rid)
            time.sleep(0.5)
        except Exception as e:
            print(f"[WARN] date {ymd}: {e}")

    if not race_ids:
        print("[SKIP] No race_ids found across target dates (no-overwrite protection)")
        return

    shutuba_list = []
    baba_list = []
    results_list = []

    for rid in race_ids[:120]:
        try:
            if mode in {"shutuba", "odds", "evening"}:
                s = parse_shutuba(session, rid)
                if s:
                    shutuba_list.append(s)
            if mode in {"baba", "results", "evening"}:
                b, r = parse_baba_and_result(session, rid)
                if b:
                    baba_list.append(b)
                if r:
                    results_list.append(r)
            time.sleep(0.3)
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