import requests
from bs4 import BeautifulSoup
from baseball_data.models import Nationality, Player

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

# 示範：指定幾個 MLB 球員頁（先少量，避免一次太多）
PLAYER_URLS = [
    "https://www.baseball-reference.com/players/o/ohtansh01.shtml",  # Shohei Ohtani
    "https://www.baseball-reference.com/players/t/troutmi01.shtml",  # Mike Trout
    "https://www.baseball-reference.com/players/a/alonspe01.shtml",
    "https://www.baseball-reference.com/players/d/diazed04.shtml",
]


def parse_full_name(soup):
    """
    功能：從 Baseball-Reference 頁面解析球員全名。
    目的：提供 MLB 球員匯入流程建立 Player 姓名欄位使用。
    """
    name_tag = soup.select_one("#meta h1 span")
    if not name_tag:
        return None
    return name_tag.get_text(strip=True)

def _extract_country_from_text(text):
    """
    功能：從出生地文字中取出國家名稱。
    目的：將 Baseball-Reference 的 Born 文字轉成 Nationality 可使用的國家值。
    """
    if " in " not in text:
        return None

    # 取 'in' 後面
    location = text.split(" in ", 1)[-1]

    # 通常最後一個逗號後是國家
    parts = [p.strip() for p in location.split(",") if p.strip()]
    if not parts:
        return None

    return parts[-1]


def parse_country(soup):
    """
    功能：從 Baseball-Reference 頁面解析球員國籍。
    目的：優先讀取出生資訊，若無法解析則回傳 Unknown 供後續修補。
    """

    # 1️⃣ 最優先：#necro-birth
    birth = soup.select_one("#necro-birth")
    if birth:
        txt = birth.get_text(" ", strip=True) #用空白連結各字串，再清理多餘的空白
        country = _extract_country_from_text(txt)
        if country:
            return country

    # 2️⃣ Fallback：掃描 #meta 裡所有 <p>
    meta_paragraphs = soup.select("#meta p")
    for p in meta_paragraphs:
        txt = p.get_text(" ", strip=True)
        if txt.startswith("Born:"):
            country = _extract_country_from_text(txt)
            if country:
                return country

    # 3️⃣ 找不到 → Unknown（流程不中斷）
    return "Unknown"



def import_mlb_players():
    """
    功能：匯入預設清單中的 MLB 球員資料。
    目的：爬取 Baseball-Reference 球員頁，建立球員與國籍資料。
    """
    for url in PLAYER_URLS:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "lxml")

        # 解析姓名       
        full_name = parse_full_name(soup)
        if not full_name or not full_name.strip():
            print(f"Could not parse name from {url}")
            continue
        parts = full_name.split(" ", 1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ""

        # 解析出生國（在 meta 區塊）
        country = parse_country(soup)
        if not country:
            country = "Unknown"

        # Nationality 入庫
        nationality, _ = Nationality.objects.get_or_create(
            name=country,
            defaults={"code": country[:2].upper() if len(country) >= 2 else "UN"},
        )

        # Player 入庫
        player, created = Player.objects.get_or_create(
            reference_url=url,
            defaults={
                "first_name":first_name,
                "last_name":last_name,
                "nationality": nationality,
                "position": "OF",  # 先給預設，之後可解析
            },
        )

        if created:
            print(f"✅ Created MLB player: {full_name} ({country})")
        else:
            print(f"⚠️ Exists: {full_name}")
