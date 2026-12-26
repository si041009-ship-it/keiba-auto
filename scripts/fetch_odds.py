"""単勝オッズと人気を取得して data/odds.json に保存する（表示用。評価には使わない）"""
import datetime
import json
import sys
import time
from pathlib import Path

import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
JST = datetime.timezone(datetime.timedelta(hours=9))
API = "https://race.netkeiba.com/api/api_get_jra_odds.html"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def load_races(name):
    try:
        return json.loads((DATA_DIR / name).read_text(encoding="utf-8")).get("races", [])
    except Exception:
        return []


def to_number(text, kind):
    try:
        value = kind(str(text).replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def fetch_odds(session, race_id):
    res = session.get(
        API,
        params={"race_id": race_id, "type": "1", "action": "init", "compress": "0"},
        headers={"User-Agent": UA,
                 "Referer": f"https://race.netkeiba.com/odds/index.html?race_id={race_id}"},
        timeout=20,
    )
    res.raise_for_status()
    body = res.json()
    status = body.get("status", "")
    # "yoso" は netkeiba の予想オッズ（本物ではない）ので使わない
    if status == "yoso":
        return None
    data = body.get("data") or {}
    win = (data.get("odds") or {}).get("1") if isinstance(data, dict) else None
    if not win:
        return None
    horses = [
        {"umaban": str(int(num)),
         "odds": to_number(values[0], float),
         "popularity": to_number(values[2], int)}
        for num, values in sorted(win.items())
    ]
    if all(h["odds"] is None for h in horses):
        return None
    return {"status": status, "official_datetime": data.get("official_datetime", ""), "horses": horses}


def main():
    now = datetime.datetime.now(JST)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S JST")
    # 19時以降は「明日」のレース（前日オッズ）、それより前は「今日」のレース
    day = now + datetime.timedelta(days=1) if now.hour >= 19 else now
    target = day.strftime("%Y%m%d")
    races = [r for r in load_races("shutuba.json") if r.get("date") == target]
    print(f"[START] odds target={target} races={len(races)}")
    if not races:
        print("対象日のレースがないので、何もしません")
        return

    saved = {r["race_id"]: r for r in load_races("odds.json")}
    session = requests.Session()
    got, errors = 0, []
    for race in races:
        rid = race["race_id"]
        if saved.get(rid, {}).get("status") == "result":   # 確定済みは取り直さない
            got += 1
            continue
        try:
            odds = fetch_odds(session, rid)
            if odds:
                saved[rid] = {"race_id": rid, "date": target, "place": race.get("place"),
                              "race_no": race.get("race_no"), "fetched_at": stamp, **odds}
                got += 1
            else:
                print(f"[INFO] {rid}: まだ本物のオッズがありません")
        except Exception as e:
            errors.append(rid)
            print(f"[WARN] {rid}: {e}")
        time.sleep(1.0)

    cutoff = (now - datetime.timedelta(days=1)).strftime("%Y%m%d")
    merged = sorted((r for r in saved.values() if r.get("date", "") >= cutoff),
                    key=lambda r: (r["date"], r["race_id"]))
    DATA_DIR.mkdir(exist_ok=True)
    (DATA_DIR / "odds.json").write_text(
        json.dumps({"updated_at": stamp, "races": merged}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"[SUMMARY] 取得 {got}/{len(races)} レース、エラー {len(errors)} 件")
    if errors or got == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
