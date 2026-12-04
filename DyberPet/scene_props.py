# -*- coding: utf-8 -*-
"""V0.05 scene props: placeable bowls and sleep blanket overlays.

The rule is config driven so future container/content pairs can reuse it
without touching this module.

V0.08：场景道具（碗/毯子）默认脱离角色，固定在屏幕最下方；鼠标可单独
拖动水平位置，道具自身不会跟随角色移动、也不会自动移动。拖动后的坐标
写入 data/bigju_scene_props.json，重启保持不变。
"""
import json
import os

from PySide6.QtCore import Qt, QObject, QPoint, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QLabel

import DyberPet.settings as settings
from DyberPet.conf import load_scene_props_config


class _PropLabel(QLabel):
    """Transparent desktop overlay for one placed prop.

    V0.08：不再鼠标穿透。左键可拖动，位置由 ScenePropsController 钳制在
    屏幕最下方；右键保持穿透给下层窗口，不干扰桌宠/桌面操作。
    """

    dragMoved = Signal(QPoint, name='dragMoved')
    dragFinished = Signal(name='dragFinished')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                            Qt.Tool | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setScaledContents(False)
        self._drag_offset = None
        self.hide()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_offset = e.globalPos() - self.pos()
            self.raise_()
            e.accept()
        else:
            # 右键不处理，交给下层窗口（桌宠右键菜单等）
            e.ignore()

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and (e.buttons() & Qt.LeftButton):
            self.dragMoved.emit(e.globalPos() - self._drag_offset)
            e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self.dragFinished.emit()
            e.accept()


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
        # V0.08：脱离角色后的自定义坐标 {slot: (x, y)}
        self._custom_pos = {}
        self.load()
        self._init_custom_pos()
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
                    item = {'placed': True, 'state': state_name}
                    # V0.08：保留拖动后的坐标
                    for key in ('pos_x', 'pos_y'):
                        if key in rec:
                            try:
                                item[key] = int(rec[key])
                            except (TypeError, ValueError):
                                pass
                    cleaned[name] = item
        self.state = cleaned

    def _init_custom_pos(self):
        self._custom_pos = {}
        for name, rec in self.state.items():
            if isinstance(rec, dict) and 'pos_x' in rec and 'pos_y' in rec:
                self._custom_pos[name] = (int(rec['pos_x']), int(rec['pos_y']))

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
        # 重新放置时丢弃旧的拖动坐标，让 refresh() 重新贴到屏幕底部
        self._custom_pos.pop(slot_name, None)
        self._sp_lastpos.pop(slot_name, None)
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
        self._custom_pos = {}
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

    # ---------- dragging (V0.08) ----------
    def _screen_for(self, point):
        try:
            return QApplication.screenAt(point) or QApplication.primaryScreen()
        except Exception:
            return QApplication.primaryScreen()

    def _bottom_pos(self, point, width, height, cfg):
        """默认贴到（角色所在）屏幕最下方；水平位置参考角色但不随之移动。"""
        screen = self._screen_for(point)
        if screen is None:
            return max(0, point.x() - width // 2), 0
        geo = screen.availableGeometry()
        px = point.x()
        try:
            pet_w = max(1, self.pet.width())
            px += int(pet_w * float(cfg.get('offset_x_ratio', 0)))
        except Exception:
            pass
        x = px - width // 2
        x = max(geo.left(), min(x, geo.right() - width))
        y = geo.bottom() - height + 1
        return x, y

    def _on_prop_dragged(self, name, global_pos):
        """拖动中：只改水平位置，垂直永远贴屏幕最下方，且不跟随角色。"""
        overlay = self.overlays.get(name)
        if overlay is None:
            return
        screen = self._screen_for(global_pos)
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = max(geo.left(), min(int(global_pos.x()), geo.right() - overlay.width()))
        y = geo.bottom() - overlay.height() + 1
        pos = (x, y)
        self._custom_pos[name] = pos
        rec = self.state.get(name)
        if isinstance(rec, dict):
            rec['pos_x'] = x
            rec['pos_y'] = y
        if self._sp_lastpos.get(name) != pos:
            overlay.move(x, y)
            overlay.raise_()
            self._sp_lastpos[name] = pos

    def _on_prop_drop(self, name):
        self.save()

    # ---------- rendering ----------
    def _ensure_overlays(self):
        if QApplication.instance() is None:
            return
        for name in self.slots:
            if name not in self.overlays:
                label = _PropLabel()
                label.dragMoved.connect(lambda pos, n=name: self._on_prop_dragged(n, pos))
                label.dragFinished.connect(lambda n=name: self._on_prop_drop(n))
                self.overlays[name] = label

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
        现在算出每个 overlay 的目标状态，与缓存一致就完全跳过。

        V0.08：detached 道具使用保存的自定义坐标（默认屏幕最下方），
        不再按 pet.x()/y() 重算，因此角色移动时道具不会跟着走。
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
            if cfg.get('detached', False):
                pos = self._custom_pos.get(name)
                if pos is None:
                    pos = self._bottom_pos(QPoint(px + pet_w // 2, py + pet_h),
                                           pix.width(), pix.height(), cfg)
                    self._custom_pos[name] = pos
                    if isinstance(rec, dict):
                        rec['pos_x'], rec['pos_y'] = pos
                    self.save()
                x, y = pos
            else:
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
                # 尺寸变了要重新贴底
                if cfg.get('detached', False) and name in self._custom_pos:
                    geo_screen = self._screen_for(QPoint(x, y))
                    if geo_screen is not None:
                        geo = geo_screen.availableGeometry()
                        x = max(geo.left(), min(x, geo.right() - pix.width()))
                        y = geo.bottom() - pix.height() + 1
                        self._custom_pos[name] = (x, y)
                        if isinstance(rec, dict):
                            rec['pos_x'], rec['pos_y'] = x, y
                        self.save()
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
