# coding: utf-8
"""大橘 · 新手大礼包领取弹窗。

更新完成后自动弹出（由 data/bigju_newbie_gift_pending.json 标记触发），
背包内也常驻「领取礼包」入口供找回。弹窗内列出全部食品、道具及限时规则，
领取后调用 PetData.claim_newbie_gift() 真实发放并清除标记。
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QWidget, QLabel, QPushButton, QFrame,
                               QGraphicsDropShadowEffect, QSizePolicy,
                               QVBoxLayout, QHBoxLayout, QGridLayout, QScrollArea)

import DyberPet.settings as settings
from DyberPet.conf import (bigju_newbie_gift_catalog, newbie_gift_claimed,
                           clear_newbie_gift_pending, NEWBIE_GIFT_SECONDS)


class NewbieGiftDialog(QDialog):
    """礼包说明 + 领取按钮；领取成功后发出 claimed 信号供界面刷新。"""

    claimed = Signal(bool, str)

    def __init__(self, parent=None):
        # 独立顶层窗口，避免以桌宠浮层为 parent 导致弹窗盖住角色。
        super().__init__(None)
        self._pet_anchor = parent if isinstance(parent, QWidget) else None
        self.setWindowTitle('新手大礼包')
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName('newbieGiftDialog')
        self.setFixedSize(520, 520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        card = QFrame(self)
        card.setObjectName('giftCard')
        outer.addWidget(card)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(24)
        shadow.setColor(QGuiApplication.palette().windowText().color())
        shadow.setOffset(0, 3)
        card.setGraphicsEffect(shadow)
        card.setStyleSheet("""
            #giftCard { background:#ffffff; border:1px solid #dfe3ea; border-radius:16px; }
            QLabel { background:transparent; }
            #giftTitle { color:#111827; font-size:18px; font-weight:700; }
            #giftSubtitle { color:#6b7280; font-size:12px; }
            #giftBadge { color:#ffffff; background:#f59e0b; border-radius:10px;
                         font-size:11px; font-weight:600; padding:3px 10px; }
            #giftSectionTitle { color:#1f2937; font-size:13px; font-weight:700; }
            #giftSectionHint { color:#6b7280; font-size:11px; }
            #foodChip { background:#fff7ed; color:#9a3412; border:1px solid #fed7aa;
                        border-radius:9px; font-size:11px; padding:4px 9px; }
            #timedChip { background:#eff6ff; color:#1d4ed8; border:1px solid #bfdbfe;
                         border-radius:9px; font-size:11px; padding:4px 9px; }
            #ruleBox { background:#f8fafc; border:1px solid #e8edf3; border-radius:9px;
                       color:#4b5563; font-size:11px; }
            #giftClose { border:none; background:transparent; color:#9ca3af;
                         font-size:18px; min-width:26px; max-width:26px; min-height:26px;
                         border-radius:13px; }
            #giftClose:hover { background:#f3f4f6; color:#374151; }
            QPushButton { border-radius:7px; padding:7px 16px; font-size:12px; min-height:20px;
                          background:#f3f4f6; color:#4b5563; border:1px solid #e5e7eb; }
            QPushButton:hover { background:#e9ebef; }
            QPushButton[primary="true"] { background:#2563eb; color:#ffffff; border:1px solid #2563eb; }
            QPushButton[primary="true"]:hover { background:#1d4ed8; }
            QPushButton[primary="true"]:disabled { background:#9ca3af; border-color:#9ca3af; }
        """)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)

        # 标题
        title_row = QHBoxLayout()
        badge = QLabel('NEW', card)
        badge.setObjectName('giftBadge')
        title = QLabel('欢迎回家，大橘的新手礼包', card)
        title.setObjectName('giftTitle')
        close = QPushButton('×', card)
        close.setObjectName('giftClose')
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.close)
        title_row.addWidget(badge)
        title_row.addSpacing(8)
        title_row.addWidget(title, 1)
        title_row.addWidget(close)
        layout.addLayout(title_row)

        subtitle = QLabel('点击下方「领取礼包」，所有物品会立即放进背包。', card)
        subtitle.setObjectName('giftSubtitle')
        layout.addWidget(subtitle)

        food, timed = bigju_newbie_gift_catalog()

        # 食品 + 道具：紧凑分区，全部一屏可见（滚动区会把 chip 行裁掉）。
        content = QWidget(card)
        content.setStyleSheet('background:transparent;')
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 2, 0, 2)
        cl.setSpacing(6)
        layout.addWidget(content, 1)

        cl.addWidget(self._section_title('🍚  食品 · 永久保留'))
        cl.addWidget(self._section_hint('领取后可直接食用；正常消耗或售卖会减少数量。'))
        cl.addLayout(self._chips(food, 'foodChip'))

        cl.addSpacing(6)
        cl.addWidget(self._section_title('🎁  收藏道具 · 2 小时限时'))
        cl.addWidget(self._section_hint('从领取瞬间开始计时，到期自动回收赠送的那一份。'))
        cl.addLayout(self._chips(timed, 'timedChip'))

        rule = QLabel(
            '规则：食品赠品永久保留；收藏道具赠送份在 %d 小时内有效，'
            '到期后需按正常解锁条件购买。若已自行额外购买，赠送份到期不会影响自购数量。'
            % (NEWBIE_GIFT_SECONDS // 3600), content)
        rule.setObjectName('ruleBox')
        rule.setWordWrap(True)
        rule.setContentsMargins(10, 8, 10, 8)
        cl.addWidget(rule)

        # 按钮行
        btn_row = QHBoxLayout()
        btn_row.setSpacing(9)
        btn_row.addStretch(1)
        self.later_btn = QPushButton('稍后再说', card)
        self.later_btn.setObjectName('giftLaterBtn')
        self.later_btn.clicked.connect(self.close)
        self.claim_btn = QPushButton('领取礼包', card)
        self.claim_btn.setObjectName('giftClaimBtn')
        self.claim_btn.setProperty('primary', True)
        self.claim_btn.clicked.connect(self._claim)
        btn_row.addWidget(self.later_btn)
        btn_row.addWidget(self.claim_btn)
        layout.addLayout(btn_row)

        # 已领取时直接禁用按钮
        if newbie_gift_claimed(getattr(settings, 'pet_data', None)):
            self.claim_btn.setEnabled(False)
            self.claim_btn.setText('已领取')

    @staticmethod
    def _section_title(text):
        label = QLabel(text)
        label.setObjectName('giftSectionTitle')
        return label

    @staticmethod
    def _section_hint(text):
        label = QLabel(text)
        label.setObjectName('giftSectionHint')
        return label

    @staticmethod
    def _chips(names, object_name):
        grid = QGridLayout()
        grid.setSpacing(6)
        columns = 4
        for index, name in enumerate(names):
            chip = QLabel(name)
            chip.setObjectName(object_name)
            chip.setAlignment(Qt.AlignCenter)
            # QLabel 在 QGridLayout 中默认垂直策略可能压成 0 高，明确给高度。
            chip.setMinimumHeight(24)
            chip.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            grid.addWidget(chip, index // columns, index % columns)
        return grid

    def _claim(self):
        try:
            ok, message = settings.pet_data.claim_newbie_gift()
        except Exception as exc:
            ok, message = False, str(exc)
        if ok:
            clear_newbie_gift_pending()
            self.claim_btn.setEnabled(False)
            self.claim_btn.setText('已领取')
        self.claimed.emit(ok, message)
        if ok:
            self.close()


_ACTIVE_GIFT_DIALOG = None


def show_newbie_gift_dialog(parent=None):
    """显示礼包领取弹窗（同一时刻只保留一个）。"""
    global _ACTIVE_GIFT_DIALOG
    if _ACTIVE_GIFT_DIALOG is not None and _ACTIVE_GIFT_DIALOG.isVisible():
        _ACTIVE_GIFT_DIALOG.raise_()
        _ACTIVE_GIFT_DIALOG.activateWindow()
        return _ACTIVE_GIFT_DIALOG
    dialog = NewbieGiftDialog(parent)
    _ACTIVE_GIFT_DIALOG = dialog
    try:
        from DyberPet.update_manager import place_window_away_from_pet
        place_window_away_from_pet(dialog, dialog._pet_anchor)
    except Exception:
        pass
    dialog.show()
    return dialog
