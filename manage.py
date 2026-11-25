#!/usr/bin/env python
"""Django 管理指令入口。

`python manage.py test` 預設使用 `buzzer.settings_test`：測試所需的密碼與金鑰
都在執行時隨機產生，不需要 `.env`（design D4、D11）。
"""
import os
import sys


def main():
    if sys.argv[1:2] == ["test"]:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "buzzer.settings_test")
    else:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "buzzer.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "找不到 Django。請先啟用虛擬環境並執行 `pip install -r requirements.txt`。"
        ) from exc

    from buzzer.config import ConfigError

    try:
        execute_from_command_line(sys.argv)
    except ConfigError as exc:
        # 啟動設定不合格：只顯示設定名稱與規則（不含任何設定值），不印出堆疊追蹤。
        print(exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
