from django.urls import path

from . import views

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("account/password/", views.password_change, name="password_change"),
    path("teacher/students/", views.student_manage, name="student_manage"),
    path("teacher/students/create/", views.student_create, name="student_create"),
    path(
        "teacher/students/<str:account>/reset-password/",
        views.student_reset_password,
        name="student_reset_password",
    ),
]
