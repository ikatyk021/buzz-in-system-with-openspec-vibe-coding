from django.urls import path

from . import views

urlpatterns = [
    path("teacher/activity/writeback/preview/", views.writeback_preview, name="writeback_preview"),
    path("teacher/activity/writeback/confirm/", views.writeback_confirm, name="writeback_confirm"),
    path("teacher/activity/export.csv", views.export_csv, name="export_csv"),
]
