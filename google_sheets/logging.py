"""遮蔽請求紀錄中的 OAuth 參數（design D4；app-foundation spec「機敏資料只來自環境變數且不外洩」）。

`runserver` 的請求紀錄（logger `django.server`）會印出完整網址，而 Google 導回的
`/teacher/google/callback/?state=…&code=…` 帶有授權碼。這個過濾器把 `code`、`state` 的值換成 `[已遮蔽]`。
"""

import logging
import re

REDACTED = "[已遮蔽]"
_PARAM = re.compile(r"([?&](?:code|state)=)[^&\s\"']*")


def redact(text: str) -> str:
    return _PARAM.sub(lambda m: m.group(1) + REDACTED, text)


class RedactOAuthParams(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True
