"""콘솔 대화 진입점 (Phase 1). 실행: .venv\\Scripts\\python -m app.main"""
from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

from app.config import Config, load_config
from llm.errors import AssistantError
from llm.ollama_client import ChatMessage, ChatResult, ChatStats, OllamaClient
from llm.prompt_manager import build_messages

log = logging.getLogger("app")

HELP = """명령:
  /help           도움말
  /reset          대화 문맥 지우기
  /model [이름]   현재 모델 보기 / 바꾸기
  /models         설치된 모델 목록
  /stats          마지막 응답 측정값
  /exit           종료
생성 중 Ctrl+C 를 누르면 응답을 멈춥니다."""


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


class ConsoleChat:
    """콘솔 멀티턴 대화. 문맥은 메모리에만 저장한다 (DB는 Phase 2)."""

    def __init__(self, cfg: Config, client: OllamaClient) -> None:
        self.cfg = cfg
        self.client = client
        self.history: list[ChatMessage] = []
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
        messages = build_messages(self.history, text, max_turns=self.cfg.history_max_turns)
        cancel = threading.Event()
        box: dict[str, object] = {}
        shown = {"thinking": False}

        def on_thinking(_: str) -> None:
            if not shown["thinking"]:
                shown["thinking"] = True
                print("(생각 중…) ", end="", flush=True)

        def work() -> None:
            try:
                box["result"] = self.client.chat(
                    messages, on_token=lambda t: print(t, end="", flush=True),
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
            print("(응답을 중단했어요. 이 턴은 문맥에 넣지 않습니다.)")
            return
        self.history += [ChatMessage("user", text), ChatMessage("assistant", result.text)]
        self.last_stats = result.stats

    def command(self, line: str) -> bool:
        """슬래시 명령을 처리한다. 종료면 False."""
        cmd, _, arg = line[1:].partition(" ")
        arg = arg.strip()
        if cmd in {"exit", "quit"}:
            return False
        if cmd == "help":
            print(HELP)
        elif cmd == "reset":
            self.history.clear()
            print("대화 문맥을 지웠어요.")
        elif cmd == "model":
            if arg:
                self.client.model = arg
                self.history.clear()
                self.check_health()
            else:
                print(f"현재 모델: {self.client.model}")
        elif cmd == "models":
            try:
                print("\n".join(self.client.list_models()) or "(없음)")
            except AssistantError as e:
                print(f"⚠ {e.user_message}")
        elif cmd == "stats":
            print(format_stats(self.last_stats))
        else:
            print(f"알 수 없는 명령: /{cmd}  (/help)")
        return True

    def run(self) -> None:
        print("로컬 AI 비서 (콘솔) — /help 로 도움말")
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
    ConsoleChat(cfg, OllamaClient.from_config(cfg)).run()


if __name__ == "__main__":
    main()
