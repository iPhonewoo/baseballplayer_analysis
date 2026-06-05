"""
CPBL 球員與年度成績爬蟲。

用途：
- 從 CPBL 官網球隊頁匯入球員基本資料。
- 可同步匯入一軍年度打擊、投球與守備成績。
- 資料會寫入 Player、Team、Nationality、BattingStat、PitchingStat、FieldingStat。

常用操作：
- 匯入全部 CPBL 球員基本資料：
  python manage.py import_cpbl_players
- 匯入指定球隊：
  python manage.py import_cpbl_players --team 中信兄弟
- 匯入指定球隊並同步成績：
  python manage.py import_cpbl_players --team 中信兄弟 --with-stats
- 調整爬取間隔：
  python manage.py import_cpbl_players --with-stats --sleep 1.0

注意：
- CPBL 成績 API 需要從球員頁解析 RequestVerificationToken。
- kindCode 預設 A，代表一軍例行賽資料。
"""

import time
import sys
import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from baseball_data.models import BattingStat, FieldingStat, Nationality, PitchingStat, Player, Team


BASE_URL = "https://www.cpbl.com.tw"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

STAT_ENDPOINTS = {
    "batting": ("/team/getbattingscore", "BattingScore"),
    "pitching": ("/team/getpitchscore", "PitchScore"),
    "fielding": ("/team/getdefencescore", "DefenceScore"),
}

CPBL_TEAM_URLS = {
    "中信兄弟": f"{BASE_URL}/team?ClubNo=ACN",
    "統一7-ELEVEn獅": f"{BASE_URL}/team?ClubNo=ADD",
    "樂天桃猿": f"{BASE_URL}/team?ClubNo=AJL",
    "富邦悍將": f"{BASE_URL}/team?ClubNo=AEO",
    "味全龍": f"{BASE_URL}/team?ClubNo=AAA",
    "台鋼雄鷹": f"{BASE_URL}/team?ClubNo=AKP",
}

POSITION_MAP = {
    "投手": "P",
    "捕手": "C",
    "一壘手": "1B",
    "二壘手": "2B",
    "三壘手": "3B",
    "游擊手": "SS",
    "左外野": "LF",
    "中外野": "CF",
    "右外野": "RF",
    "左外野手": "LF",
    "中外野手": "CF",
    "右外野手": "RF",
    "內野手": "IF",
    "外野手": "OF",
}

VALID_POSITIONS = {
    "P", "C", "1B", "2B", "3B", "SS", "IF", "LF", "CF", "RF", "OF", "DH",
}


def normalize_position(raw_position: str, default: str = "OF") -> str:
    """
    功能：將來源網站位置文字轉成 Player.position 可接受代碼。
    目的：避免未知位置或中文字直接寫進 choices 不支援的值。
    """
    mapped = POSITION_MAP.get(raw_position, raw_position[:3])
    return mapped if mapped in VALID_POSITIONS else default


def safe_print(message: str) -> None:
    """
    功能：安全輸出訊息到終端機。
    目的：避免 Windows 終端機遇到無法編碼的中文字時中斷爬蟲流程。
    """
    encoding = sys.stdout.encoding or "utf-8"
    print(message.encode(encoding, errors="replace").decode(encoding))


def get_or_create_team(name: str) -> Team:
    """
    功能：依球隊名稱取得或建立 Team 資料。
    目的：確保匯入球員前，資料庫中已有對應的 CPBL 球隊。
    """
    team, _ = Team.objects.get_or_create(name=name)
    return team


def get_or_create_cpbl_nationality() -> Nationality:
    """
    功能：取得或建立 CPBL 預設國籍資料。
    目的：讓 CPBL 球員匯入時能關聯到預設的 Taiwan 國籍紀錄。
    """
    nationality, _ = Nationality.objects.get_or_create(
        name="Taiwan",
        defaults={"code": "TW"},
    )
    return nationality


def parse_cpbl_acnt(reference_url: str) -> str:
    """
    功能：從 CPBL 球員頁網址解析 Acnt 球員編號。
    目的：提供 CPBL 成績 API 呼叫時所需的球員識別碼。
    """
    match = re.search(r"[?&]Acnt=([0-9]+)", reference_url, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def to_int(value) -> int:
    """
    功能：將 CPBL API 回傳值轉成整數。
    目的：統一處理 None、空字串或小數字串，避免匯入資料時型別錯誤。
    """
    if value in (None, ""):
        return 0
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, ValueError):
        return 0


def to_decimal(value, places: str = "0.000") -> Decimal:
    """
    功能：將 CPBL API 回傳值轉成 Decimal。
    目的：讓打擊率、防禦率、守備率等小數資料能安全寫入 DecimalField。
    """
    if value in (None, ""):
        return Decimal(places)
    try:
        return Decimal(str(value)).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        return Decimal(places)


def parse_cpbl_players(html: str, team_name: str, page_url: str) -> list[dict]:
    """
    功能：解析 CPBL 球隊頁面的 HTML 並整理球員資料。
    目的：將網頁中的姓名、守備位置、球隊與個人頁網址轉成可寫入資料庫的結構。
    """
    soup = BeautifulSoup(html, "html.parser")
    players = []
    seen_urls = set()

    for item in soup.select(".TeamPlayersList .item"):
        name_tag = item.select_one(".cont .name a[href*='/team/person']")
        if not name_tag:
            name_tag = item.select_one("a[href*='/team/person']")
        if not name_tag:
            continue

        full_name = name_tag.get_text(strip=True).lstrip("*").strip()
        href = name_tag.get("href")
        if not full_name or not href:
            continue

        reference_url = urljoin(page_url, href)
        if reference_url in seen_urls:
            continue
        seen_urls.add(reference_url)

        raw_position = ""
        pos_tag = item.select_one(".cont .pos")
        if pos_tag:
            raw_position = pos_tag.get_text(strip=True)

        players.append(
            {
                "full_name": full_name,
                "position": normalize_position(raw_position),
                "raw_position": raw_position,
                "team_name": team_name,
                "reference_url": reference_url,
            }
        )

    return players


def fetch_team_players(team_name: str, url: str, session: requests.Session | None = None) -> list[dict]:
    """
    功能：下載指定 CPBL 球隊頁面並解析球員列表。
    目的：封裝網路請求與 HTML 解析流程，提供匯入程序使用。
    """
    session = session or requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return parse_cpbl_players(resp.text, team_name, resp.url)


def extract_request_token(html: str, endpoint: str) -> str:
    """
    功能：從 CPBL 球員頁 HTML 找出指定 API 的 RequestVerificationToken。
    目的：讓後續 POST 成績 API 時能通過 CPBL 網站的驗證需求。
    """
    marker = f'url: "{endpoint}"'
    index = html.find(marker)
    if index == -1:
        return ""

    chunk = html[index:index + 1000]
    match = re.search(r"RequestVerificationToken:\s*'([^']+)'", chunk)
    return match.group(1) if match else ""


def fetch_player_stat_payload(
    acnt: str,
    stat_type: str,
    kind_code: str = "A",
    session: requests.Session | None = None,
) -> list[dict] | dict:
    """
    功能：呼叫 CPBL 球員成績 API 並回傳解析後資料。
    目的：取得指定球員的一軍打擊、投球或守備年度成績。
    """
    if stat_type not in STAT_ENDPOINTS:
        raise ValueError(f"Unknown CPBL stat type: {stat_type}")

    session = session or requests.Session()
    endpoint, result_key = STAT_ENDPOINTS[stat_type]
    page_url = f"{BASE_URL}/team/person?Acnt={acnt}"
    headers = {
        **HEADERS,
        "Referer": page_url,
        "X-Requested-With": "XMLHttpRequest",
    }

    page_resp = session.get(page_url, headers=headers, timeout=15)
    page_resp.raise_for_status()

    token = extract_request_token(page_resp.text, endpoint)
    if token:
        headers["RequestVerificationToken"] = token

    resp = session.post(
        f"{BASE_URL}{endpoint}",
        headers=headers,
        data={"acnt": acnt, "kindCode": kind_code},
        timeout=15,
    )
    resp.raise_for_status()
    result = resp.json()
    if not result.get("Success"):
        return [] if stat_type != "fielding" else {}

    return json.loads(result.get(result_key) or ("{}" if stat_type == "fielding" else "[]"))


def flatten_fielding_payload(payload: dict | list) -> list[dict]:
    """
    功能：攤平 CPBL 守備 API 的年度分組資料。
    目的：將以年度球隊分組的守備資料轉成逐筆可寫入資料庫的清單。
    """
    if isinstance(payload, list):
        return payload
    rows = []
    for grouped_rows in payload.values():
        rows.extend(grouped_rows)
    return rows


def import_cpbl_batting_stats(player: Player, acnt: str, kind_code: str, session: requests.Session) -> int:
    """
    功能：匯入單一 CPBL 球員的打擊年度成績。
    目的：將 CPBL 打擊 API 的資料寫入 BattingStat，並保存完整 raw_data。
    """
    rows = fetch_player_stat_payload(acnt, "batting", kind_code=kind_code, session=session)
    saved = 0
    for row in rows:
        season = to_int(row.get("Year"))
        team_no = row.get("TeamNo", "")
        if not season or not team_no:
            continue

        BattingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            defaults={
                "team_name": row.get("TeamAbbrName", ""),
                "games": to_int(row.get("TotalGames")),
                "plate_appearances": to_int(row.get("PlateAppearances")),
                "at_bats": to_int(row.get("HitCnt")),
                "runs": to_int(row.get("ScoreCnt")),
                "hits": to_int(row.get("HittingCnt")),
                "single": to_int(row.get("OneBaseHitCnt")),
                "double": to_int(row.get("TwoBaseHitCnt")),
                "triple": to_int(row.get("ThreeBaseHitCnt")),
                "hrs": to_int(row.get("HomeRunCnt")),
                "total_bases": to_int(row.get("TotalBases")),
                "rbi": to_int(row.get("RunBattedINCnt")),
                "walks": to_int(row.get("BasesONBallsCnt")),
                "k": to_int(row.get("StrikeOutCnt")),
                "hit_by_pitch": to_int(row.get("HitBYPitchCnt")),
                "sacrifice_hit": to_int(row.get("SacrificeHitCnt")),
                "sacrifice_fly": to_int(row.get("SacrificeFlyCnt")),
                "stolen_bases": to_int(row.get("StealBaseOKCnt")),
                "caught_stealing": to_int(row.get("StealBaseFailCnt")),
                "ground_into_double_play": to_int(row.get("DoublePlayBatCnt")),
                "goao": to_decimal(row.get("Goao")),
                "ops": to_decimal(row.get("Ops")),
                "avg": to_decimal(row.get("Avg")),
                "obp": to_decimal(row.get("Obp")),
                "slg": to_decimal(row.get("Slg")),
                "raw_data": row,
            },
        )
        saved += 1
    return saved


def import_cpbl_pitching_stats(player: Player, acnt: str, kind_code: str, session: requests.Session) -> int:
    """
    功能：匯入單一 CPBL 球員的投球年度成績。
    目的：將 CPBL 投球 API 的資料寫入 PitchingStat，並保存完整 raw_data。
    """
    rows = fetch_player_stat_payload(acnt, "pitching", kind_code=kind_code, session=session)
    saved = 0
    for row in rows:
        season = to_int(row.get("Year"))
        team_no = row.get("TeamNo", "")
        if not season or not team_no:
            continue

        PitchingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            defaults={
                "team_name": row.get("TeamAbbrName", ""),
                "games": to_int(row.get("TotalGames")),
                "starts": to_int(row.get("PitchStarting")),
                "relief_appearances": to_int(row.get("PitchCloser")),
                "complete_games": to_int(row.get("CompleteGames")),
                "shutouts": to_int(row.get("ShoutOut")),
                "wins": to_int(row.get("Wins")),
                "loses": to_int(row.get("Loses")),
                "saves": to_int(row.get("SaveOK")),
                "blown_saves": to_int(row.get("SaveFail")),
                "holds": to_int(row.get("ReliefPointCnt")),
                "innings_pitched": to_decimal(row.get("InningPitched"), "0.0"),
                "batters_faced": to_int(row.get("PlateAppearances")),
                "pitch_count": to_int(row.get("PitchCnt")),
                "hits_allowed": to_int(row.get("HittingCnt")),
                "homeruns_allowed": to_int(row.get("HomeRunCnt")),
                "k": to_int(row.get("StrikeOutCnt")),
                "walks": to_int(row.get("BasesONBallsCnt")),
                "intentional_walks": to_int(row.get("IntentionalBasesONBallsCnt")),
                "hit_by_pitch": to_int(row.get("HitBYPitchCnt")),
                "wild_pitches": to_int(row.get("WildPitchCnt")),
                "balks": to_int(row.get("BalkCnt")),
                "runs": to_int(row.get("RunCnt")),
                "earned_runs": to_int(row.get("EarnedRunCnt")),
                "era": to_decimal(row.get("Era")),
                "whip": to_decimal(row.get("Whip")),
                "avg_allowed": to_decimal(row.get("Avg")),
                "raw_data": row,
            },
        )
        saved += 1
    return saved


def import_cpbl_fielding_stats(player: Player, acnt: str, kind_code: str, session: requests.Session) -> int:
    """
    功能：匯入單一 CPBL 球員的守備年度成績。
    目的：將 CPBL 守備 API 的分組資料攤平後寫入 FieldingStat，並保存完整 raw_data。
    """
    payload = fetch_player_stat_payload(acnt, "fielding", kind_code=kind_code, session=session)
    rows = flatten_fielding_payload(payload)
    saved = 0
    for row in rows:
        season = to_int(row.get("Year"))
        team_no = row.get("TeamNo", "")
        position = row.get("DefendStationName", "")
        if not season or not team_no or not position:
            continue

        FieldingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            position=position,
            defaults={
                "team_name": row.get("TeamAbbrName", ""),
                "games": to_int(row.get("TotalGames")),
                "total_year_games": to_int(row.get("TotalYearGames")),
                "chances": to_int(row.get("DefendCnt")),
                "putouts": to_int(row.get("PutoutCnt")),
                "assists": to_int(row.get("AssistCnt")),
                "errors": to_int(row.get("ErrorCnt")),
                "double_plays": to_int(row.get("JoinDoublePlayCnt")),
                "triple_plays": to_int(row.get("JoinTripplePlayCnt")),
                "passed_balls": to_int(row.get("PassedBallCnt")),
                "caught_stealing": to_int(row.get("CaughtStealingCnt")),
                "stolen_bases_allowed": to_int(row.get("StealCnt")),
                "caught_stealing_pct": to_decimal(row.get("CSPct")),
                "fielding_pct": to_decimal(row.get("Fpct")),
                "raw_data": row,
            },
        )
        saved += 1
    return saved


def import_cpbl_player_stats(player: Player, kind_code: str = "A", session: requests.Session | None = None) -> dict:
    """
    功能：匯入單一 CPBL 球員的打擊、投球與守備成績。
    目的：根據球員 reference_url 取得 Acnt，集中執行三種成績的匯入流程。
    """
    acnt = parse_cpbl_acnt(player.reference_url or "")
    if not acnt:
        return {"batting": 0, "pitching": 0, "fielding": 0}

    session = session or requests.Session()
    return {
        "batting": import_cpbl_batting_stats(player, acnt, kind_code, session),
        "pitching": import_cpbl_pitching_stats(player, acnt, kind_code, session),
        "fielding": import_cpbl_fielding_stats(player, acnt, kind_code, session),
    }


def import_cpbl_players(
    team_names: list[str] | None = None,
    sleep_seconds: float = 0.3,
    include_stats: bool = False,
    kind_code: str = "A",
) -> dict:
    """
    功能：匯入指定或全部 CPBL 球隊的球員資料。
    目的：將爬取結果寫入 Player、Team、Nationality 模型，並回傳建立與更新統計。
    """
    selected_teams = CPBL_TEAM_URLS
    if team_names:
        selected_teams = {
            name: url for name, url in CPBL_TEAM_URLS.items() if name in set(team_names)
        }

    nationality = get_or_create_cpbl_nationality()
    summary = {
        "created": 0,
        "updated": 0,
        "teams": 0,
        "players": 0,
        "batting_stats": 0,
        "pitching_stats": 0,
        "fielding_stats": 0,
    }
    session = requests.Session()

    for team_name, url in selected_teams.items():
        safe_print(f"Fetching CPBL team: {team_name}")
        team = get_or_create_team(team_name)
        players = fetch_team_players(team_name, url, session=session)
        summary["teams"] += 1
        summary["players"] += len(players)

        for data in players:
            player, created = Player.objects.update_or_create(
                reference_url=data["reference_url"],
                defaults={
                    "first_name": data["full_name"],
                    "last_name": "",
                    "team": team,
                    "position": data["position"],
                    "nationality": nationality,
                    "league": "CPBL",
                },
            )

            if created:
                summary["created"] += 1
                safe_print(f"Created CPBL player: {player.first_name}")
            else:
                summary["updated"] += 1
                safe_print(f"Updated CPBL player: {player.first_name}")

            if include_stats:
                stat_summary = import_cpbl_player_stats(
                    player,
                    kind_code=kind_code,
                    session=session,
                )
                summary["batting_stats"] += stat_summary["batting"]
                summary["pitching_stats"] += stat_summary["pitching"]
                summary["fielding_stats"] += stat_summary["fielding"]
                safe_print(
                    "Stats imported: "
                    f"{player.first_name} "
                    f"B{stat_summary['batting']} "
                    f"P{stat_summary['pitching']} "
                    f"F{stat_summary['fielding']}"
                )

        time.sleep(sleep_seconds)

    return summary
