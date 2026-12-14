"""HUD 부품: 격자 배경, 모서리 브래킷 패널, 리액터 코어(고라), 상단 헤더, 시스템 계기.

모두 그리기만 한다. 상태 값은 MainWindow가 넣는다.
"""
from __future__ import annotations

import logging
import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
                               QWidget)

from gui import theme as T

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- 배경

class HudBackground(QWidget):
    """창 전체 바탕: 짙은 남색 + 흐린 격자 + 위쪽 은은한 빛.

    테두리 없는 창일 때는 가장자리 EDGE 픽셀을 끌어 크기를 바꾼다 (Windows 기본 크기 조절을 그대로 씀).
    """

    GRID = 28
    EDGE = 6

    def __init__(self) -> None:
        super().__init__()
        self.resizable = False
        self.setMouseTracking(True)

    def edges_at(self, pos) -> Qt.Edge:
        if not self.resizable or self.window().isMaximized():
            return Qt.Edge(0)
        e, x, y, w, h = self.EDGE, pos.x(), pos.y(), self.width(), self.height()
        edges = Qt.Edge(0)
        if x < e:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - e:
            edges |= Qt.Edge.RightEdge
        if y < e:
            edges |= Qt.Edge.TopEdge
        elif y >= h - e:
            edges |= Qt.Edge.BottomEdge
        return edges

    _CURSOR = {Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor, Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
               Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor, Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor}

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        edges = self.edges_at(e.position().toPoint())
        if edges in self._CURSOR:
            self.setCursor(self._CURSOR[edges])
        elif edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edges:
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        edges = self.edges_at(e.position().toPoint())
        handle = self.window().windowHandle()
        if edges and e.button() == Qt.MouseButton.LeftButton and handle is not None:
            handle.startSystemResize(edges)
            e.accept()
            return
        super().mousePressEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        r = self.rect()
        p.fillRect(r, T.qcolor(T.BG))
        glow = QRadialGradient(QPointF(r.width() * 0.55, -r.height() * 0.15), r.width() * 0.75)
        glow.setColorAt(0, T.qcolor(T.CYAN, 34))
        glow.setColorAt(1, T.qcolor(T.CYAN, 0))
        p.fillRect(r, QBrush(glow))
        p.setPen(QPen(T.qcolor(T.CYAN, 12), 1))
        for x in range(0, r.width(), self.GRID):
            p.drawLine(x, 0, x, r.height())
        for y in range(0, r.height(), self.GRID):
            p.drawLine(0, y, r.width(), y)
        p.end()


# --------------------------------------------------------------------------- 패널

class HudPanel(QWidget):
    """모서리가 잘린 반투명 패널 + 네 귀퉁이 브래킷 + 제목줄 (예: '대화 기록 // LOG')."""

    CUT = 12

    def __init__(self, title: str = "", code: str = "", accent: str = T.CYAN) -> None:
        super().__init__()
        self.accent = accent
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 30 if title else 12, 12, 12)
        self._body.setSpacing(8)
        self.title, self.code = title, code
        self.shrinkable = False   # True면 창 최소 너비 계산에서 빠진다 (좁은 창에서는 MainWindow가 숨김)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(0, 0) if self.shrinkable else hint

    def body(self) -> QVBoxLayout:
        return self._body

    def _shape(self) -> QPainterPath:
        w, h, c = self.width() - 1, self.height() - 1, self.CUT
        path = QPainterPath()
        path.moveTo(c, 0)
        path.lineTo(w, 0)
        path.lineTo(w, h - c)
        path.lineTo(w - c, h)
        path.lineTo(0, h)
        path.lineTo(0, c)
        path.closeSubpath()
        return path

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = self._shape()
        p.fillPath(shape, T.qcolor(T.PANEL, 214))
        p.setPen(QPen(T.qcolor(T.LINE), 1))
        p.drawPath(shape)
        # 귀퉁이 강조
        a = T.qcolor(self.accent, 230)
        p.setPen(QPen(a, 2))
        w, h, c, L = self.width() - 1, self.height() - 1, self.CUT, 18
        p.drawLine(QPointF(0, c), QPointF(c, 0))
        p.drawLine(QPointF(c, 0), QPointF(c + L, 0))
        p.drawLine(QPointF(0, c), QPointF(0, c + L))
        p.drawLine(QPointF(w, h - c), QPointF(w - c, h))
        p.drawLine(QPointF(w - c, h), QPointF(w - c - L, h))
        p.drawLine(QPointF(w, h - c), QPointF(w, h - c - L))
        if self.title:
            p.setPen(T.qcolor(self.accent))
            p.setFont(T.font("hud", 12, bold=True, spacing=1.5))
            p.drawText(QRectF(18, 6, w - 30, 18), Qt.AlignmentFlag.AlignVCenter, self.title)
            if self.code:
                p.setPen(T.qcolor(T.MUTED))
                p.setFont(T.font("hud", 10, spacing=1.5))
                p.drawText(QRectF(18, 6, w - 30, 18),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.code)
            p.setPen(QPen(T.qcolor(self.accent, 60), 1))
            p.drawLine(QPointF(14, 25), QPointF(w - 10, 25))
        p.end()


# --------------------------------------------------------------------------- 리액터 코어

class ReactorCore(QWidget):
    """돌아가는 동심원 고리 + 가운데 고라 얼굴. 상태에 따라 색·속도·맥박이 바뀐다."""

    FPS = 30
    SPEED = {"대기": 0.35, "준비 중": 1.2, "녹음 중": 2.2, "인식 중": 3.0, "생각 중": 3.0, "말하는 중": 1.8,
             "승인 대기": 0.8, "오류": 0.15, "사용 불가": 0.0, "중단하는 중": 4.0}
    PULSE = {"녹음 중", "말하는 중", "승인 대기"}

    def __init__(self, size: int = 236) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.state = "대기"
        self.color = T.CYAN
        self.face: QPixmap | None = None
        self.angle = 0.0
        self.level = 0.0          # 0~1, 지금 들리는(말하는·듣는) 소리 크기 → 얼굴 둘레 파형
        self._target = 0.0
        self.t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000 // self.FPS)

    def set_state(self, state: str) -> None:
        self.state = state
        self.color = T.STATE_STYLE.get(state, (T.CYAN, ""))[0]
        self.update()

    def pixmap(self) -> QPixmap | None:
        return self.face

    def set_face(self, pm: QPixmap) -> None:
        self.face = pm
        self.update()

    def set_color(self, color: str) -> None:
        self.color = color
        self.update()

    def set_level(self, level: float) -> None:
        self._target = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            return
        self.angle = (self.angle + self.SPEED.get(self.state, 0.5)) % 360
        k = 0.45 if self._target > self.level else 0.18     # 빨리 오르고 천천히 내려감
        self.level += (self._target - self.level) * k
        if self.level < 0.005:
            self.level = 0.0
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.width()
        c = QPointF(s / 2, s / 2)
        R = s / 2 - 4
        col = self.color
        t = time.monotonic() - self.t0
        pulse = (math.sin(t * 4.0) + 1) / 2 if self.state in self.PULSE else 0.35
        lv = self.level
        if lv > 0:
            pulse = max(pulse * 0.4, lv)          # 실제 소리가 있으면 맥박 대신 소리 크기로 빛남

        # 바깥 빛
        g = QRadialGradient(c, R)
        g.setColorAt(0.45, T.qcolor(col, int(40 + 50 * pulse)))
        g.setColorAt(0.75, T.qcolor(col, int(12 + 20 * pulse)))
        g.setColorAt(1.0, T.qcolor(col, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, R, R)

        # 얼굴 둘레 파형 (소리 크기) — 고리보다 먼저 그려서 고리가 위에 보이게
        fr = R * 0.56
        if lv > 0.01:
            p.save()
            p.translate(c)
            bars, base = 72, fr + 4
            room = (R - 14) - base
            for i in range(bars):
                wave = 0.55 + 0.45 * math.sin(i * 0.7 + t * 9) * math.sin(i * 0.23 - t * 5)
                length = 3 + room * lv * max(0.2, wave)
                p.setPen(QPen(T.qcolor(col, int(90 + 150 * lv)), 2.4, Qt.PenStyle.SolidLine,
                              Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(0, -base), QPointF(0, -(base + length)))
                p.rotate(360 / bars)
            p.restore()

        def ring(radius, width, alpha, start, span, n=1, gap=0):
            p.setPen(QPen(T.qcolor(col, alpha), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            rect = QRectF(c.x() - radius, c.y() - radius, radius * 2, radius * 2)
            step = 360 / n
            for i in range(n):
                p.drawArc(rect, int((start + i * step) * 16), int((span - gap) * 16))

        a = self.angle
        # 눈금 고리
        p.save()
        p.translate(c)
        p.rotate(-a * 0.25)
        for i in range(72):
            long = i % 6 == 0
            p.setPen(QPen(T.qcolor(col, 170 if long else 70), 1.6 if long else 1))
            p.drawLine(QPointF(0, -(R - 2)), QPointF(0, -(R - (11 if long else 6))))
            p.rotate(5)
        p.restore()
        ring(R - 18, 2, 120, a * 1.0, 360, n=24, gap=7)                 # 점선 고리
        ring(R - 30, 5, int(150 + 90 * pulse), -a * 1.6, 70, n=3)       # 굵은 호 3개 (반대 방향)
        ring(R - 40, 1.2, 140, a * 2.4, 120, n=2)                       # 가는 호
        ring(R - 46, 1, 90, 0, 360)

        # 얼굴
        rect = QRectF(c.x() - fr, c.y() - fr, fr * 2, fr * 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qcolor(T.BG))
        p.drawEllipse(rect)
        if self.face is not None and not self.face.isNull():
            path = QPainterPath()
            path.addEllipse(rect)
            p.save()
            p.setClipPath(path)
            p.drawPixmap(rect.toRect(), self.face)
            # 홀로그램 느낌의 가로 줄
            p.setPen(QPen(T.qcolor(col, 26), 1))
            y = rect.top()
            while y < rect.bottom():
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                y += 3
            p.restore()
        p.setPen(QPen(T.qcolor(col, int(200 + 55 * pulse)), 2.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)
        p.end()


# --------------------------------------------------------------------------- 계기·헤더

class SystemMonitor:
    """CPU·RAM·GPU 사용량. psutil·NVML이 없거나 실패하면 그 항목만 비운다 (화면 표시는 멈추지 않음)."""

    def __init__(self) -> None:
        self._nv = None
        try:
            import psutil
            self._ps = psutil
            psutil.cpu_percent(None)
        except Exception:  # noqa: BLE001
            self._ps = None
        try:
            import pynvml
            pynvml.nvmlInit()
            self._nv = pynvml
            self._h = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:  # noqa: BLE001
            self._nv = None

    def read(self) -> dict:
        out: dict = {}
        if self._ps is not None:
            try:
                vm = self._ps.virtual_memory()
                out["cpu"] = f"{self._ps.cpu_percent(None):.0f}%"
                out["ram"] = f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.0f}G"
            except Exception:  # noqa: BLE001
                pass
        if self._nv is not None:
            try:
                nv, h = self._nv, self._h
                mem = nv.nvmlDeviceGetMemoryInfo(h)
                out["gpu"] = f"{nv.nvmlDeviceGetUtilizationRates(h).gpu}%"
                out["vram"] = f"{mem.used / 2**30:.1f}/{mem.total / 2**30:.0f}G"
                out["temp"] = f"{nv.nvmlDeviceGetTemperature(h, 0)}°C"
            except Exception:  # noqa: BLE001
                pass
        return out


class Gauge(QWidget):
    """'CPU' 같은 작은 이름표 + 값."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self.key = QLabel(label)
        self.key.setFont(T.font("hud", 10, spacing=1.5))
        self.key.setProperty("muted", True)
        self.value = QLabel("--")
        self.value.setFont(T.font("hud", 15, bold=True))
        self.value.setStyleSheet(f"color:{T.CYAN};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(0)
        lay.addWidget(self.key)
        lay.addWidget(self.value)


class WindowButtons(QWidget):
    """테두리 없는 창의 최소화·최대화·닫기 버튼 (HUD 모양)."""

    minimize = Signal()
    maximize = Signal()
    close = Signal()

    def __init__(self) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.buttons = {}
        for key, text, tip in (("minimize", "—", "최소화"), ("maximize", "□", "최대화"), ("close", "✕", "닫기")):
            b = QPushButton(text)
            b.setObjectName("winbtn_close" if key == "close" else "winbtn")
            b.setFixedSize(38, 28)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(getattr(self, key).emit)
            lay.addWidget(b)
            self.buttons[key] = b

    def set_maximized(self, on: bool) -> None:
        b = self.buttons["maximize"]
        b.setText("❐" if on else "□")
        b.setToolTip("이전 크기로" if on else "최대화")


class HudHeader(QWidget):
    """맨 위 띠: 이름·부제 / 시스템 계기 / 시계 (+ 테두리 없는 창이면 창 버튼, 끌어서 창 이동)."""

    def __init__(self, monitor: SystemMonitor | None = None) -> None:
        super().__init__()
        self.draggable = False
        self.setFixedHeight(64)
        self.monitor = monitor if monitor is not None else SystemMonitor()
        self.logo = QLabel("G.O.R.A")
        self.logo.setFont(T.font("hud", 26, bold=True, spacing=6))
        self.logo.setStyleSheet(f"color:{T.CYAN};")
        self.sub = QLabel("고라 · 로컬 AI 음성 비서  //  ON-DEVICE")
        self.sub.setFont(T.font("hud", 11, spacing=1.5))
        self.sub.setProperty("muted", True)
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.sub.setMinimumWidth(0)
        name = QVBoxLayout()
        name.setSpacing(0)
        name.addWidget(self.logo)
        name.addWidget(self.sub)
        self.status = QLabel("● SYSTEM ONLINE")
        self.status.setFont(T.font("hud", 11, bold=True, spacing=1.5))
        self.status.setStyleSheet(f"color:{T.GREEN};")
        self.gauges = {k: Gauge(lbl) for k, lbl in
                       (("cpu", "CPU"), ("ram", "RAM"), ("gpu", "GPU"), ("vram", "VRAM"), ("temp", "GPU TEMP"))}
        self.clock = QLabel("--:--:--")
        self.clock.setFont(T.font("hud", 24, bold=True, spacing=2))
        self.clock.setStyleSheet(f"color:{T.TEXT};")
        self.date = QLabel("")
        self.date.setFont(T.font("hud", 11, spacing=1.5))
        self.date.setProperty("muted", True)
        self.date.setAlignment(Qt.AlignmentFlag.AlignRight)
        clock = QVBoxLayout()
        clock.setSpacing(0)
        clock.addWidget(self.clock, 0, Qt.AlignmentFlag.AlignRight)
        clock.addWidget(self.date)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 6, 18, 6)
        lay.addLayout(name)
        lay.addSpacing(24)
        lay.addWidget(self.status)
        lay.addStretch(1)
        for gg in self.gauges.values():
            lay.addWidget(gg)
        lay.addSpacing(18)
        lay.addLayout(clock)
        self.win_buttons = WindowButtons()
        self.win_buttons.setVisible(False)
        lay.addSpacing(10)
        lay.addWidget(self.win_buttons, 0, Qt.AlignmentFlag.AlignTop)

        self.compact = False
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)
        self._stats_timer = QTimer(self)
        self._stats_timer.timeout.connect(self.refresh_stats)
        self._stats_timer.start(2000)
        self._tick_clock()
        self.refresh_stats()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """좁은 창에서는 계기 일부를 숨기므로 그 상태 기준의 최소 너비."""
        return QSize(560, 64)

    def set_frameless(self, on: bool) -> None:
        self.draggable = on
        self.win_buttons.setVisible(on)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        handle = self.window().windowHandle()
        if self.draggable and e.button() == Qt.MouseButton.LeftButton and handle is not None:
            handle.startSystemMove()        # Windows 기본 이동 (화면 가장자리 스냅 포함)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self.draggable and e.button() == Qt.MouseButton.LeftButton:
            self.win_buttons.maximize.emit()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def set_online(self, ok: bool, text: str | None = None) -> None:
        color = T.GREEN if ok else T.RED
        self.status.setText(text or ("● SYSTEM ONLINE" if ok else "● LLM OFFLINE"))
        self.status.setStyleSheet(f"color:{color};")

    def _tick_clock(self) -> None:
        now = time.localtime()
        self.clock.setText(time.strftime("%H:%M:%S", now))
        days = "월화수목금토일"
        self.date.setText(time.strftime("%Y.%m.%d", now) + f" ({days[now.tm_wday]})")

    def refresh_stats(self) -> None:
        stats = self.monitor.read()
        for k, gg in self.gauges.items():
            gg.value.setText(stats.get(k, "--"))
            gg.setVisible((k in stats or k in ("cpu", "ram")) and not (self.compact and k in self.EXTRA))

    EXTRA = ("gpu", "vram", "temp")      # 창이 좁으면 숨기는 계기

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        compact = self.width() < 1100
        if compact != self.compact:
            self.compact = compact
            self.refresh_stats()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), T.qcolor("#03070d", 235))
        p.setPen(QPen(T.qcolor(T.CYAN_DIM), 1))
        p.drawLine(0, h - 1, w, h - 1)
        # 아래 선 가운데의 강조 막대
        p.setPen(QPen(T.qcolor(T.CYAN), 3))
        p.drawLine(QPointF(w * 0.4, h - 2), QPointF(w * 0.6, h - 2))
        p.end()


class Readout(QWidget):
    """'STT  cuda:large-v3-turbo' 처럼 이름-값 줄 목록."""

    def __init__(self, rows: list[tuple[str, str]]) -> None:
        super().__init__()
        self.values: dict[str, QLabel] = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        for i, (key, label) in enumerate(rows):
            k = QLabel(label)
            k.setFont(T.font("hud", 10, spacing=1.5))
            k.setProperty("muted", True)
            v = QLabel("-")
            v.setFont(T.font("mono", 12))
            v.setStyleSheet(f"color:{T.TEXT};")
            v.setWordWrap(True)
            v.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            grid.addWidget(k, i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v, i, 1)
            self.values[key] = v
        grid.setColumnStretch(1, 1)

    def set(self, key: str, text: str) -> None:
        if key in self.values:
            self.values[key].setText(text or "-")
            self.values[key].setToolTip(text)
