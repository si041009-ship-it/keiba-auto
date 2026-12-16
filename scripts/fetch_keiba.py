import os
import re
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)

BASE_URL = "https://www.jra.go.jp"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

VENUES = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"]

os.makedirs("data", exist_ok=True)

def save_json(filename, payload):
    with open(f"data/{filename}", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Saved: data/{filename}")

def get_soup(url):
    res = requests.get(url, headers=HEADERS, timeout=15)
    res.encoding = res.apparent_encoding or "cp932"
    return BeautifulSoup(res.text, "lxml")

def find_jra_menu_links(category_keyword):
    soup = get_soup(f"{BASE_URL}/")
    for a in soup.find_all("a", href=True):
        if category_keyword in a.get_text(strip=True):
            return urljoin(BASE_URL, a["href"])
    return None

def collect_race_urls_from_menu(menu_url, target_date):
    if not menu_url:
        return []
    
    date_label = f"{target_date.month}月{target_date.day}日"
    soup = get_soup(menu_url)
    venue_urls = []

    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True)
        parent_text = a.parent.get_text(" ", strip=True) if a.parent else ""
        if date_label in text or date_label in parent_text:
            full_url = urljoin(menu_url, a["href"])
            if "access" in full_url or "JRADB" in full_url:
                if full_url not in venue_urls:
                    venue_urls.append(full_url)

    race_urls = []
    for v_url in venue_urls:
        time.sleep(0.8)
        v_soup = get_soup(v_url)
        for a in v_soup.find_all("a", href=True):
            txt = a.get_text(strip=True)
            if re.match(r"^([1-9]|1[0-2])R$", txt):
                r_url = urljoin(v_url, a["href"])
                if r_url not in race_urls:
                    race_urls.append(r_url)
    return race_urls

def extract_kaisai_info(text, target_venue=""):
    """テキストから『5回中山4日』のような開催回・開催日を抽出"""
    venue_pattern = target_venue if target_venue else "|".join(VENUES)
    m = re.search(rf"(\d+)回({venue_pattern})(\d+)日", text)
    if m:
        return {
            "kaisai_kai": int(m.group(1)),
            "kaisai_day": int(m.group(3)),
            "kaisai_label": f"{m.group(1)}回{m.group(2)}{m.group(3)}日"
        }
    return {
        "kaisai_kai": None,
        "kaisai_day": None,
        "kaisai_label": ""
    }

def parse_race_header(soup):
    """レースの共通メタ情報（競馬場・開催回/日・R・レース名・クラス・芝ダート・距離・発走時刻・天候・馬場）を抽出"""
    full_text = soup.get_text(" ", strip=True)
    title_el = soup.select_one("h1, .race_title, .cell_title")
    race_name = title_el.get_text(" ", strip=True) if title_el else ""

    venue = next((v for v in VENUES if v in full_text[:600]), "")
    kaisai = extract_kaisai_info(full_text[:800], venue)

    r_match = re.search(r"([1-9]|1[0-2])R", full_text[:600])
    race_num = int(r_match.group(1)) if r_match else None

    dist_match = re.search(r"(芝|ダート|障害)[^\d]{0,6}(\d{3,4})m", full_text[:1000])
    surface = dist_match.group(1) if dist_match else ""
    distance = int(dist_match.group(2)) if dist_match else None

    time_match = re.search(r"発走時刻[^\d]*(\d{1,2}:\d{2})", full_text[:1000])
    post_time = time_match.group(1) if time_match else ""

    weather_match = re.search(r"天候[^\w晴曇雨雪小]*(晴|曇|雨|小雨|雪|小雪)", full_text[:1000])
    weather = weather_match.group(1) if weather_match else ""

    baba_match = re.search(r"(?:芝|ダート|馬場)[^\w良稍重不]*(良|稍重|重|不良)", full_text[:1000])
    baba_cond = baba_match.group(1) if baba_match else ""

    cond_match = re.search(r"(新馬|未勝利|1勝クラス|2勝クラス|3勝クラス|オープン|G[1-3]|J・G[1-3])", full_text[:1000])
    race_class = cond_match.group(1) if cond_match else ""

    return {
        "venue": venue,
        **kaisai,
        "race_number": race_num,
        "race_name": race_name,
        "race_class": race_class,
        "surface": surface,
        "distance": distance,
        "post_time": post_time,
        "weather": weather,
        "baba_condition": baba_cond
    }

def fetch_baba_info(target_date):
    """馬場情報（競馬場・開催回/日・芝ダ状態・クッション値＆測定日時・含水率＆測定日時・馬場コメント）を取得"""
    date_str = target_date.strftime("%Y%m%d")
    baba_url = f"{BASE_URL}/keiba/baba/"
    try:
        soup = get_soup(baba_url)
        page_text = soup.get_text(" ", strip=True)
        venues_data = []

        for section in soup.select("div, section, table"):
            txt = section.get_text(" ", strip=True)
            if ("クッション値" in txt or "含水率" in txt) and len(txt) < 2500:
                venue_name = next((v for v in VENUES if v in txt), "")
                if venue_name and not any(d["venue"] == venue_name for d in venues_data):
                    # セクション内またはページ全体から該当競馬場の「〇回〇〇〇日」を取得
                    kaisai = extract_kaisai_info(txt, venue_name)
                    if not kaisai["kaisai_label"]:
                        kaisai = extract_kaisai_info(page_text, venue_name)

                    turf_cond = re.search(r"芝[^\w良稍重不]*(良|稍重|重|不良)", txt)
                    dirt_cond = re.search(r"ダート[^\w良稍重不]*(良|稍重|重|不良)", txt)

                    cushion_val = re.search(r"クッション値[^\d]*(\d+\.\d+)", txt)
                    cushion_dt = re.search(r"クッション値[^（(]*[（(]([^）)]+)[）)]", txt)

                    moisture_dt = re.search(r"含水率[^（(]*[（(]([^）)]+)[）)]", txt)
                    turf_goal = re.search(r"芝[^\d]*ゴール前[^\d]*(\d+\.\d+%?)", txt)
                    turf_4c = re.search(r"芝[^\d]*4コーナー[^\d]*(\d+\.\d+%?)", txt)
                    dirt_goal = re.search(r"ダート[^\d]*ゴール前[^\d]*(\d+\.\d+%?)", txt)
                    dirt_4c = re.search(r"ダート[^\d]*4コーナー[^\d]*(\d+\.\d+%?)", txt)

                    comments = []
                    for line in [s.get_text(" ", strip=True) for s in section.find_all(["p", "li", "dd", "td"])]:
                        if len(line) > 20 and ("状態" in line or "コース" in line or "芝" in line or "ダート" in line):
                            if line not in comments:
                                comments.append(line)

                    venues_data.append({
                        "date": date_str,
                        "venue": venue_name,
                        **kaisai,
                        "turf_condition": turf_cond.group(1) if turf_cond else "",
                        "dirt_condition": dirt_cond.group(1) if dirt_cond else "",
                        "cushion": {
                            "value": cushion_val.group(1) if cushion_val else "",
                            "measured_at": cushion_dt.group(1) if cushion_dt else ""
                        },
                        "moisture": {
                            "measured_at": moisture_dt.group(1) if moisture_dt else "",
                            "turf_goal": turf_goal.group(1) if turf_goal else "",
                            "turf_4c": turf_4c.group(1) if turf_4c else "",
                            "dirt_goal": dirt_goal.group(1) if dirt_goal else "",
                            "dirt_4c": dirt_4c.group(1) if dirt_4c else ""
                        },
                        "baba_comment": " / ".join(comments) if comments else txt[:500]
                    })

        if venues_data:
            save_json("baba.json", {
                "updated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
                "target_date": date_str,
                "venues": venues_data
            })
        else:
            print(f"{date_str}: 馬場情報の更新はまだありません。")
    except Exception as e:
        print(f"Error fetching baba info: {e}")

def parse_shutuba_page(r_url, date_str):
    """1レース分の出馬表ページを解析（枠順確定済み・枠順未定の出走馬確定どちらも対応）"""
    soup = get_soup(r_url)
    meta = parse_race_header(soup)
    entries = []
    has_post_position = False

    for tr in soup.select("table tr"):
        row_txt = tr.get_text(" ", strip=True)
        tds = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if len(tds) < 4:
            continue

        if tds[0].isdigit() and tds[1].isdigit():
            has_post_position = True
            waku = int(tds[0])
            umaban = int(tds[1])
            horse_idx = 2
        elif (tds[0] in ["", "-", "－"] or tds[1] in ["", "-", "－"]) and len(tds) >= 5 and re.search(r"[牡牝セ]\d", row_txt):
            waku = None
            umaban = None
            horse_idx = 2 if tds[1] in ["", "-", "－"] else 1
        elif len(tds) >= 4 and re.search(r"^[ァ-ヶー一-龠A-Za-z0-9]{2,15}$", tds[0]) and re.search(r"[牡牝セ]\d", tds[1]):
            waku = None
            umaban = None
            horse_idx = 0
        else:
            continue

        is_scratched = any(k in row_txt for k in ["取消", "除外", "競走除外", "出走取消"])
        horse_name = tds[horse_idx]
        sex_age = tds[horse_idx + 1] if len(tds) > horse_idx + 1 else ""
        jockey = tds[horse_idx + 2] if len(tds) > horse_idx + 2 else ""
        trainer = tds[horse_idx + 3] if len(tds) > horse_idx + 3 else ""

        sire, dam, damsire = "", "", ""
        ped_lines = [p.get_text(strip=True) for p in tr.select("p, span, li, div") if p.get_text(strip=True)]
        for val in ped_lines:
            if "母父" in val or "（" in val or "(" in val:
                m_ds = re.search(r"[（(]([^）)]+)[）)]", val)
                if m_ds:
                    damsire = m_ds.group(1)
            if val.startswith("父") and len(val) > 1:
                sire = val.replace("父", "").strip("：: ")
            elif val.startswith("母") and not val.startswith("母父") and len(val) > 1:
                dam = val.replace("母", "").strip("：: ")

        weight_match = re.search(r"(\d{2}\.\d)", row_txt)
        kinryo = weight_match.group(1) if weight_match else ""

        entries.append({
            "waku": waku,
            "umaban": umaban,
            "horse": horse_name,
            "sex_age": sex_age,
            "jockey": jockey,
            "weight": kinryo,
            "trainer": trainer,
            "sire": sire,
            "dam": dam,
            "damsire": damsire,
            "is_scratched": is_scratched
        })

    if not entries:
        return None

    return {
        "date": date_str,
        "waku_confirmed": has_post_position,
        **meta,
        "entries": entries
    }

def fetch_shutuba(target_dates):
    """指定された日付リスト（金曜実行時は土・日・月の最大3日分）の出馬表を一括取得"""
    menu_url = find_jra_menu_links("出馬表")
    all_races = []
    collected_dates = []

    for t_date in target_dates:
        date_str = t_date.strftime("%Y%m%d")
        race_urls = collect_race_urls_from_menu(menu_url, t_date)
        if not race_urls:
            print(f"{date_str}: JRA公式に出馬表がありません。")
            continue

        collected_dates.append(date_str)
        for r_url in race_urls:
            try:
                race_data = parse_shutuba_page(r_url, date_str)
                if race_data:
                    all_races.append(race_data)
            except Exception as e:
                print(f"Error shutuba {r_url}: {e}")
            time.sleep(1.0)

    if all_races:
        save_json("shutuba.json", {
            "updated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
            "target_dates": collected_dates,
            "races": all_races
        })

def fetch_odds(target_date):
    date_str = target_date.strftime("%Y%m%d")
    menu_url = find_jra_menu_links("オッズ")
    race_urls = collect_race_urls_from_menu(menu_url, target_date)

    if not race_urls:
        print(f"{date_str}: JRA公式に本日のオッズがありません。")
        return

    all_odds = []
    for r_url in race_urls:
        try:
            soup = get_soup(r_url)
            meta = parse_race_header(soup)
            odds_list = []
            for tr in soup.select("table tr"):
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                if len(tds) >= 4 and tds[1].isdigit():
                    odds_list.append({
                        "waku": tds[0],
                        "umaban": int(tds[1]),
                        "horse": tds[2],
                        "win_odds": tds[3],
                        "place_odds": tds[4] if len(tds) > 4 else ""
                    })
            all_odds.append({
                "venue": meta["venue"],
                "kaisai_label": meta["kaisai_label"],
                "race_number": meta["race_number"],
                "race_name": meta["race_name"],
                "odds": odds_list
            })
        except Exception as e:
            print(f"Error odds {r_url}: {e}")
        time.sleep(1.0)

    save_json("odds.json", {
        "updated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "target_date": date_str,
        "races": all_odds
    })

def fetch_results(target_date):
    """レース結果（着順・タイム・着差・通過順・個別上がり3F・馬体重増減・装具・取消除外・ラップ・払戻・天候馬場）"""
    date_str = target_date.strftime("%Y%m%d")
    menu_url = find_jra_menu_links("レース結果")
    race_urls = collect_race_urls_from_menu(menu_url, target_date)

    if not race_urls:
        print(f"{date_str}: JRA公式に本日のレース結果がありません。")
        return

    all_results = []
    for r_url in race_urls:
        try:
            soup = get_soup(r_url)
            meta = parse_race_header(soup)
            results_list = []

            for tr in soup.select("table tr"):
                row_txt = tr.get_text(" ", strip=True)
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                if len(tds) >= 8 and (tds[0].isdigit() or any(k in tds[0] for k in ["取消", "除外", "中止"])):
                    is_scratched = any(k in row_txt for k in ["取消", "除外", "中止"])
                    rank = int(tds[0]) if tds[0].isdigit() else None

                    bw_match = re.search(r"(\d{3})\(([+-]?\d+|前計不)\)", row_txt)
                    body_weight = int(bw_match.group(1)) if bw_match else None
                    weight_diff = bw_match.group(2) if bw_match else ""

                    gear_match = re.search(r"(ブリンカー|チークピーシーズ|シャドーロール|メンコ)", row_txt)
                    gear = gear_match.group(1) if gear_match else ""

                    results_list.append({
                        "rank": rank,
                        "waku": tds[1] if len(tds) > 1 else "",
                        "umaban": int(tds[2]) if len(tds) > 2 and tds[2].isdigit() else None,
                        "horse": tds[3] if len(tds) > 3 else "",
                        "time": tds[6] if len(tds) > 6 else "",
                        "margin": tds[7] if len(tds) > 7 else "",
                        "passing": tds[8] if len(tds) > 8 else "",
                        "last_3f": tds[9] if len(tds) > 9 else "",
                        "body_weight": body_weight,
                        "weight_diff": weight_diff,
                        "gear": gear,
                        "is_scratched": is_scratched
                    })

            laps = ""
            for tr in soup.select("table tr"):
                txt = tr.get_text(" ", strip=True)
                if "ハロンタイム" in txt or "ラップ" in txt:
                    laps = txt
                    break

            payouts = {}
            for table in soup.select("table"):
                t_text = table.get_text()
                if "単勝" in t_text and "複勝" in t_text:
                    for tr in table.select("tr"):
                        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                        if len(cells) >= 3:
                            payouts[cells[0]] = {"combo": cells[1], "payout": cells[2]}

            all_results.append({
                "date": date_str,
                **meta,
                "lap_times": laps,
                "results": results_list,
                "payouts": payouts
            })
        except Exception as e:
            print(f"Error results {r_url}: {e}")
        time.sleep(1.0)

    save_json("results.json", {
        "updated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "target_date": date_str,
        "races": all_results
    })

def run_evening_tasks():
    """17:00の統合実行：1回のジョブ内で『本日の結果取得 → 翌日の出馬表取得』を順番に直列実行"""
    if NOW.weekday() in [5, 6, 0]:
        fetch_results(NOW)

    if NOW.weekday() in [4, 5, 6]:
        days_ahead = 3 if NOW.weekday() == 4 else (2 if NOW.weekday() == 5 else 1)
        fetch_shutuba([NOW + timedelta(days=i) for i in range(1, days_ahead + 1)])

if __name__ == "__main__":
    schedule = os.getenv("EVENT_SCHEDULE", "")
    manual = os.getenv("MANUAL_MODE", "")

    if manual == "shutuba":
        days_ahead = 3 if NOW.weekday() == 4 else (2 if NOW.weekday() == 5 else 1)
        fetch_shutuba([NOW + timedelta(days=i) for i in range(1, days_ahead + 1)])
    elif manual == "baba":
        fetch_baba_info(NOW)
    elif manual == "odds":
        fetch_odds(NOW)
    elif manual == "results":
        fetch_results(NOW)
    elif manual == "evening" or schedule == "0 8 * * 5,6,0,1":
        run_evening_tasks()
    elif schedule == "30 23 * * 5,6,0":
        fetch_baba_info(NOW)
    else:
        fetch_odds(NOW)