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

def fetch_shutuba(target_date):
    date_str = target_date.strftime("%Y%m%d")
    menu_url = find_jra_menu_links("出馬表")
    race_urls = collect_race_urls_from_menu(menu_url, target_date)

    if not race_urls:
        print(f"{date_str}: JRA公式に翌日の出馬表がありません。")
        return

    all_races = []
    for r_url in race_urls:
        try:
            soup = get_soup(r_url)
            title_el = soup.select_one("h1, .race_title, .cell_title")
            title = title_el.get_text(" ", strip=True) if title_el else r_url
            entries = []
            for tr in soup.select("table tr"):
                tds = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
                if len(tds) >= 5 and tds[0].isdigit() and tds[1].isdigit():
                    entries.append({
                        "waku": int(tds[0]),
                        "umaban": int(tds[1]),
                        "horse": tds[2],
                        "sex_age_weight": tds[3],
                        "jockey": tds[4]
                    })
            all_races.append({
                "race_name": title,
                "date": date_str,
                "entries": entries
            })
        except Exception as e:
            print(f"Error shutuba {r_url}: {e}")
        time.sleep(1.0)

    save_json("shutuba.json", {
        "updated_at": NOW.strftime("%Y-%m-%d %H:%M:%S"),
        "target_date": date_str,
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
            title_el = soup.select_one("h1, .race_title, .cell_title")
            title = title_el.get_text(" ", strip=True) if title_el else r_url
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
                "race_name": title,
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
            title_el = soup.select_one("h1, .race_title, .cell_title")
            title = title_el.get_text(" ", strip=True) if title_el else r_url

            results_list = []
            for tr in soup.select("table tr"):
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                if len(tds) >= 9 and tds[0].isdigit() and tds[2].isdigit():
                    results_list.append({
                        "rank": int(tds[0]),
                        "waku": tds[1],
                        "umaban": int(tds[2]),
                        "horse": tds[3],
                        "time": tds[6],
                        "passing": tds[8] if len(tds) > 8 else "",
                        "last_3f": tds[9] if len(tds) > 9 else ""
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
                "race_name": title,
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

if __name__ == "__main__":
    schedule = os.getenv("EVENT_SCHEDULE", "")
    manual = os.getenv("MANUAL_MODE", "")

    if manual == "shutuba":
        fetch_shutuba(NOW + timedelta(days=1))
    elif manual == "odds":
        fetch_odds(NOW)
    elif manual == "results":
        fetch_results(NOW)
    elif schedule == "0 8 * * 5,6,0":
        fetch_shutuba(NOW + timedelta(days=1))
    elif schedule == "0 8 * * 6,0,1":
        fetch_results(NOW)
    else:
        fetch_odds(NOW)
