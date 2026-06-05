"""
Django command：覆寫本專案開發伺服器的預設 port。

用途：
- 讓 python manage.py runserver 預設使用 8002。
- 仍可用 python manage.py runserver 8000 手動指定其他 port。
"""

from django.contrib.staticfiles.management.commands.runserver import Command as StaticfilesRunserverCommand


class Command(StaticfilesRunserverCommand):
    """
    功能：設定 Django 開發伺服器預設 port。
    目的：讓本專案啟動時預設 host 在 http://127.0.0.1:8002/。
    """

    default_port = "8002"
