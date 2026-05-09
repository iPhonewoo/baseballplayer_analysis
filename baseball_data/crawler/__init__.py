"""
Crawler package for collecting baseball data.

這個資料夾放「資料抓取與匯入邏輯」，通常不直接從命令列執行。
正式執行入口在 baseball_data/management/commands/，也就是透過
`python manage.py ...` 呼叫 crawler 裡的函式。

主要資料流：
python manage.py import_cpbl_players --with-stats
python manage.py import_mlb_players --since-year 2020
python manage.py import_mlb_stats --start-year 2020
python manage.py import_mlb_contract_salaries --start-year 1985 --end-year 2016
"""
