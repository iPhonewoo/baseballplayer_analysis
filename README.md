# Baseball Player Analysis

這是一個 Django 專案，用來整理棒球球員資料、年度成績、合約薪資資料，並用機器學習建立 MLB 合約薪資預測模型。

目前保留的資料來源以穩定可維護為原則：

- MLB 年度成績使用官方 StatsAPI。
- CPBL 球員與成績使用 CPBL 官網資料。
- MLB 合約資料使用可解析的公開 HTML 合約表，目前保留 Spotrac contracts 與 Spotrac free-agents preset。
- 已移除 Baseball-Reference 球員頁爬蟲、pybaseball/FanGraphs 匯入、國籍 repair 工具、早期假資料匯入工具，以及已確認爬不到資料的 Spotrac extensions preset。

## 專案結構

## Management Commands

### `baseball_data/management/commands/sync_mlb_players.py`

同步 MLB 官方 StatsAPI 的球員與年度成績。會建立或更新 `Player`、`Team`、`Nationality`，保存球員生日、主要守位、現役狀態，以及一般打擊、投球、守備與兩種進階成績各自所屬年度球隊的 AL／NL。

### `baseball_data/management/commands/import_cpbl_players.py`

從 CPBL 官網匯入球員資料，可同步匯入打擊、投球與守備年度成績。主要寫入 `Player`、`Team`、`Nationality`、`BattingStat`、`PitchingStat`、`FieldingStat`。

### `baseball_data/management/commands/sync_contract_salaries.py`

同步合約資料的統一指令。使用內建 Spotrac MLB contracts 或 free-agents 來源取得公開合約列表，輸出標準 CSV，也可直接或事後將 CSV 寫入 `ContractSalary`。

### `baseball_data/management/commands/recalculate_advanced_stats.py`

依資料庫內既有年度成績重算 `ops_plus` 與 `era_plus`，讓前端與薪資模型可以直接使用進階數據。

## Crawler / Fetch Modules

### `baseball_data/crawler/fetch_mlb_statsapi.py`

MLB 官方 StatsAPI 匯入器。負責抓取 `season` 一般年度成績、`seasonAdvanced` 進階年度成績，以及球員生日、主要守位、`active` 狀態與每筆年度成績的球隊所屬聯盟，並以 `update_or_create` 寫入 Django models，因此重跑會更新既有資料而不會新增重複列。

### `baseball_data/crawler/fetch_cpbl_players.py`

CPBL 球員與成績爬蟲。負責解析 CPBL 球隊頁、球員資料與年度打擊、投球、守備資料。

### `baseball_data/crawler/fetch_contract_salaries.py`

合約薪資資料的核心 parser 與 importer。負責解析公開 HTML table、處理金額與年限欄位、輸出 CSV，並將 CSV 或球員合約頁資料匯入 `ContractSalary`。

### `baseball_data/crawler/utils.py`

爬蟲共用工具，負責國籍代碼、`Nationality` 建立、短代碼截斷等共用邏輯。

## Machine Learning

### `baseball_data/ml/training.py`

薪資模型訓練邏輯。使用 `ContractSalary` 作為樣本，以合約年前五年的球員成績建立 feature，並用 `RandomForestRegressor` 預測合約總值、合約年限與年均值。

主要功能：

- 依投手或野手提供可選 feature。
- 支援簽約年年齡、年均出賽量、年均打數、守備率、捕手阻殺率與守位類別 feature。
- 打者可使用官方進階數據 BABIP、ISO、P/PA、BB/PA、K/PA、HR/PA 與 BB/K。
- 投手可使用被打 BABIP、被 OBP/SLG/OPS、K/9、BB/9、HR/9、H/9、K/BB、K-BB%、Whiff%、好球率、每局用球與優質先發。
- Feature 清單會依守位調整：捕手提供阻殺率、其他守位不提供阻殺率、DH 不提供守備 feature。
- 建立訓練資料集。
- 訓練隨機森林模型。
- 回傳 R2、MAE、RMSE、feature importance 與訓練建議。

目前限制：

- StatsAPI 不提供 WAR，因此 WAR 仍需要其他穩定來源補足後才會更有分析價值。
- `ops_plus` 與 `era_plus` 會依現有資料庫成績重算；目前沒有球場因子，因此是聯盟校正版，不含球場校正。
- 年齡由 `Player.birth_date` 與簽約年推算，不另外保存固定年齡欄位。
- 合約資料量仍偏少，模型結果目前較適合當原型分析，不適合直接視為正式估價。

### `baseball_data/ml/advanced_stats.py`

進階數據重算邏輯。依年度聯盟平均 OBP、SLG 與 ERA 計算 `ops_plus`、`era_plus`。

## Web / API

### `baseball_data/views.py`

提供訓練模型頁面與 API。前端可以依守位、現役／歷史狀態及美國／國家聯盟選擇已有合約的球員；球員查詢也支援相同篩選。同年度多球隊成績會彙總成一列，並可切換查看同年度、同聯盟的一般、進階與守備數據平均值或 PR80。PR80 代表表現前 20% 的門檻，ERA、WHIP 等越低越好的指標使用第 20 百分位。

主要 API：

- `/api/features/`：回傳投手或野手可使用的 feature。
- `/api/contract-players/`：回傳已有合約資料的球員。
- `/api/train-salary-model/`：訓練薪資模型並回傳結果。

### `baseball_data/templates/baseball_data/training_dashboard.html`

模型訓練前端頁面。提供角色切換、球員選擇、feature 選擇、訓練結果、指標解釋、模型建議與可水平捲動的球員成績表；訓練預覽每頁顯示兩位球員，並可展開查看較早的簽約範圍。球員查詢預設顯示最新三年成績與最新一年聯盟比較，其餘年度可用按鈕展開。

## Models 資料結構

### `Nationality`

檔案：`baseball_data/models/nationality.py`

用途：保存國籍資料。

主要欄位：

- `name`：國籍名稱。
- `code`：國籍代碼。
- `batting_avg`：預留統計欄位。
- `pitching_era`：預留統計欄位。

### `Team`

檔案：`baseball_data/models/team.py`

用途：保存球隊資料。

主要欄位：

- `name`：球隊名稱。
- `mlb_id`：MLB 官方球隊 ID。
- `mlb_league`：MLB 球隊所屬聯盟，分為 `AL`、`NL`、`UNKNOWN`。
- `city`：城市。
- `nationality`：球隊所屬國籍。

### `Player`

檔案：`baseball_data/models/player.py`

用途：保存球員基本資料。

主要欄位：

- `first_name`：名字。
- `last_name`：姓氏或中文姓名。
- `position`：守備位置。
- `team`：目前球隊。
- `nationality`：國籍。
- `birth_date`：生日，薪資模型會用它推算簽約年年齡。
- `career_status`：球員狀態，分為 `ACTIVE`、`HISTORICAL`、`UNKNOWN`；舊資料預設為 `UNKNOWN`，重新同步 MLB profile 後更新。
- `reference_url`：資料來源識別。
- `league`：所屬聯盟。

### `BattingStat`

檔案：`baseball_data/models/batting.py`

用途：保存年度打擊成績。

主要欄位：

- `player`：球員。
- `season`：年度。
- `team_name`、`team_no`：球隊資訊。
- `mlb_league`：該年度成績所屬的美國聯盟或國家聯盟。
- `games`、`plate_appearances`、`at_bats`：出賽與打席資料。
- `runs`、`hits`、`double`、`triple`、`hrs`、`total_bases`：打擊結果。
- `rbi`、`walks`、`k`、`stolen_bases`、`caught_stealing`：進攻統計。
- `avg`、`obp`、`slg`、`ops`：比率數據。
- `ops_plus`、`war`：進階數據欄位。
- `raw_data`：原始資料。

唯一鍵：`player`、`season`、`team_no`。

### `PitchingStat`

檔案：`baseball_data/models/pitching.py`

用途：保存年度投球成績。

主要欄位：

- `player`：球員。
- `season`：年度。
- `team_name`、`team_no`：球隊資訊。
- `mlb_league`：該年度成績所屬的美國聯盟或國家聯盟。
- `games`、`starts`、`relief_appearances`：出賽型態。
- `wins`、`loses`、`saves`、`holds`：勝敗與救援資料。
- `innings_pitched`、`batters_faced`、`pitch_count`：投球量。
- `hits_allowed`、`homeruns_allowed`、`runs`、`earned_runs`：被打擊與失分。
- `k`、`walks`、`intentional_walks`、`hit_by_pitch`：三振與保送。
- `era`、`whip`、`avg_allowed`：比率數據。
- `era_plus`、`war`：進階數據欄位。
- `raw_data`：原始資料。

唯一鍵：`player`、`season`、`team_no`。

### `AdvancedBattingStat`

檔案：`baseball_data/models/advanced_batting.py`

用途：保存 MLB StatsAPI `seasonAdvanced` 的年度打者進階數據。

主要欄位：該年度成績所屬的 `mlb_league`、BABIP、ISO、揮棒數、揮空數、每打席用球數、BB/PA、K/PA、HR/PA、BB/K、滾地球與飛球等擊球型態資料。

唯一鍵：`player`、`season`、`team_no`。

### `AdvancedPitchingStat`

檔案：`baseball_data/models/advanced_pitching.py`

用途：保存 MLB StatsAPI `seasonAdvanced` 的年度投手進階數據。

主要欄位：該年度成績所屬的 `mlb_league`、BABIP、被上壘率、被長打率、被 OPS、K/9、BB/9、HR/9、H/9、K/BB、K-BB%、Whiff%、好球率、每局用球、優質先發與承接跑者資料。

唯一鍵：`player`、`season`、`team_no`。

### `FieldingStat`

檔案：`baseball_data/models/fielding.py`

用途：保存年度守備成績。

主要欄位：

- `player`：球員。
- `season`：年度。
- `team_name`、`team_no`：球隊資訊。
- `mlb_league`：該年度守備成績所屬的美國聯盟或國家聯盟。
- `position`：守備位置。
- `games`、`total_year_games`：出賽資料。
- `chances`、`putouts`、`assists`、`errors`：守備機會與結果。
- `double_plays`、`triple_plays`：雙殺與三殺。
- `passed_balls`、`caught_stealing`、`stolen_bases_allowed`、`caught_stealing_pct`：捕手相關數據。
- `fielding_pct`：守備率。
- `caught_stealing_pct`：捕手阻殺率。
- `raw_data`：原始資料。

唯一鍵：`player`、`season`、`team_no`、`position`。

### `ContractSalary`

檔案：`baseball_data/models/contract.py`

用途：保存合約薪資資料，也是薪資模型的 target 來源。

主要欄位：

- `player`：球員。
- `season`：合約球季。
- `signing_year`：簽約年。
- `contract_start_year`、`contract_end_year`：合約起訖年。
- `team`：簽約球隊。
- `salary`：年度薪資或 AAV fallback。
- `total_value`：合約總值。
- `contract_years`：合約年限。
- `annual_average_value`：年均值。
- `currency`：幣別。
- `contract_type`：合約類型。
- `source_url`：資料來源。
- `raw_data`：原始資料。

唯一鍵：`player`、`season`、`team`。

### `Game`

檔案：`baseball_data/models/game.py`

用途：保存比賽資料，目前不是薪資模型主要資料來源。

主要欄位：

- `date`：比賽日期。
- `home_team`、`away_team`：主客隊。
- `venue`：場地。
- `home_team_score`、`away_team_score`：比分。
- `home_team_k`、`away_team_k`：三振數。
- `home_team_hr`、`away_team_hr`：全壘打數。

## 目前狀態

目前專案保留的資料流偏向穩定與可測試。MLB 成績資料可透過 StatsAPI 穩定匯入，但進階數據仍不足；合約資料可匯入合約總值、年限與 AAV，但公開來源資料量仍有限。後續若要提升模型可信度，最重要的是找到穩定、可大量取得、且明確提供合約總值與年限的公開資料來源。
