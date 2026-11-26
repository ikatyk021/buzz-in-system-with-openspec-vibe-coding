from django.urls import path

from . import views

urlpatterns = [
    path("teacher/questions/", views.teacher_questions, name="teacher_questions"),
    path("teacher/questions/read/", views.read_sheet, name="question_read"),
    path(
        "teacher/questions/drafts/<uuid:draft_id>/annotations/",
        views.save_draft_annotations,
        name="question_draft_annotations",
    ),
    path("teacher/questions/drafts/<uuid:draft_id>/preview/", views.draft_preview, name="question_draft_preview"),
    path("teacher/questions/drafts/<uuid:draft_id>/confirm/", views.draft_confirm, name="question_draft_confirm"),
    path("teacher/questions/reimport/", views.question_set_reimport, name="question_set_reimport"),
    path("teacher/questions/clear/", views.question_set_clear, name="question_set_clear"),
    # Google 授權回呼網址固定為 /teacher/google/callback/（foundation-auth-groups design D1）
    path("teacher/google/connect/", views.google_connect, name="google_connect"),
    path("teacher/google/callback/", views.google_callback, name="google_callback"),
    path("teacher/google/disconnect/", views.google_disconnect, name="google_disconnect"),
]
