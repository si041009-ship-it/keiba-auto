"""netkeiba の馬場情報ページの構造を調べるための調査用スクリプト（本体には影響しません）"""
import json
import re
import sys
from pathlib import Path

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_keiba import HEADERS, JST, fetch_html, now_jst_str  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "data" / "probe_track.json"
URLS = [
    "https://race.netkeiba.com/race/track.html",
    "https://race.sp.netkeiba.com/race/track.html",
]
KEYWORDS = ["含水率", "クッション", "馬場", "Cushion", "Moist", "Water", "Track"]
MAX_HTML = 2500     # 1要素あたりの最大文字数
MAX_ITEMS = 40      # 1ページあたりの最大要素数


def short(html: str) -> str:
    html = re.sub(r"\s+", " ", html)
    return html[:MAX_HTML]


def probe(session: requests.Session, url: str) -> dict:
    info: dict = {"url": url}
    try:
        html = fetch_html(session, url, headers=HEADERS, retries=1)
    except Exception as e:
        info["error"] = str(e)
        return info
    info["length"] = len(html)
    soup = BeautifulSoup(html, "lxml")
    info["title"] = soup.title.get_text(strip=True) if soup.title else ""

    # 1) キーワードを含むクラス名・IDを持つ要素
    seen, items = set(), []
    for el in soup.find_all(True):
        key = " ".join(el.get("class", [])) + " " + (el.get("id") or "")
        if any(k.lower() in key.lower() for k in KEYWORDS):
            h = short(str(el))
            if h not in seen:
                seen.add(h)
                items.append({"tag": el.name, "class": el.get("class"), "id": el.get("id"), "html": h})
        if len(items) >= MAX_ITEMS:
            break
    info["by_class"] = items

    # 2) 見出し・ラベルのテキストに「含水率」「クッション値」「馬場」を含む要素の周辺
    around = []
    for el in soup.find_all(string=re.compile("含水率|クッション値|馬場")):
        parent = el.parent
        for _ in range(3):
            if parent.parent is not None and len(parent.get_text(" ", strip=True)) < 200:
                parent = parent.parent
        around.append(short(str(parent)))
        if len(around) >= MAX_ITEMS:
            break
    info["around_text"] = around

    # 3) JavaScript で後から読み込むデータの手がかり（URL らしきもの）
    hints = set()
    for sc in soup.find_all("script"):
        txt = (sc.get("src") or "") + " " + (sc.string or "")
        for m in re.finditer(r"[\"']([^\"' ]*(?:cushion|moist|track|baba|water)[^\"' ]*)[\"']", txt, re.I):
            hints.add(m.group(1)[:200])
    info["script_hints"] = sorted(hints)[:40]
    return info


def main() -> None:
    session = requests.Session()
    doc = {"fetched_at": now_jst_str(), "pages": [probe(session, u) for u in URLS]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for p in doc["pages"]:
        print(p["url"], "->", p.get("error") or f"ok len={p.get('length')} by_class={len(p.get('by_class', []))}")


if __name__ == "__main__":
    main()
