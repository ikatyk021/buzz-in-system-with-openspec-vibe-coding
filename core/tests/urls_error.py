"""只在測試中使用的網址：觸發非預期錯誤，用來檢查 500 頁不洩漏內部細節。"""

from django.urls import include, path


def boom(request):
    raise RuntimeError("internal detail that must not leak")


urlpatterns = [
    path("boom/", boom),
    path("", include("buzzer.urls")),
]
