from django.urls import path

from . import views

urlpatterns = [
    # 老師主頁「搶答活動」：URL 名稱沿用 teacher_activity（design D1）
    path("teacher/", views.teacher_activity, name="teacher_activity"),
    path("teacher/activity/state/", views.teacher_state, name="activity_teacher_state"),
    path("teacher/activity/start/", views.teacher_start, name="activity_start"),
    path("teacher/activity/open/", views.teacher_open, name="activity_open"),
    path("teacher/activity/reopen/", views.teacher_reopen, name="activity_reopen"),
    path("teacher/activity/close/", views.teacher_close, name="activity_close"),
    path("teacher/activity/back-to-waiting/", views.teacher_back_to_waiting, name="activity_back_to_waiting"),
    path("teacher/activity/end/", views.teacher_end, name="activity_end"),
    path(
        "teacher/activity/questions/<int:question_id>/result/",
        views.teacher_question_result,
        name="activity_question_result",
    ),
    path("student/buzzer/", views.student_buzzer, name="student_buzzer"),
    path("student/buzzer/state/", views.student_state, name="student_buzzer_state"),
    path("student/buzzer/submit/", views.student_submit, name="student_buzzer_submit"),
]
