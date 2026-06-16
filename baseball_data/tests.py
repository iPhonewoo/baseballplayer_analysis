from decimal import Decimal
from datetime import date
from io import StringIO
from tempfile import NamedTemporaryFile
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase

from baseball_data.crawler.fetch_cpbl_players import (
    flatten_fielding_payload,
    import_cpbl_players,
    normalize_position,
    parse_cpbl_acnt,
    parse_cpbl_players,
    to_decimal as cpbl_to_decimal,
    to_int as cpbl_to_int,
)
from baseball_data.crawler.fetch_contract_salaries import (
    clean_contract_player_name,
    crawl_contract_listing_to_csv,
    extract_next_page_url,
    import_contract_salaries,
    import_contract_salaries_from_csv,
    import_contract_salaries_for_player,
    inspect_contract_listing_html,
    normalize_header_key,
    normalized_contract_name_candidates,
    normalize_person_name,
    parse_contract_listing_rows,
    parse_contract_salary_rows,
    parse_money,
)
from baseball_data.crawler.fetch_mlb_statsapi import import_statsapi_mlb_stats
from baseball_data.ml.advanced_stats import (
    calculate_era_plus,
    calculate_ops_plus,
    recalculate_advanced_stats,
)
from baseball_data.ml.training import build_training_dataset, train_salary_model
from baseball_data.models import (
    AdvancedBattingStat,
    AdvancedPitchingStat,
    BattingStat,
    ContractSalary,
    FieldingStat,
    Nationality,
    PitchingStat,
    Player,
    Team,
)


class FakeResponse:
    def __init__(
        self,
        text: str = "",
        status_code: int = 200,
        url: str = "https://example.test/page",
        json_data: dict | None = None,
    ):
        self.text = text
        self.status_code = status_code
        self.url = url
        self._json_data = json_data or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json_data


class ContractSalaryParserTests(SimpleTestCase):
    def test_normalize_person_name(self):
        self.assertEqual(normalize_person_name("Andrés Muñoz"), "andres munoz")
        self.assertEqual(normalize_person_name("Lance McCullers Jr."), "lance mccullers")
        self.assertEqual(normalize_person_name("Bryce Harper QO"), "bryce harper")

    def test_clean_spotrac_free_agent_headers_and_names(self):
        self.assertEqual(normalize_header_key("Player (136)"), "player")
        self.assertEqual(normalize_header_key("Value $1,296,090,377"), "value")
        self.assertEqual(normalize_header_key("AAV $7,043,969"), "aav")
        self.assertEqual(clean_contract_player_name("Josh Hamilton QO"), "Josh Hamilton")
        self.assertIn("michael morse", normalized_contract_name_candidates("Mike Morse"))
        self.assertIn("norichika aoki", normalized_contract_name_candidates("Nori Aoki"))
        self.assertIn("vicente padilla", normalized_contract_name_candidates("Vincente Padilla"))

    def test_parse_money(self):
        self.assertEqual(parse_money("$30,000,000"), Decimal("30000000.00"))
        self.assertEqual(parse_money("USD 1.5M"), Decimal("1500000.00"))
        self.assertEqual(parse_money("NT$700K"), Decimal("700000.00"))

    def test_parse_contract_salary_rows(self):
        html = """
        <html>
          <table id="br-salaries">
            <thead>
              <tr>
                <th data-stat="year_ID">Year</th>
                <th data-stat="team_ID">Team</th>
                <th data-stat="salary">Salary</th>
                <th data-stat="total_value">Total Value</th>
                <th data-stat="contract_years">Years</th>
                <th data-stat="signing_year">Signed</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th data-stat="year_ID">2024</th>
                <td data-stat="team_ID">LAD</td>
                <td data-stat="salary">$30,000,000</td>
                <td data-stat="total_value">$700,000,000</td>
                <td data-stat="contract_years">10 years</td>
                <td data-stat="signing_year">2023</td>
              </tr>
            </tbody>
          </table>
        </html>
        """

        rows = parse_contract_salary_rows(html, source_url="https://example.test/player")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["season"], 2024)
        self.assertEqual(rows[0]["team_name"], "LAD")
        self.assertEqual(rows[0]["salary"], Decimal("30000000.00"))
        self.assertEqual(rows[0]["total_value"], Decimal("700000000.00"))
        self.assertEqual(rows[0]["contract_years"], 10)
        self.assertEqual(rows[0]["annual_average_value"], Decimal("70000000.00"))
        self.assertEqual(rows[0]["signing_year"], 2023)
        self.assertEqual(rows[0]["currency"], "USD")
        self.assertEqual(rows[0]["source_url"], "https://example.test/player")

    def test_parse_contract_listing_rows_for_csv_export(self):
        html = """
        <html>
          <table id="contracts">
            <thead>
              <tr>
                <th>Player</th>
                <th>Team</th>
                <th>Total Value</th>
                <th>Years</th>
                <th>AAV</th>
                <th>Signed</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td><a href="/player/660271">Shohei Ohtani</a></td>
                <td>LAD</td>
                <td>$700,000,000</td>
                <td>10 years</td>
                <td>$70,000,000</td>
                <td>2023</td>
              </tr>
            </tbody>
          </table>
        </html>
        """

        rows = parse_contract_listing_rows(
            html,
            source_url="https://example.test/contracts",
            default_season=2024,
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mlb_id"], "660271")
        self.assertEqual(rows[0]["player_name"], "Shohei Ohtani")
        self.assertEqual(rows[0]["season"], "2024")
        self.assertEqual(rows[0]["signing_year"], "2023")
        self.assertEqual(rows[0]["team"], "LAD")
        self.assertEqual(rows[0]["total_value"], "700000000.00")
        self.assertEqual(rows[0]["contract_years"], "10")
        self.assertEqual(rows[0]["aav"], "70000000.00")

    def test_parse_spotrac_free_agent_listing_rows(self):
        html = """
        <html>
          <table>
            <thead>
              <tr>
                <th>From</th>
                <th>To</th>
                <th>Player (116)</th>
                <th>Pos</th>
                <th>Yrs</th>
                <th>Value $1,883,861,527</th>
                <th>AAV $10,294,325</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>WSH</td>
                <td>PHI</td>
                <td><a href="/mlb/player/bryce-harper-6882/">Bryce Harper QO</a></td>
                <td>RF/RF</td>
                <td>13</td>
                <td>$330,000,000</td>
                <td>$25,384,615</td>
              </tr>
            </tbody>
          </table>
        </html>
        """

        rows = parse_contract_listing_rows(
            html,
            source_url="https://www.spotrac.com/mlb/free-agents/_/year/2019",
            default_season=2019,
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["player_name"], "Bryce Harper")
        self.assertEqual(rows[0]["season"], "2019")
        self.assertEqual(rows[0]["signing_year"], "2019")
        self.assertEqual(rows[0]["team"], "PHI")
        self.assertEqual(rows[0]["total_value"], "330000000.00")
        self.assertEqual(rows[0]["contract_years"], "13")
        self.assertEqual(rows[0]["aav"], "25384615.00")

    def test_inspect_contract_listing_html_reports_headers_and_samples(self):
        html = """
        <html>
          <table id="free-agents">
            <thead>
              <tr>
                <th>Player</th>
                <th>Status</th>
                <th>Years</th>
                <th>Total Value</th>
                <th>AAV</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Test Free Agent</td>
                <td>Signed</td>
                <td>3 years</td>
                <td>$60,000,000</td>
                <td>$20,000,000</td>
              </tr>
            </tbody>
          </table>
        </html>
        """

        inspection = inspect_contract_listing_html(
            html,
            source_url="https://example.test/free-agents",
        )

        self.assertEqual(inspection["table_count"], 1)
        self.assertTrue(inspection["tables"][0]["looks_like_salary"])
        self.assertIn("total value", inspection["tables"][0]["headers"])
        self.assertEqual(inspection["tables"][0]["samples"][0]["player"], "Test Free Agent")

    def test_crawl_contract_listing_to_csv_writes_import_file(self):
        html = """
        <table id="contracts">
          <thead>
            <tr>
              <th>Player</th>
              <th>Team</th>
              <th>Contract Value</th>
              <th>Term</th>
              <th>Avg Salary</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><a href="/player/660271">Shohei Ohtani</a></td>
              <td>LAD</td>
              <td>$700M</td>
              <td>10 yrs</td>
              <td>$70M</td>
            </tr>
          </tbody>
        </table>
        """
        session = Mock()
        session.get.return_value = FakeResponse(html, url="https://example.test/contracts")

        with NamedTemporaryFile("r+", suffix=".csv") as csv_file:
            summary = crawl_contract_listing_to_csv(
                "https://example.test/contracts",
                csv_file.name,
                default_season=2024,
                default_signing_year=2023,
                timeout_seconds=4,
                session=session,
            )
            csv_file.seek(0)
            content = csv_file.read()

        self.assertEqual(summary["rows"], 1)
        self.assertIn("mlb_id,player_name,season,signing_year", content)
        self.assertIn("660271,Shohei Ohtani,2024,2023,LAD,700000000.00,10,70000000.00", content)
        self.assertEqual(session.get.call_args.kwargs["timeout"], 4)

    def test_extract_next_page_url(self):
        html = """
        <nav>
          <a class="pagination-next" href="/contracts?page=2">Next</a>
        </nav>
        """

        next_url = extract_next_page_url(html, "https://example.test/contracts?page=1")

        self.assertEqual(next_url, "https://example.test/contracts?page=2")


class CPBLCrawlerTests(SimpleTestCase):
    def test_parse_cpbl_players(self):
        html = """
        <div class="TeamPlayersList">
          <div class="item">
            <div class="cont">
              <div class="name"><a href="/team/person?Acnt=0000001">王小明</a></div>
              <div class="pos">投手</div>
            </div>
          </div>
        </div>
        """

        players = parse_cpbl_players(html, "中信兄弟", "https://www.cpbl.com.tw/team?ClubNo=ACN")

        self.assertEqual(len(players), 1)
        self.assertEqual(players[0]["full_name"], "王小明")
        self.assertEqual(players[0]["position"], "P")
        self.assertEqual(players[0]["team_name"], "中信兄弟")
        self.assertEqual(players[0]["reference_url"], "https://www.cpbl.com.tw/team/person?Acnt=0000001")

    def test_cpbl_helpers(self):
        self.assertEqual(parse_cpbl_acnt("https://www.cpbl.com.tw/team/person?Acnt=123"), "123")
        self.assertEqual(cpbl_to_int("12.0"), 12)
        self.assertEqual(cpbl_to_decimal(".321"), Decimal("0.321"))
        self.assertEqual(flatten_fielding_payload({"2024": [{"Year": "2024"}]}), [{"Year": "2024"}])
        self.assertEqual(normalize_position("內野手"), "IF")
        self.assertEqual(normalize_position("外野手"), "OF")
        self.assertEqual(normalize_position("未知位置"), "OF")


class ImporterExecutionTests(TestCase):
    @patch("baseball_data.crawler.fetch_cpbl_players.fetch_team_players")
    def test_import_cpbl_players_writes_player_rows(self, mock_fetch_team_players):
        mock_fetch_team_players.return_value = [
            {
                "full_name": "王小明",
                "position": "P",
                "raw_position": "投手",
                "team_name": "中信兄弟",
                "reference_url": "https://www.cpbl.com.tw/team/person?Acnt=0000001",
            }
        ]

        summary = import_cpbl_players(team_names=["中信兄弟"], sleep_seconds=0, include_stats=False)

        self.assertEqual(summary["players"], 1)
        self.assertEqual(summary["created"], 1)
        player = Player.objects.get(first_name="王小明", league="CPBL")
        self.assertEqual(player.career_status, Player.CareerStatus.UNKNOWN)

    @patch("baseball_data.crawler.fetch_mlb_statsapi.time.sleep")
    @patch("baseball_data.crawler.fetch_mlb_statsapi.requests.Session")
    def test_import_statsapi_mlb_stats_writes_batting_and_pitching(self, mock_session_class, mock_sleep):
        session = Mock()
        session.get.side_effect = [
            FakeResponse(
                json_data={
                    "stats": [
                        {
                            "splits": [
                                {
                                    "season": "2024",
                                    "player": {"id": 3001, "fullName": "Api Hitter"},
                                    "team": {
                                        "id": 119,
                                        "name": "Los Angeles Dodgers",
                                        "league": {"id": 104, "name": "National League"},
                                    },
                                    "stat": {
                                        "gamesPlayed": 100,
                                        "plateAppearances": 450,
                                        "atBats": 400,
                                        "runs": 80,
                                        "hits": 120,
                                        "doubles": 20,
                                        "triples": 2,
                                        "homeRuns": 25,
                                        "totalBases": 219,
                                        "rbi": 90,
                                        "baseOnBalls": 50,
                                        "strikeOuts": 100,
                                        "avg": ".300",
                                        "obp": ".380",
                                        "slg": ".550",
                                        "ops": ".930",
                                    },
                                }
                            ]
                        }
                    ]
                }
            ),
            FakeResponse(
                json_data={
                    "people": [
                        {
                            "id": 3001,
                            "fullName": "Api Hitter",
                            "birthDate": "2000-06-14",
                            "active": True,
                            "primaryPosition": {"name": "Shortstop"},
                        }
                    ]
                }
            ),
            FakeResponse(
                json_data={
                    "stats": [
                        {
                            "splits": [
                                {
                                    "season": "2024",
                                    "player": {"id": 3002, "fullName": "Api Pitcher"},
                                    "team": {
                                        "id": 136,
                                        "name": "Seattle Mariners",
                                        "league": {"id": 103, "name": "American League"},
                                    },
                                    "stat": {
                                        "gamesPlayed": 30,
                                        "gamesStarted": 30,
                                        "wins": 12,
                                        "losses": 6,
                                        "inningsPitched": "180.0",
                                        "battersFaced": 720,
                                        "hits": 150,
                                        "homeRuns": 20,
                                        "strikeOuts": 210,
                                        "baseOnBalls": 45,
                                        "runs": 70,
                                        "earnedRuns": 64,
                                        "era": "3.20",
                                        "whip": "1.08",
                                        "avg": ".225",
                                    },
                                }
                            ]
                        }
                    ]
                }
            ),
            FakeResponse(
                json_data={
                    "people": [
                        {
                            "id": 3002,
                            "fullName": "Api Pitcher",
                            "birthDate": "1998-03-22",
                            "active": False,
                            "primaryPosition": {"code": "1", "name": "Pitcher"},
                        }
                    ]
                }
            ),
        ]
        mock_session_class.return_value = session

        summary = import_statsapi_mlb_stats(2024, 2024, limit=1, sleep_seconds=0)

        self.assertEqual(summary["batting"], 1)
        self.assertEqual(summary["pitching"], 1)
        self.assertTrue(Player.objects.filter(first_name="Api", last_name="Hitter").exists())
        self.assertTrue(Player.objects.filter(first_name="Api", last_name="Pitcher").exists())
        batting = BattingStat.objects.get(player__last_name="Hitter")
        pitching = PitchingStat.objects.get(player__last_name="Pitcher")
        self.assertEqual(batting.ops, Decimal("0.930"))
        self.assertEqual(batting.player.position, "SS")
        self.assertEqual(batting.player.birth_date, date(2000, 6, 14))
        self.assertEqual(batting.player.career_status, Player.CareerStatus.ACTIVE)
        self.assertEqual(batting.team_no, "119")
        self.assertLessEqual(len(batting.team_no), 20)
        self.assertEqual(batting.team_name, "Los Angeles Dodgers")
        self.assertEqual(batting.mlb_league, Team.MLBLeague.NATIONAL)
        self.assertEqual(batting.player.team.mlb_id, 119)
        self.assertEqual(batting.player.team.mlb_league, Team.MLBLeague.NATIONAL)
        self.assertEqual(pitching.era, Decimal("3.200"))
        self.assertEqual(pitching.player.position, "P")
        self.assertEqual(pitching.player.birth_date, date(1998, 3, 22))
        self.assertEqual(pitching.player.career_status, Player.CareerStatus.HISTORICAL)
        self.assertEqual(pitching.team_no, "136")
        self.assertLessEqual(len(pitching.team_no), 20)
        self.assertEqual(pitching.team_name, "Seattle Mariners")
        self.assertEqual(pitching.mlb_league, Team.MLBLeague.AMERICAN)
        self.assertEqual(pitching.player.team.mlb_league, Team.MLBLeague.AMERICAN)

    @patch("baseball_data.crawler.fetch_mlb_statsapi.time.sleep")
    @patch("baseball_data.crawler.fetch_mlb_statsapi.requests.Session")
    def test_import_statsapi_advanced_stats_updates_without_duplicates(self, mock_session_class, mock_sleep):
        def advanced_responses(hitter_babip: str, pitcher_whiff: str, active: bool):
            return [
                FakeResponse(
                    json_data={
                        "stats": [{
                            "splits": [{
                                "season": "2024",
                                "player": {"id": 4101, "fullName": "Advanced Hitter"},
                                "team": {
                                    "id": 119,
                                    "name": "Los Angeles Dodgers",
                                    "league": {"id": 104, "name": "National League"},
                                },
                                "stat": {
                                    "age": 27,
                                    "plateAppearances": 650,
                                    "babip": hitter_babip,
                                    "iso": ".245",
                                    "totalSwings": 1100,
                                    "swingAndMisses": 220,
                                    "pitchesPerPlateAppearance": "4.12",
                                    "walksPerStrikeout": "0.61",
                                },
                            }]
                        }]
                    }
                ),
                FakeResponse(
                    json_data={
                        "people": [{
                            "id": 4101,
                            "fullName": "Advanced Hitter",
                            "active": active,
                            "primaryPosition": {"name": "Shortstop"},
                        }]
                    }
                ),
                FakeResponse(
                    json_data={
                        "stats": [{
                            "splits": [{
                                "season": "2024",
                                "player": {"id": 4102, "fullName": "Advanced Pitcher"},
                                "team": {
                                    "id": 136,
                                    "name": "Seattle Mariners",
                                    "league": {"id": 103, "name": "American League"},
                                },
                                "stat": {
                                    "age": 29,
                                    "babip": ".281",
                                    "strikeoutsPer9": "10.45",
                                    "baseOnBallsPer9": "2.31",
                                    "strikeoutsToWalks": "4.52",
                                    "whiffPercentage": pitcher_whiff,
                                    "strikeoutsMinusWalksPercentage": ".221",
                                    "qualityStarts": 18,
                                },
                            }]
                        }]
                    }
                ),
                FakeResponse(
                    json_data={
                        "people": [{
                            "id": 4102,
                            "fullName": "Advanced Pitcher",
                            "active": active,
                            "primaryPosition": {"name": "Pitcher"},
                        }]
                    }
                ),
            ]

        first_session = Mock()
        first_session.get.side_effect = advanced_responses(".310", ".302", True)
        second_session = Mock()
        second_session.get.side_effect = advanced_responses(".325", ".318", False)
        mock_session_class.side_effect = [first_session, second_session]

        first_summary = import_statsapi_mlb_stats(
            2024,
            2024,
            include_batting=False,
            include_pitching=False,
            include_advanced_batting=True,
            include_advanced_pitching=True,
            sleep_seconds=0,
        )
        second_summary = import_statsapi_mlb_stats(
            2024,
            2024,
            include_batting=False,
            include_pitching=False,
            include_advanced_batting=True,
            include_advanced_pitching=True,
            sleep_seconds=0,
        )

        self.assertEqual(first_summary["advanced_batting"], 1)
        self.assertEqual(first_summary["advanced_pitching"], 1)
        self.assertEqual(second_summary["updated"], 2)
        self.assertEqual(AdvancedBattingStat.objects.count(), 1)
        self.assertEqual(AdvancedPitchingStat.objects.count(), 1)
        self.assertEqual(AdvancedBattingStat.objects.get().babip, Decimal("0.3250"))
        self.assertEqual(AdvancedBattingStat.objects.get().isolated_power, Decimal("0.2450"))
        self.assertEqual(AdvancedBattingStat.objects.get().mlb_league, Team.MLBLeague.NATIONAL)
        self.assertEqual(AdvancedPitchingStat.objects.get().whiff_percentage, Decimal("0.3180"))
        self.assertEqual(AdvancedPitchingStat.objects.get().strikeouts_per_nine, Decimal("10.4500"))
        self.assertEqual(AdvancedPitchingStat.objects.get().mlb_league, Team.MLBLeague.AMERICAN)
        self.assertEqual(
            set(Player.objects.values_list("career_status", flat=True)),
            {Player.CareerStatus.HISTORICAL},
        )
        self.assertEqual(
            first_session.get.call_args_list[0].kwargs["params"]["stats"],
            "seasonAdvanced",
        )
        self.assertEqual(
            first_session.get.call_args_list[2].kwargs["params"]["stats"],
            "seasonAdvanced",
        )

    @patch("baseball_data.crawler.fetch_mlb_statsapi._ensure_model_table")
    @patch("baseball_data.crawler.fetch_mlb_statsapi.requests.Session")
    def test_advanced_stats_sync_checks_migration_before_http_request(
        self,
        mock_session_class,
        mock_ensure_model_table,
    ):
        mock_ensure_model_table.side_effect = RuntimeError(
            'database table "baseball_data_advancedbattingstat" does not exist; '
            "run `python manage.py migrate` before syncing advanced stats"
        )
        session = Mock()
        mock_session_class.return_value = session

        summary = import_statsapi_mlb_stats(
            2024,
            2024,
            include_batting=False,
            include_pitching=False,
            include_advanced_batting=True,
            sleep_seconds=0,
        )

        self.assertEqual(summary["skipped"], 1)
        self.assertIn("python manage.py migrate", summary["errors"][0])
        session.get.assert_not_called()

    @patch("baseball_data.crawler.fetch_mlb_statsapi.requests.Session")
    def test_import_statsapi_mlb_stats_records_http_errors(self, mock_session_class):
        session = Mock()
        session.get.return_value = FakeResponse(status_code=403)
        mock_session_class.return_value = session

        summary = import_statsapi_mlb_stats(2024, 2024, limit=1, sleep_seconds=0)

        self.assertEqual(summary["players"], 0)
        self.assertEqual(summary["skipped"], 2)
        self.assertEqual(len(summary["errors"]), 2)
        self.assertIn("Stats API batting import failed", summary["errors"][0])

    @patch("baseball_data.crawler.fetch_mlb_statsapi.time.sleep")
    @patch("baseball_data.crawler.fetch_mlb_statsapi.requests.Session")
    def test_import_statsapi_mlb_stats_writes_fielding_and_birth_date(self, mock_session_class, mock_sleep):
        session = Mock()
        session.get.side_effect = [
            FakeResponse(
                json_data={
                    "stats": [
                        {
                            "splits": [
                                {
                                    "season": "2024",
                                    "player": {"id": 3003, "fullName": "Api Catcher"},
                                    "team": {
                                        "id": 147,
                                        "name": "New York Yankees",
                                        "league": {"id": 103, "name": "American League"},
                                    },
                                    "position": {"abbreviation": "C"},
                                    "stat": {
                                        "gamesPlayed": 90,
                                        "chances": 800,
                                        "putOuts": 720,
                                        "assists": 70,
                                        "errors": 10,
                                        "doublePlays": 8,
                                        "passedBall": 4,
                                        "caughtStealing": 18,
                                        "stolenBases": 42,
                                        "fielding": ".988",
                                    },
                                }
                            ]
                        }
                    ]
                }
            ),
            FakeResponse(
                json_data={
                    "people": [
                        {
                            "id": 3003,
                            "fullName": "Api Catcher",
                            "birthDate": "1999-02-03",
                            "primaryPosition": {"abbreviation": "C"},
                        }
                    ]
                }
            ),
        ]
        mock_session_class.return_value = session

        summary = import_statsapi_mlb_stats(
            2024,
            2024,
            include_batting=False,
            include_pitching=False,
            include_fielding=True,
            limit=1,
            sleep_seconds=0,
        )

        self.assertEqual(summary["fielding"], 1)
        fielding = FieldingStat.objects.get(player__last_name="Catcher")
        self.assertEqual(fielding.player.birth_date, date(1999, 2, 3))
        self.assertEqual(fielding.position, "C")
        self.assertEqual(fielding.team_no, "147")
        self.assertEqual(fielding.mlb_league, Team.MLBLeague.AMERICAN)
        self.assertEqual(fielding.fielding_pct, Decimal("0.988"))
        self.assertEqual(fielding.caught_stealing_pct, Decimal("0.300"))

    def test_import_contract_salaries_for_player_writes_contract(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        player = Player.objects.create(
            first_name="Test",
            last_name="Contract",
            position="RF",
            league="MLB",
            nationality=nationality,
            reference_url="https://example.test/player",
        )
        html = """
        <table id="contracts">
          <thead>
            <tr>
              <th data-stat="year_ID">Year</th>
              <th data-stat="team_ID">Team</th>
              <th data-stat="total_value">Total Value</th>
              <th data-stat="contract_years">Years</th>
              <th data-stat="aav">AAV</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th data-stat="year_ID">2024</th>
              <td data-stat="team_ID">NYY</td>
              <td data-stat="total_value">$100,000,000</td>
              <td data-stat="contract_years">5</td>
              <td data-stat="aav">$20,000,000</td>
            </tr>
          </tbody>
        </table>
        """
        session = Mock()
        session.get.return_value = FakeResponse(html, url="https://example.test/contracts")

        summary = import_contract_salaries_for_player(player, session=session, timeout_seconds=3)

        self.assertEqual(summary["saved"], 1)
        self.assertEqual(summary["requested"], 1)
        self.assertEqual(session.get.call_args.kwargs["timeout"], 3)
        contract = ContractSalary.objects.get(player=player)
        self.assertEqual(contract.total_value, Decimal("100000000.00"))
        self.assertEqual(contract.contract_years, 5)
        self.assertEqual(contract.annual_average_value, Decimal("20000000.00"))

    def test_import_contract_salaries_skips_non_http_reference_url(self):
        nationality = Nationality.objects.create(name="Unknown", code="UN")
        player = Player.objects.create(
            first_name="Stats",
            last_name="Api",
            position="DH",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/688883",
        )

        summary = import_contract_salaries_for_player(player)

        self.assertEqual(summary["saved"], 0)
        self.assertEqual(summary["skipped"], 1)
        self.assertIn("unsupported contract source URL scheme", summary["errors"][0])

    @patch("baseball_data.crawler.fetch_contract_salaries.time.sleep")
    def test_import_contract_salaries_batch_skips_non_http_reference_url(self, mock_sleep):
        nationality = Nationality.objects.create(name="Unknown", code="UN")
        Player.objects.create(
            first_name="Stats",
            last_name="Api",
            position="DH",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/688883",
        )

        summary = import_contract_salaries(league="MLB", sleep_seconds=1)

        self.assertEqual(summary["players"], 1)
        self.assertEqual(summary["saved"], 0)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["requests"], 0)
        self.assertIn("unsupported contract source URL scheme", summary["errors"][0])
        mock_sleep.assert_not_called()

    def test_import_contract_salaries_from_csv_matches_statsapi_player_id(self):
        nationality = Nationality.objects.create(name="Japan", code="JP")
        player = Player.objects.create(
            first_name="Shohei",
            last_name="Ohtani",
            position="DH",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/660271",
        )

        with NamedTemporaryFile("w+", suffix=".csv") as csv_file:
            csv_file.write(
                "mlb_id,player_name,season,signing_year,team,total_value,contract_years,aav,currency\n"
                "660271,Shohei Ohtani,2024,2023,LAD,$700000000,10,$70000000,USD\n"
            )
            csv_file.flush()

            summary = import_contract_salaries_from_csv(csv_file.name, league="MLB")

        self.assertEqual(summary["rows"], 1)
        self.assertEqual(summary["saved"], 1)
        self.assertEqual(summary["skipped"], 0)
        contract = ContractSalary.objects.get(player=player)
        self.assertEqual(contract.total_value, Decimal("700000000.00"))
        self.assertEqual(contract.contract_years, 10)
        self.assertEqual(contract.annual_average_value, Decimal("70000000.00"))

    def test_import_contract_salaries_from_csv_matches_accentless_and_suffix_names(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        munoz = Player.objects.create(
            first_name="Andrés",
            last_name="Muñoz",
            position="P",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/662253",
        )
        mccullers = Player.objects.create(
            first_name="Lance",
            last_name="McCullers Jr.",
            position="P",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/621121",
        )

        with NamedTemporaryFile("w+", suffix=".csv") as csv_file:
            csv_file.write(
                "player_name,season,signing_year,team,total_value,contract_years,aav,currency\n"
                "Andres Munoz,2024,2024,SEA,$7500000,1,$7500000,USD\n"
                "Lance McCullers,2024,2022,HOU,$85000000,5,$17000000,USD\n"
            )
            csv_file.flush()

            summary = import_contract_salaries_from_csv(csv_file.name, league="MLB")

        self.assertEqual(summary["rows"], 2)
        self.assertEqual(summary["saved"], 2)
        self.assertEqual(summary["skipped"], 0)
        self.assertTrue(ContractSalary.objects.filter(player=munoz).exists())
        self.assertTrue(ContractSalary.objects.filter(player=mccullers).exists())

    def test_import_contract_salaries_from_csv_matches_common_name_aliases(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        michael_morse = Player.objects.create(
            first_name="Michael",
            last_name="Morse",
            position="RF",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/434604",
        )
        aoki = Player.objects.create(
            first_name="Norichika",
            last_name="Aoki",
            position="RF",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/493114",
        )
        padilla = Player.objects.create(
            first_name="Vicente",
            last_name="Padilla",
            position="P",
            league="MLB",
            nationality=nationality,
            reference_url="mlbstatsapi://player/150302",
        )

        with NamedTemporaryFile("w+", suffix=".csv") as csv_file:
            csv_file.write(
                "player_name,season,signing_year,team,total_value,contract_years,aav,currency\n"
                "Mike Morse,2014,2014,SF,$6000000,1,$6000000,USD\n"
                "Nori Aoki,2015,2015,SF,$4000000,1,$4000000,USD\n"
                "Vincente Padilla,2010,2010,LAD,$5025000,1,$5025000,USD\n"
            )
            csv_file.flush()

            summary = import_contract_salaries_from_csv(csv_file.name, league="MLB")

        self.assertEqual(summary["rows"], 3)
        self.assertEqual(summary["saved"], 3)
        self.assertEqual(summary["skipped"], 0)
        self.assertTrue(ContractSalary.objects.filter(player=michael_morse).exists())
        self.assertTrue(ContractSalary.objects.filter(player=aoki).exists())
        self.assertTrue(ContractSalary.objects.filter(player=padilla).exists())


class AdvancedStatsCalculationTests(TestCase):
    def test_formula_helpers_calculate_relative_to_league_average(self):
        self.assertEqual(calculate_ops_plus(Decimal("0.400"), Decimal("0.500"), Decimal("0.320"), Decimal("0.420")), 144)
        self.assertEqual(calculate_era_plus(Decimal("2.50"), Decimal("4.00")), 160)

    def test_recalculate_advanced_stats_updates_ops_plus_and_era_plus(self):
        hitter_one = Player.objects.create(first_name="Good", last_name="Hitter", position="SS", league="MLB")
        hitter_two = Player.objects.create(first_name="Light", last_name="Hitter", position="2B", league="MLB")
        pitcher_one = Player.objects.create(first_name="Good", last_name="Pitcher", position="P", league="MLB")
        pitcher_two = Player.objects.create(first_name="Back", last_name="Pitcher", position="P", league="MLB")

        BattingStat.objects.create(
            player=hitter_one,
            season=2024,
            team_no="111",
            at_bats=100,
            hits=30,
            walks=20,
            total_bases=60,
            obp=Decimal("0.417"),
            slg=Decimal("0.600"),
            ops=Decimal("1.017"),
        )
        BattingStat.objects.create(
            player=hitter_two,
            season=2024,
            team_no="222",
            at_bats=100,
            hits=20,
            walks=5,
            total_bases=30,
            obp=Decimal("0.238"),
            slg=Decimal("0.300"),
            ops=Decimal("0.538"),
        )
        PitchingStat.objects.create(
            player=pitcher_one,
            season=2024,
            team_no="333",
            innings_pitched=Decimal("90.0"),
            earned_runs=20,
            era=Decimal("2.000"),
        )
        PitchingStat.objects.create(
            player=pitcher_two,
            season=2024,
            team_no="444",
            innings_pitched=Decimal("90.0"),
            earned_runs=60,
            era=Decimal("6.000"),
        )

        summary = recalculate_advanced_stats(start_year=2024, end_year=2024, league="MLB")

        self.assertEqual(summary["batting_updated"], 2)
        self.assertEqual(summary["pitching_updated"], 2)
        self.assertEqual(BattingStat.objects.get(player=hitter_one).ops_plus, 158)
        self.assertEqual(BattingStat.objects.get(player=hitter_two).ops_plus, 38)
        self.assertEqual(PitchingStat.objects.get(player=pitcher_one).era_plus, 200)
        self.assertEqual(PitchingStat.objects.get(player=pitcher_two).era_plus, 67)


class TrainingModelTests(TestCase):
    def _create_hitter_with_contract(self, first_name: str, last_name: str, contract_total: Decimal) -> Player:
        nationality, _ = Nationality.objects.get_or_create(name="United States", defaults={"code": f"US{Player.objects.count()}"})
        team, _ = Team.objects.get_or_create(name=f"Team {last_name}")
        player = Player.objects.create(
            first_name=first_name,
            last_name=last_name,
            position="RF",
            league="MLB",
            nationality=nationality,
            team=team,
            birth_date=date(1995, 1, 1),
            reference_url=f"https://example.test/{first_name.lower()}-{last_name.lower()}",
        )
        for index, season in enumerate(range(2019, 2024), start=1):
            BattingStat.objects.create(
                player=player,
                season=season,
                team_no="TOT",
                team_name=team.name,
                games=120,
                plate_appearances=500,
                at_bats=450,
                hits=140 + index,
                hrs=20 + index,
                rbi=75 + index,
                avg=Decimal("0.280") + Decimal(index) / Decimal("1000"),
                obp=Decimal("0.350") + Decimal(index) / Decimal("1000"),
                slg=Decimal("0.480") + Decimal(index) / Decimal("1000"),
                ops=Decimal("0.830") + Decimal(index) / Decimal("1000"),
                ops_plus=120 + index,
                war=Decimal("3.00") + Decimal(index) / Decimal("10"),
            )
        ContractSalary.objects.create(
            player=player,
            team=team,
            season=2024,
            signing_year=2024,
            salary=contract_total / Decimal("5"),
            total_value=contract_total,
            contract_years=5,
            annual_average_value=contract_total / Decimal("5"),
            currency="USD",
        )
        return player

    def test_build_training_dataset_and_train_hitter_model(self):
        player_one = self._create_hitter_with_contract("Alpha", "Hitter", Decimal("100000000.00"))
        player_two = self._create_hitter_with_contract("Beta", "Slugger", Decimal("150000000.00"))

        dataset = build_training_dataset(
            role="hitter",
            player_ids=[player_one.id, player_two.id],
            selected_features=["ops", "ops_plus", "war"],
        )
        result = train_salary_model(
            role="hitter",
            player_ids=[player_one.id, player_two.id],
            selected_features=["ops", "ops_plus", "war"],
        )

        self.assertEqual(len(dataset["X"]), 2)
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(len(result["metrics"]), 3)
        self.assertTrue(result["feature_importances"])
        advice_text = " ".join(result["advice"])
        self.assertIn("簽約年 2010-2026", advice_text)
        self.assertIn("Train 模式", advice_text)
        self.assertIn("五年平均、最近一年、五年最佳", advice_text)
        self.assertIn("Feature 重要度", advice_text)
        self.assertIn("OPS+ 目前是依聯盟平均重算", advice_text)

    def test_build_training_dataset_filters_by_signing_year(self):
        player = self._create_hitter_with_contract("Gamma", "Infielder", Decimal("120000000.00"))
        ContractSalary.objects.filter(player=player).update(season=2027, signing_year=2024)

        dataset = build_training_dataset(
            role="hitter",
            player_ids=[player.id],
            selected_features=["ops"],
            start_year=2024,
            end_year=2024,
        )

        self.assertEqual(len(dataset["X"]), 1)
        self.assertEqual(dataset["samples"][0]["contract_year"], 2024)

    def test_training_dataset_supports_age_fielding_volume_and_position_features(self):
        catcher = self._create_hitter_with_contract("Casey", "Catcher", Decimal("90000000.00"))
        outfielder = self._create_hitter_with_contract("Riley", "Rightfield", Decimal("120000000.00"))
        catcher.position = "C"
        catcher.birth_date = date(1993, 5, 20)
        catcher.save(update_fields=["position", "birth_date"])
        outfielder.position = "RF"
        outfielder.birth_date = date(1996, 8, 10)
        outfielder.save(update_fields=["position", "birth_date"])

        for player in (catcher, outfielder):
            for season in range(2019, 2024):
                FieldingStat.objects.create(
                    player=player,
                    season=season,
                    team_no="TOT",
                    position=player.position,
                    games=100,
                    putouts=200,
                    assists=20,
                    errors=5,
                    caught_stealing=10 if player.position == "C" else 0,
                    stolen_bases_allowed=30 if player.position == "C" else 0,
                    fielding_pct=Decimal("0.978"),
                    caught_stealing_pct=Decimal("0.250") if player.position == "C" else Decimal("0.000"),
                )

        dataset = build_training_dataset(
            role="hitter",
            player_ids=[catcher.id, outfielder.id],
            selected_features=["age", "games", "at_bats", "fielding_pct", "position"],
        )

        self.assertEqual(len(dataset["X"]), 2)
        self.assertIn("age_at_signing", dataset["feature_columns"])
        self.assertIn("games_avg_5yr", dataset["feature_columns"])
        self.assertIn("at_bats_avg_5yr", dataset["feature_columns"])
        self.assertIn("fielding_pct_avg_5yr", dataset["feature_columns"])
        self.assertIn("position_C", dataset["feature_columns"])
        self.assertIn("position_RF", dataset["feature_columns"])

        catcher_dataset = build_training_dataset(
            role="hitter",
            player_ids=[catcher.id, outfielder.id],
            selected_features=["caught_stealing_pct"],
            position="C",
        )

        self.assertEqual(len(catcher_dataset["X"]), 1)
        self.assertEqual(catcher_dataset["samples"][0]["player"], "Casey Catcher")
        self.assertIn("caught_stealing_pct_avg_5yr", catcher_dataset["feature_columns"])

        with self.assertRaisesRegex(ValueError, "不支援的 feature"):
            build_training_dataset(
                role="hitter",
                player_ids=[outfielder.id],
                selected_features=["caught_stealing_pct"],
                position="RF",
            )

    def test_training_dataset_uses_position_specific_advanced_stats(self):
        hitter = self._create_hitter_with_contract("Advanced", "Shortstop", Decimal("110000000.00"))
        hitter.position = "SS"
        hitter.save(update_fields=["position"])
        for index, season in enumerate(range(2019, 2024), start=1):
            AdvancedBattingStat.objects.create(
                player=hitter,
                season=season,
                team_no="TOT",
                plate_appearances=500,
                babip=Decimal("0.300") + Decimal(index) / Decimal("1000"),
                isolated_power=Decimal("0.180") + Decimal(index) / Decimal("1000"),
                pitches_per_plate_appearance=Decimal("4.000") + Decimal(index) / Decimal("100"),
            )

        hitter_dataset = build_training_dataset(
            role="hitter",
            player_ids=[hitter.id],
            selected_features=["babip", "isolated_power", "pitches_per_plate_appearance"],
            position="SS",
        )

        self.assertIn("babip_avg_5yr", hitter_dataset["feature_columns"])
        self.assertIn("isolated_power_last_year", hitter_dataset["feature_columns"])
        self.assertIn("pitches_per_plate_appearance_best_5yr", hitter_dataset["feature_columns"])

        nationality = Nationality.objects.create(name="Japan", code="JP-ADV")
        team = Team.objects.create(name="Advanced Pitching Team")
        pitcher = Player.objects.create(
            first_name="Advanced",
            last_name="Pitcher",
            position="P",
            league="MLB",
            nationality=nationality,
            team=team,
            birth_date=date(1994, 4, 1),
            reference_url="mlbstatsapi://player/900001-advanced-training",
        )
        for index, season in enumerate(range(2019, 2024), start=1):
            PitchingStat.objects.create(
                player=pitcher,
                season=season,
                team_no="TOT",
                innings_pitched=Decimal("160.0"),
                era=Decimal("3.200"),
            )
            AdvancedPitchingStat.objects.create(
                player=pitcher,
                season=season,
                team_no="TOT",
                batters_faced=650,
                strikeouts_per_nine=Decimal("9.000") + Decimal(index) / Decimal("10"),
                walks_per_nine=Decimal("2.500"),
                whiff_percentage=Decimal("0.270") + Decimal(index) / Decimal("1000"),
                quality_starts=15 + index,
            )
        ContractSalary.objects.create(
            player=pitcher,
            team=team,
            season=2024,
            signing_year=2024,
            salary=Decimal("20000000.00"),
            total_value=Decimal("100000000.00"),
            contract_years=5,
            annual_average_value=Decimal("20000000.00"),
            currency="USD",
        )

        pitcher_dataset = build_training_dataset(
            role="pitcher",
            player_ids=[pitcher.id],
            selected_features=["strikeouts_per_nine", "walks_per_nine", "whiff_percentage", "quality_starts"],
            position="P",
        )

        self.assertIn("strikeouts_per_nine_avg_5yr", pitcher_dataset["feature_columns"])
        self.assertIn("walks_per_nine_best_5yr", pitcher_dataset["feature_columns"])
        self.assertIn("whiff_percentage_last_year", pitcher_dataset["feature_columns"])
        self.assertIn("quality_starts_avg_5yr", pitcher_dataset["feature_columns"])

    def test_training_advice_warns_when_selected_feature_has_no_signal(self):
        player_one = self._create_hitter_with_contract("Zero", "War", Decimal("100000000.00"))
        player_two = self._create_hitter_with_contract("Flat", "War", Decimal("140000000.00"))
        BattingStat.objects.filter(player__in=[player_one, player_two]).update(war=Decimal("0.00"))

        result = train_salary_model(
            role="hitter",
            player_ids=[player_one.id, player_two.id],
            selected_features=["war"],
        )

        advice_text = " ".join(result["advice"])
        self.assertIn("目前全部是 0", advice_text)
        self.assertIn("StatsAPI 不提供 WAR", advice_text)


class ManagementCommandExecutionTests(SimpleTestCase):
    @patch("baseball_data.management.commands.sync_contract_salaries.crawl_contract_listing_to_csv")
    def test_sync_contract_salaries_command_executes(self, mock_crawl):
        mock_crawl.return_value = {
            "source_url": "https://example.test/contracts",
            "output_path": "data/mlb_contracts.csv",
            "rows": 1,
        }
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source-url",
            "https://example.test/contracts",
            "--season",
            "2024",
            stdout=output,
        )

        self.assertIn("Contract salary crawl finished", output.getvalue())
        mock_crawl.assert_called_once()

    @patch("baseball_data.management.commands.sync_contract_salaries.write_contract_rows_to_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.fetch_contract_listing_rows")
    def test_sync_contract_salaries_command_executes_year_template(self, mock_fetch, mock_write):
        mock_fetch.side_effect = [
            [{"player_name": "Year One", "season": "2024"}],
            [{"player_name": "Year Two", "season": "2025"}],
        ]
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source-url-template",
            "https://example.test/contracts/{year}",
            "--start-year",
            "2024",
            "--end-year",
            "2025",
            "--output",
            "data/mlb_contracts.csv",
            stdout=output,
        )

        self.assertIn("Tried 2 pages; 2 succeeded.", output.getvalue())
        self.assertEqual(mock_fetch.call_count, 2)
        self.assertEqual(mock_fetch.call_args_list[0].args[0], "https://example.test/contracts/2024")
        self.assertEqual(mock_fetch.call_args_list[0].kwargs["default_season"], 2024)
        self.assertEqual(mock_fetch.call_args_list[1].args[0], "https://example.test/contracts/2025")
        self.assertEqual(mock_fetch.call_args_list[1].kwargs["default_season"], 2025)
        mock_write.assert_called_once()
        self.assertEqual(len(mock_write.call_args.args[0]), 2)

    @patch("baseball_data.management.commands.sync_contract_salaries.write_contract_rows_to_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.fetch_contract_listing_rows")
    def test_sync_contract_salaries_command_executes_spotrac_source(self, mock_fetch, mock_write):
        mock_fetch.return_value = [{"player_name": "Spotrac Player", "season": "2024"}]
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source",
            "spotrac",
            "--start-year",
            "2024",
            "--end-year",
            "2024",
            "--output",
            "data/mlb_contracts.csv",
            stdout=output,
        )

        self.assertIn("Using source preset: Spotrac MLB Contracts", output.getvalue())
        self.assertEqual(mock_fetch.call_args.args[0], "https://www.spotrac.com/mlb/contracts/_/year/2024")
        self.assertEqual(mock_fetch.call_args.kwargs["default_season"], 2024)
        mock_write.assert_called_once()

    @patch("baseball_data.management.commands.sync_contract_salaries.inspect_contract_listing_url")
    def test_sync_contract_salaries_command_inspects_spotrac_free_agents_source(self, mock_inspect):
        mock_inspect.return_value = {
            "source_url": "https://www.spotrac.com/mlb/free-agents/_/year/2025",
            "table_count": 1,
            "tables": [
                {
                    "index": 1,
                    "id": "free-agents",
                    "class": "",
                    "caption": "",
                    "looks_like_salary": True,
                    "headers": ["player", "status", "years", "total value", "aav"],
                    "row_count": 1,
                    "samples": [{"player": "Test Player", "status": "Signed"}],
                }
            ],
        }
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source",
            "spotrac-free-agents",
            "--start-year",
            "2025",
            "--end-year",
            "2025",
            "--inspect-source",
            stdout=output,
        )

        self.assertIn("Spotrac MLB Free Agents", output.getvalue())
        self.assertIn("https://www.spotrac.com/mlb/free-agents/_/year/2025", output.getvalue())
        self.assertIn("total value", output.getvalue())
        mock_inspect.assert_called_once()

    @patch("baseball_data.management.commands.sync_contract_salaries.import_contract_salaries_from_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.write_contract_rows_to_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.fetch_contract_listing_rows")
    def test_sync_contract_salaries_skips_import_when_crawl_has_only_errors(
        self,
        mock_fetch,
        mock_write,
        mock_import,
    ):
        mock_fetch.side_effect = RuntimeError("404 Client Error")
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source-url-template",
            "https://example.test/contracts/{year}",
            "--start-year",
            "2024",
            "--end-year",
            "2024",
            "--import-to-db",
            stdout=output,
        )

        self.assertIn("0 rows written", output.getvalue())
        self.assertIn("Skipped database import because the crawl produced 0 rows", output.getvalue())
        mock_write.assert_called_once()
        mock_import.assert_not_called()

    @patch("baseball_data.management.commands.sync_contract_salaries.import_contract_salaries_from_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.write_contract_rows_to_csv")
    @patch("baseball_data.management.commands.sync_contract_salaries.fetch_contract_listing_rows")
    def test_sync_contract_salaries_skips_import_when_crawl_has_zero_rows_without_errors(
        self,
        mock_fetch,
        mock_write,
        mock_import,
    ):
        mock_fetch.return_value = []
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--source-url-template",
            "https://example.test/contracts/{year}",
            "--start-year",
            "2024",
            "--end-year",
            "2024",
            "--import-to-db",
            stdout=output,
        )

        self.assertIn("0 rows written", output.getvalue())
        self.assertIn("Skipped database import because the crawl produced 0 rows", output.getvalue())
        mock_write.assert_called_once()
        mock_import.assert_not_called()

    @patch("baseball_data.management.commands.sync_contract_salaries.import_contract_salaries_from_csv")
    def test_sync_contract_salaries_command_imports_csv_file(self, mock_import):
        mock_import.return_value = {"rows": 1, "saved": 1, "skipped": 0, "errors": []}
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--csv-file",
            "data/mlb_contracts.csv",
            stdout=output,
        )

        self.assertIn("Contract salary CSV import finished", output.getvalue())
        mock_import.assert_called_once()

    @patch("baseball_data.management.commands.sync_mlb_players.recalculate_advanced_stats")
    @patch("baseball_data.management.commands.sync_mlb_players.import_statsapi_mlb_stats")
    def test_sync_mlb_players_command_executes(self, mock_import, mock_recalculate):
        mock_import.return_value = {
            "players": 1,
            "created": 1,
            "updated": 0,
            "skipped": 0,
            "batting": 1,
            "pitching": 0,
            "fielding": 0,
            "errors": [],
        }
        mock_recalculate.return_value = {"batting_updated": 1, "pitching_updated": 0}
        output = StringIO()

        call_command("sync_mlb_players", "--with-stats", stdout=output)

        self.assertIn("MLB import finished", output.getvalue())
        self.assertIn("Advanced stats recalculated", output.getvalue())
        mock_import.assert_called_once()
        mock_recalculate.assert_called_once()

    @patch("baseball_data.management.commands.sync_mlb_players.recalculate_advanced_stats")
    @patch("baseball_data.management.commands.sync_mlb_players.import_statsapi_mlb_stats")
    def test_sync_mlb_players_command_executes_statsapi_source(self, mock_import, mock_recalculate):
        mock_import.return_value = {
            "players": 2,
            "created": 2,
            "updated": 0,
            "skipped": 0,
            "batting": 1,
            "pitching": 1,
            "fielding": 0,
            "errors": [],
        }
        mock_recalculate.return_value = {"batting_updated": 1, "pitching_updated": 1}
        output = StringIO()

        call_command(
            "sync_mlb_players",
            "--data-source",
            "statsapi",
            "--with-stats",
            "--limit",
            "1",
            stdout=output,
        )

        self.assertIn("MLB import finished", output.getvalue())
        mock_import.assert_called_once()
        mock_recalculate.assert_called_once()

    @patch("baseball_data.management.commands.sync_mlb_players.recalculate_advanced_stats")
    @patch("baseball_data.management.commands.sync_mlb_players.import_statsapi_mlb_stats")
    def test_sync_mlb_players_command_can_import_only_official_advanced_stats(
        self,
        mock_import,
        mock_recalculate,
    ):
        mock_import.return_value = {
            "players": 2,
            "created": 0,
            "updated": 2,
            "skipped": 0,
            "batting": 0,
            "pitching": 0,
            "fielding": 0,
            "advanced_batting": 1,
            "advanced_pitching": 1,
            "profile_requests": 0,
            "errors": [],
        }
        output = StringIO()

        call_command(
            "sync_mlb_players",
            "--source",
            "advanced",
            "--start-year",
            "2024",
            "--end-year",
            "2024",
            stdout=output,
        )

        kwargs = mock_import.call_args.kwargs
        self.assertFalse(kwargs["include_batting"])
        self.assertFalse(kwargs["include_pitching"])
        self.assertFalse(kwargs["include_fielding"])
        self.assertTrue(kwargs["include_advanced_batting"])
        self.assertTrue(kwargs["include_advanced_pitching"])
        self.assertIn("1 advanced batting rows", output.getvalue())
        self.assertIn("1 advanced pitching rows", output.getvalue())
        mock_recalculate.assert_not_called()

    @patch("baseball_data.management.commands.sync_contract_salaries.import_contract_salaries")
    def test_sync_contract_salaries_command_imports_existing_player_urls(self, mock_import):
        mock_import.return_value = {"players": 1, "saved": 1, "skipped": 0, "requests": 1}
        output = StringIO()

        call_command(
            "sync_contract_salaries",
            "--import-existing-player-urls",
            "--limit",
            "1",
            stdout=output,
        )

        self.assertIn("Contract salary import finished", output.getvalue())
        mock_import.assert_called_once()

    @patch("baseball_data.management.commands.import_cpbl_players.import_cpbl_players")
    def test_import_cpbl_players_command_executes(self, mock_import):
        mock_import.return_value = {
            "players": 1,
            "created": 1,
            "updated": 0,
            "teams": 1,
            "batting_stats": 0,
            "pitching_stats": 0,
            "fielding_stats": 0,
        }
        output = StringIO()

        call_command("import_cpbl_players", "--team", "中信兄弟", stdout=output)

        self.assertIn("CPBL import finished", output.getvalue())
        mock_import.assert_called_once()

    def test_runserver_defaults_to_port_8002(self):
        from django.core.management import get_commands, load_command_class

        app_name = get_commands()["runserver"]
        command = load_command_class(app_name, "runserver")

        self.assertEqual(app_name, "baseball_data")
        self.assertEqual(command.default_port, "8002")


class TrainingViewTests(TestCase):
    def test_feature_options_api_changes_features_by_position(self):
        all_hitters = self.client.get("/api/features/?role=hitter")
        catcher = self.client.get("/api/features/?role=hitter&position=C")
        shortstop = self.client.get("/api/features/?role=hitter&position=SS")
        designated_hitter = self.client.get("/api/features/?role=hitter&position=DH")
        pitcher = self.client.get("/api/features/?role=pitcher&position=P")

        self.assertEqual(all_hitters.status_code, 200)
        self.assertEqual(catcher.status_code, 200)
        self.assertEqual(shortstop.status_code, 200)
        self.assertEqual(designated_hitter.status_code, 200)
        self.assertEqual(pitcher.status_code, 200)

        all_keys = {feature["key"] for feature in all_hitters.json()["features"]}
        catcher_keys = {feature["key"] for feature in catcher.json()["features"]}
        shortstop_keys = {feature["key"] for feature in shortstop.json()["features"]}
        designated_hitter_keys = {feature["key"] for feature in designated_hitter.json()["features"]}
        pitcher_keys = {feature["key"] for feature in pitcher.json()["features"]}

        self.assertIn("position", all_keys)
        self.assertNotIn("caught_stealing_pct", all_keys)
        self.assertIn("caught_stealing_pct", catcher_keys)
        self.assertIn("fielding_pct", catcher_keys)
        self.assertNotIn("position", catcher_keys)
        self.assertIn("fielding_pct", shortstop_keys)
        self.assertNotIn("caught_stealing_pct", shortstop_keys)
        self.assertNotIn("position", shortstop_keys)
        self.assertNotIn("fielding_pct", designated_hitter_keys)
        self.assertNotIn("caught_stealing_pct", designated_hitter_keys)
        self.assertNotIn("position", designated_hitter_keys)
        self.assertIn("babip", catcher_keys)
        self.assertIn("isolated_power", shortstop_keys)
        self.assertIn("walks_per_strikeout", designated_hitter_keys)
        self.assertIn("strikeouts_per_nine", pitcher_keys)
        self.assertIn("whiff_percentage", pitcher_keys)
        self.assertIn("quality_starts", pitcher_keys)
        feature_groups = {feature["group"] for feature in catcher.json()["features"]}
        self.assertIn("進階打擊", feature_groups)
        self.assertIn("捕手守備", feature_groups)

    def test_contract_players_api_filters_by_position(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Los Angeles Dodgers")
        catcher = Player.objects.create(
            first_name="Will",
            last_name="Smith",
            position="C",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/669257-training-position",
        )
        shortstop = Player.objects.create(
            first_name="Mookie",
            last_name="Betts",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/605141-training-position",
        )
        for player in (catcher, shortstop):
            ContractSalary.objects.create(
                player=player,
                team=team,
                season=2025,
                signing_year=2025,
                salary=Decimal("20000000.00"),
                total_value=Decimal("100000000.00"),
                contract_years=5,
                annual_average_value=Decimal("20000000.00"),
                currency="USD",
            )

        response = self.client.get(
            "/api/contract-players/?role=hitter&position=C&start_year=2025&end_year=2025"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([player["name"] for player in response.json()["players"]], ["Will Smith"])

    def test_contract_players_api_filters_by_career_status(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Los Angeles Dodgers")
        active = Player.objects.create(
            first_name="Active",
            last_name="Player",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            career_status=Player.CareerStatus.ACTIVE,
            reference_url="mlbstatsapi://player/700001-status",
        )
        historical = Player.objects.create(
            first_name="Historical",
            last_name="Player",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            career_status=Player.CareerStatus.HISTORICAL,
            reference_url="mlbstatsapi://player/700002-status",
        )
        for player in (active, historical):
            ContractSalary.objects.create(
                player=player,
                team=team,
                season=2025,
                signing_year=2025,
                salary=Decimal("1000000.00"),
                currency="USD",
            )

        response = self.client.get(
            "/api/contract-players/?role=hitter&career_status=ACTIVE&start_year=2025&end_year=2025"
        )

        self.assertEqual(response.status_code, 200)
        players = response.json()["players"]
        self.assertEqual([player["name"] for player in players], ["Active Player"])
        self.assertEqual(players[0]["career_status_label"], "現役")

    def test_contract_players_api_filters_by_mlb_league(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        al_team = Team.objects.create(name="Seattle Mariners", mlb_league=Team.MLBLeague.AMERICAN)
        nl_team = Team.objects.create(name="Los Angeles Dodgers", mlb_league=Team.MLBLeague.NATIONAL)
        al_player = Player.objects.create(
            first_name="American",
            last_name="Player",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=al_team,
            reference_url="mlbstatsapi://player/720001-league",
        )
        nl_player = Player.objects.create(
            first_name="National",
            last_name="Player",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=nl_team,
            reference_url="mlbstatsapi://player/720002-league",
        )
        for player in (al_player, nl_player):
            ContractSalary.objects.create(
                player=player,
                team=player.team,
                season=2025,
                signing_year=2025,
                salary=Decimal("1000000.00"),
                currency="USD",
            )

        response = self.client.get(
            "/api/contract-players/?role=hitter&mlb_league=AL&start_year=2025&end_year=2025"
        )

        self.assertEqual(response.status_code, 200)
        players = response.json()["players"]
        self.assertEqual([player["name"] for player in players], ["American Player"])
        self.assertEqual(players[0]["mlb_league_label"], "美國聯盟")

    def test_contract_players_api_filters_by_signing_year_range(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Kansas City Royals", mlb_league=Team.MLBLeague.AMERICAN)
        included = Player.objects.create(
            first_name="Bobby",
            last_name="Witt Jr.",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/677951",
        )
        excluded = Player.objects.create(
            first_name="Old",
            last_name="Contract",
            position="RF",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/100001",
        )
        ContractSalary.objects.create(
            player=included,
            team=team,
            season=2027,
            signing_year=2024,
            salary=Decimal("26000000.00"),
            total_value=Decimal("260000000.00"),
            contract_years=10,
            annual_average_value=Decimal("26000000.00"),
            currency="USD",
        )
        ContractSalary.objects.create(
            player=excluded,
            team=team,
            season=2024,
            signing_year=2019,
            salary=Decimal("10000000.00"),
            total_value=Decimal("50000000.00"),
            contract_years=5,
            annual_average_value=Decimal("10000000.00"),
            currency="USD",
        )

        response = self.client.get("/api/contract-players/?role=hitter&start_year=2024&end_year=2024")

        self.assertEqual(response.status_code, 200)
        players = response.json()["players"]
        self.assertEqual([player["name"] for player in players], ["Bobby Witt Jr."])
        self.assertEqual(players[0]["contract_count"], 1)

    def test_contract_players_api_validates_year_range(self):
        response = self.client.get("/api/contract-players/?role=hitter&start_year=bad&end_year=2024")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "start_year and end_year must be numbers")

    def test_player_stats_api_returns_selected_hitter_stats(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Kansas City Royals", mlb_league=Team.MLBLeague.AMERICAN)
        player = Player.objects.create(
            first_name="Bobby",
            last_name="Witt Jr.",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/677951-stats",
        )
        BattingStat.objects.create(
            player=player,
            season=2025,
            team_no="KC",
            team_name="Kansas City Royals",
            mlb_league=Team.MLBLeague.AMERICAN,
            games=158,
            plate_appearances=700,
            avg=Decimal("0.288"),
            obp=Decimal("0.345"),
            slg=Decimal("0.520"),
            ops=Decimal("0.865"),
            ops_plus=130,
            war=Decimal("7.10"),
            hrs=32,
            rbi=108,
            stolen_bases=31,
        )
        AdvancedBattingStat.objects.create(
            player=player,
            season=2025,
            team_no="KC",
            team_name="Kansas City Royals",
            mlb_league=Team.MLBLeague.AMERICAN,
            plate_appearances=700,
            babip=Decimal("0.3210"),
            isolated_power=Decimal("0.2320"),
            pitches_per_plate_appearance=Decimal("4.1100"),
            walks_per_strikeout=Decimal("0.6200"),
        )
        for index, avg in enumerate(("0.200", "0.220", "0.240", "0.260"), start=1):
            comparison_player = Player.objects.create(
                first_name="Comparison",
                last_name=f"Hitter {index}",
                position="SS",
                league="MLB",
                nationality=nationality,
                team=team,
                reference_url=f"mlbstatsapi://player/73000{index}-comparison",
            )
            BattingStat.objects.create(
                player=comparison_player,
                season=2025,
                team_no="KC",
                team_name="Kansas City Royals",
                mlb_league=Team.MLBLeague.AMERICAN,
                games=100,
                plate_appearances=400,
                avg=Decimal(avg),
                obp=Decimal("0.300"),
                slg=Decimal("0.400"),
                ops=Decimal("0.700"),
                ops_plus=100,
            )
        FieldingStat.objects.create(
            player=player,
            season=2025,
            team_no="KC",
            team_name="Kansas City Royals",
            mlb_league=Team.MLBLeague.AMERICAN,
            position="SS",
            games=155,
            chances=620,
            putouts=210,
            assists=395,
            errors=15,
            double_plays=92,
            fielding_pct=Decimal("0.976"),
        )

        response = self.client.get(f"/api/player-stats/?role=hitter&player_ids={player.id}")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["players"][0]["name"], "Bobby Witt Jr.")
        self.assertEqual(payload["players"][0]["stats"][0]["season"], 2025)
        self.assertEqual(payload["players"][0]["stats"][0]["ops"], 0.865)
        advanced = payload["players"][0]["advanced_stats"][0]
        self.assertEqual(advanced["season"], 2025)
        self.assertEqual(advanced["babip"], 0.321)
        self.assertEqual(advanced["isolated_power"], 0.232)
        fielding = payload["players"][0]["fielding_stats"][0]
        self.assertEqual(fielding["position"], "SS")
        self.assertEqual(fielding["fielding_pct"], 0.976)
        comparison = payload["players"][0]["league_comparisons"][0]
        avg_metric = next(metric for metric in comparison["metrics"] if metric["key"] == "avg")
        self.assertEqual(comparison["mlb_league"], "AL")
        self.assertEqual(comparison["sample_size"], 5)
        self.assertEqual(avg_metric["league_average"], 0.242)
        self.assertEqual(avg_metric["pr80"], 0.266)
        comparison_groups = {row["group"] for row in payload["players"][0]["league_comparisons"]}
        self.assertIn("進階打擊", comparison_groups)
        self.assertIn("守備", comparison_groups)

    def test_player_stats_api_combines_team_splits_into_one_row_per_season(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="New York Yankees", mlb_league=Team.MLBLeague.AMERICAN)
        player = Player.objects.create(
            first_name="Traded",
            last_name="Hitter",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/799001-splits",
        )
        for team_no, team_name, at_bats, hits, total_bases, plate_appearances in (
            ("NYY", "New York Yankees", 100, 30, 50, 115),
            ("LAD", "Los Angeles Dodgers", 200, 50, 90, 225),
        ):
            BattingStat.objects.create(
                player=player,
                season=2025,
                team_no=team_no,
                team_name=team_name,
                mlb_league=(
                    Team.MLBLeague.AMERICAN
                    if team_no == "NYY"
                    else Team.MLBLeague.NATIONAL
                ),
                games=60,
                plate_appearances=plate_appearances,
                at_bats=at_bats,
                hits=hits,
                total_bases=total_bases,
                walks=10,
                sacrifice_fly=2,
                hrs=5,
                rbi=20,
            )
            AdvancedBattingStat.objects.create(
                player=player,
                season=2025,
                team_no=team_no,
                team_name=team_name,
                mlb_league=(
                    Team.MLBLeague.AMERICAN
                    if team_no == "NYY"
                    else Team.MLBLeague.NATIONAL
                ),
                plate_appearances=plate_appearances,
                babip=Decimal("0.3000") if team_no == "NYY" else Decimal("0.3300"),
                total_swings=200,
                swing_and_misses=40,
            )
            FieldingStat.objects.create(
                player=player,
                season=2025,
                team_no=team_no,
                team_name=team_name,
                mlb_league=(
                    Team.MLBLeague.AMERICAN
                    if team_no == "NYY"
                    else Team.MLBLeague.NATIONAL
                ),
                position="SS",
                games=60,
                chances=150,
                putouts=50,
                assists=95,
                errors=5,
            )

        response = self.client.get(f"/api/player-stats/?role=hitter&player_ids={player.id}")

        self.assertEqual(response.status_code, 200)
        player_data = response.json()["players"][0]
        self.assertEqual(len(player_data["stats"]), 1)
        self.assertEqual(player_data["stats"][0]["season"], 2025)
        self.assertEqual(player_data["stats"][0]["games"], 120)
        self.assertEqual(player_data["stats"][0]["avg"], 0.267)
        self.assertEqual(player_data["stats"][0]["team"], "Los Angeles Dodgers / New York Yankees")
        self.assertEqual(len(player_data["advanced_stats"]), 1)
        self.assertEqual(player_data["advanced_stats"][0]["total_swings"], 400)
        self.assertEqual(len(player_data["fielding_stats"]), 1)
        self.assertEqual(player_data["fielding_stats"][0]["chances"], 300)

    def test_player_stats_api_uses_team_league_when_stat_league_is_unknown(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="New York Yankees", mlb_league=Team.MLBLeague.AMERICAN)
        player = Player.objects.create(
            first_name="Legacy",
            last_name="Row",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/799002-legacy",
        )
        BattingStat.objects.create(
            player=player,
            season=2024,
            team_no="NYY",
            team_name="New York Yankees",
            mlb_league=Team.MLBLeague.UNKNOWN,
            games=120,
            plate_appearances=500,
            at_bats=450,
            hits=135,
            total_bases=220,
            avg=Decimal("0.300"),
            obp=Decimal("0.360"),
            slg=Decimal("0.489"),
            ops=Decimal("0.849"),
            ops_plus=125,
        )
        comparison_player = Player.objects.create(
            first_name="Legacy",
            last_name="Comparison",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/799003-legacy-comparison",
        )
        BattingStat.objects.create(
            player=comparison_player,
            season=2024,
            team_no="NYY",
            team_name="New York Yankees",
            mlb_league=Team.MLBLeague.UNKNOWN,
            games=100,
            plate_appearances=400,
            avg=Decimal("0.250"),
            obp=Decimal("0.320"),
            slg=Decimal("0.410"),
            ops=Decimal("0.730"),
            ops_plus=100,
        )

        response = self.client.get(f"/api/player-stats/?role=hitter&player_ids={player.id}")

        self.assertEqual(response.status_code, 200)
        comparisons = response.json()["players"][0]["league_comparisons"]
        self.assertTrue(comparisons)
        self.assertEqual(comparisons[0]["mlb_league"], Team.MLBLeague.AMERICAN)
        avg_metric = next(metric for metric in comparisons[0]["metrics"] if metric["key"] == "avg")
        self.assertEqual(avg_metric["league_average"], 0.275)

    def test_player_stats_api_training_mode_returns_five_years_before_signing(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Kansas City Royals")
        player = Player.objects.create(
            first_name="Bobby",
            last_name="Witt Jr.",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/677951-window",
        )
        ContractSalary.objects.create(
            player=player,
            team=team,
            season=2026,
            signing_year=2025,
            salary=Decimal("25000000.00"),
            total_value=Decimal("250000000.00"),
            contract_years=10,
            annual_average_value=Decimal("25000000.00"),
            currency="USD",
        )
        ContractSalary.objects.create(
            player=player,
            team=team,
            season=2027,
            signing_year=2025,
            salary=Decimal("25000000.00"),
            total_value=Decimal("250000000.00"),
            contract_years=10,
            annual_average_value=Decimal("25000000.00"),
            currency="USD",
        )
        ContractSalary.objects.create(
            player=player,
            team=team,
            season=2024,
            signing_year=2023,
            salary=Decimal("1000000.00"),
            total_value=Decimal("1000000.00"),
            contract_years=1,
            annual_average_value=Decimal("1000000.00"),
            currency="USD",
        )
        for season in range(2019, 2025):
            BattingStat.objects.create(
                player=player,
                season=season,
                team_no="KC",
                team_name="Kansas City Royals",
                games=140,
                plate_appearances=620,
                ops=Decimal("0.800"),
            )
            AdvancedBattingStat.objects.create(
                player=player,
                season=season,
                team_no="KC",
                team_name="Kansas City Royals",
                plate_appearances=620,
                babip=Decimal("0.3000"),
                isolated_power=Decimal("0.1900"),
            )
            FieldingStat.objects.create(
                player=player,
                season=season,
                team_no="KC",
                team_name="Kansas City Royals",
                position="SS",
                games=138,
                chances=560,
                fielding_pct=Decimal("0.970"),
            )

        response = self.client.get(
            f"/api/player-stats/?mode=training&role=hitter&start_year=2023&end_year=2025&player_ids={player.id}"
        )

        self.assertEqual(response.status_code, 200)
        windows = response.json()["players"][0]["stat_windows"]
        self.assertEqual([row["contract"]["signing_year"] for row in windows], [2025, 2023])
        window = windows[0]
        self.assertEqual(window["history_start"], 2020)
        self.assertEqual(window["history_end"], 2024)
        self.assertEqual([row["season"] for row in window["stats"]], [2024, 2023, 2022, 2021, 2020])
        self.assertEqual([row["season"] for row in window["advanced_stats"]], [2024, 2023, 2022, 2021, 2020])
        self.assertEqual([row["season"] for row in window["fielding_stats"]], [2024, 2023, 2022, 2021, 2020])

    def test_player_stats_api_returns_only_primary_position_fielding_stats(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Los Angeles Dodgers", mlb_league=Team.MLBLeague.NATIONAL)
        player = Player.objects.create(
            first_name="Will",
            last_name="Smith",
            position="C",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/669257-fielding",
        )
        FieldingStat.objects.create(
            player=player,
            season=2025,
            team_no="LAD",
            team_name="Los Angeles Dodgers",
            mlb_league=Team.MLBLeague.NATIONAL,
            position="C",
            games=112,
            chances=980,
            passed_balls=5,
            caught_stealing=24,
            stolen_bases_allowed=56,
            caught_stealing_pct=Decimal("0.300"),
            fielding_pct=Decimal("0.995"),
        )
        FieldingStat.objects.create(
            player=player,
            season=2025,
            team_no="LAD",
            team_name="Los Angeles Dodgers",
            position="1B",
            games=3,
            chances=18,
            fielding_pct=Decimal("1.000"),
        )

        response = self.client.get(f"/api/player-stats/?role=hitter&player_ids={player.id}")

        self.assertEqual(response.status_code, 200)
        fielding_rows = response.json()["players"][0]["fielding_stats"]
        self.assertEqual(len(fielding_rows), 1)
        self.assertEqual(fielding_rows[0]["position"], "C")
        self.assertEqual(fielding_rows[0]["caught_stealing_pct"], 0.3)

    def test_player_stats_api_returns_selected_pitcher_stats(self):
        nationality = Nationality.objects.create(name="Japan", code="JP")
        team = Team.objects.create(name="Los Angeles Dodgers", mlb_league=Team.MLBLeague.NATIONAL)
        player = Player.objects.create(
            first_name="Shohei",
            last_name="Ohtani",
            position="P",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/660271-stats",
        )
        PitchingStat.objects.create(
            player=player,
            season=2025,
            team_no="LAD",
            team_name="Los Angeles Dodgers",
            mlb_league=Team.MLBLeague.NATIONAL,
            games=20,
            starts=20,
            innings_pitched=Decimal("112.1"),
            wins=10,
            loses=5,
            saves=0,
            era=Decimal("3.180"),
            era_plus=128,
            whip=Decimal("1.050"),
            war=Decimal("3.40"),
            k=150,
        )
        AdvancedPitchingStat.objects.create(
            player=player,
            season=2025,
            team_no="LAD",
            team_name="Los Angeles Dodgers",
            mlb_league=Team.MLBLeague.NATIONAL,
            batters_faced=450,
            babip=Decimal("0.2760"),
            strikeouts_per_nine=Decimal("12.0300"),
            walks_per_nine=Decimal("2.0100"),
            whiff_percentage=Decimal("0.3350"),
            quality_starts=12,
        )
        for index, era in enumerate(("2.000", "3.000", "4.000", "5.000"), start=1):
            comparison_player = Player.objects.create(
                first_name="Comparison",
                last_name=f"Pitcher {index}",
                position="P",
                league="MLB",
                nationality=nationality,
                team=team,
                reference_url=f"mlbstatsapi://player/74000{index}-comparison",
            )
            PitchingStat.objects.create(
                player=comparison_player,
                season=2025,
                team_no="LAD",
                team_name="Los Angeles Dodgers",
                mlb_league=Team.MLBLeague.NATIONAL,
                games=20,
                innings_pitched=Decimal("100.0"),
                era=Decimal(era),
                whip=Decimal("1.200"),
                era_plus=100,
                k=100,
            )

        response = self.client.get(f"/api/player-stats/?role=pitcher&player_ids={player.id}")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["players"][0]["name"], "Shohei Ohtani")
        self.assertEqual(payload["players"][0]["stats"][0]["innings_pitched"], 112.1)
        self.assertEqual(payload["players"][0]["stats"][0]["k"], 150)
        advanced = payload["players"][0]["advanced_stats"][0]
        self.assertEqual(advanced["strikeouts_per_nine"], 12.03)
        self.assertEqual(advanced["whiff_percentage"], 0.335)
        comparison = payload["players"][0]["league_comparisons"][0]
        era_metric = next(metric for metric in comparison["metrics"] if metric["key"] == "era")
        self.assertEqual(era_metric["league_average"], 3.436)
        self.assertEqual(era_metric["pr80"], 2.8)
        comparison_groups = {row["group"] for row in payload["players"][0]["league_comparisons"]}
        self.assertIn("進階投球", comparison_groups)

    def test_player_search_api_filters_by_team_position_and_query(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        royals = Team.objects.create(name="Kansas City Royals", mlb_league=Team.MLBLeague.AMERICAN)
        dodgers = Team.objects.create(name="Los Angeles Dodgers", mlb_league=Team.MLBLeague.NATIONAL)
        Player.objects.create(
            first_name="Bobby",
            last_name="Witt Jr.",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=royals,
            reference_url="mlbstatsapi://player/677951-query",
        )
        Player.objects.create(
            first_name="Will",
            last_name="Smith",
            position="C",
            league="MLB",
            nationality=nationality,
            team=dodgers,
            reference_url="mlbstatsapi://player/669257-query",
        )

        response = self.client.get(
            f"/api/player-search/?q=Bobby&team_id={royals.id}&position=SS&mlb_league=AL"
        )

        self.assertEqual(response.status_code, 200)
        players = response.json()["players"]
        self.assertEqual(len(players), 1)
        self.assertEqual(players[0]["name"], "Bobby Witt Jr.")
        self.assertEqual(players[0]["mlb_league_label"], "美國聯盟")

    def test_player_search_api_filters_by_historical_status(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Kansas City Royals")
        Player.objects.create(
            first_name="Active",
            last_name="Shortstop",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            career_status=Player.CareerStatus.ACTIVE,
            reference_url="mlbstatsapi://player/710001-status",
        )
        Player.objects.create(
            first_name="Former",
            last_name="Shortstop",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            career_status=Player.CareerStatus.HISTORICAL,
            reference_url="mlbstatsapi://player/710002-status",
        )

        response = self.client.get("/api/player-search/?position=SS&career_status=HISTORICAL")

        self.assertEqual(response.status_code, 200)
        players = response.json()["players"]
        self.assertEqual([player["name"] for player in players], ["Former Shortstop"])
        self.assertEqual(players[0]["career_status_label"], "歷史球員")

    def test_player_filter_options_api_returns_mlb_teams_and_positions(self):
        nationality = Nationality.objects.create(name="United States", code="US")
        team = Team.objects.create(name="Kansas City Royals")
        Player.objects.create(
            first_name="Bobby",
            last_name="Witt Jr.",
            position="SS",
            league="MLB",
            nationality=nationality,
            team=team,
            reference_url="mlbstatsapi://player/677951-options",
        )

        response = self.client.get("/api/player-filter-options/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn({"id": team.id, "name": "Kansas City Royals"}, payload["teams"])
        self.assertIn({"value": "SS", "label": "Shortstop"}, payload["positions"])

    def test_training_dashboard_sets_csrf_cookie(self):
        client = Client(enforce_csrf_checks=True)

        response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("csrftoken", response.cookies)
        content = response.content.decode()
        self.assertIn("Feature 重要度", content)
        self.assertIn('id="trainingPosition"', content)
        self.assertIn('id="trainingCareerStatus"', content)
        self.assertIn('id="queryCareerStatus"', content)
        self.assertIn('id="trainingMlbLeague"', content)
        self.assertIn('id="queryMlbLeague"', content)
        self.assertIn('data-comparison-mode="average"', content)
        self.assertIn('data-comparison-mode="pr80"', content)
        self.assertIn("年度守備成績", content)
        self.assertIn("overflow-x: scroll", content)
        self.assertIn("previewPageSize: 2", content)
        self.assertIn("查看更多（另", content)
        self.assertIn('data-toggle-windows="${player.id}"', content)
        self.assertIn("expandedYears: false", content)
        self.assertIn("expandedComparisons: false", content)
        self.assertIn("查看更多年度（另", content)
        self.assertIn("查看更多聯盟比較（另", content)
        self.assertIn("較大的預測誤差", content)
        self.assertNotIn("Feature 解讀", content)
        self.assertNotIn("大錯", content)

    def test_train_api_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)

        response = client.post(
            "/api/train-salary-model/",
            data="{}",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 403)

    def test_train_api_validates_year_input_with_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get("/")
        token = response.cookies["csrftoken"].value

        response = client.post(
            "/api/train-salary-model/",
            data='{"role":"hitter","player_ids":[],"features":["ops"],"start_year":"bad","end_year":2026}',
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "start_year and end_year must be numbers")
