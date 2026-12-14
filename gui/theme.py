"""HUD 테마 (화면정의서 v0.3): 어두운 남색 바탕 + 시안 발광, 상태별 강조색.

색·글꼴·스타일시트를 한곳에 모은다. 위젯은 여기 상수만 쓴다.
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

# ---- 색
BG = "#050a12"          # 창 바탕
PANEL = "#0a1522"       # 패널
PANEL_2 = "#0e1e30"     # 입력칸·표 머리
LINE = "#143b54"        # 흐린 테두리
CYAN = "#3fe0ff"        # 주 강조 (발광)
CYAN_DIM = "#1d8bb0"
TEXT = "#d4f3ff"
MUTED = "#6b8fa5"
AMBER = "#ffb547"       # 승인·생각
RED = "#ff5468"         # 녹음·오류
GREEN = "#47f5a0"       # 성공·말하기
USER_BG = "#0f3350"

# AI·음성 상태 → (강조색, 영문 표시)
STATE_STYLE = {
    "대기": (CYAN, "STANDBY"),
    "준비 중": ("#5b7f99", "BOOTING"),
    "녹음 중": (RED, "LISTENING"),
    "인식 중": (AMBER, "RECOGNIZING"),
    "생각 중": (AMBER, "THINKING"),
    "말하는 중": (GREEN, "SPEAKING"),
    "오류": (RED, "ERROR"),
    "사용 불가": ("#5b6b78", "OFFLINE"),
    "승인 대기": (AMBER, "AUTH REQUIRED"),
    "중단하는 중": (RED, "ABORTING"),
}

# ---- 글꼴 (Windows 기본 글꼴. Noto Sans KR이 없으면 맑은 고딕, 이모지는 Segoe UI Emoji)
BODY_FAMILIES = ["Noto Sans KR", "Malgun Gothic", "Segoe UI Emoji"]
HUD_FAMILIES = ["Bahnschrift", "Segoe UI", "Malgun Gothic"]
MONO_FAMILIES = ["Consolas", "Malgun Gothic", "Segoe UI Emoji"]


def font(kind: str = "body", px: int = 13, bold: bool = False, spacing: float = 0.0) -> QFont:
    f = QFont()
    f.setFamilies({"body": BODY_FAMILIES, "hud": HUD_FAMILIES, "mono": MONO_FAMILIES}[kind])
    f.setPixelSize(px)
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def qcolor(hex_: str, alpha: int = 255) -> QColor:
    c = QColor(hex_)
    c.setAlpha(alpha)
    return c


_FAM = ", ".join(f'"{f}"' for f in BODY_FAMILIES)
_HUD = ", ".join(f'"{f}"' for f in HUD_FAMILIES)

QSS = f"""
* {{ font-family: {_FAM}; }}
QMainWindow, QDialog {{ background:{BG}; }}
QLabel {{ background:transparent; color:{TEXT}; }}
QLabel[muted="true"] {{ color:{MUTED}; }}
QLabel[tone="ok"] {{ color:{GREEN}; }}
QLabel[tone="bad"] {{ color:{RED}; }}
QToolTip {{ background:{PANEL_2}; color:{TEXT}; border:1px solid {CYAN_DIM}; padding:4px; }}

QPushButton {{ background:rgba(63,224,255,0.04); color:{CYAN}; border:1px solid {CYAN_DIM};
               border-radius:3px; padding:6px 14px; font-family:{_HUD}; font-size:13px; }}
QPushButton:hover {{ background:rgba(63,224,255,0.14); border-color:{CYAN}; }}
QPushButton:pressed {{ background:{CYAN}; color:{BG}; }}
QPushButton:disabled {{ color:#36556a; border-color:#16303f; background:transparent; }}
QPushButton:default {{ border:1px solid {CYAN}; }}
QPushButton#ptt {{ font-size:15px; font-weight:bold; border:2px solid {CYAN}; border-radius:22px;
                   padding:8px 22px; background:rgba(63,224,255,0.08); }}
QPushButton#ptt:hover {{ background:rgba(63,224,255,0.2); }}
QPushButton#ptt:pressed {{ background:rgba(255,84,104,0.25); color:{RED}; border-color:{RED}; }}
QPushButton#ptt:disabled {{ border-color:#1c3444; color:#36556a; background:transparent; }}
QPushButton#danger {{ color:{AMBER}; border-color:{AMBER}; }}
QPushButton#danger:hover {{ background:rgba(255,181,71,0.16); }}
QPushButton#danger:disabled {{ color:#4a4030; border-color:#2a2418; background:transparent; }}
QPushButton#winbtn, QPushButton#winbtn_close {{ background:transparent; border:1px solid {LINE};
               color:{MUTED}; padding:0; font-size:15px; }}
QPushButton#winbtn:hover {{ color:{CYAN}; border-color:{CYAN}; background:rgba(63,224,255,0.12); }}
QPushButton#winbtn_close:hover {{ color:#ffffff; border-color:{RED}; background:rgba(255,84,104,0.55); }}

QPlainTextEdit, QTextEdit, QLineEdit {{ background:{PANEL_2}; color:{TEXT}; border:1px solid {LINE};
               border-radius:3px; padding:6px; selection-background-color:{CYAN_DIM}; }}
QPlainTextEdit:focus, QTextEdit:focus, QLineEdit:focus {{ border:1px solid {CYAN}; }}

QComboBox {{ background:{PANEL_2}; color:{TEXT}; border:1px solid {LINE}; border-radius:3px; padding:4px 8px; }}
QComboBox:hover {{ border-color:{CYAN_DIM}; }}
QComboBox QAbstractItemView {{ background:{PANEL_2}; color:{TEXT}; border:1px solid {CYAN_DIM};
               selection-background-color:#11405c; }}
QCheckBox {{ color:{TEXT}; spacing:8px; }}
QCheckBox::indicator, QTableWidget::indicator {{ width:14px; height:14px; border:1px solid {CYAN_DIM};
               background:{BG}; border-radius:2px; }}
QCheckBox::indicator:checked, QTableWidget::indicator:checked {{ background:{CYAN}; border-color:{CYAN}; }}
QTableWidget::indicator:disabled {{ border-color:#1c3444; background:#0c2433; }}

QTabWidget::pane {{ border:1px solid {LINE}; background:rgba(10,21,34,0.82); top:-1px; }}
QTabBar::tab {{ background:transparent; color:{MUTED}; padding:8px 20px; margin-right:2px;
               border-bottom:2px solid transparent; font-family:{_HUD}; font-size:13px; }}
QTabBar::tab:hover {{ color:{TEXT}; }}
QTabBar::tab:selected {{ color:{CYAN}; border-bottom:2px solid {CYAN}; background:rgba(63,224,255,0.06); }}

QListWidget {{ background:transparent; color:{TEXT}; border:none; outline:0; }}
QListWidget::item {{ padding:7px 8px; border-left:2px solid transparent; border-bottom:1px solid #0f2738; }}
QListWidget::item:hover {{ background:rgba(63,224,255,0.06); }}
QListWidget::item:selected {{ background:rgba(63,224,255,0.14); color:{CYAN}; border-left:2px solid {CYAN}; }}

QTableWidget {{ background:{PANEL}; alternate-background-color:#0c1928; color:{TEXT}; border:1px solid {LINE};
               gridline-color:#10293a; selection-background-color:#11405c; selection-color:{TEXT}; outline:0; }}
QHeaderView::section {{ background:{PANEL_2}; color:{CYAN}; border:none; border-bottom:1px solid {CYAN_DIM};
               padding:6px; font-family:{_HUD}; font-size:12px; }}
QTableCornerButton::section {{ background:{PANEL_2}; border:none; }}

QGroupBox {{ color:{CYAN}; border:1px solid {LINE}; border-radius:3px; margin-top:14px; padding:12px 8px 8px 8px;
               font-family:{_HUD}; }}
QGroupBox::title {{ subcontrol-origin:margin; left:10px; padding:0 6px; }}

QScrollArea {{ background:transparent; border:none; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QScrollBar:vertical {{ background:transparent; width:8px; margin:2px; }}
QScrollBar::handle:vertical {{ background:#1b4a62; border-radius:3px; min-height:30px; }}
QScrollBar::handle:vertical:hover {{ background:{CYAN_DIM}; }}
QScrollBar:horizontal {{ background:transparent; height:8px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:#1b4a62; border-radius:3px; min-width:30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}

QSplitter::handle {{ background:transparent; }}
QStatusBar {{ background:#03070c; color:{MUTED}; border-top:1px solid {LINE}; font-family:{_HUD}; font-size:12px; }}
QStatusBar QLabel {{ color:{MUTED}; padding:0 10px; }}
QMessageBox QLabel {{ color:{TEXT}; }}
QMenu {{ background:{PANEL_2}; color:{TEXT}; border:1px solid {CYAN_DIM}; }}
QMenu::item:selected {{ background:#11405c; }}
"""


def apply(app: QApplication) -> None:
    """앱 전체에 팔레트·글꼴·스타일시트를 적용한다 (대화 상자 포함). 앱당 한 번만.

    다시 적용하면 Qt가 살아 있는 모든 위젯을 다시 꾸미는데, 삭제 대기 중인 창이 있으면 비정상 종료할 수 있다
    (GUI 테스트에서 창을 여러 개 만들 때 실측).
    """
    if app.property("gora_theme_applied"):
        return
    app.setProperty("gora_theme_applied", True)
    pal = QPalette()
    for role, c in ((QPalette.ColorRole.Window, BG), (QPalette.ColorRole.WindowText, TEXT),
                    (QPalette.ColorRole.Base, PANEL_2), (QPalette.ColorRole.AlternateBase, PANEL),
                    (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.Button, PANEL),
                    (QPalette.ColorRole.ButtonText, CYAN), (QPalette.ColorRole.Highlight, "#11405c"),
                    (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.ToolTipBase, PANEL_2),
                    (QPalette.ColorRole.ToolTipText, TEXT), (QPalette.ColorRole.PlaceholderText, "#46677c")):
        pal.setColor(role, QColor(c))
    app.setPalette(pal)
    app.setFont(font("body", 13))
    app.setStyleSheet(QSS)
