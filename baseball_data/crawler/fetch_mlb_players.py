"""
MLB 球員基本資料匯入 crawler。

用途：
從 Lahman/Rdatasets 的 People.csv 與 Appearances.csv 讀取 MLB 球員資料，
建立或更新 Player、Nationality。守位會依歷年出賽欄位推斷，資料會標記
`league='MLB'`，並產生 Baseball-Reference 的 reference_url。

主要執行方式：
python manage.py import_mlb_players --since-year 2020
python manage.py import_mlb_players --all
python manage.py import_mlb_players --since-year 2020 --limit 10

開發測試：
python manage.py shell -c "from baseball_data.crawler.fetch_mlb_players import fetch_mlb_player_records; print(fetch_mlb_player_records(since_year=2020, limit=3))"

注意：
這支程式不直接爬 Baseball-Reference 頁面，因為該站可能有 Cloudflare
防爬限制；正式匯入優先使用穩定的 CSV 資料源。
"""

import csv
import io
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

from baseball_data.models import Nationality, Player


BASEBALL_REFERENCE_BASE_URL = "https://www.baseball-reference.com"
LAHMAN_BASE_URL = "https://vincentarelbundock.github.io/Rdatasets/csv/Lahman"
PEOPLE_CSV_URL = f"{LAHMAN_BASE_URL}/People.csv"
APPEARANCES_CSV_URL = f"{LAHMAN_BASE_URL}/Appearances.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

POSITION_COLUMNS = [
    ("G_p", "P"),
    ("G_c", "C"),
    ("G_1b", "1B"),
    ("G_2b", "2B"),
    ("G_3b", "3B"),
    ("G_ss", "SS"),
    ("G_lf", "LF"),
    ("G_cf", "CF"),
    ("G_rf", "RF"),
    ("G_dh", "DH"),
]

COUNTRY_CODES = {
    "United States": "US",
    "Dominican Republic": "DO",
    "Venezuela": "VE",
    "Puerto Rico": "PR",
    "Japan": "JP",
    "Canada": "CA",
    "Cuba": "CU",
    "Mexico": "MX",
    "Panama": "PA",
    "South Korea": "KR",
    "Korea": "KR",
    "Taiwan": "TW",
    "Colombia": "CO",
    "Curacao": "CW",
    "Aruba": "AW",
    "Australia": "AU",
    "Nicaragua": "NI",
    "Netherlands": "NL",
}

COUNTRY_NAME_ALIASES = {
    "USA": "United States",
    "US": "United States",
    "U.S.A.": "United States",
    "D.R.": "Dominican Republic",
    "Korea": "South Korea",
}

COUNTRY_SUFFIX_ALIASES = {
    "us": "United States",
    "jp": "Japan",
    "pr": "Puerto Rico",
    "do": "Dominican Republic",
    "ve": "Venezuela",
    "ca": "Canada",
    "cu": "Cuba",
    "mx": "Mexico",
    "pa": "Panama",
    "kr": "South Korea",
    "tw": "Taiwan",
    "co": "Colombia",
    "cw": "Curacao",
    "aw": "Aruba",
    "au": "Australia",
    "ni": "Nicaragua",
    "nl": "Netherlands",
}


def safe_print(message: str) -> None:
    encoding = sys.stdout.encoding or "utf-8"
    print(message.encode(encoding, errors="replace").decode(encoding))


def fetch_csv_rows(url: str, session: requests.Session | None = None) -> list[dict]:
    """
    說明:
    讀取遠端 CSV URL 或本機 CSV 路徑。本機路徑支援 Windows 常見的反斜線寫法，
    會在檔案不存在時再嘗試轉成 Linux/WSL 可用的斜線路徑。

    執行方式:
    fetch_csv_rows("https://example.com/file.csv")
    fetch_csv_rows("data/mlb_salaries_2024.csv")
    fetch_csv_rows("data\\mlb_salaries_2024.csv")
    """
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        path = Path(url)
        if not path.exists() and "\\" in url:
            path = Path(url.replace("\\", "/"))
        if not path.exists():
            raise FileNotFoundError(f"CSV file not found: {path}")
        text = path.read_text(encoding="utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    session = session or requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    return list(csv.DictReader(io.StringIO(resp.text)))


def to_int(value, default: int = 0) -> int:
    if value in (None, ""):
        return default
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def parse_year(value) -> int | None:
    if value in (None, ""):
        return None
    match = re.search(r"\d{4}", str(value))
    return int(match.group(0)) if match else None


def parse_birth_date(row: dict) -> date | None:
    year = to_int(row.get("birthYear"))
    month = to_int(row.get("birthMonth"), 1)
    day = to_int(row.get("birthDay"), 1)
    if not year:
        return None
    try:
        return date(year, month or 1, day or 1)
    except ValueError:
        return None


def build_bbref_url(bbref_id: str) -> str:
    bbref_id = (bbref_id or "").strip()
    if not bbref_id:
        return ""
    return f"{BASEBALL_REFERENCE_BASE_URL}/players/{bbref_id[0]}/{quote(bbref_id)}.shtml"


def _country_code_base(country_name: str) -> str:
    if not country_name:
        return "UN"
    if country_name in COUNTRY_CODES:
        return COUNTRY_CODES[country_name]
    compact = re.sub(r"[^A-Z0-9]", "", country_name.upper())
    return (compact or "UN")[:10]


def normalize_country_name(country_name: str) -> str:
    country_name = (country_name or "Unknown").replace("\xa0", " ").strip() or "Unknown"
    if country_name in COUNTRY_NAME_ALIASES:
        return COUNTRY_NAME_ALIASES[country_name]

    parts = country_name.split()
    if parts:
        suffix = parts[-1].lower()
        if suffix in COUNTRY_SUFFIX_ALIASES:
            return COUNTRY_SUFFIX_ALIASES[suffix]

    return country_name


def get_or_create_nationality(country_name: str) -> Nationality:
    country_name = normalize_country_name(country_name)
    existing = Nationality.objects.filter(name=country_name).first()
    if existing:
        return existing

    base_code = _country_code_base(country_name)[:10]
    code = base_code
    suffix = 2
    while Nationality.objects.filter(code=code).exclude(name=country_name).exists():
        root = base_code[: max(1, 10 - len(str(suffix)))]
        code = f"{root}{suffix}"
        suffix += 1

    nationality, _ = Nationality.objects.get_or_create(
        name=country_name,
        defaults={"code": code},
    )
    return nationality


def infer_positions(appearance_rows: list[dict]) -> dict[str, str]:
    totals = defaultdict(lambda: defaultdict(int))
    has_outfield = defaultdict(int)

    for row in appearance_rows:
        player_id = row.get("playerID", "")
        if not player_id:
            continue
        for column, position in POSITION_COLUMNS:
            totals[player_id][position] += to_int(row.get(column))
        has_outfield[player_id] += to_int(row.get("G_of"))

    positions = {}
    for player_id, counts in totals.items():
        position, games = max(counts.items(), key=lambda item: item[1])
        if games:
            positions[player_id] = position
        elif has_outfield[player_id]:
            positions[player_id] = "OF"
        else:
            positions[player_id] = "OF"
    return positions


def parse_full_name(soup: BeautifulSoup) -> str | None:
    name_tag = soup.select_one("#meta h1 span")
    if not name_tag:
        return None
    return name_tag.get_text(strip=True)


def _extract_country_from_text(text: str) -> str | None:
    if " in " not in text:
        return None

    location = text.split(" in ", 1)[-1]
    parts = [p.strip() for p in location.split(",") if p.strip()]
    if not parts:
        return None

    country = parts[-1]
    return country.replace("\xa0", " ").strip()


def parse_country(soup: BeautifulSoup) -> str:
    birth = soup.select_one("#necro-birth")
    if birth:
        country = _extract_country_from_text(birth.get_text(" ", strip=True))
        if country:
            return country

    for paragraph in soup.select("#meta p"):
        text = paragraph.get_text(" ", strip=True)
        if text.startswith("Born:"):
            country = _extract_country_from_text(text)
            if country:
                return country

    return "Unknown"


def should_include_player(row: dict, since_year: int | None = 2020) -> bool:
    if since_year is None:
        return True

    debut_year = parse_year(row.get("debut"))
    final_year = parse_year(row.get("finalGame"))
    if final_year is None:
        return debut_year is not None
    return final_year >= since_year


def fetch_mlb_player_records(
    since_year: int | None = 2020,
    limit: int | None = None,
    session: requests.Session | None = None,
) -> list[dict]:
    session = session or requests.Session()
    people_rows = fetch_csv_rows(PEOPLE_CSV_URL, session=session)
    appearance_rows = fetch_csv_rows(APPEARANCES_CSV_URL, session=session)
    positions = infer_positions(appearance_rows)

    records = []
    for row in people_rows:
        if not should_include_player(row, since_year=since_year):
            continue

        player_id = row.get("playerID", "")
        first_name = (row.get("nameFirst") or "").strip()
        last_name = (row.get("nameLast") or "").strip()
        if not player_id or not first_name or not last_name:
            continue

        records.append(
            {
                "player_id": player_id,
                "first_name": first_name,
                "last_name": last_name,
                "position": positions.get(player_id, "OF"),
                "nationality": (row.get("birthCountry") or "Unknown").strip() or "Unknown",
                "birth_date": parse_birth_date(row),
                "reference_url": build_bbref_url(row.get("bbrefID", "")),
                "raw_data": row,
            }
        )
        if limit and len(records) >= limit:
            break

    return records


def save_mlb_player_record(data: dict) -> tuple[Player, bool]:
    nationality = get_or_create_nationality(data["nationality"])
    defaults = {
        "first_name": data["first_name"],
        "last_name": data["last_name"],
        "position": data["position"],
        "nationality": nationality,
        "birth_date": data["birth_date"],
        "league": "MLB",
    }

    reference_url = data.get("reference_url")
    if reference_url:
        player, created = Player.objects.update_or_create(
            reference_url=reference_url,
            defaults=defaults,
        )
        return player, created

    player, created = Player.objects.update_or_create(
        first_name=data["first_name"],
        last_name=data["last_name"],
        league="MLB",
        defaults=defaults,
    )
    return player, created


def import_mlb_players(
    since_year: int | None = 2020,
    limit: int | None = None,
) -> dict:
    summary = {"players": 0, "created": 0, "updated": 0}
    session = requests.Session()
    records = fetch_mlb_player_records(
        since_year=since_year,
        limit=limit,
        session=session,
    )

    for data in records:
        player, created = save_mlb_player_record(data)
        summary["players"] += 1
        if created:
            summary["created"] += 1
            safe_print(f"Created MLB player: {player.first_name} {player.last_name}")
        else:
            summary["updated"] += 1
            safe_print(f"Updated MLB player: {player.first_name} {player.last_name}")

    return summary
