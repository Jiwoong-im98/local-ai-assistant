"""PyInstaller 실행 시 훅: 창 앱(console=False)은 sys.stdout/stderr가 None이다.

모델을 처음 내려받을 때 진행 막대(tqdm)나 print가 None에 쓰려다 앱이 죽지 않도록 빈 출력으로 연결한다.
로그는 DATA_DIR/logs/assistant.log 에 남는다.
"""
import os
import sys

for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
