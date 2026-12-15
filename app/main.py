"""콘솔 대화 진입점 (Phase 1~5). 실행: .venv\\Scripts\\python -m app.main"""
from __future__ import annotations

import logging
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from app.config import Config, load_config
from core.assistant import Assistant
from database.db import DatabaseError, open_database
from database.repositories import ConversationNotFoundError, ConversationRepository, StoredMessage
from llm.errors import AssistantError
from llm.ollama_client import ChatMessage, ChatResult, ChatStats, OllamaClient
from voice.audio import AudioClip

if TYPE_CHECKING:
    from agent.schemas import ToolOutcome
    from security.permission_manager import ApprovalRequest
    from voice.voice_manager import VoiceManager, VoiceTurn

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
  /v              음성으로 말하기 (녹음 → Enter로 끝)
  /wav <파일>     WAV 파일을 음성 입력으로 처리
  /say <문장>     문장을 소리로 읽기 (TTS 확인)
  /tts on|off     텍스트 응답도 소리로 읽기
  /voice          마이크·음성 엔진 상태
  /tools          사용할 수 있는 도구 목록
  /history        최근 도구 실행 이력
  /mem            저장된 기억 목록  (/mem add <내용>, /mem del <번호>)
  /exit           종료
생성·말하기 중 Ctrl+C 를 누르면 멈춥니다."""

STATUS_LABEL = {"cancelled": " (중단됨)", "error": " (오류)", "ok": ""}


def setup_logging(cfg: Config) -> None:
    from app.config import adopt_legacy_data
    moved = adopt_legacy_data(cfg.data_dir)      # 예전 exe의 data\ → 사용자 폴더 (한 번만)
    log_dir = cfg.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "assistant.log", maxBytes=5_000_000, backupCount=3,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(cfg.log_level.upper())
    root.addHandler(handler)
    logging.getLogger(__name__).info("데이터 폴더: %s%s", cfg.data_dir, " (예전 exe 옆 data에서 옮겨 옴)" if moved else "")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    log_session_start()


def log_session_start() -> None:
    """실사용 점검용 (tests/usage_check.py): '고라 시작' 뒤에 '고라 종료'가 없으면 비정상 종료로 본다.

    처리되지 않은 예외(메인·작업 스레드)도 남긴다. 남는 것은 예외 종류·메시지와 코드 위치(traceback)뿐.
    """
    import os

    from app.config import FROZEN
    lg = logging.getLogger(__name__)

    def hook(exc_type, exc, tb):
        lg.critical("처리되지 않은 예외", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    def thread_hook(a) -> None:
        lg.critical("작업 스레드에서 처리되지 않은 예외 (%s)", a.thread.name if a.thread else "?",
                    exc_info=(a.exc_type, a.exc_value, a.exc_traceback))

    sys.excepthook = hook
    threading.excepthook = thread_hook
    lg.info("고라 시작: pid %d, %s", os.getpid(), "exe" if FROZEN else "소스")


def format_stats(stats: ChatStats | None) -> str:
    if stats is None:
        return "(측정값 없음)"
    first = f"{stats.first_token_ms:.0f}ms" if stats.first_token_ms is not None else "-"
    return (f"첫 토큰 {first} | 생성 {stats.output_tokens}tok {stats.tokens_per_s:.1f}tok/s | "
            f"프롬프트 {stats.prompt_tokens}tok {stats.prompt_ms:.0f}ms | "
            f"로드 {stats.load_ms:.0f}ms | 전체 {stats.wall_ms:.0f}ms")


def _print_token(t: str) -> None:
    print(t, end="", flush=True)


def format_voice_timings(tm: dict[str, float]) -> str:
    """녹음 종료 시점 기준 구간 시간."""
    labels = [("stt_ms", "인식"), ("llm_first_token_ms", "첫 토큰"), ("first_audio_ms", "첫 소리"),
              ("total_ms", "전체")]
    return " · ".join(f"{name} {tm[k] / 1000:.2f}s" for k, name in labels if k in tm)


_OUTCOME_ICON = {"success": "✓", "unverified": "≈", "failed": "✗", "error": "✗", "timeout": "⏱",
                 "unknown_tool": "⛔", "invalid_args": "⛔", "denied": "🚫", "cancelled": "–"}


def format_tool_outcome(o: "ToolOutcome") -> str:
    """Tool 결과 한 줄. LLM 답과 별개로 실제 처리 결과를 그대로 보여 준다 (FR-24)."""
    return f"  {_OUTCOME_ICON.get(o.outcome.value, '?')} [{o.tool_name}] {o.message}"


def tool_line(content: str) -> str:
    """저장된 도구 기록(JSON)을 '✓ [도구] 결과' 한 줄로."""
    from memory.conversation import describe_tool_record
    name, status, message = describe_tool_record(content)
    return f"{_OUTCOME_ICON.get(status, '?')} [{name}] {message}"


def format_message(m: StoredMessage) -> str:
    if m.role == "tool":
        return f"[{m.created_at[11:16]}]     {tool_line(m.content)}"
    who = {"user": "나", "assistant": "비서"}.get(m.role, m.role)
    return f"[{m.created_at[11:16]}] {who}> {m.content}{STATUS_LABEL.get(m.status, '')}"


class ConsoleChat:
    """콘솔 멀티턴 대화. 대화는 Assistant를 통해 SQLite에 저장된다."""

    def __init__(self, cfg: Config, assistant: Assistant,
                 voice_factory: Callable[[], "VoiceManager"] | None = None) -> None:
        self.cfg = cfg
        self.assistant = assistant
        self.client = assistant.client
        self.last_stats: ChatStats | None = None
        self.tts_for_text = cfg.tts_for_text
        self._voice_factory = voice_factory
        self._voice: VoiceManager | None = None
        self._voice_lock = threading.Lock()

    def check_health(self) -> bool:
        status = self.client.health()
        if status.error is not None:
            print(f"⚠ {status.error.user_message}")
            if status.server_ok and status.models:
                print(f"  설치된 모델: {', '.join(status.models)}")
            return False
        print(f"✓ Ollama 연결됨 · 모델 {self.client.model}")
        return True

    # ------------------------------------------------------------------ 실행 도우미

    def _run_cancellable(self, fn: Callable[[threading.Event], object],
                         on_cancel: Callable[[], None] | None = None) -> tuple[object, BaseException | None]:
        """fn(cancel)을 워커 스레드에서 실행하고, Ctrl+C면 cancel을 세운다."""
        cancel = threading.Event()
        box: dict[str, object] = {}

        def work() -> None:
            try:
                box["result"] = fn(cancel)
            except BaseException as e:  # noqa: BLE001 - 메인 스레드로 전달
                box["error"] = e

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(timeout=0.1)
        except KeyboardInterrupt:
            cancel.set()
            if on_cancel:
                on_cancel()
            worker.join(timeout=5)
        return box.get("result"), box.get("error")  # type: ignore[return-value]

    def _report_error(self, err: BaseException) -> None:
        if isinstance(err, AssistantError):
            log.warning("오류: %s", err)
            print(f"⚠ {err.user_message}")
            return
        if not isinstance(err, Exception):
            raise err  # KeyboardInterrupt/SystemExit 등은 그대로
        log.error("예기치 못한 오류", exc_info=err)
        print(f"⚠ 예기치 못한 오류가 발생했어요 ({type(err).__name__}). "
              f"자세한 내용은 {self.cfg.data_dir / 'logs' / 'assistant.log'}에 기록했어요.")

    def _thinking_printer(self) -> Callable[[str], None]:
        shown = {"v": False}

        def on_thinking(_: str) -> None:
            if not shown["v"]:
                shown["v"] = True
                print("(생각 중…) ", end="", flush=True)
        return on_thinking

    # ------------------------------------------------------------------ 텍스트

    def ask(self, text: str) -> None:
        """한 턴을 처리한다. 워커 스레드에서 생성하고, Ctrl+C로 취소할 수 있다."""
        if self.tts_for_text and self.voice is not None:
            print("비서> ", end="", flush=True)
            turn, err = self._run_cancellable(
                lambda c: self.voice.speak_reply(text, on_token=_print_token, cancel=c),
                on_cancel=self.voice.stop_speaking)
            print()
            self._after_turn(turn, err)
            return
        on_thinking = self._thinking_printer()
        print("비서> ", end="", flush=True)
        result, err = self._run_cancellable(lambda c: self.assistant.send_text(
            text, on_token=_print_token, on_thinking=on_thinking, cancel=c))
        print()
        if err is not None:
            self._report_error(err)
            return
        self._print_tool_outcomes()
        if not isinstance(result, ChatResult) or result.cancelled:
            print("(응답을 중단했어요. 이 턴은 '중단됨'으로 저장되고 문맥에는 넣지 않습니다.)")
            return
        self.last_stats = result.stats

    def _print_tool_outcomes(self) -> None:
        for o in self.assistant.last_tool_outcomes:
            print(format_tool_outcome(o))

    # ------------------------------------------------------------------ 음성

    @property
    def voice(self) -> "VoiceManager | None":
        """음성 파이프라인 (처음 쓸 때 만든다). 음성이 꺼져 있거나 만들 수 없으면 None."""
        with self._voice_lock:
            if self._voice is None and self._voice_factory is not None:
                try:
                    self._voice = self._voice_factory()
                except AssistantError as e:
                    print(f"⚠ {e.user_message}")
                    self._voice_factory = None
            return self._voice

    def preload_voice_async(self) -> None:
        """음성 모델을 백그라운드로 미리 불러온다."""
        def work() -> None:
            v = self.voice
            if v is None:
                return
            info = v.preload()
            log.info("음성 엔진 준비: %s", info)
            stt = info.get("stt", "")
            note = f" (GPU 사용 불가: {v.stt.fallback_reason})" if stt.startswith("cpu") and v.stt.fallback_reason else ""
            print(f"\n(음성 준비 완료 · 인식 {stt}{note} · 합성 {info.get('tts')}) — /v 로 말하기", flush=True)
        threading.Thread(target=work, name="voice-preload", daemon=True).start()

    def _after_turn(self, turn: "VoiceTurn | None", err: BaseException | None) -> None:
        self._print_tool_outcomes()
        if err is not None:
            self._report_error(err)
            return
        if turn is None:
            print("(중단했어요.)")
            return
        if turn.reply is not None:
            if turn.reply.cancelled:
                print("(응답을 중단했어요.)")
            else:
                self.last_stats = turn.reply.stats
        if turn.error is not None:
            print(f"⚠ {turn.error.user_message}")
        if turn.timings:
            print("  " + format_voice_timings(turn.timings))

    def voice_turn(self, clip: "AudioClip") -> None:
        v = self.voice
        if v is None:
            return

        def on_transcript(tr) -> None:
            print(f"나(음성)> {tr.text}")
            print("비서> ", end="", flush=True)

        turn, err = self._run_cancellable(
            lambda c: v.process(clip, on_token=_print_token, on_transcript=on_transcript, cancel=c),
            on_cancel=v.stop_speaking)
        print()
        self._after_turn(turn, err)

    def memory_command(self, arg: str) -> None:
        mem = self.assistant.memory
        if mem is None:
            print("기억 기능이 꺼져 있어요.")
            return
        sub, _, rest = arg.partition(" ")
        try:
            if sub == "add" and rest.strip():
                m = mem.add(rest)
                print(f"기억했어요 (#{m.id}).")
            elif sub == "del" and rest.strip().isdigit():
                mem.delete(int(rest))
                print(f"{rest.strip()}번 기억을 지웠어요.")
            elif not sub:
                items = mem.list()
                print("\n".join(f"  #{m.id} {m.content}" for m in items) or "저장된 기억이 없어요.")
            else:
                print("사용법: /mem, /mem add <내용>, /mem del <번호>")
        except (ValueError, LookupError) as e:
            print(f"할 수 없어요: {e}" if isinstance(e, ValueError) else "그 번호의 기억이 없어요.")

    def record_and_process(self) -> None:
        v = self.voice
        if v is None:
            print("음성 기능이 꺼져 있어요 (VOICE_ENABLED).")
            return
        try:
            v.start_recording()
        except AssistantError as e:
            print(f"⚠ {e.user_message}")
            return
        except RuntimeError as e:
            print(f"⚠ {e}")
            return
        try:
            input("🎙 녹음 중… 말씀을 마치면 Enter")
        except (EOFError, KeyboardInterrupt):
            pass
        clip = v.stop_recording()
        print(f"  (녹음 {clip.duration_s:.1f}초)")
        self.voice_turn(clip)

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
                if self.assistant.settings is not None:
                    try:
                        self.assistant.settings.set("llm_model", arg)  # 다음 실행에도 이 모델 (FR-50)
                    except ValueError:
                        print("모델 이름 형식이 이상해서 저장하지는 않았어요.")
            else:
                print(f"현재 모델: {self.client.model}")
        elif cmd == "models":
            print("\n".join(self.client.list_models()) or "(없음)")
        elif cmd == "stats":
            print(format_stats(self.last_stats))
        elif cmd == "tools":
            agent = self.assistant.agent
            if agent is None:
                print("도구 기능이 꺼져 있어요 (TOOLS_ENABLED).")
            else:
                from security.policy import parse_level
                lv = parse_level(self.cfg.permission_level)
                print(f"권한 단계 {lv.value} ({lv.label}) — 바꾸려면 .env 의 PERMISSION_LEVEL (0~3)")
                for spec in agent.registry.specs():
                    appr = " 승인필요" if spec.risk.needs_approval else ""
                    print(f"  {spec.name:<20} 위험도 {spec.risk.label}{appr:<5} {spec.description[:60]}")
        elif cmd == "history":
            agent = self.assistant.agent
            if agent is None or agent.router.history is None:
                print("도구 실행 이력이 없어요.")
            else:
                rows = agent.router.history.recent(15)
                if not rows:
                    print("아직 실행한 도구가 없어요.")
                for r in reversed(rows):
                    appr = {None: "", 1: " 승인", 0: " 거부"}[r.approved]
                    print(f"  {r.started_at[5:16].replace('T', ' ')} {_OUTCOME_ICON.get(r.outcome, '?')} "
                          f"{r.tool_name} {r.args_json}{appr} — {r.message}")
        elif cmd == "mem":
            self.memory_command(arg)
        elif cmd == "v":
            self.record_and_process()
        elif cmd == "wav":
            path = Path(arg.strip('"'))
            if not path.is_file():
                print("파일을 찾을 수 없어요. 예: /wav C:\\test\\hello.wav")
            elif self.voice is not None:
                print(f"  ({path.name} 음성으로 처리)")
                self.voice_turn(AudioClip.from_file(str(path)))
        elif cmd == "say":
            if not arg:
                print("읽을 문장을 적어 주세요. 예: /say 안녕하세요")
            elif self.voice is not None:
                v = self.voice
                def speak(c):
                    v.speaker.begin(); v.speaker.say(arg); return v.speaker.finish()
                _, err = self._run_cancellable(speak, on_cancel=v.stop_speaking)
                if err is not None:
                    self._report_error(err)
                elif v.speaker.error is not None:
                    print(f"⚠ {v.speaker.error.user_message}")
        elif cmd == "tts":
            if arg in {"on", "off"}:
                self.tts_for_text = arg == "on"
            print(f"텍스트 응답 읽어 주기: {'켜짐' if self.tts_for_text else '꺼짐'}  (/tts on|off)")
        elif cmd == "voice":
            v = self.voice
            if v is not None:
                try:
                    mic = v.recorder.check_device()
                except AssistantError as e:
                    mic = f"없음 — {e.user_message}"
                print(f"마이크: {mic}\n인식: {v.stt.device or '(아직 불러오지 않음)'} {v.stt.fallback_reason}\n"
                      f"합성: {getattr(v.tts, 'name', '?')} {getattr(v.tts, 'fallback_reason', '')}\n상태: {v.state.value}")
        else:
            print(f"알 수 없는 명령: /{cmd}  (/help)")

    def run(self) -> None:
        print("로컬 AI 비서 (콘솔) — /help 로 도움말, /list 로 이전 대화, /v 로 음성")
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


def build_voice(cfg: Config, assistant: Assistant) -> "VoiceManager":
    """음성 파이프라인 조립 (엔진은 처음 쓸 때 또는 preload 때 불러온다)."""
    from voice.microphone import Player, Recorder
    from voice.stt_engine import WhisperSTT
    from voice.tts_engine import FallbackTTS, SapiTTS, SupertonicTTS
    from voice.vad_engine import SileroVAD
    from voice.voice_manager import VoiceManager

    # 마이크: 설정 탭에서 고른 장치(저장값) > .env MIC_DEVICE > Windows 기본. 이름은 Recorder가 장치 번호로 바꾼다
    settings = getattr(assistant, "settings", None)
    saved_mic = settings.get("mic_device") if settings is not None else None
    mic = saved_mic if saved_mic is not None else (cfg.mic_device or None)
    stt = WhisperSTT(cfg.stt_model, device=cfg.stt_device, gpu_compute=cfg.stt_gpu_compute,
                     cpu_model=cfg.stt_cpu_model)
    if cfg.tts_engine == "sapi":
        tts = FallbackTTS(SapiTTS(), None)
    else:
        tts = FallbackTTS(SupertonicTTS(cfg.tts_model, cfg.tts_voice), SapiTTS())
    def llm_warmup() -> None:
        client = assistant.client
        client.chat([ChatMessage("user", "안녕")], options={"num_predict": 1})

    return VoiceManager(assistant, Recorder(device=mic, max_seconds=cfg.max_record_s), stt, tts, Player(),
                        SileroVAD(), llm_warmup=llm_warmup)


def console_approver(req: "ApprovalRequest") -> bool:
    """콘솔에서 승인 받기. 'y' 또는 '네'만 승인, 나머지는 모두 거부 (기본 거부)."""
    print(f"\n🔐 승인 필요 [위험도 {req.risk.label}] {req.summary}")
    try:
        answer = input(f"   실행할까요? (y/N, {req.timeout_s:g}초 안에 답하지 않으면 취소) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes", "네", "예", "ㅇ"}


def build_assistant(cfg: Config, approver: "Callable[[ApprovalRequest], bool] | None" = console_approver) -> Assistant:
    from database.memories import MemoryRepository
    from database.settings import SettingsRepository, ToolPermissionRepository
    from memory.memory_manager import MemoryManager

    db = open_database(cfg.data_dir / "assistant.db")
    repo = ConversationRepository(db)
    client = OllamaClient.from_config(cfg)
    settings = SettingsRepository(db)
    saved = settings.load()
    if saved.get("llm_model"):  # 지난번에 고른 모델 (FR-50)
        client.model = saved["llm_model"]
    from memory.embedder import make_embedder
    embedder = make_embedder(cfg.memory_embed_model, cfg.ollama_host)
    vectors = None
    if embedder is not None:
        from database.memory_vectors import MemoryVectorRepository
        vectors = MemoryVectorRepository(db)
    memory = MemoryManager(MemoryRepository(db), embedder=embedder, vectors=vectors)
    if embedder is not None:   # 임베딩 모델 올리기·기억 벡터 계산을 미리 (첫 대화가 느려지지 않게)
        threading.Thread(target=memory.search_engine.warm, name="memory-warm", daemon=True).start()
    documents = None
    if cfg.doc_search:
        from database.documents import DocumentRepository
        from memory.doc_index import DocIndex
        from security.allowlist import Allowlist, PathNotAllowedError
        allow = Allowlist.default([Path(p.strip()) for p in cfg.extra_file_roots.split(";") if p.strip()])

        def doc_allowed(path: Path) -> bool:
            try:
                allow.resolve(str(path))
                return True
            except PathNotAllowedError:
                return False

        # Ollama 임베딩은 대화 모델을 밀어내므로 문서 색인에는 쓰지 않는다 (키워드만)
        doc_embedder = embedder if getattr(embedder, "model", "").startswith("onnx") else None
        documents = DocIndex(DocumentRepository(db), allow.roots, doc_embedder, is_allowed=doc_allowed)
        documents.refresh_in_background(delay_s=20)   # 켜자마자 음성·LLM 준비와 겹치지 않게
    agent = None
    if cfg.tools_enabled:
        from agent.agent import Agent
        from agent.tool_router import ToolRouter
        from database.task_history import TaskHistoryRepository
        from security.allowlist import Allowlist
        from security.permission_manager import PermissionManager
        from security.policy import allowed, parse_level
        from tools import build_default_registry

        extra = [Path(p.strip()) for p in cfg.extra_file_roots.split(";") if p.strip()]
        level = parse_level(cfg.permission_level)
        from agent.schemas import RiskLevel
        from tools.desktop import TimerManager
        timers = TimerManager()
        permissions = PermissionManager(approver, timeout_s=cfg.approval_timeout_s)

        def ocr_review(text: str) -> bool:
            """화면에서 읽은 글(개인정보 가림)을 보여 주고, 고라에게 보낼지 한 번 더 묻는다."""
            summary = "화면에서 읽은 글을 고라에게 보낼까요? (자동으로 못 가린 이름·주소가 있으면 '취소')\n\n" + text
            return permissions.request("read_screen_text", RiskLevel.MEDIUM, summary).approved

        registry = build_default_registry(Allowlist.default(extra), level, timers=timers,
                                          weather_city=cfg.weather_city, ocr_review=ocr_review,
                                          documents=documents)
        for spec in memory.tool_specs():  # remember — 권한 단계 검사를 똑같이 거친다
            if allowed(spec.name, level):
                registry.register(spec)
        holder: dict[str, Assistant] = {}
        router = ToolRouter(registry, permissions,
                            TaskHistoryRepository(db),
                            conversation_id=lambda: holder["a"].current_conversation_id if "a" in holder else None)
        from tools.intents import assistant_intent
        from agent.tool_selector import select_tools
        agent = Agent(client, registry, router, max_rounds=cfg.agent_max_rounds, intent_fallback=assistant_intent,
                      tool_selector=select_tools)
    assistant = Assistant(client, repo, max_turns=cfg.history_max_turns, num_ctx=cfg.llm_num_ctx, agent=agent,
                          memory=memory, settings=settings, tool_permissions=ToolPermissionRepository(db))
    assistant.timers = timers if agent is not None else None   # 화면·콘솔이 알림을 받는다 (listeners)
    assistant.documents = documents
    if agent is not None:
        holder["a"] = assistant
        assistant.apply_saved_tool_restrictions()  # 사용자가 꺼 둔 도구·항상 승인 (줄이는 방향만)
    return assistant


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
    voice_factory = (lambda: build_voice(cfg, assistant)) if cfg.voice_enabled else None
    chat = ConsoleChat(cfg, assistant, voice_factory)
    if getattr(assistant, "timers", None) is not None:
        assistant.timers.listeners.append(lambda msg: print(f"\n{msg}", flush=True))
    if cfg.voice_enabled and cfg.voice_preload:
        chat.preload_voice_async()
    t0 = time.monotonic()
    chat.run()
    log.info("고라 종료: 정상 (콘솔, 실행 %.0f분)", (time.monotonic() - t0) / 60)


if __name__ == "__main__":
    main()
