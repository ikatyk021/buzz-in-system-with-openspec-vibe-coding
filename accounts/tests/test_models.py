"""User 模型與老師初始化（tasks 4.1、4.2；user-auth spec「老師帳號初始化」）。"""

from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from accounts.models import User
from core.testing import create_student


class UserModelTests(TestCase):
    def test_account_is_trimmed_and_uppercased(self):
        student = create_student(account="  b1103 ")
        self.assertEqual(student.account, "B1103")
        self.assertEqual(User.objects.get_by_natural_key(" b1103").pk, student.pk)

    def test_teacher_cannot_have_group(self):
        teacher = User.objects.create_user("teacher", "老師", User.Role.TEACHER, "x" * 10)
        teacher.group_number = 1
        with self.assertRaises(IntegrityError), transaction.atomic():
            teacher.save()

    def test_group_number_must_be_positive(self):
        student = create_student()
        student.group_number = 0
        with self.assertRaises(IntegrityError), transaction.atomic():
            student.save()

    def test_account_is_unique_regardless_of_case(self):
        create_student(account="B1103")
        with self.assertRaises(IntegrityError), transaction.atomic():
            create_student(account="b1103")


class InitTeacherCommandTests(TestCase):
    def run_command(self):
        out = StringIO()
        call_command("init_teacher", stdout=out)
        return out.getvalue()

    def test_first_initialization(self):
        output = self.run_command()
        teacher = User.objects.get(account="TEACHER")
        self.assertEqual(teacher.role, User.Role.TEACHER)
        self.assertEqual(teacher.display_name, "老師")
        self.assertTrue(teacher.check_password(settings.TEACHER_INITIAL_PASSWORD))
        self.assertIn("已建立老師帳號 TEACHER", output)
        self.assertNotIn(settings.TEACHER_INITIAL_PASSWORD, output)

    def test_changed_password_is_never_overwritten(self):
        self.run_command()
        teacher = User.objects.get(account="TEACHER")
        teacher.set_password("my-new-password")
        teacher.save()
        output = self.run_command()
        teacher.refresh_from_db()
        self.assertTrue(teacher.check_password("my-new-password"))
        self.assertIn("已存在", output)
        self.assertEqual(User.objects.filter(role=User.Role.TEACHER).count(), 1)

    @override_settings(TEACHER_ACCOUNT="prof01")
    def test_custom_teacher_account(self):
        self.run_command()
        self.assertTrue(User.objects.filter(account="PROF01", role=User.Role.TEACHER).exists())
