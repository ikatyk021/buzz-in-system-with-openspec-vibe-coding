from django.core.management.base import BaseCommand, CommandError

from accounts.models import User
from accounts.services import ensure_teacher


class Command(BaseCommand):
    help = (
        "依環境變數 TEACHER_ACCOUNT／TEACHER_INITIAL_PASSWORD 建立老師帳號；"
        "帳號已存在時不修改任何資料（不會覆蓋改過的密碼）。"
    )

    def handle(self, *args, **options):
        teacher, created = ensure_teacher()
        if teacher.role != User.Role.TEACHER:
            raise CommandError(
                f"帳號 {teacher.account} 已是學生帳號，請在 .env 把 TEACHER_ACCOUNT 改成其他名稱。"
            )
        if created:
            self.stdout.write(self.style.SUCCESS(f"已建立老師帳號 {teacher.account}"))
        else:
            self.stdout.write(f"老師帳號 {teacher.account} 已存在，未做任何修改。")
