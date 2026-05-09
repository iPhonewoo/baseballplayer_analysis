"""
Django management commands for baseball data import tasks.

這個資料夾的檔案是正式命令列入口，使用方式都是：
python manage.py <command_name> [options]

常用命令：
python manage.py import_cpbl_players --with-stats
python manage.py import_mlb_players --since-year 2020
python manage.py import_mlb_stats --start-year 2020
python manage.py import_mlb_contract_salaries --start-year 1985 --end-year 2016
python manage.py repair_mlb_nationalities --limit 20
"""
