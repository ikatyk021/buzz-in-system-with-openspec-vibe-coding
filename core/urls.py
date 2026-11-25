from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("teacher/", views.teacher_activity, name="teacher_activity"),
    path("teacher/questions/", views.teacher_questions, name="teacher_questions"),
]
