"""콘솔 대화 진입점 (Phase 1~5). 실행: .venv\\Scripts\\python -m app.main"""
from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

from app.config import Config, load_config
from core.assistant import Assistant
from database.db import DatabaseError, open_database
from database.repositories import ConversationNotFoundError, ConversationRepository, StoredMessage
from llm.errors import AssistantError
from llm.ollama_client import ChatResult, ChatStats, OllamaClient

log = logging.getLogger("app")

HELP = """명령:
  /help           도움말
  /new            새 대화 시작
  /list           저장된 대화 목록
  /load <번호>    저장된 대화 불러와 이어가기
  /show           현재 대화 내용 보기
  /delete <번호>  대화 삭제
  /model [이름]   현재 모델 보기 / 바꾸기
  /models         설치된 모델 목록
  /stats          마지막 응답 측정값
  /exit           종료
생성 중 Ctrl+C 를 누르면 응답을 멈춥니다."""

STATUS_LABEL = {"cancelled": " (중단됨)", "error": " (오류)", "ok": ""}


def setup_logging(cfg: Config) -> None:
    log_dir = cfg.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "assistant.log", maxBytes=5_000_000, backupCount=3,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(cfg.log_level.upper())
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def format_stats(stats: ChatStats | None) -> str:
    if stats is None:
        return "(측정값 없음)"
    first = f"{stats.first_token_ms:.0f}ms" if stats.first_token_ms is not None else "-"
    return (f"첫 토큰 {first} | 생성 {stats.output_tokens}tok {stats.tokens_per_s:.1f}tok/s | "
            f"프롬프트 {stats.prompt_tokens}tok {stats.prompt_ms:.0f}ms | "
            f"로드 {stats.load_ms:.0f}ms | 전체 {stats.wall_ms:.0f}ms")


def format_message(m: StoredMessage) -> str:
    who = {"user": "나", "assistant": "비서"}.get(m.role, m.role)
    return f"[{m.created_at[11:16]}] {who}> {m.content}{STATUS_LABEL.get(m.status, '')}"


class ConsoleChat:
    """콘솔 멀티턴 대화. 대화는 Assistant를 통해 SQLite에 저장된다."""

    def __init__(self, cfg: Config, assistant: Assistant) -> None:
        self.cfg = cfg
        self.assistant = assistant
        self.client = assistant.client
        self.last_stats: ChatStats | None = None

    def check_health(self) -> bool:
        status = self.client.health()
        if status.error is not None:
            print(f"⚠ {status.error.user_message}")
            if status.server_ok and status.models:
                print(f"  설치된 모델: {', '.join(status.models)}")
            return False
        print(f"✓ Ollama 연결됨 · 모델 {self.client.model}")
        return True

    def ask(self, text: str) -> None:
        """한 턴을 처리한다. 워커 스레드에서 생성하고, Ctrl+C로 취소할 수 있다."""
        cancel = threading.Event()
        box: dict[str, object] = {}
        shown = {"thinking": False}

        def on_thinking(_: str) -> None:
            if not shown["thinking"]:
                shown["thinking"] = True
                print("(생각 중…) ", end="", flush=True)

        def work() -> None:
            try:
                box["result"] = self.assistant.send_text(
                    text, on_token=lambda t: print(t, end="", flush=True),
                    on_thinking=on_thinking, cancel=cancel)
            except BaseException as e:  # noqa: BLE001 - 메인 스레드로 전달
                box["error"] = e

        print("비서> ", end="", flush=True)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(timeout=0.1)
        except KeyboardInterrupt:
            cancel.set()
            worker.join(timeout=5)
        print()

        if "error" in box:
            err = box["error"]
            if isinstance(err, AssistantError):
                log.warning("LLM 오류: %s", err)
                print(f"⚠ {err.user_message}")
                return
            if not isinstance(err, Exception):
                raise err  # type: ignore[misc]  # KeyboardInterrupt/SystemExit 등은 그대로
            log.error("예기치 못한 오류", exc_info=err)
            print(f"⚠ 예기치 못한 오류가 발생했어요 ({type(err).__name__}). "
                  f"자세한 내용은 {self.cfg.data_dir / 'logs' / 'assistant.log'}에 기록했어요.")
            return
        result = box.get("result")
        if not isinstance(result, ChatResult) or result.cancelled:
            print("(응답을 중단했어요. 이 턴은 '중단됨'으로 저장되고 문맥에는 넣지 않습니다.)")
            return
        self.last_stats = result.stats

    # ------------------------------------------------------------------ 명령

    def _parse_id(self, arg: str) -> int | None:
        if not arg.isdigit():
            print("번호를 입력해 주세요. 예: /load 3  (번호는 /list 에서 확인)")
            return None
        return int(arg)

    def show_list(self) -> None:
        convs = self.assistant.list_conversations(limit=20)
        if not convs:
            print("저장된 대화가 없어요.")
            return
        current = self.assistant.current_conversation_id
        for c in convs:
            mark = "▶" if c.id == current else " "
            print(f"{mark} {c.id:>4}  {c.updated_at[:16].replace('T', ' ')}  "
                  f"메시지 {c.message_count:>3}  {c.title}")

    def show_messages(self, messages: list[StoredMessage], last: int | None = None) -> None:
        shown = messages[-last:] if last else messages
        if last and len(messages) > last:
            print(f"… 앞의 메시지 {len(messages) - last}개 생략 (/show 로 전체 보기)")
        for m in shown:
            print(format_message(m))

    def command(self, line: str) -> bool:
        """슬래시 명령을 처리한다. 종료면 False."""
        cmd, _, arg = line[1:].partition(" ")
        arg = arg.strip()
        if cmd in {"exit", "quit"}:
            return False
        try:
            self._command(cmd, arg)
        except ConversationNotFoundError:
            print(f"{arg}번 대화를 찾을 수 없어요. /list 로 번호를 확인해 주세요.")
        except AssistantError as e:
            print(f"⚠ {e.user_message}")
        return True

    def _command(self, cmd: str, arg: str) -> None:
        if cmd == "help":
            print(HELP)
        elif cmd in {"new", "reset"}:
            self.assistant.new_conversation()
            print("새 대화를 시작해요.")
        elif cmd == "list":
            self.show_list()
        elif cmd == "load":
            if (cid := self._parse_id(arg)) is not None:
                msgs = self.assistant.open_conversation(cid)
                print(f"{cid}번 대화를 불러왔어요. 이어서 말씀하세요.")
                self.show_messages(msgs, last=6)
        elif cmd == "show":
            if self.assistant.current_conversation_id is None:
                print("아직 이 대화에 저장된 메시지가 없어요.")
            else:
                self.show_messages(self.assistant.conversation.messages)
        elif cmd == "delete":
            if (cid := self._parse_id(arg)) is not None:
                self.assistant.delete_conversation(cid)
                print(f"{cid}번 대화를 삭제했어요.")
        elif cmd == "model":
            if arg:
                self.client.model = arg
                self.check_health()
            else:
                print(f"현재 모델: {self.client.model}")
        elif cmd == "models":
            print("\n".join(self.client.list_models()) or "(없음)")
        elif cmd == "stats":
            print(format_stats(self.last_stats))
        else:
            print(f"알 수 없는 명령: /{cmd}  (/help)")

    def run(self) -> None:
        print("로컬 AI 비서 (콘솔) — /help 로 도움말, /list 로 이전 대화")
        self.check_health()
        interrupts = 0
        while True:
            try:
                line = input("\n나> ").strip()
                interrupts = 0
            except EOFError:
                break
            except KeyboardInterrupt:
                interrupts += 1
                if interrupts >= 2:
                    break
                print("\n종료하려면 /exit 또는 Ctrl+C를 한 번 더 누르세요.")
                continue
            if not line:
                continue
            if line.startswith("/"):
                if not self.command(line):
                    break
                continue
            self.ask(line)
        print("안녕히 가세요.")


def build_assistant(cfg: Config) -> Assistant:
    db = open_database(cfg.data_dir / "assistant.db")
    return Assistant(OllamaClient.from_config(cfg), ConversationRepository(db),
                     max_turns=cfg.history_max_turns, num_ctx=cfg.llm_num_ctx)


def main() -> None:
    # 파이프 입력은 Windows 기본 코드페이지(cp949)로 읽혀 한글이 깨지므로 stdin도 UTF-8로 맞춘다
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    try:
        cfg = load_config()
    except ValueError as e:
        print(f"⚠ 설정 오류: {e}")
        sys.exit(2)
    setup_logging(cfg)
    try:
        assistant = build_assistant(cfg)
    except DatabaseError as e:
        log.error("DB 열기 실패", exc_info=e)
        print(f"⚠ 대화 저장소를 열 수 없어요: {e}")
        sys.exit(3)
    ConsoleChat(cfg, assistant).run()


if __name__ == "__main__":
    main()
