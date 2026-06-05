"""
爬蟲共用工具。

用途：
- 集中處理跨資料源會共用的資料清理邏輯。
- 避免不同爬蟲各自產生不一致的國籍代碼、隊伍代碼或欄位長度問題。
"""

from baseball_data.models import Nationality


COUNTRY_CODE_MAP = {
    "unknown": "UN",
    "united states": "US",
    "usa": "US",
    "japan": "JP",
    "taiwan": "TW",
    "dominican republic": "DO",
    "venezuela": "VE",
    "cuba": "CU",
    "puerto rico": "PR",
    "canada": "CA",
    "mexico": "MX",
    "south korea": "KR",
    "korea, south": "KR",
    "curacao": "CW",
    "curaçao": "CW",
    "colombia": "CO",
    "panama": "PA",
    "australia": "AU",
    "netherlands": "NL",
}


def country_code_for_name(country_name: str) -> str:
    """
    功能：依國家名稱產生穩定代碼。
    目的：避免用前兩個字母造成 United States -> UN 與 Unknown 衝突。
    """
    normalized = (country_name or "Unknown").strip()
    lowered = normalized.lower()
    if lowered in COUNTRY_CODE_MAP:
        return COUNTRY_CODE_MAP[lowered]

    words = ["".join(ch for ch in word if ch.isalpha()) for word in normalized.split()]
    words = [word for word in words if word]
    if len(words) >= 2:
        return f"{words[0][0]}{words[1][0]}".upper()
    if words:
        return words[0][:2].upper().ljust(2, "X")
    return "UN"


def unique_nationality_code(country_name: str) -> str:
    """
    功能：取得不會與既有 Nationality.code 衝突的代碼。
    目的：保護不同資料源匯入時不因 unique code 直接失敗。
    """
    base_code = country_code_for_name(country_name)[:8]
    candidate = base_code
    suffix = 1
    while Nationality.objects.filter(code=candidate).exclude(name=country_name).exists():
        candidate = f"{base_code}{suffix}"[:10]
        suffix += 1
    return candidate


def get_or_create_nationality(country_name: str) -> Nationality:
    """
    功能：取得或建立 Nationality。
    目的：統一國籍建立方式，避免 code 衝突讓匯入流程中斷。
    """
    name = (country_name or "Unknown").strip() or "Unknown"
    nationality = Nationality.objects.filter(name=name).first()
    if nationality:
        return nationality

    return Nationality.objects.create(
        name=name,
        code=unique_nationality_code(name),
    )


def short_code(value, fallback: str = "MLB", max_length: int = 20) -> str:
    """
    功能：產生可安全寫入短代碼欄位的字串。
    目的：避免外部來源把完整隊名塞進 team_no 這類短欄位。
    """
    text = str(value or fallback).strip() or fallback
    return text[:max_length]
