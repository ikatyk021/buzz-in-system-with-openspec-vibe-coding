from django.urls import path

from . import views

urlpatterns = [
    path("teacher/groups/count/", views.group_count, name="group_count"),
    path("teacher/groups/assign/", views.group_assign, name="group_assign"),
    path("student/", views.student_home, name="student_home"),
    path("student/group/", views.student_group_select, name="student_group_select"),
]
