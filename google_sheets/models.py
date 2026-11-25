"""Google 授權的保存（design D3、D4；SpecKit data-model §1.1、§1.2）。授權資訊一律加密後才存入。"""

from django.conf import settings
from django.db import models


class GoogleConnection(models.Model):
    """老師的 Google 帳號連結。每位老師最多一筆；中斷連結＝刪除資料列。"""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, related_name="google_connection"
    )
    google_email = models.CharField(max_length=320)
    refresh_token_enc = models.TextField()
    access_token_enc = models.TextField(null=True, blank=True)
    access_token_expires_at = models.DateTimeField(null=True, blank=True)
    scopes = models.TextField()
    connected_at = models.DateTimeField()
    last_used_at = models.DateTimeField()

    class Meta:
        db_table = "google_connections"

    def __str__(self):
        return f"GoogleConnection({self.user_id})"


class OAuthState(models.Model):
    """進行中的授權請求：10 分鐘內有效，回呼時取出即刪除（只能用一次）。"""

    state = models.CharField(max_length=64, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    # 發起授權的 session（存 SHA-256，不存明文 session key）
    session_hash = models.CharField(max_length=64)
    code_verifier_enc = models.TextField()
    redirect_uri = models.TextField()
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        db_table = "oauth_states"

    def __str__(self):
        return "OAuthState"
