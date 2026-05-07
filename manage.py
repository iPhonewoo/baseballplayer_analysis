#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def main():
    """
    功能：啟動 Django 命令列管理工具。
    目的：設定專案環境並執行使用者輸入的 manage.py 指令。
    """
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'BaseballDataAnalysis.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
