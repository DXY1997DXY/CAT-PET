# -*- coding: utf-8 -*-
"""V0.05 scene props: placeable bowls and sleep blanket overlays.

The rule is config driven so future container/content pairs can reuse it
without touching this module.
"""
import json
import os

from PySide6.QtCore import Qt, QObject
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QLabel

import DyberPet.settings as settings
from DyberPet.conf import load_scene_props_config


class _PropLabel(QLabel):
    """Transparent, click-through desktop overlay for one placed prop."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                            Qt.Tool | Qt.WindowTransparentForInput |
                            Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setScaledContents(False)
        self.hide()


class ScenePropsController(QObject):
    def __init__(self, pet_widget, cfg=None):
        super().__init__(pet_widget)
        self.pet = pet_widget
        self.cfg = cfg if isinstance(cfg, dict) and cfg else load_scene_props_config()
        self.slots = self.cfg.get('slots', {}) or {}
        self._base = getattr(settings, 'BASEDIR', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        _state_rel = self.cfg.get('state_file', 'data/bigju_scene_props.json')
        self.state_path = _state_rel if os.path.isabs(_state_rel) else os.path.join(self._base, _state_rel)
        self.state = {}
        self.overlays = {}
        self._pix_cache = {}
        self._sleep_prop_visible = False
        self._suppressed = False
        # V0.06：增量刷新缓存。move_sig 每帧都会触发 refresh()，若无脑
        # setPixmap/raise_/show，多个置顶窗口每帧抢 Z 序 → 视觉闪烁。
        # 这里记住每个 overlay 的上次显示/图片/位置，无变化就直接跳过。
        self._sp_shown = {}
        self._sp_pixkey = {}
        self._sp_lastpos = {}
        self.load()
        self._ensure_overlays()
        self.refresh()

    # ---------- persistence ----------
    def load(self):
        self.state = {}
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.state = data.get('slots', data) if isinstance(data.get('slots', None), dict) else data
        except Exception:
            self.state = {}
        # Drop stale slots and repair malformed records.
        cleaned = {}
        for name, cfg in self.slots.items():
            rec = self.state.get(name)
            if isinstance(rec, dict) and rec.get('placed'):
                states = cfg.get('states', {}) or {}
                state_name = rec.get('state') if rec.get('state') in states else next(iter(states), None)
                if state_name:
                    cleaned[name] = {'placed': True, 'state': state_name}
        self.state = cleaned

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, 'w', encoding='utf-8') as f:
                json.dump({'slots': self.state}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print('scene props save failed:', e)

    # ---------- public API ----------
    def is_placed(self, slot_name):
        rec = self.state.get(slot_name, {})
        return bool(isinstance(rec, dict) and rec.get('placed'))

    def slot_for_base_item(self, item_name):
        for name, cfg in self.slots.items():
            if cfg.get('base_item') == item_name:
                return name
        return None

    def place(self, slot_name):
        cfg = self.slots.get(slot_name)
        if not cfg:
            return False
        states = cfg.get('states', {}) or {}
        first = next(iter(states), None)
        if not first:
            return False
        self.state[slot_name] = {'placed': True, 'state': first}
        self.save()
        self.refresh()
        return True

    def use_item(self, item_name):
        """Return True when the item is a placeable base item."""
        slot = self.slot_for_base_item(item_name)
        return self.place(slot) if slot else False

    def fill(self, item_name):
        """Switch a placed slot to its filled state. Returns the slot name or None."""
        for slot_name, cfg in self.slots.items():
            target = (cfg.get('fillers', {}) or {}).get(item_name)
            if not target or not self.is_placed(slot_name):
                continue
            self.state[slot_name]['state'] = target
            self.save()
            self.refresh()
            return slot_name
        return None

    def clear(self):
        """Reset all placed props; used by save reset and runtime reset."""
        for overlay in self.overlays.values():
            overlay.hide()
        self.state = {}
        self._sleep_prop_visible = False
        self._sp_shown = {}
        self._sp_pixkey = {}
        self._sp_lastpos = {}
        self.save()

    def set_suppressed(self, suppressed):
        """Hide props while a mutually-exclusive visual state is active."""
        value = bool(suppressed)
        if value != self._suppressed:
            self._suppressed = value
            self.refresh()

    def on_frame(self, act_name):
        """Show sleep-prop overlays only for their bound sleep animation."""
        changed = False
        for cfg in self.slots.values():
            if cfg.get('kind') != 'sleep_prop':
                continue
            visible = bool(act_name) and act_name == cfg.get('pet_act')
            if visible != self._sleep_prop_visible:
                self._sleep_prop_visible = visible
                changed = True
        if changed:
            self.refresh()

    # ---------- rendering ----------
    def _ensure_overlays(self):
        if QApplication.instance() is None:
            return
        for name in self.slots:
            if name not in self.overlays:
                self.overlays[name] = _PropLabel()

    def _pixmap(self, rel_path, width, height):
        key = (rel_path, width, height)
        if key in self._pix_cache:
            return self._pix_cache[key]
        path = os.path.join(self._base, 'res', rel_path)
        pix = QPixmap(path)
        if pix.isNull():
            self._pix_cache[key] = None
            return None
        scaled = pix.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._pix_cache[key] = scaled
        return scaled

    def refresh(self):
        """增量刷新：只在显示/图片/位置真正变化时才动窗口。

        V0.06：本方法被 move_sig 每帧触发。旧实现每帧 setPixmap + raise_ +
        show，再加 pet.raise_()，多个置顶透明窗口每帧抢 Z 序 → 视觉闪烁。
        现在算出每个 overlay 的目标状态，与缓存一致就完全跳过，只有真正
        变化时才操作，且 raise_() 只在从隐藏变可见时调用一次。
        """
        if QApplication.instance() is None or not self.pet:
            return
        self._ensure_overlays()
        pet_w, pet_h = max(1, self.pet.width()), max(1, self.pet.height())
        px, py = self.pet.x(), self.pet.y()
        z_changed = False
        for name, cfg in self.slots.items():
            overlay = self.overlays.get(name)
            if overlay is None:
                continue
            rec = self.state.get(name, {})
            visible = not (self._suppressed or not rec.get('placed') or
                           (cfg.get('kind') == 'sleep_prop' and not self._sleep_prop_visible))
            if not visible:
                if self._sp_shown.get(name):
                    overlay.hide()
                    self._sp_shown[name] = False
                continue
            rel = (cfg.get('states', {}) or {}).get(rec.get('state'))
            if not rel:
                if self._sp_shown.get(name):
                    overlay.hide()
                    self._sp_shown[name] = False
                continue
            base_w = max(1, int(pet_w * float(cfg.get('size_ratio', 0.6))))
            if cfg.get('kind') == 'sleep_prop':
                width = base_w
                height = max(1, int(width * 0.5))
            else:
                width = height = base_w
            pix = self._pixmap(rel, width, height)
            if pix is None:
                if self._sp_shown.get(name):
                    overlay.hide()
                    self._sp_shown[name] = False
                continue
            ox = int(pet_w * float(cfg.get('offset_x_ratio', 0)))
            oy = int(pet_h * float(cfg.get('offset_y_ratio', 0)))
            x = px + pet_w // 2 + ox - pix.width() // 2
            y = py + pet_h - pix.height() + oy
            # 图片/尺寸变化才重设 pixmap
            pixkey = (rel, width, height)
            if self._sp_pixkey.get(name) != pixkey:
                overlay.setPixmap(pix)
                overlay.resize(pix.size())
                self._sp_pixkey[name] = pixkey
            # 位置变化才移动
            if self._sp_lastpos.get(name) != (x, y):
                overlay.move(x, y)
                self._sp_lastpos[name] = (x, y)
            # 只在从隐藏变可见时 raise + show
            if not self._sp_shown.get(name):
                overlay.raise_()
                overlay.show()
                self._sp_shown[name] = True
                z_changed = True
        # 宠物窗口只在新道具显示时提一次，避免每帧抢 Z 序。
        if z_changed:
            try:
                self.pet.raise_()
            except Exception:
                pass
