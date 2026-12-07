"""Declarative Roadmap / Upcoming Modules workspace pages («Скоро в CopyShift»)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ui.icons import svg_pixmap
from app.ui.theme import ThemePalette


@dataclass(frozen=True)
class UpcomingModuleSpec:
    module_id: str
    title: str
    badge: str
    subtitle: str
    icon_name: str
    features: List[Tuple[str, str]]
    quick_jump_label: str
    quick_jump_target: str


UPCOMING_MODULES: Dict[str, UpcomingModuleSpec] = {
    "pdf_tools": UpcomingModuleSpec(
        module_id="pdf_tools",
        title="PDF-инструменты",
        badge="Запланировано · v2.3",
        subtitle="Визуальный редактор страниц PDF прямо внутри CopyShift: перетаскивание страниц, удаление лишних листов, склейка, сжатие и штампы.",
        icon_name="pdf_tools",
        features=[
            ("Визуальная сортировка страниц", "Просмотр миниатюр всех страниц PDF, поворот отдельных листов, удаление пустых и изменение порядка мышью."),
            ("Разрезка и извлечение диапазонов", "Разделение многостраничных договоров и учебников на отдельные файлы по диапазонам или по каждой странице."),
            ("Сжатие под Госуслуги и почту", "Умная оптимизация изображений внутри PDF с предпросмотром итогового веса до сохранения."),
            ("Нумерация и водяные знаки", "Добавление номеров страниц, штампа «КОПИЯ ВЕРНА» и текстовых водяных знаков на весь документ."),
        ],
        quick_jump_label="Базовая склейка и сжатие уже работают в «Конвертации» →",
        quick_jump_target="convert",
    ),
    "print_layouts": UpcomingModuleSpec(
        module_id="print_layouts",
        title="Макеты печати и полиграфия",
        badge="Запланировано · v2.4",
        subtitle="Быстрая миллиметровая вёрстка типовых заказов копицентра с точными линиями реза и вылетами под гильотину или резак.",
        icon_name="print_layout",
        features=[
            ("Визитки 90×50 мм на лист A4", "Автоматическая раскладка 10 или 12 визиток на A4/SRA3 с двухсторонним совмещением и метками реза."),
            ("Буклеты и брошюры A5 из A4", "Спуск полос для двусторонней печати и сгибания пополам (порядок страниц рассчитывается сам)."),
            ("N-up: 2, 4, 6, 9 страниц на лист", "Экономная раскладка презентаций, шпаргалок, этикеток и карточек на один лист A4 или A3."),
            ("Постерная печать по частям", "Разбиение большого плаката на 2×2 или 3×3 листа A4 с полями для склейки."),
        ],
        quick_jump_label="Раскладка 2×2, паспорт на A4 и 10×15 уже доступны сейчас →",
        quick_jump_target="convert",
    ),
}


class UpcomingModulePage(QWidget):
    """Clean, informative roadmap workspace page for upcoming CopyShift categories."""

    navigate_requested = Signal(str)

    def __init__(self, spec: UpcomingModuleSpec, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self._palette = palette
        self._build_ui()
        self.apply_theme(palette)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        # Hero header card
        hero = QFrame()
        hero.setObjectName("Card")
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(20, 18, 20, 18)
        h_lay.setSpacing(16)

        self._icon_box = QLabel()
        self._icon_box.setFixedSize(56, 56)
        self._icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(5)

        top_r = QHBoxLayout()
        top_r.setSpacing(10)
        title = QLabel(self.spec.title)
        title.setObjectName("PageTitle")
        badge = QLabel(self.spec.badge)
        badge.setObjectName("PillInfo")
        top_r.addWidget(title)
        top_r.addWidget(badge)
        top_r.addStretch(1)

        sub = QLabel(self.spec.subtitle)
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        txt_col.addLayout(top_r)
        txt_col.addWidget(sub)

        h_lay.addWidget(self._icon_box, 0, Qt.AlignmentFlag.AlignTop)
        h_lay.addLayout(txt_col, 1)
        root.addWidget(hero)

        # Planned tools 2x2 grid
        sec_lbl = QLabel("Что появится в этом разделе")
        sec_lbl.setObjectName("SectionTitle")
        root.addWidget(sec_lbl)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        for idx, (feat_title, feat_desc) in enumerate(self.spec.features):
            card = QFrame()
            card.setObjectName("RoadmapCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 14, 16, 14)
            cl.setSpacing(6)
            ft = QLabel(feat_title)
            ft.setStyleSheet("font-weight: 700; font-size: 13.5px;")
            fd = QLabel(feat_desc)
            fd.setObjectName("MutedLabel")
            fd.setWordWrap(True)
            cl.addWidget(ft)
            cl.addWidget(fd)
            cl.addStretch(1)
            grid.addWidget(card, idx // 2, idx % 2)
        root.addLayout(grid)

        # Action footer linking to working tools today
        foot = QHBoxLayout()
        btn_jump = QPushButton(self.spec.quick_jump_label)
        btn_jump.setObjectName("PrimaryBtn")
        btn_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_jump.clicked.connect(lambda: self.navigate_requested.emit(self.spec.quick_jump_target))
        foot.addWidget(btn_jump)
        foot.addStretch(1)
        root.addLayout(foot)
        root.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._icon_box.setStyleSheet(f"background-color: {palette.accent_soft}; border-radius: 14px;")
        self._icon_box.setPixmap(svg_pixmap(self.spec.icon_name, color=palette.accent, size=28, accent=palette.accent))
