from django.apps import AppConfig


class GoogleSheetsConfig(AppConfig):
    """Google 試算表串接層（sheets-question-import design D1）：沒有畫面，不依賴 questions。"""

    name = "google_sheets"
    verbose_name = "Google 試算表串接"
