from django.apps import AppConfig


class ResultsConfig(AppConfig):
    """搶答結果的寫回與匯出：寫回 Google 試算表、匯出結果 CSV（sheets-writeback-csv-export design D1）。"""

    name = "results"
    verbose_name = "結果寫回與匯出"
