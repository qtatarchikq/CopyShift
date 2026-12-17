"""Built-in interactive CopyShift Operator Guide («Инструкция», hotkey F1)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.meta import APP_VERSION
from app.ui.icons import svg_pixmap
from app.ui.theme import ThemePalette


@dataclass(frozen=True)
class _GuideSection:
    icon: str
    tone: str
    title: str
    bullets: List[str]
    keywords: str


_GUIDE_SECTIONS: List[_GuideSection] = [
    _GuideSection(
        icon="convert",
        tone="accent",
        title="Конвертация и быстрые сценарии",
        bullets=[
            "Перетащите файлы или целую папку прямо в окно (или кликните ПКМ по файлу в Проводнике → «Открыть в CopyShift»).",
            "Выберите готовую задачу в сетке 4×2 (например, «Паспорт → 1 лист A4», «4 фото на лист A4», «Фото с iPhone → JPG», «Ч/Б для печати», «Сжать для Госуслуг»).",
            "Порядок страниц перед склейкой в PDF можно менять перетаскиванием строк мышью.",
            "Свои повторяющиеся настройки сохраняйте кнопкой «+ Свой сценарий» — они всегда под рукой.",
        ],
        keywords="конвертация паспорт heic iphone pdf jpg png docx word excel ч/б скан сжатие госуслуги сценарий очередь",
    ),
    _GuideSection(
        icon="id_photo",
        tone="emerald",
        title="Фото на документы (1:1 в миллиметрах)",
        bullets=[
            "Откройте портрет во вкладке «Фото на документы» — умный «✦ Авто ГОСТ» (Ctrl+G) сам найдёт зрачки, подбородок и макушку волос, выровняет наклон и выставит пропорции по ГОСТ.",
            "Выбирайте точный размер фотобумаги: «4×6″ (102×152)» для стандартной фотобумаги Epson/Lomond/Canon, «10×15 (100×150)», «13×18» или «A4».",
            "Если принтер искажает масштаб (например, выдаёт 3.6×4.6 вместо 3.5×4.5 см), нажмите «⚙ Точность мм», введите замер линейкой — поправка сохранится навсегда.",
            "Жмите «Печать 1:1» для прямой печати на принтер Windows в точных миллиметрах (минуя авто-масштаб браузера и Windows Фото), при желании включив «Контрольную линейку 50 мм».",
        ],
        keywords="фото документы 3x4 3.5x4.5 4x6 5x5 паспорт виза гост автоподгон зрачки калибровка точность линейка 50мм печать 1:1 10x15 13x18 a4 уголок",
    ),
    _GuideSection(
        icon="ai_tools",
        tone="purple",
        title="ИИ-обработка фото, сканов и документов",
        bullets=[
            "Удаление фона: вырезает товары, портреты и логотипы в прозрачный PNG или на любой цветной фон — можно сразу пачкой, без интернета.",
            "Очистка сканов и фото с телефона: находит 4 угла листа (можно поправить мышью), убирает тени и серую бумагу с сохранением синих печатей и сохраняет в A4 PDF.",
            "Улучшить фото 2×/4×: делает чёткие фото для печати 10×15 и A4 или убирает размытие и «квадратики» из WhatsApp / Telegram (со шторкой «До / После»).",
            "Документы (ИИ): при подключённом ключе DeepSeek в Настройках перепечатывает сканы в Word, составляет заявления, объявления A4, правит ошибки и переносит таблицы в Excel.",
        ],
        keywords="ии фон удалить вырезать нейросеть скан тени перспектива улучшить фото 4x 2x апскейл документы deepseek заявление объявление перевод таблица excel word офлайн",
    ),
    _GuideSection(
        icon="watch",
        tone="amber",
        title="Автопапка (автоматическая обработка)",
        bullets=[
            "Укажите отдельную входящую папку (например, куда сохраняются файлы клиентов из Telegram или со сканера).",
            "Выберите сценарий и нажмите «Запустить автопапку» — все новые файлы будут конвертироваться автоматически.",
            "Безопасность: старые файлы в папке не трогаются, оригиналы не удаляются; папку сохранения выбрать нельзя (защита от цикла).",
            "Включайте «Запускать при старте», только если хотите постоянный автоприём на смене.",
        ],
        keywords="автопапка watch folder telegram сканер автоматическая папка фон мониторинг",
    ),
    _GuideSection(
        icon="history",
        tone="slate",
        title="История заказов, предпросмотр и флешка",
        bullets=[
            "Последние 25 заказов сохраняются между перезапусками во вкладке «История заказов» с поиском и фильтром.",
            "Кнопка «Просмотр» открывает встроенный просмотрщик PDF (с перелистыванием страниц) и фото прямо внутри программы.",
            "«Сохранить на флешку…» открывает системное окно сохранения прямо на нужный диск или USB.",
            "Очистка журнала в истории удаляет только записи списка — готовые файлы на диске остаются нетронутыми.",
        ],
        keywords="история заказов предпросмотр pdf флешка usb сохранить открыть печать удалить",
    ),
    _GuideSection(
        icon="settings",
        tone="accent",
        title="Настройки, темы и обновления в 1 клик",
        bullets=[
            "В «Настройках» задаётся папка для готовых файлов, светлая или тёмная тема и нагрузка встроенного ИИ на процессор.",
            "Офисные файлы (Word, Excel, PowerPoint) конвертируются через установленный Microsoft Office или LibreOffice с сохранением оформления.",
            "При наличии интернета CopyShift тихо проверяет новые версии, скачивает и обновляется в один клик.",
            "Без интернета все основные функции (конвертация, фото на документы, удаление фона, очистка сканов, улучшение фото) работают полностью локально.",
        ],
        keywords="настройки обновления github перезапуск тема светлая тёмная word excel libreoffice офлайн ключ deepseek",
    ),
]

_SHORTCUTS: List[Tuple[str, str]] = [
    ("F1", "Открыть эту инструкцию"),
    ("Ctrl + G", "Автоподгон лица по ГОСТ"),
    ("Колесо мыши", "Приблизить / отдалить фото"),
    ("← ↑ → ↓", "Сдвиг кадра в студии фото"),
    ("Shift + Стрелки", "Точный мелкий сдвиг кадра"),
    ("Перетаскивание", "Добавить файлы / папки или поменять порядок"),
]


class HelpPage(QWidget):
    """Clean searchable Light/Dark Pro operator guide accessible from sidebar, header '?' and F1."""

    navigate_requested = Signal(str)

    def __init__(self, palette: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._cards: List[Tuple[_GuideSection, QFrame, QLabel]] = []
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
        root.setContentsMargins(20, 16, 20, 20)
        root.setSpacing(13)

        # Top header + live search input
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        title = QLabel("Инструкция оператора")
        title.setObjectName("PageTitle")
        sub = QLabel(f"Краткая шпаргалка по работе с CopyShift v{APP_VERSION} на смене · горячая клавиша F1")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        sub.setMinimumWidth(0)
        sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        t_col.addWidget(title)
        t_col.addWidget(sub)
        hdr.addLayout(t_col, 1)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Поиск (паспорт, 3×4, ИИ, печать…)")
        self._search.setClearButtonEnabled(True)
        self._search.setMinimumWidth(0)
        self._search.setMaximumWidth(360)
        self._search.textChanged.connect(self._filter_sections)
        hdr.addWidget(self._search, 1, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(hdr)

        # Quick-start 3-step banner
        hero = QFrame()
        hero.setObjectName("TonalCard")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(12)

        for num, heading, desc in (
            ("1", "Бросьте файлы или папку", "Поддерживаются фото, HEIC, PDF, Word, Excel и PPTX"),
            ("2", "Кликните нужную задачу", "Паспорт A4, 4 фото, Фото 3×4 с ИИ-фоном или формат"),
            ("3", "Печатайте или на флешку", "Открыть / Печать, Просмотр PDF и Сохранить как…"),
        ):
            step_box = QHBoxLayout()
            step_box.setSpacing(9)
            n = QLabel(num)
            n.setObjectName("StepNum")
            n.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tc = QVBoxLayout()
            tc.setSpacing(1)
            h_lbl = QLabel(heading)
            h_lbl.setStyleSheet("font-weight: 700; font-size: 12.5px;")
            h_lbl.setWordWrap(True)
            h_lbl.setMinimumWidth(0)
            h_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            d_lbl = QLabel(desc)
            d_lbl.setObjectName("MutedLabel")
            d_lbl.setStyleSheet("font-size: 11px;")
            d_lbl.setWordWrap(True)
            tc.addWidget(h_lbl)
            tc.addWidget(d_lbl)
            step_box.addWidget(n, 0, Qt.AlignmentFlag.AlignTop)
            step_box.addLayout(tc, 1)
            hl.addLayout(step_box, 1)
        root.addWidget(hero)

        # 2-column guide cards grid
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)

        for idx, sec in enumerate(_GUIDE_SECTIONS):
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(15, 13, 15, 13)
            cl.setSpacing(7)

            ch = QHBoxLayout()
            ch.setSpacing(9)
            icon_lbl = QLabel()
            icon_lbl.setFixedSize(28, 28)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ct = QLabel(sec.title)
            ct.setObjectName("SectionTitle")
            ct.setWordWrap(True)
            ch.addWidget(icon_lbl)
            ch.addWidget(ct, 1)
            cl.addLayout(ch)

            for bullet in sec.bullets:
                bl = QLabel(f"•  {bullet}")
                bl.setObjectName("MutedLabel")
                bl.setWordWrap(True)
                bl.setStyleSheet("font-size: 12px;")
                cl.addWidget(bl)
            cl.addStretch(1)

            self._cards.append((sec, card, icon_lbl))
            self._grid.addWidget(card, idx // 2, idx % 2)

        root.addLayout(self._grid)

        self._empty_lbl = QLabel("По вашему запросу разделы инструкции не найдены.")
        self._empty_lbl.setObjectName("MutedLabel")
        self._empty_lbl.setWordWrap(True)
        self._empty_lbl.setMinimumWidth(0)
        self._empty_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lbl.setStyleSheet("padding: 20px;")
        self._empty_lbl.setVisible(False)
        root.addWidget(self._empty_lbl)

        # Shortcuts & Quick Jump footer card
        sc_card = QFrame()
        sc_card.setObjectName("Card")
        scl = QVBoxLayout(sc_card)
        scl.setContentsMargins(16, 12, 16, 12)
        scl.setSpacing(9)

        sc_hdr = QHBoxLayout()
        sc_title = QLabel("Горячие клавиши и быстрые переходы")
        sc_title.setObjectName("SectionTitle")
        sc_title.setWordWrap(True)
        sc_title.setMinimumWidth(0)
        sc_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        btn_conv = QPushButton("Перейти к конвертации →")
        btn_conv.setObjectName("SecondaryBtn")
        btn_conv.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_conv.clicked.connect(lambda: self.navigate_requested.emit("convert"))
        btn_id = QPushButton("Студия фото 3×4 →")
        btn_id.setObjectName("SecondaryBtn")
        btn_id.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_id.clicked.connect(lambda: self.navigate_requested.emit("id_photo"))
        btn_ai = QPushButton("ИИ-обработка →")
        btn_ai.setObjectName("SecondaryBtn")
        btn_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ai.clicked.connect(lambda: self.navigate_requested.emit("ai_tools"))
        sc_hdr.addWidget(sc_title, 1)
        scl.addLayout(sc_hdr)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(btn_conv)
        btn_row.addWidget(btn_id)
        btn_row.addWidget(btn_ai)
        btn_row.addStretch(1)
        scl.addLayout(btn_row)

        sc_grid = QGridLayout()
        sc_grid.setHorizontalSpacing(10)
        sc_grid.setVerticalSpacing(8)
        for idx, (key_txt, desc_txt) in enumerate(_SHORTCUTS):
            chip = QFrame()
            chip.setObjectName("TonalCard")
            chl = QHBoxLayout(chip)
            chl.setContentsMargins(9, 6, 10, 6)
            chl.setSpacing(8)
            kl = QLabel(key_txt)
            kl.setObjectName("PillInfo")
            dl = QLabel(desc_txt)
            dl.setObjectName("MutedLabel")
            dl.setStyleSheet("font-size: 11.5px;")
            dl.setWordWrap(True)
            chl.addWidget(kl)
            chl.addWidget(dl, 1)
            sc_grid.addWidget(chip, idx // 3, idx % 3)
        scl.addLayout(sc_grid)
        root.addWidget(sc_card)

        root.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

    def _filter_sections(self, text: str) -> None:
        q = text.strip().lower()
        while self._grid.count():
            self._grid.takeAt(0)
        visible_idx = 0
        for sec, card, _icon_lbl in self._cards:
            hay = f"{sec.title} {' '.join(sec.bullets)} {sec.keywords}".lower()
            matched = (not q) or all(tok in hay for tok in q.split())
            card.setVisible(matched)
            if matched:
                self._grid.addWidget(card, visible_idx // 2, visible_idx % 2)
                visible_idx += 1
        self._empty_lbl.setVisible(visible_idx == 0)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        tone_map = {
            "accent": (palette.accent_soft, palette.accent),
            "emerald": (palette.emerald_soft, palette.emerald_ink),
            "amber": (palette.amber_soft, palette.amber_ink),
            "purple": (palette.purple_soft, palette.purple_ink),
            "slate": (palette.slate_soft, palette.slate_ink),
        }
        for sec, _card, icon_lbl in self._cards:
            bg, fg = tone_map.get(sec.tone, (palette.accent_soft, palette.accent))
            icon_lbl.setStyleSheet(f"background-color: {bg}; border-radius: 8px;")
            icon_lbl.setPixmap(svg_pixmap(sec.icon, color=fg, size=15, accent=palette.accent))
