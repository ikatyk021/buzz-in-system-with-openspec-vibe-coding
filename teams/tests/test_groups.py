"""group-management spec，以及 teacher-navigation「學生管理畫面」的兩區塊連動（tasks 7.1–7.5）。"""

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import User
from core.testing import (
    create_student,
    create_teacher,
    get_group_count,
    login_student,
    login_teacher,
    set_group_count,
)
from teams.models import GroupSettings


class GroupSettingsMigrationTests(TestCase):
    def test_single_row_with_zero_groups(self):
        self.assertEqual(list(GroupSettings.objects.values_list("id", "group_count")), [(1, 0)])


class GroupCountTests(TestCase):
    def setUp(self):
        create_teacher()
        login_teacher(self.client)

    def set_count(self, value):
        return self.client.post(reverse("group_count"), {"group_count": value})

    def test_set_group_count(self):
        response = self.set_count("4")
        self.assertRedirects(response, reverse("student_manage"))
        self.assertEqual(get_group_count(), 4)
        create_student()
        student = Client()
        login_student(student)
        html = student.get(reverse("student_home")).content.decode()
        for n in range(1, 5):
            self.assertIn(f"第 {n} 組", html)
        self.assertNotIn("第 5 組", html)

    def test_invalid_counts_are_rejected(self):
        set_group_count(3)
        for bad in ("-1", "51", "2.5", "", "abc", " "):
            response = self.set_count(bad)
            self.assertContains(response, "組數必須是 0–50 的整數", status_code=400)
            self.assertContains(response, "請輸入 0 到 50 之間的整數", status_code=400)
        self.assertEqual(get_group_count(), 3)

    def test_boundaries_are_accepted(self):
        self.assertEqual(self.set_count("50").status_code, 302)
        self.assertEqual(get_group_count(), 50)
        self.assertEqual(self.set_count("0").status_code, 302)
        self.assertEqual(get_group_count(), 0)

    def test_cannot_remove_group_with_members(self):
        set_group_count(4)
        create_student("B1103", "王小明", group=4)
        response = self.set_count("3")
        self.assertContains(response, "第 4 組仍有成員，無法將組數調降為 3", status_code=409)
        self.assertContains(response, "第 4 組：B1103 王小明", status_code=409)
        self.assertContains(response, "請先將這些學生移到其他組或改回未分配", status_code=409)
        self.assertEqual(get_group_count(), 4)

    def test_remove_empty_group(self):
        set_group_count(4)
        create_student("B1103", "王小明", group=2)
        self.assertEqual(self.set_count("3").status_code, 302)
        self.assertEqual(get_group_count(), 3)

    def test_zero_only_when_everyone_unassigned(self):
        set_group_count(2)
        student = create_student(group=1)
        self.assertEqual(self.set_count("0").status_code, 409)
        student.group_number = None
        student.save()
        self.assertEqual(self.set_count("0").status_code, 302)


class AssignAndOverviewTests(TestCase):
    def setUp(self):
        create_teacher()
        login_teacher(self.client)
        set_group_count(3)

    def assign(self, account, group):
        return self.client.post(reverse("group_assign"), {"account": account, "group": group})

    def test_move_student_between_groups(self):
        create_student("B1101", "學生甲", group=1)
        response = self.assign("B1101", "2")
        self.assertRedirects(response, reverse("student_manage"), fetch_redirect_response=False)
        self.assertEqual(User.objects.get(account="B1101").group_number, 2)
        self.assertContains(self.client.get(reverse("student_manage")), "已將 B1101 學生甲 改為第 2 組")

    def test_unassign_then_student_can_choose_again(self):
        create_student("B1102", "學生乙", group=2)
        self.assign("B1102", "")
        self.assertIsNone(User.objects.get(account="B1102").group_number)
        html = self.client.get(reverse("student_manage")).content.decode()
        unassigned_block = html.split("未分組（", 1)[1]
        self.assertIn("B1102", unassigned_block)
        student = Client()
        login_student(student, "B1102")
        response = student.post(reverse("student_group_select"), {"group": "3"})
        self.assertRedirects(response, reverse("student_home"))
        self.assertEqual(User.objects.get(account="B1102").group_number, 3)

    def test_assign_outside_range(self):
        create_student("B1101", "學生甲")
        response = self.assign("B1101", "4")
        self.assertContains(response, "可選範圍為 1–3", status_code=400)
        self.assertIsNone(User.objects.get(account="B1101").group_number)

    def test_assign_unknown_student(self):
        response = self.assign("NOBODY01", "1")
        self.assertContains(response, "找不到學號 NOBODY01 的學生", status_code=404)

    def test_overview_counts(self):
        create_student("B1101", "學生甲", group=1)
        create_student("B1102", "學生乙", group=1)
        create_student("B1103", "學生丙", group=2)
        create_student("B1104", "學生丁")
        html = self.client.get(reverse("student_manage")).content.decode()
        positions = [html.index(f"第 {n} 組（{c} 人）") for n, c in ((1, 2), (2, 1), (3, 0))]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("未分組（1 人）", html)
        self.assertIn("目前沒有成員", html)

    def test_new_student_immediately_assignable(self):
        self.client.post(reverse("student_create"), {"student_id": "B1103", "name": "王小明"})
        html = self.client.get(reverse("student_manage")).content.decode()
        self.assertIn('<select class="select" id="assign-B1103" name="group">', html)

    def test_assignment_updates_student_list(self):
        create_student("B1103", "王小明")
        self.assign("B1103", "2")
        html = self.client.get(reverse("student_manage")).content.decode()
        list_part = html.split("學生清單", 1)[1].split("組別管理", 1)[0]
        self.assertIn("第 2 組", list_part)


class StudentSelfSelectTests(TestCase):
    def setUp(self):
        self.student = create_student()
        login_student(self.client)

    def choose(self, group):
        return self.client.post(reverse("student_group_select"), {"group": group})

    def test_groups_not_open(self):
        html = self.client.get(reverse("student_home")).content.decode()
        self.assertIn("老師尚未開放分組", html)
        self.assertNotIn(reverse("student_group_select"), html)
        response = self.choose("1")
        self.assertContains(response, "老師尚未開放分組", status_code=409)

    def test_unassigned_student_sees_choices(self):
        set_group_count(4)
        html = self.client.get(reverse("student_home")).content.decode()
        self.assertIn("尚未分組", html)
        self.assertEqual(html.count('name="group" value='), 4)

    def test_choose_group(self):
        set_group_count(5)
        response = self.choose("3")
        self.assertRedirects(response, reverse("student_home"))
        html = self.client.get(reverse("student_home")).content.decode()
        self.assertIn("你在第 3 組", html)
        self.assertNotIn(reverse("student_group_select"), html)

    def test_cannot_change_after_assigned(self):
        set_group_count(5)
        self.choose("3")
        response = self.choose("4")
        self.assertContains(response, "你已分組，如需更換請洽老師", status_code=409)
        self.student.refresh_from_db()
        self.assertEqual(self.student.group_number, 3)

    def test_invalid_choice(self):
        set_group_count(5)
        for bad in ("6", "0", "abc", "", "2.5"):
            response = self.choose(bad)
            self.assertContains(response, "可選範圍為 1–5", status_code=400)
        self.student.refresh_from_db()
        self.assertIsNone(self.student.group_number)

    def test_teacher_assigned_first(self):
        set_group_count(5)
        User.objects.filter(pk=self.student.pk).update(group_number=2)
        response = self.choose("3")
        self.assertContains(response, "你已分組，如需更換請洽老師", status_code=409)
        self.assertContains(response, "你目前在第 2 組", status_code=409)
        self.assertContains(response, "你在第 2 組", status_code=409)
        self.student.refresh_from_db()
        self.assertEqual(self.student.group_number, 2)

    def test_count_change_applies_on_next_load(self):
        set_group_count(2)
        set_group_count(5)
        html = self.client.get(reverse("student_home")).content.decode()
        self.assertEqual(html.count('name="group" value='), 5)
