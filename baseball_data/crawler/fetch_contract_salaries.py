"""
合約薪資表格爬蟲。

用途：
- 從球員頁或合約薪資頁中的 HTML table 解析合約資料。
- 依 ContractSalary 模型寫入簽約年、合約起訖年、年薪、合約總值、年限、年均值與來源網址。
- 支援常見欄位名稱如 Salary、Total Value、Years、AAV、Guaranteed。
- 支援 Spotrac free-agents 表頭中的 player (136)、value $1,296,090,377、aav $7,043,969 這類彙總標籤。

常用操作：
- 爬取 Spotrac MLB contracts 2010 到 2026 年並輸出 CSV：
  python manage.py sync_contract_salaries --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv
  實際爬取：https://www.spotrac.com/mlb/contracts/_/year/2010 到 https://www.spotrac.com/mlb/contracts/_/year/2026
- 爬取 Spotrac MLB contracts 並直接匯入資料庫：
  python manage.py sync_contract_salaries --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv --import-to-db
- 已有 data/mlb_contracts.csv 時只匯入資料庫：
  python manage.py sync_contract_salaries --csv-file data/mlb_contracts.csv --league MLB --start-year 2010 --end-year 2026
- 爬取 Spotrac MLB free-agents 2010 到 2026 年並輸出 CSV：
  python manage.py sync_contract_salaries --source spotrac-free-agents --start-year 2010 --end-year 2026 --output data/mlb_free_agent_contracts.csv

注意：
- 這支爬蟲是通用 table parser；若來源網站使用特殊版面或 JS 動態載入，需再為該網站補專用 parser。
- 若來源只有 Total Value 與 Years，程式會自動推算 annual_average_value。
"""

import csv
import re
import time
import unicodedata
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlparse

import requests
from requests import RequestException
from bs4 import BeautifulSoup, Comment

from baseball_data.models import ContractSalary, Player, Team


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
CONTRACT_NAME_MARKERS = {"qo"}
FIRST_NAME_ALIASES = {
    "bill": ("william",),
    "billy": ("william",),
    "bob": ("robert",),
    "bobby": ("robert",),
    "chris": ("christopher",),
    "dan": ("daniel",),
    "danny": ("daniel",),
    "jim": ("james",),
    "jimmy": ("james",),
    "joe": ("joseph",),
    "joey": ("joseph",),
    "jon": ("jonathan",),
    "mike": ("michael",),
    "nori": ("norichika",),
    "rob": ("robert",),
    "tony": ("anthony",),
    "vincente": ("vicente",),
    "will": ("william",),
}
FULL_NAME_ALIASES = {
    "mike morse": ("michael morse",),
    "nori aoki": ("norichika aoki",),
    "vincente padilla": ("vicente padilla",),
}


def is_fetchable_url(url: str) -> bool:
    """
    功能：判斷 URL 是否可由 requests 抓取。
    目的：避免把 mlbstatsapi:// 等內部識別碼丟給 HTTP 爬蟲。
    """
    parsed = urlparse(url or "")
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def build_soup(html: str) -> BeautifulSoup:
    """
    功能：建立可解析註解表格的 BeautifulSoup。
    目的：支援來源網站將薪資表放在 HTML comment 中的情境。
    """
    soup = BeautifulSoup(html, "lxml")
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        if "<table" not in str(comment):
            continue
        commented = BeautifulSoup(str(comment), "lxml")
        for table in commented.find_all("table"):
            soup.append(table)
    return soup


def clean_text(value) -> str:
    """
    功能：清理 HTML 文字。
    目的：統一處理空值、星號註記與多餘空白。
    """
    if value is None:
        return ""
    return " ".join(str(value).replace("*", "").replace("#", "").split())


def normalize_header_key(value: str) -> str:
    """
    功能：標準化來源表格欄位名稱。
    目的：讓 Spotrac free-agents 的 player (136)、value $1,296,090,377 這類表頭可被 parser 對到 player/value。
    """
    text = clean_text(value).lower()
    text = re.sub(r"\s*\(\d+\)\s*$", "", text)
    text = re.sub(r"\s+\$[-+]?\d[\d,]*(?:\.\d+)?\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def clean_contract_player_name(value: str) -> str:
    """
    功能：清理合約表中的球員姓名。
    目的：移除 Spotrac free-agents 在姓名後方附加的 QO 等非姓名標記。
    """
    text = clean_text(value)
    parts = text.split()
    while parts and parts[-1].lower().strip(".") in CONTRACT_NAME_MARKERS:
        parts.pop()
    return " ".join(parts)


def normalize_person_name(value: str) -> str:
    """
    功能：標準化球員姓名。
    目的：讓 Andres Munoz 可對到 Andrés Muñoz，也讓 Lance McCullers 可對到 Lance McCullers Jr.。
    """
    text = clean_text(value)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    parts = [part for part in text.split() if part]
    while parts and parts[-1] in NAME_SUFFIXES | CONTRACT_NAME_MARKERS:
        parts.pop()
    return " ".join(parts)


def normalized_contract_name_candidates(value: str) -> list[str]:
    """
    功能：產生合約資料姓名可能對應到的官方姓名。
    目的：處理 Spotrac 常見短名、暱稱或拼字差異，降低 player not found。
    """
    normalized = normalize_person_name(value)
    if not normalized:
        return []

    candidates = [normalized]
    candidates.extend(FULL_NAME_ALIASES.get(normalized, ()))

    parts = normalized.split()
    if len(parts) >= 2:
        for first_name in FIRST_NAME_ALIASES.get(parts[0], ()):
            candidates.append(" ".join([first_name, *parts[1:]]))

    deduped = []
    seen = set()
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.add(candidate)
            deduped.append(candidate)
    return deduped


def parse_money(value) -> Decimal | None:
    """
    功能：將薪資字串轉為 Decimal。
    目的：支援 $12,000,000、NT$7000000、USD 1.2M 等常見格式。
    """
    text = clean_text(value).upper()
    if not text or text in {"-", "N/A"}:
        return None

    multiplier = Decimal("1")
    if re.search(r"\d(?:\.\d+)?\s*M\b|MILLION", text):
        multiplier = Decimal("1000000")
    elif re.search(r"\d(?:\.\d+)?\s*K\b|THOUSAND", text):
        multiplier = Decimal("1000")

    match = re.search(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?", text)
    if not match:
        return None

    try:
        return (Decimal(match.group(0).replace(",", "")) * multiplier).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def parse_year_count(value) -> int | None:
    """
    功能：從合約年限文字解析年份數。
    目的：支援 10 years、10 yrs、10 等常見格式。
    """
    text = clean_text(value)
    if not text:
        return None
    match = re.search(r"\d+", text)
    if not match:
        return None
    years = int(match.group(0))
    return years if years > 0 else None


def detect_currency(value: str, default: str = "USD") -> str:
    """
    功能：從薪資文字推測幣別。
    目的：依 ContractSalary.currency 保存 USD/TWD 等代碼。
    """
    text = clean_text(value).upper()
    if "NT$" in text or "TWD" in text:
        return "TWD"
    if "USD" in text or "$" in text:
        return "USD"
    return default


def _cell_text(row, data_stat: str) -> str:
    cell = row.select_one(f'[data-stat="{data_stat}"]')
    return clean_text(cell.get_text(" ", strip=True)) if cell else ""


def _table_looks_like_salary(table) -> bool:
    table_id = clean_text(table.get("id", "")).lower()
    caption = clean_text(table.caption.get_text(" ", strip=True) if table.caption else "").lower()
    header_text = clean_text(table.get_text(" ", strip=True)).lower()
    searchable = " ".join([table_id, caption, header_text])
    keywords = ("salary", "salar", "contract", "aav", "guaranteed", "total value")
    return any(keyword in searchable for keyword in keywords)


def _header_map(table) -> dict[int, str]:
    headers = table.select("thead tr:last-child th")
    if not headers:
        headers = table.select("tr:first-child th")

    mapping = {}
    for index, header in enumerate(headers):
        key = header.get("data-stat") or header.get_text(" ", strip=True)
        mapping[index] = normalize_header_key(key)
    return mapping


def _table_caption(table) -> str:
    return clean_text(table.caption.get_text(" ", strip=True) if table.caption else "")


def _row_as_dict(row, headers: dict[int, str]) -> dict:
    cells = row.find_all(["th", "td"], recursive=False)
    data = {}
    for index, cell in enumerate(cells):
        key = cell.get("data-stat") or headers.get(index) or f"col_{index}"
        data[normalize_header_key(key)] = clean_text(cell.get_text(" ", strip=True))
    return data


def _row_as_dict_with_links(row, headers: dict[int, str]) -> dict:
    cells = row.find_all(["th", "td"], recursive=False)
    data = {}
    for index, cell in enumerate(cells):
        key = cell.get("data-stat") or headers.get(index) or f"col_{index}"
        normalized_key = normalize_header_key(key)
        data[normalized_key] = clean_text(cell.get_text(" ", strip=True))
        link = cell.find("a", href=True)
        if link:
            data[f"{normalized_key}_url"] = link["href"]
    return data


def inspect_contract_listing_html(
    html: str,
    source_url: str = "",
    sample_rows: int = 2,
    max_tables: int = 5,
) -> dict:
    """
    功能：檢查公開合約列表頁的 table 結構。
    目的：判斷候選來源是否真的有合約欄位可爬，或只是 parser 尚未支援該版面。
    """
    soup = build_soup(html)
    tables = []
    for index, table in enumerate(soup.find_all("table"), start=1):
        if len(tables) >= max_tables:
            break

        headers = _header_map(table)
        body_rows = table.select("tbody tr") or table.select("tr")
        samples = []
        for row in body_rows:
            sample = {
                key: value
                for key, value in _row_as_dict_with_links(row, headers).items()
                if value and not key.endswith("_url")
            }
            if not sample:
                continue
            samples.append(sample)
            if len(samples) >= sample_rows:
                break

        tables.append(
            {
                "index": index,
                "id": clean_text(table.get("id", "")),
                "class": clean_text(" ".join(table.get("class", []))),
                "caption": _table_caption(table),
                "looks_like_salary": _table_looks_like_salary(table),
                "headers": [header for _, header in sorted(headers.items()) if header],
                "row_count": len(body_rows),
                "samples": samples,
            }
        )

    return {
        "source_url": source_url,
        "table_count": len(soup.find_all("table")),
        "tables": tables,
    }


def inspect_contract_listing_url(
    url: str,
    session: requests.Session | None = None,
    timeout_seconds: float = 10.0,
    sample_rows: int = 2,
    max_tables: int = 5,
) -> dict:
    """
    功能：下載公開合約列表頁並檢查 table 結構。
    目的：用於確認 Spotrac free-agents 等候選來源是否有可解析的合約資料。
    """
    session = session or requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=timeout_seconds)
    resp.raise_for_status()
    return inspect_contract_listing_html(
        resp.text,
        source_url=resp.url,
        sample_rows=sample_rows,
        max_tables=max_tables,
    )


def _pick_value(data: dict, candidates: tuple[str, ...]) -> str:
    for key in candidates:
        lowered = key.lower()
        if lowered in data and data[lowered]:
            return data[lowered]
    return ""


def _decimal_to_csv(value: Decimal | None) -> str:
    return f"{value:.2f}" if value is not None else ""


def _absolute_url(url: str, base_url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc:
        return url
    base = urlparse(base_url)
    if url.startswith("/"):
        return f"{base.scheme}://{base.netloc}{url}"
    base_path = base.path.rsplit("/", 1)[0]
    return f"{base.scheme}://{base.netloc}{base_path}/{url}"


def _extract_mlb_id_from_text(value: str) -> str:
    text = clean_text(value)
    match = re.search(r"(?:mlb|statsapi|mlbam|player)[^\d]*(\d{4,})", text, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def parse_contract_salary_rows(html: str, source_url: str = "", default_currency: str = "USD") -> list[dict]:
    """
    功能：從球員頁或薪資頁解析年度合約薪資列。
    目的：產生符合 ContractSalary 模型的 season/team/salary/currency/raw_data 結構。
    """
    soup = build_soup(html)
    rows = []

    for table in soup.find_all("table"):
        if not _table_looks_like_salary(table):
            continue

        headers = _header_map(table)
        body_rows = table.select("tbody tr") or table.select("tr")
        for row in body_rows:
            if "thead" in row.get("class", []):
                continue

            data = _row_as_dict(row, headers)
            year = _pick_value(data, ("year_id", "year", "season"))
            if not year or not year[:4].isdigit():
                continue

            total_value_text = _pick_value(
                data,
                (
                    "total_value",
                    "total value",
                    "value",
                    "contract value",
                    "guaranteed",
                    "total",
                ),
            )
            salary_text = _pick_value(
                data,
                (
                    "salary",
                    "payroll salary",
                    "cash",
                    "annual salary",
                    "base salary",
                ),
            )
            annual_average_text = _pick_value(
                data,
                (
                    "annual_average_value",
                    "average annual value",
                    "aav",
                    "avg annual",
                ),
            )
            years_text = _pick_value(
                data,
                (
                    "contract_years",
                    "years",
                    "year(s)",
                    "yrs",
                    "length",
                    "term",
                ),
            )
            signing_year_text = _pick_value(data, ("signing_year", "signed", "signed year", "date signed"))
            start_year_text = _pick_value(data, ("start_year", "start", "contract_start_year", "from"))
            end_year_text = _pick_value(data, ("end_year", "end", "contract_end_year", "through", "to"))

            contract_years = parse_year_count(years_text) or 1
            salary = parse_money(salary_text)
            total_value = parse_money(total_value_text)
            annual_average_value = parse_money(annual_average_text)

            if annual_average_value is None and total_value and contract_years:
                annual_average_value = (total_value / Decimal(contract_years)).quantize(Decimal("0.01"))
            if salary is None:
                salary = annual_average_value
            if salary is None and not salary_text:
                money_text = next((value for value in data.values() if "$" in value or "USD" in value.upper()), "")
                salary = parse_money(money_text)
                salary_text = money_text
            if total_value is None and salary is not None:
                total_value = (salary * contract_years).quantize(Decimal("0.01"))
            if annual_average_value is None:
                annual_average_value = salary
            if salary is None:
                continue

            signing_year = int(signing_year_text[:4]) if signing_year_text[:4].isdigit() else int(year[:4])
            contract_start_year = int(start_year_text[:4]) if start_year_text[:4].isdigit() else int(year[:4])
            contract_end_year = int(end_year_text[:4]) if end_year_text[:4].isdigit() else (
                contract_start_year + contract_years - 1 if contract_years else None
            )

            team_name = _pick_value(data, ("team_id", "team", "tm"))
            rows.append(
                {
                    "season": int(year[:4]),
                    "signing_year": signing_year,
                    "contract_start_year": contract_start_year,
                    "contract_end_year": contract_end_year,
                    "team_name": team_name,
                    "salary": salary,
                    "total_value": total_value,
                    "contract_years": contract_years,
                    "annual_average_value": annual_average_value,
                    "currency": detect_currency(salary_text or total_value_text or annual_average_text, default_currency),
                    "contract_type": _pick_value(data, ("contract_type", "type")) or "annual",
                    "source_url": source_url,
                    "raw_data": {
                        "source": "salary-table",
                        "table_id": table.get("id", ""),
                        "row": data,
                    },
                }
            )

    return rows


def parse_contract_listing_rows(
    html: str,
    source_url: str = "",
    default_currency: str = "USD",
    default_season: int | None = None,
    default_signing_year: int | None = None,
) -> list[dict]:
    """
    功能：從公開合約列表頁解析多位球員的合約資料。
    目的：讓爬蟲可產生 sync_contract_salaries --csv-file 可直接匯入的 CSV rows。
    """
    soup = build_soup(html)
    rows = []

    for table in soup.find_all("table"):
        if not _table_looks_like_salary(table):
            continue

        headers = _header_map(table)
        body_rows = table.select("tbody tr") or table.select("tr")
        for row in body_rows:
            if "thead" in row.get("class", []):
                continue

            data = _row_as_dict_with_links(row, headers)
            player_name = clean_contract_player_name(
                _pick_value(data, ("player", "player name", "player_name", "name", "full_name"))
            )
            if not player_name:
                continue

            player_url = _pick_value(data, ("player_url", "player name_url", "player_name_url", "name_url"))
            mlb_id = _pick_value(data, ("mlb_id", "statsapi_id", "mlbam_id"))
            if not mlb_id:
                mlb_id = _extract_mlb_id_from_text(player_url) or _extract_mlb_id_from_text(_pick_value(data, ("id",)))

            season = (
                _parse_year(_pick_value(data, ("season", "year", "contract_start_year", "start_year", "start")))
                or default_season
            )
            signing_year = (
                _parse_year(_pick_value(data, ("signing_year", "signed_year", "signed", "date signed")))
                or default_signing_year
                or season
            )

            contract_start_year = _parse_year(
                _pick_value(data, ("contract_start_year", "start_year", "start", "from"))
            ) or season
            contract_end_year = _parse_year(
                _pick_value(data, ("contract_end_year", "end_year", "through", "end", "free agent"))
            )
            years_text = _pick_value(
                data,
                (
                    "contract_years",
                    "years",
                    "yrs",
                    "length",
                    "term",
                    "contract",
                    "contract terms",
                ),
            )
            contract_years = parse_year_count(years_text) or (
                contract_end_year - contract_start_year + 1
                if contract_start_year and contract_end_year and contract_end_year >= contract_start_year
                else None
            )

            total_value = parse_money(
                _pick_value(
                    data,
                    (
                        "total_value",
                        "total value",
                        "contract_value",
                        "contract value",
                        "guaranteed",
                        "value",
                        "dollars",
                        "total",
                        "contract",
                        "contract terms",
                    ),
                )
            )
            annual_average_value = parse_money(
                _pick_value(
                    data,
                    (
                        "annual_average_value",
                        "average annual value",
                        "aav",
                        "avg salary",
                        "average salary",
                        "avg annual",
                    ),
                )
            )
            salary = parse_money(_pick_value(data, ("salary", "annual salary", "base salary", "cash")))
            if annual_average_value is None and total_value and contract_years:
                annual_average_value = (total_value / Decimal(contract_years)).quantize(Decimal("0.01"))
            if salary is None:
                salary = annual_average_value
            if total_value is None and salary is not None and contract_years:
                total_value = (salary * contract_years).quantize(Decimal("0.01"))
            if not season or salary is None:
                continue

            team = _pick_value(data, ("team", "team_id", "tm", "club", "to", "new team"))
            source = _absolute_url(player_url, source_url) or source_url
            rows.append(
                {
                    "mlb_id": mlb_id,
                    "player_name": player_name,
                    "season": str(season),
                    "signing_year": str(signing_year or season),
                    "team": team,
                    "total_value": _decimal_to_csv(total_value),
                    "contract_years": str(contract_years or 1),
                    "aav": _decimal_to_csv(annual_average_value or salary),
                    "salary": _decimal_to_csv(salary),
                    "currency": detect_currency(
                        _pick_value(data, ("salary", "total value", "contract value", "aav", "dollars")),
                        default_currency,
                    ),
                    "source_url": source,
                }
            )

    return rows


def fetch_contract_listing_rows(
    url: str,
    default_currency: str = "USD",
    default_season: int | None = None,
    default_signing_year: int | None = None,
    session: requests.Session | None = None,
    timeout_seconds: float = 10.0,
    max_pages: int = 1,
) -> list[dict]:
    """
    功能：下載公開合約列表頁並解析為 CSV row。
    目的：支援真正的網頁爬蟲流程，而不是人工整理 CSV。
    """
    session = session or requests.Session()
    rows = []
    seen_urls = set()
    next_url = url
    page_count = 0
    max_pages = max(int(max_pages or 1), 1)

    while next_url and next_url not in seen_urls and page_count < max_pages:
        seen_urls.add(next_url)
        page_count += 1
        resp = session.get(next_url, headers=HEADERS, timeout=timeout_seconds)
        resp.raise_for_status()
        rows.extend(
            parse_contract_listing_rows(
                resp.text,
                source_url=resp.url,
                default_currency=default_currency,
                default_season=default_season,
                default_signing_year=default_signing_year,
            )
        )
        next_url = extract_next_page_url(resp.text, resp.url)

    return rows


def extract_next_page_url(html: str, current_url: str) -> str:
    """
    功能：從列表頁找下一頁 URL。
    目的：支援合約表分頁，避免只抓到第一頁。
    """
    soup = build_soup(html)
    selectors = [
        'a[rel="next"]',
        "li.next a",
        "a.next",
        "a.pagination-next",
        'a[aria-label*="Next"]',
        'a[aria-label*="next"]',
    ]
    for selector in selectors:
        link = soup.select_one(selector)
        if link and link.get("href"):
            return urljoin(current_url, link["href"])

    for link in soup.find_all("a", href=True):
        label = clean_text(link.get_text(" ", strip=True)).lower()
        if label in {"next", "next page", ">", "›", "»"}:
            return urljoin(current_url, link["href"])
    return ""


def write_contract_rows_to_csv(rows: list[dict], output_path: str) -> int:
    """
    功能：將爬到的合約 rows 寫成標準 CSV。
    目的：輸出的檔案可直接交給 sync_contract_salaries --csv-file 匯入。
    """
    fieldnames = [
        "mlb_id",
        "player_name",
        "season",
        "signing_year",
        "team",
        "total_value",
        "contract_years",
        "aav",
        "salary",
        "currency",
        "source_url",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})
    return len(rows)


def crawl_contract_listing_to_csv(
    source_url: str,
    output_path: str,
    default_currency: str = "USD",
    default_season: int | None = None,
    default_signing_year: int | None = None,
    timeout_seconds: float = 10.0,
    max_pages: int = 1,
    session: requests.Session | None = None,
) -> dict:
    """
    功能：從公開合約列表頁爬資料並輸出標準 CSV。
    目的：讓合約資料取得仍是爬蟲流程，CSV 只是中介檔。
    """
    rows = fetch_contract_listing_rows(
        source_url,
        default_currency=default_currency,
        default_season=default_season,
        default_signing_year=default_signing_year,
        session=session,
        timeout_seconds=timeout_seconds,
        max_pages=max_pages,
    )
    written = write_contract_rows_to_csv(rows, output_path)
    return {"source_url": source_url, "output_path": output_path, "rows": written}


def fetch_contract_salary_rows(
    url: str,
    default_currency: str = "USD",
    session: requests.Session | None = None,
    timeout_seconds: float = 10.0,
) -> list[dict]:
    """
    功能：下載指定頁面並解析合約薪資列。
    目的：封裝 HTTP 請求與 HTML 解析，供匯入流程使用。
    """
    session = session or requests.Session()
    resp = session.get(url, headers=HEADERS, timeout=timeout_seconds)
    resp.raise_for_status()
    return parse_contract_salary_rows(resp.text, source_url=resp.url, default_currency=default_currency)


def _get_team(team_name: str) -> Team | None:
    if not team_name:
        return None
    return Team.objects.get_or_create(name=team_name)[0]


def _normalize_csv_row(row: dict) -> dict:
    """
    功能：標準化 CSV 欄位名稱。
    目的：允許 Player Name、player-name、player_name 等常見寫法混用。
    """
    normalized = {}
    for key, value in row.items():
        if key is None:
            continue
        normalized_key = clean_text(key).lower().replace(" ", "_").replace("-", "_")
        normalized[normalized_key] = clean_text(value)
    return normalized


def _pick_csv_value(row: dict, candidates: tuple[str, ...]) -> str:
    for key in candidates:
        normalized_key = key.lower().replace(" ", "_").replace("-", "_")
        if row.get(normalized_key):
            return row[normalized_key]
    return ""


def _parse_year(value: str) -> int | None:
    text = clean_text(value)
    return int(text[:4]) if text[:4].isdigit() else None


def _player_full_name(player: Player) -> str:
    return f"{player.first_name} {player.last_name}"


def _find_player_by_normalized_name(player_name: str, league: str = "MLB") -> Player | None:
    normalized_targets = set(normalized_contract_name_candidates(player_name))
    if not normalized_targets:
        return None

    queryset = Player.objects.all()
    if league:
        queryset = queryset.filter(league=league)

    matches = [
        player
        for player in queryset
        if normalize_person_name(_player_full_name(player)) in normalized_targets
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _find_player_for_contract_row(row: dict, league: str = "MLB") -> Player | None:
    player_id = _pick_csv_value(row, ("player_id", "id"))
    if player_id.isdigit():
        player = Player.objects.filter(id=int(player_id)).first()
        if player:
            return player

    mlb_id = _pick_csv_value(row, ("mlb_id", "statsapi_id", "mlbam_id"))
    if mlb_id:
        player = Player.objects.filter(reference_url=f"mlbstatsapi://player/{mlb_id}").first()
        if player:
            return player

    first_name = _pick_csv_value(row, ("first_name", "firstname"))
    last_name = _pick_csv_value(row, ("last_name", "lastname"))
    if first_name and last_name:
        queryset = Player.objects.filter(first_name__iexact=first_name, last_name__iexact=last_name)
        if league:
            queryset = queryset.filter(league=league)
        player = queryset.first()
        if player:
            return player
        player = _find_player_by_normalized_name(f"{first_name} {last_name}", league=league)
        if player:
            return player

    player_name = _pick_csv_value(row, ("player_name", "name", "full_name", "player"))
    if player_name:
        name_parts = player_name.split()
        if len(name_parts) >= 2:
            queryset = Player.objects.filter(
                first_name__iexact=name_parts[0],
                last_name__iexact=" ".join(name_parts[1:]),
            )
            if league:
                queryset = queryset.filter(league=league)
            player = queryset.first()
            if player:
                return player
        player = _find_player_by_normalized_name(player_name, league=league)
        if player:
            return player
    return None


def _contract_data_from_csv_row(row: dict, source_label: str) -> dict | None:
    season = _parse_year(_pick_csv_value(row, ("season", "year", "contract_start_year", "start_year")))
    signing_year = _parse_year(_pick_csv_value(row, ("signing_year", "signed_year", "signed")))
    contract_start_year = _parse_year(_pick_csv_value(row, ("contract_start_year", "start_year", "start")))
    contract_end_year = _parse_year(_pick_csv_value(row, ("contract_end_year", "end_year", "through", "end")))
    contract_years = parse_year_count(_pick_csv_value(row, ("contract_years", "years", "term", "length"))) or 1

    if season is None:
        season = contract_start_year or signing_year
    if season is None:
        return None

    salary = parse_money(_pick_csv_value(row, ("salary", "annual_salary", "base_salary", "cash")))
    total_value = parse_money(_pick_csv_value(row, ("total_value", "contract_value", "guaranteed", "value", "total")))
    annual_average_value = parse_money(
        _pick_csv_value(row, ("annual_average_value", "aav", "average_annual_value", "avg_annual"))
    )

    if annual_average_value is None and total_value and contract_years:
        annual_average_value = (total_value / Decimal(contract_years)).quantize(Decimal("0.01"))
    if salary is None:
        salary = annual_average_value
    if total_value is None and salary is not None and contract_years:
        total_value = (salary * contract_years).quantize(Decimal("0.01"))
    if annual_average_value is None:
        annual_average_value = salary
    if salary is None:
        return None

    signing_year = signing_year or season
    contract_start_year = contract_start_year or season
    contract_end_year = contract_end_year or (contract_start_year + contract_years - 1 if contract_years else None)
    source_url = _pick_csv_value(row, ("source_url", "url", "source")) or source_label

    return {
        "season": season,
        "signing_year": signing_year,
        "contract_start_year": contract_start_year,
        "contract_end_year": contract_end_year,
        "team_name": _pick_csv_value(row, ("team_name", "team", "team_id", "tm")),
        "salary": salary,
        "total_value": total_value,
        "contract_years": contract_years,
        "annual_average_value": annual_average_value,
        "currency": _pick_csv_value(row, ("currency",)) or "USD",
        "contract_type": _pick_csv_value(row, ("contract_type", "type")) or "csv",
        "source_url": source_url,
        "raw_data": {
            "source": "contract-csv",
            "source_file": source_label,
            "row": row,
        },
    }


def import_contract_salaries_from_csv(
    csv_path: str,
    league: str = "MLB",
    start_year: int | None = 2010,
    end_year: int | None = 2026,
) -> dict:
    """
    功能：從 CSV 匯入合約薪資資料。
    目的：讓 StatsAPI 球員可用 mlb_id 或姓名對應合約薪資，避開網站 403/JS 載入問題。
    """
    summary = {"rows": 0, "saved": 0, "skipped": 0, "errors": []}
    with open(csv_path, newline="", encoding="utf-8-sig") as csv_file:
        reader = csv.DictReader(csv_file)
        for row_number, raw_row in enumerate(reader, start=2):
            summary["rows"] += 1
            row = _normalize_csv_row(raw_row)
            player = _find_player_for_contract_row(row, league=league)
            if not player:
                summary["skipped"] += 1
                name = _pick_csv_value(row, ("player_name", "name", "full_name", "player", "mlb_id", "player_id"))
                summary["errors"].append(f"CSV row {row_number}: player not found ({name or 'missing player key'})")
                continue

            data = _contract_data_from_csv_row(row, source_label=csv_path)
            if data is None:
                summary["skipped"] += 1
                summary["errors"].append(f"CSV row {row_number}: missing season or salary fields")
                continue

            if start_year and data["season"] < start_year:
                summary["skipped"] += 1
                continue
            if end_year and data["season"] > end_year:
                summary["skipped"] += 1
                continue

            team = _get_team(data.pop("team_name", ""))
            ContractSalary.objects.update_or_create(
                player=player,
                season=data["season"],
                team=team,
                defaults=data,
            )
            summary["saved"] += 1
    return summary


def import_contract_salaries_for_player(
    player: Player,
    source_url: str | None = None,
    default_currency: str = "USD",
    session: requests.Session | None = None,
    start_year: int | None = 2010,
    end_year: int | None = 2026,
    timeout_seconds: float = 10.0,
) -> dict:
    """
    功能：匯入單一球員的年度合約薪資。
    目的：依 ContractSalary 模型寫入 season、team、salary、currency 等欄位。
    """
    url = source_url or player.reference_url
    if not url:
        return {
            "saved": 0,
            "skipped": 1,
            "requested": 0,
            "errors": [f"{player}: missing contract source URL"],
        }
    if not is_fetchable_url(url):
        return {
            "saved": 0,
            "skipped": 1,
            "requested": 0,
            "errors": [f"{player}: unsupported contract source URL scheme: {url}"],
        }

    try:
        rows = fetch_contract_salary_rows(
            url,
            default_currency=default_currency,
            session=session,
            timeout_seconds=timeout_seconds,
        )
    except RequestException as exc:
        return {
            "saved": 0,
            "skipped": 1,
            "requested": 1,
            "errors": [f"{player}: contract source request failed: {exc}"],
        }
    if not rows:
        return {
            "saved": 0,
            "skipped": 1,
            "requested": 1,
            "errors": [f"{player}: no contract salary rows found at {url}"],
        }

    saved = 0
    for data in rows:
        if start_year and data["season"] < start_year:
            continue
        if end_year and data["season"] > end_year:
            continue
        team = _get_team(data.pop("team_name", ""))
        ContractSalary.objects.update_or_create(
            player=player,
            season=data["season"],
            team=team,
            defaults=data,
        )
        saved += 1
    skipped = 0 if saved else 1
    errors = [] if saved else [f"{player}: no contract salary rows matched the selected year range"]
    return {"saved": saved, "skipped": skipped, "requested": 1, "errors": errors}


def import_contract_salaries(
    league: str = "MLB",
    limit: int | None = None,
    sleep_seconds: float = 1.0,
    default_currency: str = "USD",
    start_year: int | None = 2010,
    end_year: int | None = 2026,
    timeout_seconds: float = 10.0,
    progress_callback: Callable[[int, int, Player, str, dict | None], None] | None = None,
) -> dict:
    """
    功能：批次匯入既有球員 reference_url 上的合約薪資。
    目的：讓已在 Player 資料表中的 MLB/CPBL 球員可以批次補薪資。
    """
    queryset = Player.objects.exclude(reference_url="").filter(reference_url__isnull=False)
    if league:
        queryset = queryset.filter(league=league)
    if limit:
        queryset = queryset[:limit]

    total = queryset.count()
    summary = {"players": 0, "total": total, "saved": 0, "skipped": 0, "requests": 0, "errors": []}
    session = requests.Session()
    for index, player in enumerate(queryset, start=1):
        if progress_callback:
            progress_callback(index, total, player, "start", None)
        result = import_contract_salaries_for_player(
            player,
            default_currency=default_currency,
            session=session,
            start_year=start_year,
            end_year=end_year,
            timeout_seconds=timeout_seconds,
        )
        summary["players"] += 1
        summary["saved"] += result["saved"]
        summary["skipped"] += result["skipped"]
        summary["requests"] += result.get("requested", 0)
        summary["errors"].extend(result.get("errors", []))
        if progress_callback:
            progress_callback(index, total, player, "finish", result)
        if result.get("requested") and sleep_seconds > 0:
            time.sleep(sleep_seconds)
    return summary
