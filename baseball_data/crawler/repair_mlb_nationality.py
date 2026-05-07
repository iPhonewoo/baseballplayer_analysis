import time
import requests
from bs4 import BeautifulSoup

from baseball_data.models import Player, Nationality
from baseball_data.crawler.fetch_mlb_players import parse_country, _extract_country_from_text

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
        referrence_url__isnull=False,
    ).order_by("id")
    print(f"Players to repair: {qs.count()}")

    if limit:
        qs = qs[:limit]

    fixed = 0

    for player in qs:
        url = player.referrence_url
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

            nationality, _ = Nationality.objects.get_or_create(
                name=country,
                defaults={"code": country[:2].upper()},
            )

            player.nationality = nationality
            player.save(update_fields=["nationality"]) # 只更新 nationality 欄位

            print(f"Fixed {player}: {country}")
            fixed += 1

            time.sleep(sleep_seconds)  # polite crawl

            return fixed

        except Exception as e:
            print(f"Error fixing {player}: {e}")
