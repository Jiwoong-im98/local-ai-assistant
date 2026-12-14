"""GUI 진입점: `.venv\\Scripts\\python -m app.gui_main` (spec §7). 콘솔은 `python -m app.main`."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from app.config import load_config
from app.main import build_assistant, build_voice, setup_logging
from database.db import DatabaseError

log = logging.getLogger(__name__)


def safety_info(cfg, assistant) -> dict:
    """설정 화면에 보여줄 권한 단계·허용 범위."""
    from security.allowlist import ROOT_KO, Allowlist
    from security.policy import parse_level
    lv = parse_level(cfg.permission_level)
    extra = [Path(p.strip()) for p in cfg.extra_file_roots.split(";") if p.strip()]
    allow = Allowlist.default(extra)
    tools = assistant.agent.registry.names() if assistant.agent else []
    return {"level": f"{lv.value} ({lv.label}) — 사용 가능한 도구 {len(tools)}개",
            "roots": [f"{ROOT_KO.get(a, a)}: {allow.root_by_alias(a)}" for a in allow.root_names()],
            "apps": [f"{a.display}: {a.path}" for a in allow.apps.values()]}


def main() -> int:
    from PySide6.QtWidgets import QApplication, QMessageBox

    from gui.bridge import Bridge, LateApprover
    from gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("로컬 AI 비서")
    from gui.single_instance import InstanceServer, notify_running
    if notify_running():       # 이미 떠 있으면 그 창을 보여 주고 끝 (트레이에 숨어 있어도)
        return 0
    from gui import theme
    theme.apply(app)
    try:
        cfg = load_config()
    except ValueError as e:
        QMessageBox.critical(None, "설정 오류", str(e))
        return 2
    setup_logging(cfg)
    approver = LateApprover()
    try:
        assistant = build_assistant(cfg, approver=approver)
    except DatabaseError as e:
        log.error("DB 열기 실패", exc_info=e)
        QMessageBox.critical(None, "데이터베이스 오류", f"대화 기록 DB를 열 수 없어요.\n{e}")
        return 1
    bridge = Bridge()
    approver.bridge = bridge
    health = assistant.client.health()
    voice_factory = (lambda: build_voice(cfg, assistant)) if cfg.voice_enabled else None
    win = MainWindow(cfg, assistant, bridge=bridge, voice_factory=voice_factory,
                     safety_info=safety_info(cfg, assistant), preload_voice=cfg.voice_preload)
    if health.error is not None:
        win.chat.view.add("⚠ " + health.error.user_message, "error")
        win.header.set_online(False)
    win.show()
    instance = InstanceServer(win.show_from_tray)   # noqa: F841 - 창이 살아 있는 동안 유지
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
