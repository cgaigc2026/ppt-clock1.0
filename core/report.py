"""向网站上报授权使用情况：启动次数与最近在线。

只在后台运行，失败静默——网络不通不能影响计时。上报内容只有设备码、
授权码、版本号和一个事件标记；服务器用公钥验签，伪造不了别人的设备。
"""

from __future__ import annotations

import json

REPORT_URL = "https://www.cgagi.cn/license-admin.php?action=report"
START_DELAY_MS = 12_000
HEARTBEAT_MS = 6 * 60 * 60 * 1000
TIMEOUT_MS = 8000


class UsageReporter:
    def __init__(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtNetwork import QNetworkAccessManager

        self.manager = QNetworkAccessManager()
        self._timer = QTimer()
        self._timer.timeout.connect(lambda: self.send("alive"))
        self._timer.start(HEARTBEAT_MS)
        QTimer.singleShot(START_DELAY_MS, lambda: self.send("start"))

    def send(self, event: str) -> None:
        from PySide6.QtCore import QByteArray, QUrl
        from PySide6.QtNetwork import QNetworkRequest
        from core import licensing, paths

        code = licensing.installed_code()
        if not code:
            return
        payload = json.dumps({
            "device": licensing.machine_id(),
            "code": code,
            "event": event,
            "version": paths.APP_VERSION,
        }).encode("utf-8")
        request = QNetworkRequest(QUrl(REPORT_URL))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setTransferTimeout(TIMEOUT_MS)
        reply = self.manager.post(request, QByteArray(payload))
        reply.finished.connect(lambda: reply.deleteLater())
