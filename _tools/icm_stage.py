"""활성 스테이지 수동 제어.

  python _tools/icm_stage.py show
  python _tools/icm_stage.py set 01_env_llm
  python _tools/icm_stage.py clear

보통은 SubagentStart/Stop 훅이 자동으로 설정·해제한다. 이 스크립트는 사람이 직접
스테이지 안에서 작업하거나, 훅이 에이전트 이름을 못 읽었을 때 쓴다.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".icm" / "active_stage"


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "show":
        print(STATE.read_text(encoding="utf-8").strip() if STATE.exists() else "(none)")
    elif cmd == "set":
        stage = sys.argv[2]
        if not (ROOT / "stages" / stage).is_dir():
            sys.exit(f"no such stage: {stage}")
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(stage, encoding="utf-8")
        print("active stage =", stage)
    elif cmd == "clear":
        if STATE.exists():
            STATE.unlink()
        print("cleared")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
