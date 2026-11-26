"""`runserver`：伺服器行程開始接受請求之前先執行重新啟動恢復（activity-extras design D4）。

`inner_run()` 只在真正提供服務的行程執行：自動重新載入時是子行程（每次修改程式碼都會產生新的子行程，
視為重新啟動），`--noreload` 時是唯一的行程；自動重新載入的父行程只監看檔案，不會執行。
`migrate`、`test`、`shell`、`check` 等其他指令都不會執行這裡，因此不會誤觸發。

繼承 staticfiles 的 `runserver`，保留開發時提供靜態檔的行為；`INSTALLED_APPS` 中 `activities`
必須排在 `django.contrib.staticfiles` 之前，Django 才會使用這個指令。
"""

from django.contrib.staticfiles.management.commands.runserver import Command as StaticfilesRunserverCommand
from django.db import DatabaseError, connection

from activities import recovery


class Command(StaticfilesRunserverCommand):
    def inner_run(self, *args, **options):
        self.recover_after_restart()
        super().inner_run(*args, **options)

    def recover_after_restart(self):
        try:
            result = recovery.recover_after_restart()
        except DatabaseError:
            # 資料表尚未建立（還沒 migrate）：略過，讓 runserver 照常提示尚未套用的 migration
            return
        finally:
            connection.close()
        if result is not None:
            self.stdout.write(self.style.WARNING(result.notice))
