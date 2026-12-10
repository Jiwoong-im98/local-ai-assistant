"""시스템 볼륨·음소거 (FR-32). pycaw(Windows Core Audio). 설정 후 값을 다시 읽어 확인한다."""
from __future__ import annotations

from typing import Protocol

from pydantic import Field

from agent.schemas import NoArgs, RiskLevel, ToolArgs, ToolResult, ToolSpec


class VolumeBackend(Protocol):
    def get(self) -> tuple[int, bool]: ...           # (0~100, 음소거)
    def set_level(self, level: int) -> None: ...
    def set_mute(self, mute: bool) -> None: ...


class PycawBackend:
    """기본 출력 장치. 호출마다 장치를 다시 얻는다 (헤드셋 연결·해제 대응)."""

    def _ep(self):
        import comtypes
        from pycaw.pycaw import AudioUtilities
        try:
            comtypes.CoInitialize()  # Tool은 작업 스레드에서 실행된다
        except OSError:
            pass
        return AudioUtilities.GetSpeakers().EndpointVolume

    def get(self) -> tuple[int, bool]:
        ep = self._ep()
        return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())

    def set_level(self, level: int) -> None:
        self._ep().SetMasterVolumeLevelScalar(level / 100, None)

    def set_mute(self, mute: bool) -> None:
        self._ep().SetMute(int(mute), None)


class SetVolumeArgs(ToolArgs):
    level: int = Field(ge=0, le=100, description="볼륨 0~100")


class ChangeVolumeArgs(ToolArgs):
    delta: int = Field(ge=-100, le=100, description="바꿀 양. 키우면 양수, 줄이면 음수 (예: 10, -10)")


class MuteArgs(ToolArgs):
    mute: bool = Field(description="true면 음소거, false면 음소거 해제")


def _err(e: Exception) -> ToolResult:
    return ToolResult(False, True, f"볼륨 장치에 접근하지 못했어요 ({type(e).__name__}). 스피커 연결을 확인해 주세요.")


def make_specs(backend: VolumeBackend | None = None) -> list[ToolSpec]:
    be = backend or PycawBackend()

    def apply(level: int) -> ToolResult:
        level = max(0, min(100, level))
        try:
            be.set_level(level)
            got, muted = be.get()
        except Exception as e:  # noqa: BLE001
            return _err(e)
        if abs(got - level) > 1:
            return ToolResult(False, True, f"볼륨을 {level}로 바꾸려 했지만 현재 {got}이에요.")
        note = " (음소거 상태라 소리는 나지 않아요)" if muted else ""
        return ToolResult(True, True, f"볼륨을 {got}로 맞췄어요.{note}", {"level": got, "muted": muted})

    def set_volume(a: SetVolumeArgs) -> ToolResult:
        return apply(a.level)

    def change_volume(a: ChangeVolumeArgs) -> ToolResult:
        try:
            cur, _ = be.get()
        except Exception as e:  # noqa: BLE001
            return _err(e)
        return apply(cur + a.delta)

    def set_mute(a: MuteArgs) -> ToolResult:
        try:
            be.set_mute(a.mute)
            _, muted = be.get()
        except Exception as e:  # noqa: BLE001
            return _err(e)
        if muted != a.mute:
            return ToolResult(False, True, "음소거 상태를 바꾸지 못했어요.")
        return ToolResult(True, True, "음소거했어요." if muted else "음소거를 해제했어요.", {"muted": muted})

    def get_volume(_: NoArgs) -> ToolResult:
        try:
            level, muted = be.get()
        except Exception as e:  # noqa: BLE001
            return _err(e)
        return ToolResult(True, True, f"현재 볼륨은 {level}{', 음소거 상태' if muted else ''}예요.",
                          {"level": level, "muted": muted})

    return [
        ToolSpec("set_volume", "시스템 볼륨을 0~100 사이 값으로 설정한다.", SetVolumeArgs, RiskLevel.LOW, set_volume, 5),
        ToolSpec("change_volume", "시스템 볼륨을 현재 값에서 delta만큼 키우거나 줄인다. '조금'은 10 정도.",
                 ChangeVolumeArgs, RiskLevel.LOW, change_volume, 5),
        ToolSpec("set_mute", "시스템 소리를 음소거하거나 음소거를 해제한다.", MuteArgs, RiskLevel.LOW, set_mute, 5),
        ToolSpec("get_volume", "현재 시스템 볼륨과 음소거 상태를 알려준다.", NoArgs, RiskLevel.LOW, get_volume, 5),
    ]

