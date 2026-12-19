import datetime
import json
import os
import random
import re
import sys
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
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    "Referer": "https://race.netkeiba.com/",
    "Connection": "keep-alive",
}

JRA_SP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja-JP,ja;q=0.9",
    "Referer": "https://sp.jra.jp/keiba/baba/",
}

JRA_PC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja-JP,ja;q=0.9",
    "Referer": "https://www.jra.go.jp/keiba/baba/",
}

JST = datetime.timezone(datetime.timedelta(hours=9))

PLACE_MAP = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉",
}

ALL_PLACES = list(PLACE_MAP.values())

# 開催場が変わっても追従できるよう、index.html〜index5.html を順に走査する
BABA_CANDIDATE_PAGES = [
    "index.html",
    "index2.html",
    "index3.html",
    "index4.html",
    "index5.html",
]

# netkeibaの天気アイコン番号マップ
WEATHER_ICON_MAP = {
    "01": "晴",
    "02": "曇",
    "03": "雨",
    "04": "小雨",
    "05": "雪",
    "06": "小雪",
}


def now_jst_str() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")


def polite_sleep(base: float = 1.0, jitter: float = 0.6) -> None:
    time.sleep(max(0.1, base + random.uniform(0.0, jitter)))


def fetch_html(
    session: requests.Session,
    url: str,
    headers: dict | None = None,
    timeout: int = 20,
    retries: int = 2,
) -> str:
    req_headers = headers or HEADERS
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, headers=req_headers, timeout=timeout)
            if resp.status_code in (403, 429, 500, 502, 503, 504):
                last_err = requests.HTTPError(f"{resp.status_code} for {url}", response=resp)
                if attempt < retries:
                    time.sleep((2 ** attempt) + random.uniform(0.5, 1.5))
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep((2 ** attempt) + random.uniform(0.5, 1.5))
                continue
            raise
    raise last_err or RuntimeError(f"Failed to fetch {url}")


def get_target_dates(mode: str) -> list[str]:
    now = datetime.datetime.now(JST)
    if mode == "results":
        offsets = [-2, -1, 0]
    else:
        offsets = [-2, -1, 0, 1, 2, 3, 4, 5, 6, 7]
    return [(now + datetime.timedelta(days=d)).strftime("%Y%m%d") for d in offsets]


def fetch_race_ids_for_date(session: requests.Session, ymd: str) -> list[str]:
    candidate_urls = [
        f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={ymd}",
        f"https://race.sp.netkeiba.com/?pid=race_list&kaisai_date={ymd}",
    ]
    last_err: Exception | None = None
    for url in candidate_urls:
        try:
            html = fetch_html(session, url, headers=HEADERS, retries=1)
            ids = re.findall(r"(?<!\d)(\d{12})(?!\d)", html)
            seen = set()
            result = []
            for rid in ids:
                if rid not in seen:
                    seen.add(rid)
                    result.append(rid)
            if result:
                return result
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err
    return []


def parse_kaisai_info(text: str) -> tuple[int | None, int | None, str]:
    m_both = re.search(r"第?\s*(\d+)\s*回[^\d]*?(\d+)\s*日", text)
    if m_both:
        kai = int(m_both.group(1))
        day = int(m_both.group(2))
        return kai, day, f"{kai}回{day}日目"
    m_kai = re.search(r"第?\s*(\d+)\s*回", text)
    if m_kai:
        kai = int(m_kai.group(1))
        return kai, None, f"{kai}回"
    return None, None, ""


def _clean_race_class(spans: list[str]) -> str:
    skip_exact = {"", " "}
    parts = []
    for s in spans:
        t = " ".join(s.split())
        if not t or t in skip_exact:
            continue
        if re.fullmatch(r"\d+回", t) or re.fullmatch(r"\d+日目", t):
            continue
        if t in PLACE_MAP.values():
            continue
        if re.fullmatch(r"\d+頭", t) or "本賞金" in t or "万円" in t:
            continue
        parts.append(t)
    return " ".join(parts)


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

    data02_spans = [sp.get_text(strip=True) for sp in soup.select(".RaceData02 span")]
    raw_kaisai = " ".join(data02_spans[:3])
    kai_num, day_num, kaisai_norm = parse_kaisai_info(raw_kaisai)
    race_class = _clean_race_class(data02_spans)

    place_code = race_id[4:6]
    place = PLACE_MAP.get(place_code, "")
    race_no = int(race_id[10:12]) if race_id[10:12].isdigit() else None

    horses = []
    seen_horse_ids = set()
    for row in soup.select("tr.HorseList"):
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
        jockey_id = extract_person_id(jockey_el.get("href", ""), "jockey") if jockey_el else ""
        trainer_id = extract_person_id(trainer_el.get("href", ""), "trainer") if trainer_el else ""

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

        sire = dam = bms = ""
        gear_flags = []
        horse_td = row.select_one("td.Horse_Info")
        if horse_td:
            items = [x.strip() for x in horse_td.stripped_strings if x.strip()]
            if hname in items:
                idx = items.index(hname)
                if idx > 0:
                    sire = items[idx - 1]
                for after in items[idx + 1:]:
                    if after in {"B", "C", "H", "※"}:
                        gear_flags.append(after)
                        continue
                    if len(after) == 1:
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
                "jockey_id": jockey_id,
                "trainer": trainer,
                "trainer_id": trainer_id,
                "interval": interval,
                "gear": " ".join(gear_flags),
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
        "kaisai_num": kai_num,
        "kaisai_day": day_num,
        "kaisai": kaisai_norm,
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


def _parse_float(val: str | None) -> float | None:
    if not val:
        return None
    m = re.search(r"\d+(?:\.\d+)?", val)
    return float(m.group(0)) if m else None


def _clean_measured_at(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    s = re.sub(r"[）\)]\s*\)+$", "）", s)
    s = re.sub(r"\)+$", "", s)
    return s.strip() or None


def fetch_jra_cushion_data(session: requests.Session) -> dict[str, dict]:
    """ENABLE_CUSHION=1 のとき netkeiba track.html から競馬場別クッション値を取得"""
    if os.environ.get("ENABLE_CUSHION", "0").strip() != "1":
        return {}
    url = "https://race.netkeiba.com/race/track.html"
    result: dict[str, dict] = {}
    try:
        html = fetch_html(session, url, headers=HEADERS, timeout=20, retries=1)
        soup = BeautifulSoup(html, "lxml")

        tab_places: list[str] = []
        tab_area = soup.select_one("div.TrackTabArea01")
        if tab_area:
            for a in tab_area.select("a"):
                txt = " ".join(a.get_text(" ", strip=True).split())
                place = next((p for p in ALL_PLACES if p in txt), None)
                if place and place not in tab_places:
                    tab_places.append(place)

        boxes = soup.select("div.RaceTrackBox01.Cushion")
        parsed_boxes: list[dict] = []
        for box in boxes:
            txt = " ".join(box.get_text(" ", strip=True).split())
            dt_m = re.search(r"(\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2})", txt)
            val_m = re.search(
                r"(\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2})\s+(\d{1,2}(?:\.\d)?)",
                txt,
            )
            if not val_m:
                val_m = re.search(r"クッション値[^\d]{0,30}(\d{1,2}(?:\.\d)?)", txt)
            if val_m:
                val_str = val_m.group(2) if val_m.lastindex and val_m.lastindex >= 2 else val_m.group(1)
                parsed_boxes.append(
                    {
                        "value": float(val_str),
                        "measured_at": dt_m.group(1) if dt_m else None,
                        "source_url": url,
                    }
                )

        if tab_places and len(tab_places) == len(parsed_boxes):
            for place, entry in zip(tab_places, parsed_boxes):
                result[place] = entry
        else:
            print(
                f"[WARN] cushion tab/box mismatch: tabs={tab_places}, boxes={len(parsed_boxes)}"
            )

        print(
            "[INFO] cushion parsed: "
            + json.dumps({k: v.get("value") for k, v in result.items()}, ensure_ascii=False)
        )
    except Exception as e:
        print(f"[WARN] cushion fetch failed: {e}")
    return result


def _detect_place_from_soup(soup: BeautifulSoup, lines: list[str], joined: str) -> str:
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for p in ALL_PLACES:
        if f"{p}競馬場" in title:
            return p
    for line in lines[:20]:
        for p in ALL_PLACES:
            if f"{p}競馬場" in line:
                return p
    m = re.search(r"(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)競馬場", joined)
    return m.group(1) if m else ""


def parse_jra_sp_baba_page(
    html: str, url: str, cushion_map: dict | None = None
) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    lines = [x.strip() for x in soup.stripped_strings if x.strip()]
    joined = "\n".join(lines)

    place = _detect_place_from_soup(soup, lines, joined)

    overview_text = ""
    for a in soup.select("a[href]"):
        href = a.get("href", "")
        if "/overview/" in href:
            overview_text = " ".join(a.get_text(" ", strip=True).split())
            break

    kai_num, day_num, kaisai_str = parse_kaisai_info(overview_text + " " + title + " " + joined[:500])

    turf_cond = ""
    dirt_cond = ""
    for i, t in enumerate(lines):
        if t == "芝" and i + 1 < len(lines) and lines[i + 1] in {"良", "稍重", "重", "不良"}:
            if not turf_cond:
                turf_cond = lines[i + 1]
        if t == "ダート" and i + 1 < len(lines) and lines[i + 1] in {"良", "稍重", "重", "不良"}:
            if not dirt_cond:
                dirt_cond = lines[i + 1]

    turf_goal = turf_4c = dirt_goal = dirt_4c = None
    for i, t in enumerate(lines):
        if "ゴール前と" in t and "含水率" in t:
            window = lines[i : i + 20]
            for j, w in enumerate(window):
                if w == "芝" and j + 2 < len(window):
                    turf_goal = _parse_float(window[j + 1])
                    turf_4c = _parse_float(window[j + 2])
                if w == "ダート" and j + 2 < len(window):
                    dirt_goal = _parse_float(window[j + 1])
                    dirt_4c = _parse_float(window[j + 2])
            break

    cushion_value = None
    cushion_measured_at = None
    if cushion_map:
        entry = cushion_map.get(place)
        if entry:
            cushion_value = entry.get("value")
            cushion_measured_at = entry.get("measured_at")

    measured_at = None
    m_dt = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日[（(][^）)\n]{1,6}[）)])", joined)
    if m_dt:
        measured_at = _clean_measured_at(m_dt.group(1))

    if not place and not turf_cond and not dirt_cond:
        return None

    return {
        "place": place,
        "kaisai_num": kai_num,
        "kaisai_day": day_num,
        "kaisai": kaisai_str,
        "measured_at": measured_at,
        "cushion_value": cushion_value,
        "cushion_measured_at": cushion_measured_at,
        "turf_condition": turf_cond,
        "dirt_condition": dirt_cond,
        "moisture": {
            "turf_goal": turf_goal,
            "turf_4corner": turf_4c,
            "dirt_goal": dirt_goal,
            "dirt_4corner": dirt_4c,
        },
        "source_url": url,
    }


def fetch_jra_sp_baba_list(session: requests.Session) -> list[dict]:
    base_url = "https://sp.jra.jp/keiba/baba/"
    cushion_map = fetch_jra_cushion_data(session)
    items = []
    seen_places = set()

    for filename in BABA_CANDIDATE_PAGES:
        url = urljoin(base_url, filename)
        try:
            html = fetch_html(session, url, headers=JRA_SP_HEADERS, retries=0)
            parsed = parse_jra_sp_baba_page(html, url, cushion_map=cushion_map)
            if parsed and parsed["place"] and parsed["place"] not in seen_places:
                seen_places.add(parsed["place"])
                items.append(parsed)
            else:
                break
            polite_sleep(0.8, 0.4)
        except Exception as e:
            print(f"[WARN] baba url {url}: {e}")
            if items and "403" in str(e):
                break
    return items


def _normalize_cond_token(raw: str) -> str:
    s = raw.strip()
    mapping = {"稍": "稍重", "不": "不良"}
    return mapping.get(s, s)


COND_PATTERN = r"不良|稍重|良|稍|重|不"


def _norm_surface_name(name: str) -> str:
    return "ダ" if name in {"ダ", "ダート"} else name


def parse_steeple_conditions(text: str) -> dict[str, str]:
    """障害などで芝・ダートの馬場状態が2つ並ぶ書き方から {'芝': '良', 'ダ': '稍重'} を作る
    対応する書き方:
      ・「芝:良 ダート:稍」のようにラベル付き
      ・「障3110m 芝 ダート / 良 稍」のようにコース名の並びと値の並びが別
    """
    if not text:
        return {}
    out: dict[str, str] = {}
    for m in re.finditer(r"(芝|ダート|ダ)\s*[:：]\s*(" + COND_PATTERN + ")", text):
        out[_norm_surface_name(m.group(1))] = _normalize_cond_token(m.group(2))
    if out:
        return out

    segments = [x.strip() for x in re.split(r"[/／|｜]", text)]
    order = ["芝", "ダ"]
    for seg in segments:
        if re.search(r"障\s*\d{3,4}m", seg):
            found = re.findall(r"芝|ダート|ダ", seg)
            if found:
                order = [_norm_surface_name(x) for x in found]
            break
    for seg in segments:
        seg = re.sub(r"^馬場\s*[:：]?\s*", "", seg)
        if not seg or not re.fullmatch(r"(?:(?:" + COND_PATTERN + r")\s*)+", seg):
            continue
        toks = re.findall(COND_PATTERN, seg)
        if len(toks) == len(order):
            return {sf: _normalize_cond_token(t) for sf, t in zip(order, toks)}
    return {}


def _extract_weather_and_conditions(soup: BeautifulSoup, race_id: str) -> tuple[str, str, dict[str, str]]:
    data01_el = soup.select_one(".RaceData01")
    data01_text = " ".join(data01_el.get_text(" ", strip=True).split()) if data01_el else ""

    weather = ""
    m_w = re.search(r"天候\s*[:：]?\s*(晴|曇|小雨|雨|小雪|雪)", data01_text)
    if m_w:
        weather = m_w.group(1)

    if not weather and data01_el:
        for el in data01_el.select("[class*='Weather'], [class*='weather'], img"):
            cls_str = " ".join(el.get("class", []))
            m_icon = re.search(r"Icon_Weather(\d{2})", cls_str)
            if m_icon and m_icon.group(1) in WEATHER_ICON_MAP:
                weather = WEATHER_ICON_MAP[m_icon.group(1)]
                break
            alt_title = f"{el.get('alt', '')} {el.get('title', '')}"
            m_alt = re.search(r"(晴|曇|小雨|雨|小雪|雪)", alt_title)
            if m_alt:
                weather = m_alt.group(1)
                break

    if not weather:
        for tok in [t.strip() for t in re.split(r"[/／|｜]", data01_text)]:
            if tok in {"晴", "曇", "小雨", "雨", "小雪", "雪"}:
                weather = tok
                break

    surface_conds: dict[str, str] = {}
    track_condition = ""
    tokens = [t.strip() for t in re.split(r"[/／|｜]", data01_text)]
    for tok in tokens:
        if tok in {"良", "稍重", "稍", "重", "不良", "不"}:
            track_condition = _normalize_cond_token(tok)
            break

    if not track_condition:
        m_c = re.search(r"(?:馬場|芝|ダート|ダ)\s*[:：]?\s*(良|稍重|稍|重|不良|不)", data01_text)
        if m_c:
            track_condition = _normalize_cond_token(m_c.group(1))

    track_m = re.search(r"(芝|ダート|ダ|障)\s*\d{3,4}m", data01_text)
    surface = "ダ" if (track_m and track_m.group(1) in {"ダ", "ダート"}) else (track_m.group(1) if track_m else "")
    if surface and track_condition:
        surface_conds[surface] = track_condition

    # 障害など「芝 ダート / 良 稍」のように2つ並ぶ場合、または見つからなかった場合
    if surface == "障" or not track_condition:
        sc = parse_steeple_conditions(data01_text)
        if sc:
            surface_conds.pop("障", None)   # 芝・ダートの値が取れたので「障」キーは不要
            surface_conds.update(sc)
            if not track_condition:
                track_condition = sc.get("芝") or sc.get("ダ") or ""

    return weather, track_condition, surface_conds


def _extract_corner_passing_map(soup: BeautifulSoup) -> dict[str, str]:
    """結果ページ下部の Corner_Num テーブルから {馬番: '3-3-2-1'} を組み立てる"""
    corner_orders: dict[str, list[str]] = {}
    corner_table = soup.select_one("table.Corner_Num")
    if not corner_table:
        return {}
    for tr in corner_table.select("tr"):
        td = tr.select_one("td")
        if not td:
            continue
        txt = td.get_text(" ", strip=True)
        tokens = re.findall(r"\d+", txt)
        if not tokens:
            continue
        seen_in_corner = set()
        for rank_i, umaban in enumerate(tokens, start=1):
            if umaban in seen_in_corner:
                continue
            seen_in_corner.add(umaban)
            corner_orders.setdefault(umaban, []).append(str(rank_i))
    return {uma: "-".join(ranks) for uma, ranks in corner_orders.items()}


def parse_result_only(session: requests.Session, race_id: str, race_date: str = "") -> dict | None:
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one(".RaceName")
    race_name = title_el.get_text(strip=True) if title_el else ""

    data01_el = soup.select_one(".RaceData01")
    data01_text = " ".join(data01_el.get_text(" ", strip=True).split()) if data01_el else ""

    track_m = re.search(r"(芝|ダート|ダ|障)\s*(\d{3,4})m", data01_text)
    raw_surface = track_m.group(1) if track_m else ""
    surface = "ダ" if raw_surface in {"ダ", "ダート"} else raw_surface
    distance = int(track_m.group(2)) if track_m else None

    weather, track_condition, surface_conds = _extract_weather_and_conditions(soup, race_id)

    place_code = race_id[4:6]
    place = PLACE_MAP.get(place_code, "")
    race_no = int(race_id[10:12]) if race_id[10:12].isdigit() else None

    corner_fallback_map = _extract_corner_passing_map(soup)

    ranking = []
    table = soup.select_one("table#All_Result_Table") or soup.select_one("table.race_table_01")
    if table:
        header_idx: dict[str, int] = {}
        header_tr = table.select_one("tr.Header") or table.select_one("tr")
        if header_tr:
            for idx, th in enumerate(header_tr.select("th")):
                htxt = "".join(th.get_text(strip=True).split())
                if htxt:
                    header_idx[htxt] = idx

        def find_col(tds: list, keywords: list[str], fallback: int) -> str:
            for kw in keywords:
                for hname, idx in header_idx.items():
                    if kw in hname and idx < len(tds):
                        return " ".join(tds[idx].get_text(" ", strip=True).split())
            return " ".join(tds[fallback].get_text(" ", strip=True).split()) if fallback < len(tds) else ""

        for tr in table.select("tr"):
            tds = tr.select("td")
            if len(tds) < 4:
                continue
            rank_txt = tds[0].get_text(strip=True)
            is_digit = rank_txt.isdigit()
            # 「中止」「取消」「除外」など2文字表記でも拾えるよう、先頭の1文字で判定する
            if not rank_txt or not (is_digit or rank_txt[0] in "取除中降失"):
                continue
            if is_digit and len(tds) < 8:
                continue
            if not is_digit:
                rank_txt = rank_txt[0]   # 「中止」→「中」

            horse_link = tr.select_one("a[href*='/horse/']")
            horse_id = ""
            if horse_link:
                hm = re.search(r"/horse/(\d+)", horse_link.get("href", ""))
                if hm:
                    horse_id = hm.group(1)

            jk_link = tr.select_one("a[href*='/jockey/']")
            tr_link = tr.select_one("a[href*='/trainer/']")
            jockey_id = extract_person_id(jk_link.get("href", ""), "jockey") if jk_link else ""
            trainer_id = extract_person_id(tr_link.get("href", ""), "trainer") if tr_link else ""

            umaban = find_col(tds, ["馬番"], 2)
            passing = find_col(tds, ["コーナー", "通過"], 12)
            if not passing or not re.search(r"\d", passing):
                for td in tds:
                    cand = td.get_text(" ", strip=True)
                    if re.fullmatch(r"\d{1,2}(?:-\d{1,2}){1,3}", cand):
                        passing = cand
                        break
            if (not passing or not re.search(r"\d", passing)) and umaban in corner_fallback_map:
                passing = corner_fallback_map[umaban]

            ranking.append(
                {
                    "rank": rank_txt,
                    "waku": find_col(tds, ["枠"], 1),
                    "umaban": umaban,
                    "horse_id": horse_id,
                    "horse_name": find_col(tds, ["馬名"], 3),
                    "sex_age": find_col(tds, ["性齢"], 4),
                    "weight": find_col(tds, ["斤量"], 5),
                    "jockey": find_col(tds, ["騎手"], 6),
                    "jockey_id": jockey_id,
                    "time": find_col(tds, ["タイム"], 7),
                    "margin": find_col(tds, ["着差"], 8),
                    "popularity": find_col(tds, ["人気"], 9),
                    "odds": find_col(tds, ["オッズ", "単勝"], 10),
                    "last_3f": find_col(tds, ["上り", "上がり", "後3F"], 11),
                    "passing": passing,
                    "trainer": find_col(tds, ["厩舎", "調教師"], 13),
                    "trainer_id": trainer_id,
                    "horse_weight": find_col(tds, ["馬体重"], 14),
                }
            )

    if not ranking:
        return None

    laps = []
    lap_table = soup.select_one("table.Race_HaronTime")
    if lap_table:
        for tr in lap_table.select("tr.HaronTime"):
            vals = [td.get_text(strip=True) for td in tr.select("td") if td.get_text(strip=True)]
            if vals:
                laps = vals

    def parse_payout_cell(td) -> list[str]:
        if td is None:
            return []
        uls = td.select("ul")
        if uls:
            out = []
            for ul in uls:
                nums = [li.get_text(" ", strip=True) for li in ul.select("li") if li.get_text(strip=True)]
                if nums:
                    out.append("-".join(nums))
            if out:
                return out
        raw_html = td.decode_contents()
        parts = re.split(r"<br\s*/?>", raw_html, flags=re.IGNORECASE)
        res = []
        for p in parts:
            txt = " ".join(BeautifulSoup(p, "lxml").get_text(" ", strip=True).split())
            if txt:
                res.append(txt)
        return res

    payouts = {}
    for pt in soup.select("table.Payout_Detail_Table"):
        for tr in pt.select("tr"):
            th = tr.select_one("th")
            if not th:
                continue
            bet_type = th.get_text(strip=True)
            tds = tr.select("td")
            if len(tds) < 2:
                continue
            combos = parse_payout_cell(tds[0])
            yen_list = parse_payout_cell(tds[1])
            pop_list = parse_payout_cell(tds[2]) if len(tds) >= 3 else []

            entries = []
            for idx, y in enumerate(yen_list):
                entries.append(
                    {
                        "combination": combos[idx] if idx < len(combos) else "",
                        "payout": y,
                        "popularity": pop_list[idx] if idx < len(pop_list) else "",
                    }
                )
            if entries:
                payouts[bet_type] = entries

    return {
        "race_id": race_id,
        "date": race_date,
        "place": place,
        "race_no": race_no,
        "race_name": race_name,
        "surface": surface,
        "distance": distance,
        "weather": weather,
        "track_condition": track_condition,
        "surface_conditions": surface_conds,
        "laps": laps,
        "ranking": ranking,
        "payouts": payouts,
    }


# ---- 保存まわりの設定 ----
RETAIN_SHUTUBA_DAYS = 2   # 出馬表: 何日前のレースまで残すか
RETAIN_RESULTS_DAYS = 7   # 結果:   何日前のレースまで残すか
MAX_RACES = 200           # 1回の実行で取得するレース数の上限
RESULT_READY_HOUR = 17    # 当日の結果が出揃っているはずの時刻（JST）


def write_json_atomic(path: Path, doc: dict) -> None:
    """書きかけのファイルが残らないよう、一時ファイル経由で保存する"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def save_or_fail(path: Path, payload_key: str, items: list, strict: bool = True) -> bool:
    """baba.json 用（そのまま上書き。0件なら保存せず失敗扱い）"""
    if not items:
        print(f"[FAIL] {path.name}: 0 items")
        return not strict
    write_json_atomic(path, {"updated_at": now_jst_str(), payload_key: items})
    print(f"[SAVED] {path.name}: {len(items)} items")
    return True


def load_existing_races(path: Path) -> dict[str, dict]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        races = doc.get("races", [])
        return {r["race_id"]: r for r in races if isinstance(r, dict) and r.get("race_id")}
    except Exception:
        return {}


def merge_save_races(path: Path, new_items: list[dict], retain_days: int, post=None) -> int:
    """今回取れたレースだけを差し替え、取れなかったレースは前回の内容を残して保存する"""
    existing = load_existing_races(path)
    stamp = now_jst_str()
    for item in new_items:
        item["fetched_at"] = stamp
        existing[item["race_id"]] = item
    cutoff = (datetime.datetime.now(JST) - datetime.timedelta(days=retain_days)).strftime("%Y%m%d")
    merged = [r for r in existing.values() if str(r.get("date", "")) >= cutoff]
    merged.sort(key=lambda r: (str(r.get("date", "")), str(r.get("race_id", ""))))
    if post:
        for r in merged:
            post(r)
    write_json_atomic(path, {"updated_at": now_jst_str(), "races": merged})
    print(f"[SAVED] {path.name}: {len(merged)} races total ({len(new_items)} updated now)")
    return len(merged)


def result_should_be_ready(ymd: str) -> bool:
    """このレースの結果が、もう出ているはずかどうか"""
    now = datetime.datetime.now(JST)
    today = now.strftime("%Y%m%d")
    if ymd < today:
        return True
    return ymd == today and now.hour >= RESULT_READY_HOUR


# ---- 騎手・調教師の名簿（ID → フルネーム） ----
MASTER_MAX_FETCH = 30     # 1回の実行で新しく調べる人数の上限（アクセス集中を避ける）
MASTER_MAX_FAILS = 3      # この回数失敗したIDは諦める
REGION_PREFIX = re.compile(r"^(美浦|栗東|地方|海外)[・\s]*")


def extract_person_id(href: str, kind: str) -> str:
    """リンク（…/jockey/01167/ や …/trainer/result/recent/01088/）から末尾のIDを取り出す"""
    path = (href or "").split("?")[0].split("#")[0].rstrip("/")
    parts = path.split("/")
    if kind not in parts:
        return ""
    last = parts[-1]
    if last == kind or last.lower() in {"result", "recent", "profile"}:
        return ""
    return last if re.fullmatch(r"[0-9A-Za-z]{4,8}", last) else ""


def split_trainer_region(short: str) -> tuple[str, str]:
    """「美浦・手塚徳」「美浦 菊沢」→ ('美浦', '手塚徳') のように所属と名前に分ける"""
    short = (short or "").strip()
    m = REGION_PREFIX.match(short)
    if not m:
        return "", short
    return m.group(1), short[m.end():].strip()


def clean_person_name(text: str) -> str:
    """ページの見出し・タイトルから名前だけを取り出す（例: '戸崎 圭太(トサキ ケイタ)｜騎手情報' → '戸崎圭太'）"""
    t = (text or "").strip()
    t = re.split(r"[(（｜|【\[]| - ", t)[0]
    t = re.sub(r"[\s\u3000]+", "", t)
    t = re.sub(r"(騎手|調教師|情報|データ|成績)+$", "", t)
    return t


def names_look_consistent(short: str, full: str) -> bool:
    """短縮名とフルネームが矛盾していないか（先頭の1文字が同じ、または短縮名がフルネームに含まれる）"""
    if not short or not full:
        return False
    return short[0] == full[0] or short in full


def fetch_person_full_name(session: requests.Session, kind: str, pid: str) -> str:
    url = f"https://db.netkeiba.com/{kind}/{pid}/"
    html = fetch_html(session, url, retries=1)
    soup = BeautifulSoup(html, "lxml")
    name = ""
    for sel in ("div.db_head_name h1", "div.Name h1", "h1"):
        el = soup.select_one(sel)
        if el:
            name = clean_person_name(el.get_text(" ", strip=True))
            if name:
                break
    if not name and soup.title:
        name = clean_person_name(soup.title.get_text(" ", strip=True))
    return name


def load_master(kind: str) -> dict[str, dict]:
    try:
        doc = json.loads((DATA_DIR / f"{kind}s.json").read_text(encoding="utf-8"))
        items = doc.get("items", {})
        return items if isinstance(items, dict) else {}
    except Exception:
        return {}


def save_master(kind: str, items: dict[str, dict]) -> None:
    path = DATA_DIR / f"{kind}s.json"
    if items == load_master(kind):
        return
    write_json_atomic(path, {"updated_at": now_jst_str(), "items": dict(sorted(items.items()))})
    print(f"[SAVED] {path.name}: {len(items)} entries")


def update_masters(session: requests.Session, races: list[dict], notes: list[str]) -> dict[str, dict]:
    """今回取れたレースに出てくる騎手・調教師のうち、名簿に無い人のフルネームを調べて保存する"""
    masters = {"jockey": load_master("jockey"), "trainer": load_master("trainer")}
    wanted: dict[str, dict[str, str]] = {"jockey": {}, "trainer": {}}
    for race in races:
        for row in list(race.get("horses", [])) + list(race.get("ranking", [])):
            for kind in ("jockey", "trainer"):
                pid = row.get(f"{kind}_id") or ""
                if pid:
                    wanted[kind].setdefault(pid, row.get(kind) or "")

    fetched = 0
    pending = 0
    consecutive_errors = 0   # 連続で失敗したらアクセス拒否の可能性があるので、その回は打ち切る
    for kind in ("jockey", "trainer"):
        items = masters[kind]
        for pid, raw_short in wanted[kind].items():
            region, short = split_trainer_region(raw_short) if kind == "trainer" else ("", raw_short.strip())
            rec = items.get(pid)
            if rec is None:
                rec = {"short": short, "full": "", "fails": 0}
                if kind == "trainer":
                    rec["region"] = region
                items[pid] = rec
            else:
                if short:
                    rec["short"] = short
                if kind == "trainer" and region:
                    rec["region"] = region
            if rec.get("full") or rec.get("fails", 0) >= MASTER_MAX_FAILS:
                continue
            if fetched >= MASTER_MAX_FETCH or consecutive_errors >= 3:
                pending += 1
                continue
            fetched += 1
            try:
                full = fetch_person_full_name(session, kind, pid)
                consecutive_errors = 0
                if full:
                    rec["full"] = full
                    rec["name_check"] = names_look_consistent(rec.get("short", ""), full)
                    rec["fails"] = 0
                    if not rec["name_check"]:
                        notes.append(f"名簿: {kind} {pid} 短縮名『{rec.get('short')}』とフルネーム『{full}』が一致しません")
                else:
                    rec["fails"] = rec.get("fails", 0) + 1
                polite_sleep(1.0, 0.5)
            except Exception as e:
                consecutive_errors += 1
                rec["fails"] = rec.get("fails", 0) + 1
                notes.append(f"名簿: {kind} {pid} の取得に失敗: {e}")
    for kind in ("jockey", "trainer"):
        save_master(kind, masters[kind])
    print(f"[MASTER] fetched={fetched} pending={pending}")
    return masters


def attach_names(item: dict, masters: dict[str, dict] | None) -> None:
    """item（出馬表の馬／結果の1行）に jockey_full / trainer_full を付ける。不明なら None"""
    if masters is None:
        return
    for kind in ("jockey", "trainer"):
        pid = item.get(f"{kind}_id") or ""
        rec = masters[kind].get(pid) if pid else None
        item[f"{kind}_full"] = (rec or {}).get("full") or None


def kaisai_from_race_id(race_id: str) -> tuple[int | None, int | None, str]:
    """race_id（年4桁+場2桁+開催回2桁+日目2桁+R2桁）から開催回・日目を取り出す"""
    if len(race_id) == 12 and race_id.isdigit():
        kai = int(race_id[6:8])
        day = int(race_id[8:10])
        return kai, day, f"{kai}回{day}日目"
    return None, None, ""


def enrich_result(
    race: dict,
    shutuba_map: dict[str, dict],
    baba_courses: list[dict] | None = None,
    masters: dict[str, dict] | None = None,
) -> None:
    """結果1レースに、race_id と出馬表から分かる情報を足す（何度実行しても同じ結果になる）"""
    rid = race.get("race_id", "")
    kai, day, label = kaisai_from_race_id(rid)
    race["kaisai_num"] = kai
    race["kaisai_day"] = day
    race["kaisai"] = label

    sh = shutuba_map.get(rid)
    race["shutuba_matched"] = bool(sh)
    horses_by_id = {}
    if sh:
        race["race_class"] = sh.get("race_class", "")
        horses_by_id = {h["horse_id"]: h for h in sh.get("horses", []) if h.get("horse_id")}

    ranking = race.get("ranking", [])
    for entry in ranking:
        h = horses_by_id.get(entry.get("horse_id", ""))
        # 出馬表と照合できないときは None（「装具なし」の空文字と区別する）
        entry["gear"] = h.get("gear", "") if h else None
        if h:   # 結果ページから取れなかったIDは出馬表のものを使う
            for k in ("jockey_id", "trainer_id"):
                if not entry.get(k) and h.get(k):
                    entry[k] = h[k]
        attach_names(entry, masters)

    # 取消・除外は出走していないので頭数に含めない（競走中止は含める）
    race["starters"] = sum(1 for e in ranking if str(e.get("rank", ""))[:1] not in {"取", "除"})
    fill_track_condition(race, sh, baba_courses or [])
    non_starters = []
    if sh:
        in_result = {e.get("horse_id") for e in ranking}
        for h in sh.get("horses", []):
            if h.get("horse_id") and h["horse_id"] not in in_result:
                non_starters.append(
                    {
                        "waku": h.get("waku", ""),
                        "umaban": h.get("umaban", ""),
                        "horse_id": h.get("horse_id", ""),
                        "horse_name": h.get("horse_name", ""),
                        "jockey": h.get("jockey", ""),
                        # 出馬表で取消の印があれば「取消」、印が無いのに結果に居なければ「要確認」
                        "status": "取消" if h.get("scratched") else "要確認",
                    }
                )
        race["entries"] = len(sh.get("horses", []))
    race["non_starters"] = non_starters


def fill_track_condition(race: dict, sh: dict | None, baba_courses: list[dict]) -> None:
    """結果ページから馬場状態が取れなかったレースを、出馬表→馬場情報の順で補う"""
    is_steeple = race.get("surface") == "障"
    need = (not race.get("track_condition")) or (is_steeple and len(race.get("surface_conditions") or {}) < 2)
    if not need:
        return

    # 1) 同じレースの出馬表に書かれた馬場状態
    if sh:
        sc = parse_steeple_conditions(sh.get("condition", ""))
        if sc:
            race["surface_conditions"] = {**(race.get("surface_conditions") or {}), **sc}
            if not race.get("track_condition"):
                race["track_condition"] = sc.get("芝") or sc.get("ダ") or ""
            race["condition_source"] = "shutuba"
            return
        # 通常レース（芝/ダ）で、出馬表の条件文に馬場状態が1つだけ書かれている場合
        m = re.search(r"/\s*(" + COND_PATTERN + r")\s*/", " " + sh.get("condition", "") + " ")
        if m and not is_steeple and not race.get("track_condition"):
            race["track_condition"] = _normalize_cond_token(m.group(1))
            if race.get("surface"):
                race["surface_conditions"] = {race["surface"]: race["track_condition"]}
            race["condition_source"] = "shutuba"
            return

    # 2) 同じ日・同じ場の馬場情報（baba.json）。日付が違うものは使わない
    for c in baba_courses:
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", c.get("measured_at") or "")
        if not m or c.get("place") != race.get("place"):
            continue
        ymd = f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}"
        if ymd != str(race.get("date", "")):
            continue
        turf, dirt = c.get("turf_condition") or "", c.get("dirt_condition") or ""
        if is_steeple and (turf or dirt):
            sc = {k: v for k, v in (("芝", turf), ("ダ", dirt)) if v}
        elif race.get("surface") == "芝" and turf:
            sc = {"芝": turf}
        elif race.get("surface") == "ダ" and dirt:
            sc = {"ダ": dirt}
        else:
            continue
        race["surface_conditions"] = {**(race.get("surface_conditions") or {}), **sc}
        if not race.get("track_condition"):
            race["track_condition"] = sc.get("芝") or sc.get("ダ") or ""
        race["condition_source"] = "baba"
        return


def load_baba_courses() -> list[dict]:
    try:
        return json.loads((DATA_DIR / "baba.json").read_text(encoding="utf-8")).get("courses", [])
    except Exception:
        return []


def fill_baba_kaisai_day() -> bool:
    """baba.json の kaisai_day（日目）が空なら、出馬表から補う"""
    path = DATA_DIR / "baba.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    shutuba = list(load_existing_races(DATA_DIR / "shutuba.json").values())
    today = datetime.datetime.now(JST).strftime("%Y%m%d")
    changed = False
    for c in doc.get("courses", []):
        if c.get("kaisai_day") is not None:
            continue
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", c.get("measured_at") or "")
        base = f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}" if m else today
        kai = c.get("kaisai_num")
        cands = [
            r for r in shutuba
            if r.get("place") == c.get("place")
            and r.get("kaisai_day")
            and (kai is None or r.get("kaisai_num") == kai)
            and str(r.get("date", "")) >= base
        ]
        if not cands:
            continue
        first = min(cands, key=lambda r: (str(r["date"]), str(r["race_id"])))
        c["kaisai_day"] = first["kaisai_day"]
        if kai is not None:
            c["kaisai"] = f"{kai}回{first['kaisai_day']}日目"
        c["kaisai_day_source"] = "shutuba（測定日以降で最初の開催日）"
        changed = True
    if changed:
        write_json_atomic(path, doc)   # updated_at は元のまま
        print("[SAVED] baba.json: kaisai_day を出馬表から補完しました")
    return changed


def carry_over_cushion(new_courses: list[dict], notes: list[str]) -> list[dict]:
    """クッション値が今回取れなかった場では、同じ日に取れていた前回の値を引き継ぐ"""
    try:
        old_doc = json.loads((DATA_DIR / "baba.json").read_text(encoding="utf-8"))
        old_by_place = {c.get("place"): c for c in old_doc.get("courses", [])}
    except Exception:
        old_by_place = {}

    def ymd_of(text: str | None) -> str:
        m = re.search(r"(\d{4})[年/](\d{1,2})[月/](\d{1,2})", text or "")
        return f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}" if m else ""

    for c in new_courses:
        if c.get("cushion_value") is not None:
            continue
        old = old_by_place.get(c.get("place"))
        same_day = old and ymd_of(old.get("measured_at")) == ymd_of(c.get("measured_at"))
        if old and old.get("cushion_value") is not None and same_day:
            c["cushion_value"] = old["cushion_value"]
            c["cushion_measured_at"] = old.get("cushion_measured_at")
            c["cushion_carried_over"] = True
            notes.append(f"baba: {c.get('place')} のクッション値は今回取れず、前回の値を引き継ぎました")
    return new_courses


def resolve_mode() -> str:
    manual = (os.environ.get("MANUAL_MODE") or "").strip().lower()
    if manual in {"shutuba", "baba", "odds", "results", "evening"}:
        return manual

    sched = (os.environ.get("EVENT_SCHEDULE") or "").strip()
    if sched == "30 23 * * 5,6,0":
        return "baba"
    if sched == "0 8 * * 5,6,0,1":
        return "evening"
    if sched == "*/15 0-7 * * 6,0,1":
        return "shutuba"

    return "shutuba"


def main() -> None:
    mode = resolve_mode()
    print(f"[START] mode={mode}")

    session = requests.Session()
    problems: list[str] = []   # 1つでもあれば最後に「失敗」で終了（保存は先に済ませる）
    notes: list[str] = []      # 参考情報（失敗扱いにはしない）
    counts: dict[str, int] = {}

    if mode in {"baba", "evening"}:
        baba_list = fetch_jra_sp_baba_list(session)
        baba_list = carry_over_cushion(baba_list, notes)
        if not save_or_fail(DATA_DIR / "baba.json", "courses", baba_list, strict=True):
            problems.append("baba: 馬場データが0件でした")
        else:
            counts["baba_courses"] = len(baba_list)
            counts["cushion_missing"] = sum(1 for c in baba_list if c.get("cushion_value") is None)
            for c in baba_list:
                if c.get("cushion_value") is None:
                    notes.append(f"baba: {c.get('place')} のクッション値が未取得")

    if mode in {"shutuba", "odds", "results", "evening"}:
        want_shutuba = mode in {"shutuba", "odds", "evening"}
        want_results = mode in {"results", "evening"}

        race_entries: list[tuple[str, str]] = []
        seen = set()
        for ymd in get_target_dates(mode):
            try:
                ids = fetch_race_ids_for_date(session, ymd)
                print(f"[DATE] {ymd}: {len(ids)} race_ids")
                for rid in ids:
                    if rid not in seen:
                        seen.add(rid)
                        race_entries.append((ymd, rid))
                polite_sleep(1.2, 0.8)
            except Exception as e:
                print(f"[WARN] date {ymd}: {e}")
                problems.append(f"日付 {ymd} のレース一覧を取得できませんでした: {e}")

        counts["race_ids_found"] = len(race_entries)
        if not race_entries:
            problems.append("対象日のrace_idが1件も見つかりませんでした")
        if len(race_entries) > MAX_RACES:
            problems.append(f"レース数が上限 {MAX_RACES} を超えています（{len(race_entries)}件）")

        shutuba_list: list[dict] = []
        results_list: list[dict] = []
        shutuba_failed: list[str] = []
        results_failed: list[str] = []
        results_empty: list[tuple[str, str]] = []

        today_str = datetime.datetime.now(JST).strftime("%Y%m%d")
        for ymd, rid in race_entries[:MAX_RACES]:
            if want_shutuba:
                try:
                    s = parse_shutuba_past(session, rid, ymd)
                    if s:
                        shutuba_list.append(s)
                    else:
                        notes.append(f"出馬表が空: {rid}")
                except Exception as e:
                    print(f"[WARN] shutuba {rid}: {e}")
                    shutuba_failed.append(rid)
                polite_sleep(0.7, 0.5)
            if want_results and ymd <= today_str:   # 未来日の結果は取りに行かない
                try:
                    r = parse_result_only(session, rid, ymd)
                    if r:
                        results_list.append(r)
                    else:
                        results_empty.append((ymd, rid))
                except Exception as e:
                    print(f"[WARN] result {rid}: {e}")
                    results_failed.append(rid)
                    results_empty.append((ymd, rid))
                polite_sleep(0.7, 0.5)

        # 騎手・調教師の名簿を更新（失敗しても収集全体は失敗扱いにしない）
        try:
            masters = update_masters(session, shutuba_list + results_list, notes)
        except Exception as e:
            print(f"[WARN] master update: {e}")
            notes.append(f"名簿の更新に失敗: {e}")
            masters = {"jockey": load_master("jockey"), "trainer": load_master("trainer")}

        # 取れた分だけ差し替え、取れなかった分は前回の内容を残して保存
        if want_shutuba and shutuba_list:
            merge_save_races(
                DATA_DIR / "shutuba.json",
                shutuba_list,
                RETAIN_SHUTUBA_DAYS,
                post=lambda r: [attach_names(h, masters) for h in r.get("horses", [])],
            )
        if want_results and results_list:
            shutuba_map = load_existing_races(DATA_DIR / "shutuba.json")
            baba_courses = load_baba_courses()
            merge_save_races(
                DATA_DIR / "results.json",
                results_list,
                RETAIN_RESULTS_DAYS,
                post=lambda r: enrich_result(r, shutuba_map, baba_courses, masters),
            )

        if want_shutuba:
            counts["shutuba_fetched"] = len(shutuba_list)
            if shutuba_failed:
                problems.append(f"出馬表の取得エラー {len(shutuba_failed)}件: {shutuba_failed[:5]}")
            if not shutuba_list:
                problems.append("出馬表が1件も取得できませんでした")
        if want_results:
            counts["results_fetched"] = len(results_list)
            missing = [rid for ymd, rid in results_empty if result_should_be_ready(ymd)]
            if results_failed:
                problems.append(f"結果の取得エラー {len(results_failed)}件: {results_failed[:5]}")
            if missing:
                problems.append(f"結果が未取得のレース {len(missing)}件: {missing[:5]}")

    try:
        fill_baba_kaisai_day()
    except Exception as e:
        notes.append(f"baba の日目補完に失敗: {e}")

    # 実行結果の記録（空振り・一部欠けの検知用）
    status = {
        "updated_at": now_jst_str(),
        "mode": mode,
        "ok": not problems,
        "counts": counts,
        "problems": problems,
        "notes": notes[:20],
    }
    write_json_atomic(DATA_DIR / "status.json", status)
    print("[SUMMARY] " + json.dumps(status, ensure_ascii=False))

    if problems:
        for p in problems:
            print(f"[FAIL] {p}")
        sys.exit(1)


if __name__ == "__main__":
    main()
