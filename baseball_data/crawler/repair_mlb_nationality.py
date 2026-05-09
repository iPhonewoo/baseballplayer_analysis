"""
MLB 國籍修復 crawler。

用途：
針對已存在 Player.reference_url、但 nationality 為 Unknown 的 MLB 球員，
重新讀取 Baseball-Reference 球員頁並解析出生國家，更新 Nationality。

主要執行方式：
python manage.py repair_mlb_nationalities
python manage.py repair_mlb_nationalities --limit 20
python manage.py repair_mlb_nationalities --limit 20 --sleep 1.5

注意：
這支會連到 Baseball-Reference，可能受對方防爬限制影響。大量修復時請保留
適當 sleep 秒數。
"""

import time
import requests
from bs4 import BeautifulSoup

from baseball_data.models import Player
from baseball_data.crawler.fetch_mlb_players import get_or_create_nationality, parse_country

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

BASE_URL = "https://www.baseball-reference.com/players"


# def build_player_url(player: Player) -> str | None:
#     if not player.last_name or not player.first_name:
#         return None

#     last = player.last_name.lower()
#     first = player.first_name.lower()

#     return f"{BASE_URL}/{last[0]}/{last[:5]}{first[:2]}01.shtml"

def repair_unknown_nationalities(limit: int | None = None, sleep_seconds: float = 1.0) -> int:
    """
    功能：重新爬取 MLB 球員頁以修補 Unknown 國籍。
    目的：針對已有參考網址但國籍未知的球員，解析國家並更新 Nationality 關聯。
    """
    qs = Player.objects.filter(
        nationality__name="Unknown",
        reference_url__isnull=False,
    ).order_by("id")
    print(f"Players to repair: {qs.count()}")

    if limit:
        qs = qs[:limit]

    fixed = 0

    for player in qs:
        url = player.reference_url
        if not url:
            print(f"Skip {player.id}: cannot build URL")
            continue

        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                print(f"{player}: page not found")
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            country = parse_country(soup)

            if not country or country == "Unknown":
                print(f"Still unknown: {player}")
                continue

            nationality = get_or_create_nationality(country)

            player.nationality = nationality
            player.save(update_fields=["nationality"]) # 只更新 nationality 欄位

            print(f"Fixed {player}: {country}")
            fixed += 1

            time.sleep(sleep_seconds)  # polite crawl

        except Exception as e:
            print(f"Error fixing {player}: {e}")

    return fixed
