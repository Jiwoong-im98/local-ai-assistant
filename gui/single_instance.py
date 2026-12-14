"""고라를 하나만 실행한다 (2026-12-14 발견: 트레이에 숨은 채 바탕화면 아이콘을 다시 누르면 고라가 둘 뜸 —
마이크·호출어 듣기·문서 색인이 두 번 돈다).

두 번째 실행은 이미 떠 있는 고라에게 '창 보여 줘'만 보내고 바로 끝난다.
같은 Windows 사용자 안에서만 통한다 (이름에 사용자 이름 해시). 주고받는 것은 고정 문자열 'show'뿐.
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger(__name__)
MESSAGE = b"show"


def server_name(user: str | None = None) -> str:
    user = user if user is not None else os.environ.get("USERNAME", "")
    return "gora-assistant-" + hashlib.sha1(user.lower().encode("utf-8")).hexdigest()[:12]


def notify_running(name: str | None = None, timeout_ms: int = 500) -> bool:
    """이미 떠 있는 고라가 있으면 창을 보여 달라고 알리고 True."""
    sock = QLocalSocket()
    sock.connectToServer(name or server_name())
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(MESSAGE)
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


class InstanceServer(QObject):
    """다른 실행이 보낸 'show'를 받으면 on_show()를 부른다."""

    def __init__(self, on_show: Callable[[], None], name: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.on_show = on_show
        self.name = name or server_name()
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # 같은 사용자만
        if not self.server.listen(self.name):
            QLocalServer.removeServer(self.name)        # 지난번 비정상 종료로 남은 이름
            if not self.server.listen(self.name):
                log.warning("한 번만 실행 확인 서버를 열지 못함: %s", self.server.errorString())
        self.server.newConnection.connect(self._accept)

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            conn = self.server.nextPendingConnection()
            # 짧은 메시지 하나라 바로 기다려 읽는다 (보낸 쪽이 곧 끊어도 남은 데이터는 읽힘)
            if not conn.bytesAvailable():
                conn.waitForReadyRead(300)
            self._read(conn)
            conn.disconnectFromServer()
            conn.deleteLater()

    def _read(self, conn: QLocalSocket) -> None:
        data = bytes(conn.readAll())
        if data[:len(MESSAGE)] == MESSAGE:
            log.info("다시 실행됨 → 기존 창 보여 주기")
            self.on_show()
