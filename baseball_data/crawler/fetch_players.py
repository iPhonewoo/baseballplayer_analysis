"""
早期示範用球員匯入程式。

用途：
使用 FAKE_PLAYERS 建立少量測試用 Player、Nationality。這不是正式爬蟲，
不會連到外部資料源，也不會匯入成績或薪資。

建議：
正式資料請改用 CPBL/MLB 專用匯入命令。

測試執行方式：
python manage.py shell -c "from baseball_data.crawler.fetch_players import fetch_players; fetch_players()"
"""

# import requests

from baseball_data.models import Nationality, Player, Team

# 假資料（之後可換成真爬蟲）
FAKE_PLAYERS = [
    {"first_name": "Shohei", "last_name": "Ohtani", "nationality": "Japan", "code": "JP"},
    {"first_name": "Yu", "last_name": "Darvish", "nationality": "Japan", "code": "JP"},
    {"first_name": "Mike", "last_name": "Trout", "nationality": "United States", "code": "US"},
]


def fetch_players():
    """
    功能：匯入範例球員資料。
    目的：以固定假資料建立 Player 與 Nationality，方便開發初期測試資料模型。
    """
    for data in FAKE_PLAYERS:
        # 1️⃣ 國籍（先確保存在）
        nationality, _ = Nationality.objects.get_or_create(
            code=data["code"],
            defaults={"name": data["nationality"]},
        )

        # 2️⃣ 球員
        player, created = Player.objects.get_or_create(
            first_name=data["first_name"],
            last_name=data["last_name"],
            defaults={
                "nationality": nationality,
                "position": "OF",  # 先給預設值
            },
        )

        if created:
            print(f"✅ Created player: {player.first_name} {player.last_name}")
        else:
            print(f"⚠️ Player already exists: {player.first_name} {player.last_name}")
