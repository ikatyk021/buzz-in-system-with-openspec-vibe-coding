"""輪詢不算使用者操作（user-auth spec「閒置逾時」、buzzer-activity-core design D10）。

設定中的 `SESSION_SAVE_EVERY_REQUEST = True` 讓每次請求都重新計算閒置時間。搶答頁與搶答活動頁
每 0.5 秒自動輪詢，若照常儲存 session，畫面開著就永遠不會閒置逾時，而且每次輪詢都要寫資料庫。
被 `core.permissions.poll_endpoint` 標記為輪詢的請求，在回應階段完全略過 session 的儲存與
cookie 的重設，其餘請求與 Django 原生的 SessionMiddleware 相同。
"""

from django.contrib.sessions.middleware import SessionMiddleware as DjangoSessionMiddleware

POLL_ATTR = "is_poll"


def mark_poll(request) -> None:
    setattr(request, POLL_ATTR, True)


class SessionMiddleware(DjangoSessionMiddleware):
    def process_response(self, request, response):
        if getattr(request, POLL_ATTR, False):
            return response
        return super().process_response(request, response)
