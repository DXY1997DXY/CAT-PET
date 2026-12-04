import sys
from sys import platform
import time
import math
import types
import random
import inspect
import webbrowser
from typing import List
from pathlib import Path
from collections import deque
import pynput.mouse as mouse

from PySide6.QtWidgets import *
from PySide6.QtCore import Qt, QTimer, QObject, QPoint, QEvent, QElapsedTimer
from PySide6.QtCore import QObject, QThread, Signal, QRectF, QRect, QSize, QPropertyAnimation, QAbstractAnimation, QEasingCurve
from PySide6.QtGui import QImage, QPixmap, QIcon, QCursor, QPainter, QFont, QFontMetrics, QAction, QBrush, QPen, QColor, QFontDatabase, QPainterPath, QRegion, QIntValidator, QDoubleValidator

from qfluentwidgets import CaptionLabel, setFont, Action #,RoundMenu
from qfluentwidgets import FluentIcon as FIF
from DyberPet.custom_widgets import SystemTray
from .custom_roundmenu import RoundMenu

from DyberPet.conf import *
from DyberPet.utils import *
from DyberPet.modules import *
from DyberPet.Accessory import MouseMoveManager, outfit_entries
from DyberPet.custom_widgets import RoundBarBase, LevelBadge
from DyberPet.bubbleManager import BubbleManager
from DyberPet.scene_props import ScenePropsController

# initialize settings
import DyberPet.settings as settings
settings.init()

basedir = settings.BASEDIR
configdir = settings.CONFIGDIR


# version
dyberpet_version = settings.VERSION
vf = open(os.path.join(configdir,'data/version'), 'w')
vf.write(dyberpet_version)
vf.close()

# some UI size parameters
status_margin = int(3)
statbar_h = int(20)
icons_wh = 20

# system config
sys_hp_tiers = settings.HP_TIERS 
sys_hp_interval = settings.HP_INTERVAL
sys_lvl_bar = settings.LVL_BAR
sys_pp_heart = settings.PP_HEART
sys_pp_item = settings.PP_ITEM
sys_pp_audio = settings.PP_AUDIO


# Pet HP progress bar
class DP_HpBar(QProgressBar):
    hptier_changed = Signal(int, str, name='hptier_changed')
    hp_updated = Signal(int, name='hp_updated')

    def __init__(self, *args, **kwargs):

        super(DP_HpBar, self).__init__(*args, **kwargs)

        self.setFormat('0/100')
        self.setValue(0)
        self.setAlignment(Qt.AlignCenter)
        self.hp_tiers = sys_hp_tiers #[0,50,80,100]

        self.hp_max = 100
        self.interval = 1
        self.hp_inner = 0
        self.hp_perct = 0

        # Custom colors and sizes
        self.bar_color = QColor("#FAC486")  # Fill color
        self.border_color = QColor(0, 0, 0) # Border color
        self.border_width = 1               # Border width in pixels
    
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Full widget rect minus border width to avoid overlap
        full_rect = QRectF(self.border_width / 2.0, self.border_width / 2.0,
                           self.width() - self.border_width, self.height() - self.border_width)
        radius = (self.height() - self.border_width) / 2.0

        # Draw the background rounded rectangle
        painter.setBrush(QBrush(QColor(240, 240, 240)))  # Light gray background
        painter.setPen(QPen(self.border_color, self.border_width))
        painter.drawRoundedRect(full_rect, radius, radius)

        # Create a clipping path for the filled progress that is inset by the border width
        clip_path = QPainterPath()
        inner_rect = full_rect.adjusted(self.border_width, self.border_width, -self.border_width, -self.border_width)
        clip_path.addRoundedRect(inner_rect, radius - self.border_width, radius - self.border_width)
        painter.setClipPath(clip_path)

        # Calculate progress rect and draw it within the clipping region
        progress_width = (self.width() - 2 * self.border_width) * self.value() / self.maximum()
        progress_rect = QRectF(self.border_width, self.border_width,
                               progress_width, self.height() - 2 * self.border_width)

        painter.setBrush(QBrush(self.bar_color))
        painter.setPen(Qt.NoPen)
        painter.drawRect(progress_rect)
        
        # Text drawing
        painter.setClipping(False)  # Disable clipping to draw text over entire bar
        text = self.format()  # Use the format string directly
        painter.setPen(QColor(0, 0, 0))  # Set text color
        font = QFont("Segoe UI", 9, QFont.Normal)
        painter.setFont(font)
        #painter.drawText(full_rect, Qt.AlignCenter, text)
        font_metrics = QFontMetrics(font)
        text_height = font_metrics.height()
        # Draw text in the calculated position
        painter.drawText(full_rect.adjusted(0, -font_metrics.descent()//2, 0, 0), Qt.AlignCenter, text)

    def init_HP(self, change_value, interval_time):
        self.hp_max = int(100*interval_time)
        self.interval = interval_time
        if change_value == -1:
            self.hp_inner = self.hp_max
            settings.pet_data.change_hp(self.hp_inner)
        else:
            self.hp_inner = change_value
        self.hp_perct = math.ceil(round(self.hp_inner/self.interval, 1))
        self.setFormat('%i/100'%self.hp_perct)
        self.setValue(self.hp_perct)
        self._onTierChanged()
        self.hp_updated.emit(self.hp_perct)

    def updateValue(self, change_value, from_mod):

        before_value = self.value()

        if from_mod == 'Scheduler':
            if settings.HP_stop:
                return
            new_hp_inner = max(self.hp_inner + change_value, 0)

        else:

            if change_value > 0:
                new_hp_inner = min(self.hp_inner + change_value*self.interval, self.hp_max)

            elif change_value < 0:
                new_hp_inner = max(self.hp_inner + change_value*self.interval, 0)

            else:
                return 0


        if new_hp_inner == self.hp_inner:
            return 0
        else:
            self.hp_inner = new_hp_inner

        new_hp_perct = math.ceil(round(self.hp_inner/self.interval, 1))
            
        if new_hp_perct == self.hp_perct:
            settings.pet_data.change_hp(self.hp_inner)
            return 0
        else:
            self.hp_perct = new_hp_perct
            self.setFormat('%i/100'%self.hp_perct)
            self.setValue(self.hp_perct)
        
        after_value = self.value()

        hp_tier = sum([int(after_value>i) for i in self.hp_tiers])

        #告知动画模块、通知模块
        if hp_tier > settings.pet_data.hp_tier:
            self.hptier_changed.emit(hp_tier,'up')
            settings.pet_data.change_hp(self.hp_inner, hp_tier)
            self._onTierChanged()

        elif hp_tier < settings.pet_data.hp_tier:
            self.hptier_changed.emit(hp_tier,'down')
            settings.pet_data.change_hp(self.hp_inner, hp_tier)
            self._onTierChanged()
            
        else:
            settings.pet_data.change_hp(self.hp_inner) #.hp = current_value

        self.hp_updated.emit(self.hp_perct)
        return int(after_value - before_value)

    def _onTierChanged(self):
        colors = ["#f8595f", "#f8595f", "#FAC486", "#abf1b7"]
        self.bar_color = QColor(colors[settings.pet_data.hp_tier])  # Fill color
        self.update()
        



# Favorability Progress Bar
class DP_FvBar(QProgressBar):
    fvlvl_changed = Signal(int, name='fvlvl_changed')
    fv_updated = Signal(int, int, name='fv_updated')

    def __init__(self, *args, **kwargs):

        super(DP_FvBar, self).__init__(*args, **kwargs)

        # Custom colors and sizes
        self.bar_color = QColor("#F4665C")  # Fill color
        self.border_color = QColor(0, 0, 0) # Border color
        self.border_width = 1               # Border width in pixels

        self.fvlvl = 0
        self.lvl_bar = sys_lvl_bar #[20, 120, 300, 600, 1200]
        self.points_to_lvlup = self.lvl_bar[self.fvlvl]
        self.setMinimum(0)
        self.setMaximum(self.points_to_lvlup)
        self.setFormat('lv%s: 0/%s'%(int(self.fvlvl), self.points_to_lvlup))
        self.setValue(0)
        self.setAlignment(Qt.AlignCenter)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Full widget rect minus border width to avoid overlap
        full_rect = QRectF(self.border_width / 2.0, self.border_width / 2.0,
                           self.width() - self.border_width, self.height() - self.border_width)
        radius = (self.height() - self.border_width) / 2.0

        # Draw the background rounded rectangle
        painter.setBrush(QBrush(QColor(240, 240, 240)))  # Light gray background
        painter.setPen(QPen(self.border_color, self.border_width))
        painter.drawRoundedRect(full_rect, radius, radius)

        # Create a clipping path for the filled progress that is inset by the border width
        clip_path = QPainterPath()
        inner_rect = full_rect.adjusted(self.border_width, self.border_width, -self.border_width, -self.border_width)
        clip_path.addRoundedRect(inner_rect, radius - self.border_width, radius - self.border_width)
        painter.setClipPath(clip_path)

        # Calculate progress rect and draw it within the clipping region
        progress_width = (self.width() - 2 * self.border_width) * self.value() / self.maximum()
        progress_rect = QRectF(self.border_width, self.border_width,
                               progress_width, self.height() - 2 * self.border_width)

        painter.setBrush(QBrush(self.bar_color))
        painter.setPen(Qt.NoPen)
        painter.drawRect(progress_rect)
        
        # Text drawing
        painter.setClipping(False)  # Disable clipping to draw text over entire bar
        text = self.format()  # Use the format string directly
        painter.setPen(QColor(0, 0, 0))  # Set text color
        font = QFont("Segoe UI", 9, QFont.Normal)
        painter.setFont(font)
        #painter.drawText(full_rect, Qt.AlignCenter, text)
        font_metrics = QFontMetrics(font)
        text_height = font_metrics.height()
        # Draw text in the calculated position
        painter.drawText(full_rect.adjusted(0, -font_metrics.descent()//2, 0, 0), Qt.AlignCenter, text)

    def init_FV(self, fv_value, fv_lvl):
        self.fvlvl = fv_lvl
        self.points_to_lvlup = self.lvl_bar[self.fvlvl]
        self.setMinimum(0)
        self.setMaximum(self.points_to_lvlup)
        self.setFormat('lv%s: %i/%s'%(int(self.fvlvl), fv_value, self.points_to_lvlup))
        self.setValue(fv_value)
        self.fv_updated.emit(self.value(), self.fvlvl)

    def updateValue(self, change_value, from_mod):

        before_value = self.value()

        if from_mod == 'Scheduler':
            if settings.pet_data.hp_tier > 1:
                prev_value = self.value()
                current_value = self.value() + change_value #, self.maximum())
            elif settings.pet_data.hp_tier == 0 and not settings.FV_stop:
                prev_value = self.value()
                current_value = self.value() - 1
            else:
                return 0

        elif change_value != 0:
            prev_value = self.value()
            current_value = self.value() + change_value

        else:
            return 0


        if current_value < self.maximum():
            self.setValue(current_value)

            current_value = self.value()
            if current_value == prev_value:
                return 0
            else:
                self.setFormat('lv%s: %s/%s'%(int(self.fvlvl), int(current_value), int(self.maximum())))
                settings.pet_data.change_fv(current_value)
            after_value = self.value()

            self.fv_updated.emit(self.value(), self.fvlvl)
            return int(after_value - before_value)

        else: #好感度升级
            addedValue = self._level_up(current_value, prev_value)
            self.fv_updated.emit(self.value(), self.fvlvl)
            return addedValue

    def _level_up(self, newValue, oldValue, added=0):
        if self.fvlvl == (len(self.lvl_bar)-1):
            current_value = self.maximum()
            if current_value == oldValue:
                return 0
            self.setFormat('lv%s: %s/%s'%(int(self.fvlvl),int(current_value),self.points_to_lvlup))
            self.setValue(current_value)
            settings.pet_data.change_fv(current_value, self.fvlvl)
            #告知动画模块、通知模块
            self.fvlvl_changed.emit(-1)
            return current_value - oldValue + added

        else:
            #after_value = newValue
            added_tmp = self.maximum() - oldValue
            newValue -= self.maximum()
            self.fvlvl += 1
            self.points_to_lvlup = self.lvl_bar[self.fvlvl]
            self.setMinimum(0)
            self.setMaximum(self.points_to_lvlup)
            self.setFormat('lv%s: %s/%s'%(int(self.fvlvl),int(newValue),self.points_to_lvlup))
            self.setValue(newValue)
            settings.pet_data.change_fv(newValue, self.fvlvl)
            #告知动画模块、通知模块
            self.fvlvl_changed.emit(self.fvlvl)

            if newValue < self.maximum():
                return newValue + added_tmp + added
            else:
                return self._level_up(newValue, 0, added_tmp)




class BigjuSmokeOverlay(QWidget):
    """趴窗沿过场的程序化烟雾浮层：QPainter 画半透明圆点粒子，不依赖任何素材。

    - burst(x, y): 在世界坐标 (x,y) 处冒一团烟，动画 life_ms 后自动淡出并停帧。
    - 用 Qt.Tool | FramelessWindowHint | WindowStaysOnTopHint | WindowTransparentForInput，
      不抢焦点、不吃鼠标，盖在猫/窗口上方也不影响交互。
    """
    finished = Signal(name='smokeFinished')

    def __init__(self, parent=None, cfg=None):
        super().__init__(parent)
        cfg = cfg or {}
        smoke = cfg.get('smoke') or {}
        self._count = max(1, int(smoke.get('particles', 14)))
        self._r0 = float(smoke.get('radius_start', 4))
        self._r1 = float(smoke.get('radius_end', 26))
        self._life = max(60, int(smoke.get('life_ms', 650)))
        colors = smoke.get('colors') or ['#d9d9d9', '#b7b7b7', '#f2f2f2']
        self._colors = [QColor(c) for c in colors] or [QColor('#d9d9d9')]
        self._particles = []
        self._elapsed = 0
        self._active = False
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint |
                            Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def burst(self, world_x, world_y, duration_ms=None):
        """在指定屏幕位置冒烟；duration_ms 可覆盖 life（用于对齐猫的淡入淡出）。"""
        try:
            life = int(duration_ms or self._life)
            self._life = max(60, life)
            # V0.04：放大烟雾画布，给 64px 终半径和向外飘的粒子留足空间
            span = int(self._r1 * 3.2)
            self.setGeometry(int(world_x) - span, int(world_y) - span,
                             span * 2, span * 2)
            random.seed()
            self._particles = []
            for _ in range(self._count):
                ang = random.uniform(0, 2 * math.pi)
                dist = random.uniform(0.2, 1.0)
                self._particles.append({
                    'dx': math.cos(ang) * dist,
                    'dy': math.sin(ang) * dist - 0.25,   # 略微向上飘
                    'r': random.uniform(0.6, 1.3),
                    'color': random.choice(self._colors),
                    'delay': random.uniform(0.0, 0.25),
                })
            self._elapsed = 0
            self._active = True
            self.show()
            self.raise_()
            self._timer.start(30)
        except Exception as e:
            print('bigju smoke burst failed:', e)

    def _tick(self):
        self._elapsed += 30
        if self._elapsed >= self._life:
            self._timer.stop()
            self._active = False
            self.hide()
            self.update()
            self.finished.emit()
            return
        self.update()

    def paintEvent(self, event):
        if not self._active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        progress = min(1.0, self._elapsed / float(self._life))
        for p in self._particles:
            t = (progress - p['delay']) / (1.0 - p['delay']) if p['delay'] < 1 else 1.0
            if t <= 0:
                continue
            t = min(1.0, t)
            radius = (self._r0 + (self._r1 - self._r0) * t) * p['r']
            px = cx + p['dx'] * self._r1 * t
            py = cy + p['dy'] * self._r1 * t
            color = QColor(p['color'])
            color.setAlphaF(max(0.0, 0.55 * (1.0 - t)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(px - radius, py - radius,
                                       radius * 2, radius * 2))
        painter.end()

    def stop(self):
        self._timer.stop()
        self._active = False
        self.hide()


# Pet Object
class PetWidget(QWidget):
    setup_notification = Signal(str, str, name='setup_notification')
    setup_bubbleText = Signal(dict, int, int, name="setup_bubbleText")
    close_bubble = Signal(str, name="close_bubble")
    addItem_toInven = Signal(int, list, name='addItem_toInven')
    fvlvl_changed_main_note = Signal(int, name='fvlvl_changed_main_note')
    fvlvl_changed_main_inve = Signal(int, name='fvlvl_changed_main_inve')
    hptier_changed_main_note = Signal(int, str, name='hptier_changed_main_note')

    setup_acc = Signal(dict, int, int, name='setup_acc')
    change_note = Signal(name='change_note')
    close_all_accs = Signal(name='close_all_accs')

    move_sig = Signal(int, int, name='move_sig')
    #acc_withdrawed = Signal(str, name='acc_withdrawed')
    send_positions = Signal(list, list, name='send_positions')

    lang_changed = Signal(name='lang_changed')
    show_controlPanel = Signal(name='show_controlPanel')

    show_dashboard = Signal(name='show_dashboard')
    show_backpack = Signal(name='show_backpack')
    show_shop = Signal(name='show_shop')
    hp_updated = Signal(int, name='hp_updated')
    fv_updated = Signal(int, int, name='fv_updated')

    compensate_rewards = Signal(name="compensate_rewards")
    refresh_bag = Signal(name="refresh_bag")
    addCoins = Signal(int, name='addCoins')
    # V0.08：随机掉币专用信号，避免用 0 触发随机导致 0 元交易被误判
    randomCoin = Signal(name='randomCoin')
    autofeed = Signal(name='autofeed')

    stopAllThread = Signal(name='stopAllThread')

    taskUI_Timer_update = Signal(name="taskUI_Timer_update")
    taskUI_task_end = Signal(name="taskUI_task_end")
    single_pomo_done = Signal(name="single_pomo_done")

    refresh_acts = Signal(name='refresh_acts')

    outfit_frame = Signal(str, int, str, name='outfit_frame')
    outfit_toggle = Signal(str, bool, name='outfit_toggle')
    outfit_clear = Signal(name='outfit_clear')

    def __init__(self, parent=None, curr_pet_name=None, pets=(), screens=[]):
        """
        宠物组件
        :param parent: 父窗口
        :param curr_pet_name: 当前宠物名称
        :param pets: 全部宠物列表
        """
        super(PetWidget, self).__init__(parent) #, flags=Qt.WindowFlags())
        self.pets = settings.pets
        if curr_pet_name is None:
            self.curr_pet_name = settings.default_pet
        else:
            self.curr_pet_name = curr_pet_name
        #self.pet_conf = PetConfig()

        self.image = None
        self.tray = None

        # 鼠标拖拽初始属性
        self.is_follow_mouse = False
        self.mouse_moving = False
        self.mouse_drag_pos = self.pos()
        self.mouse_pos = [0, 0]

        # Record too frequent mouse clicking
        self.click_timer = QElapsedTimer()
        self.click_interval = 1000  # Max interval in ms to consider consecutive clicks
        self.click_count = 0

        # Screen info
        settings.screens = screens #[i.geometry() for i in screens]
        self.current_screen = settings.screens[0].availableGeometry() #geometry()
        settings.current_screen = settings.screens[0]
        #self.screen_geo = QDesktopWidget().availableGeometry() #screenGeometry()
        self.screen_width = self.current_screen.width() #self.screen_geo.width()
        self.screen_height = self.current_screen.height() #self.screen_geo.height()

        self._init_ui()
        self._init_widget()
        self.init_conf(self.curr_pet_name) # if curr_pet_name else self.pets[0])

        #self._set_menu(pets)
        #self._set_tray()
        self.show()

        self._setup_ui()

        # V0.05：场景道具控制器必须先于动画线程创建，睡眠权重需要读到毯子状态。
        self.scene_props = ScenePropsController(self)
        settings.scene_props = self.scene_props
        self.move_sig.connect(self.scene_props.refresh)

        # 开始动画模块和交互模块
        self.threads = {}
        self.workers = {}
        self.runAnimation()
        self.runInteraction()
        self.runScheduler()
        

        # 初始化重复提醒任务 - feature deleted
        #self.remind_window.initial_task()

        # 启动完毕10s后检查好感度等级奖励补偿
        self.compensate_timer = None
        self._setup_compensate()

    def _setup_compensate(self):
        self._stop_compensate()
        self.compensate_timer = QTimer(singleShot=True, timeout=self._compensate_rewards)
        self.compensate_timer.start(10000)

    def _stop_compensate(self):
        if self.compensate_timer:
            self.compensate_timer.stop()

    def moveEvent(self, event):
        self.move_sig.emit(self.pos().x()+self.width()//2, self.pos().y()+self.height())
        self._reposition_mystery_overlay()

    def enterEvent(self, event):
        # Change the cursor when it enters the window
        self.setCursor(self.cursor_default)
        super().enterEvent(event)

    def leaveEvent(self, event):
        # Restore the original cursor when it leaves the window
        self.setCursor(self.cursor_user)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        """
        鼠标点击事件
        :param event: 事件
        :return:
        """
        
        if event.button() == Qt.RightButton:
            # 打开右键菜单
            if settings.draging:
                return
            self._perch_interrupt()
            #self.setContextMenuPolicy(Qt.CustomContextMenu)
            #self.customContextMenuRequested.connect(self._show_Staus_menu)
            self._show_Staus_menu()
            
        if event.button() == Qt.LeftButton:
            # V0.05：趴窗沿时单击是「提起 → 落下」专用交互，不走拖拽/连点。
            if (getattr(self, '_perch_active', False)
                    and self._perch_lift_click_enabled()
                    and not getattr(self, '_perch_drop_busy', False)):
                self._perch_lift_drop()
                event.accept()
                return
            self._perch_interrupt()
            # V0.03(2026-11-24)：睡觉时连点 6 次（超过 5 次）才唤醒——
            # 只弹一条随机反抗台词，强制舔菊花 15 秒，之后切普通左右行走。
            state = getattr(self, 'bigju_state', None)
            if state == 'sleep':
                self.bigju_drag_hits = getattr(self, 'bigju_drag_hits', 0) + 1
                self._try_sleep_wake(state)
            else:
                self.bigju_say('idle')

            # 左键绑定拖拽
            self.is_follow_mouse = True
            self.mouse_drag_pos = event.globalPos() - self.pos()
            
            if settings.onfloor == 0:
            # Left press activates Drag interaction
            # 大橘：按下先只暂停动画，等真正拖动（鼠标移动）再启动 mousedrag，
            # 这样单击不会把画面闪成站立帧
                if settings.set_fall:              
                    settings.onfloor=0
                settings.draging=1
                self._bigju_drag_pending = True
                self.workers['Animation'].pause()
            
            # Record click（V0.03：1 秒窗口，沿用原有 click_interval=1000ms）
            if self.click_timer.isValid() and self.click_timer.elapsed() <= self.click_interval:
                self.click_count += 1
            else:
                self.click_count = 1
                self.click_timer.restart()
            # V0.03：连点计数达标由 _try_combo_chase 统一处理（press 与双击事件共用）
            self._try_combo_chase(state)
            # 神秘状态：10 分钟内累计点击超过 30 次（press/dblclick 都算一次物理点击）
            self._bigju_mystery_click()

            event.accept()
            #self.setCursor(QCursor(Qt.ArrowCursor))
            self.setCursor(self.cursor_clicked)

    def mouseDoubleClickEvent(self, event):
        """V0.03：双击本身不触发追鼠标，但为连点计数补 1。

        Windows 会把 1 秒内的快速连点合并：7 次物理点击通常只派发 4 次
        mousePress + 3 次 doubleClick（实测）。若只数 press，永远到不了 7，
        连点 7 次触发的功能就形同虚设。这里给每次双击补 1，使 4+3=7 达标；
        正常双击（2 次点击 = 2 press + 1 dblclick）只补到 3，远不至于误触发。
        """
        if event.button() == Qt.LeftButton:
            state = getattr(self, 'bigju_state', None)
            # 系统吞掉的 press 由双击补计（实测 7 次连点 = 4 press + 3 dblclick）
            if state == 'sleep':
                self.bigju_drag_hits = getattr(self, 'bigju_drag_hits', 0) + 1
                self._try_sleep_wake(state)
            else:
                self.click_count = getattr(self, 'click_count', 0) + 1
                self._try_combo_chase(state)
            self._bigju_mystery_click()
        event.accept()

    def _try_sleep_wake(self, state):
        """睡觉连点 ≥6 次（超过 5 次）：弹反抗台词 → 舔菊花 15 秒 → 切左右行走。"""
        if state != 'sleep' or self.bigju_drag_hits < 6:
            return
        self.bigju_drag_hits = 0
        self.bigju_say('sleep_drag')
        try:
            # 状态时长设 16s（比 15s 多 1s 余量），由 QTimer 精确控制 15s 后切 walk，
            # 避免状态机与定时器在同一秒抢切换。
            self.workers['Animation'].bigju_force_act('lick', 'lickbutt', 16)
            self.bigju_state = 'lick'
            self.bigju_interrupt()
            QTimer.singleShot(15000, self._bigju_walk_after_butt)
            self.bigju_log('sleep wake -> lickbutt 15s')
        except Exception as e:
            print('bigju switch state failed:', e)

    def _try_combo_chase(self, state):
        """连点 ≥7 次（超过 6 次）触发追鼠标 30 秒；press 与双击事件共用此判定。"""
        if (self.click_count >= 7 and not getattr(self, '_chase_active', False)
                and state != 'sleep'):
            self.click_count = 0
            self.bigju_start_chase(30)
            self.bigju_say('double_click')
            self.bigju_log('combo chase x7 state=%s' % state)

    def _bigju_walk_after_butt(self):
        """睡觉被连点唤醒：舔菊花 15 秒后切普通左右行走（left_walk/right_walk）。"""
        try:
            anim = self.workers['Animation']
            # 期间若用户主动触发了追鼠标，就不覆盖追击状态
            if getattr(self, '_chase_active', False):
                self.bigju_log('wake walk skipped: chasing')
                return
            anim.bigju_force_state('walk')
            self.bigju_state = 'walk'
            self.bigju_interrupt()
            self.bigju_log('wake -> walk')
        except Exception as e:
            print('bigju wake walk failed:', e)

    def bigju_log(self, msg):
        try:
            path = os.path.join(basedir, 'data', 'bigju.log')
            if os.path.isfile(path) and os.path.getsize(path) > 200 * 1024:
                with open(path, 'rb') as f:
                    tail = f.read()[-64 * 1024:]
                with open(path, 'wb') as f:
                    f.write(tail)
            with open(path, 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S ') + str(msg) + '\n')
        except Exception:
            pass

    def bigju_interrupt(self):
        """break the act that is currently playing so a forced state starts right away"""
        try:
            anim = self.workers['Animation']
            anim.pause()
            QTimer.singleShot(160, self._bigju_resume)
        except Exception as e:
            print('bigju interrupt failed:', e)

    def _bigju_resume(self):
        self.workers['Animation'].resume()

    def bigju_start_chase(self, seconds=30):
        """let the engine play the real run act while we steer towards the cursor"""
        try:
            # 神秘状态/趴窗沿期间不启动追鼠标；这些状态绝不重叠
            if getattr(self, '_mystery_active', False):
                self.bigju_log('chase skipped: mystery state active')
                return
            if getattr(self, '_perch_active', False):
                self.bigju_log('chase skipped: perch active')
                return
            self._chase_end = time.time() + seconds
            self._chase_act = None
            self._chase_active = True
            self._chase_last_x = self.pos().x()
            self._chase_stuck = 0
            self._chase_seam = False
            self._chase_running = False   # 滞回状态：False=等待中，>45px 才进入追
            self._chase_hold_until = 0.0  # 切换动作后的最短驻留截止时刻
            self._chase_wait_act = None  # 到位等待用的普通行走方向（进入等待时按 dx 选一次）
            self.bigju_log('chase start %ss' % seconds)
            if not hasattr(self, '_chase_timer'):
                self._chase_timer = QTimer(self)
                self._chase_timer.timeout.connect(self.bigju_chase_tick)
            self._chase_timer.start(120)
            self.bigju_chase_tick()
        except Exception as e:
            print('bigju chase start failed:', e)

    def bigju_chase_tick(self):
        try:
            if time.time() >= self._chase_end:
                self.bigju_stop_chase()
                return
            cursor = QCursor.pos()
            pet_cx = self.pos().x() + self.width() // 2
            dx = cursor.x() - pet_cx
            cur_geo = self.current_screen
            cursor_on_screen = cur_geo.left() <= cursor.x() <= cur_geo.left() + cur_geo.width()
            # 大橘 fix(2026-11-24)：滞回阈值，消除 run ↔ lickpaw 的高频横跳。
            # 旧逻辑用单一阈值 45：猫追到 45px 附近时 dx 在阈值两侧抖动，
            # 每个 tick(120ms) 都在 run/lickpaw 之间反复 force，画面疯狂闪烁。
            # 新逻辑：> 45 才开始追；一旦在追，要 < 20 才算到位切等待。
            running_now = getattr(self, '_chase_running', False)
            enter_px, exit_px = 45, 20
            if not (cursor_on_screen and abs(dx) > enter_px):
                if getattr(self, '_chase_seam', False) or (running_now and abs(dx) <= exit_px):
                    running_now = False
            if cursor_on_screen and abs(dx) > enter_px:
                running_now = True
                self._chase_seam = False
            self._chase_running = running_now

            if running_now:
                # 只用「普通奔跑中段」的专用动作（56-124 帧），不再从头用到尾
                act = 'run_right_chase' if dx > 0 else 'run_left_chase'
                self._chase_wait_act = None  # 重新进入追击：下次等待重新选方向
                # 大橘：真撞屏幕边（位置被整窗钳制跑不动）才原地等待，绝不跨屏。
                # 连续 5 个 tick 没挪动才算撞边（run 一帧能挪 ~21px/tick）
                _pet_x = self.pos().x()
                _last = getattr(self, '_chase_last_x', _pet_x)
                if abs(_pet_x - _last) < 2:
                    self._chase_stuck = getattr(self, '_chase_stuck', 0) + 1
                    if self._chase_stuck >= 5:
                        # V0.03：撞边等待也用普通行走帧，不用舔爪
                        self._chase_wait_act = 'right_walk' if dx > 0 else 'left_walk'
                        act = self._chase_wait_act
                        self._chase_seam = True
                        self._chase_running = False
                        self._chase_stuck = 0
                else:
                    self._chase_stuck = 0
                self._chase_last_x = _pet_x
            else:
                # V0.03：到位等待改成普通左右行走的序列帧。
                # 方向在进入等待那一刻按 dx 选一次，等待期间保持不变（避免走过头时左右横跳）。
                act = getattr(self, '_chase_wait_act', None)
                if act not in ('left_walk', 'right_walk'):
                    act = 'right_walk' if dx >= 0 else 'left_walk'
                    self._chase_wait_act = act

            # 方向反转免打扰；run ↔ 走 ↔ 跑切换至少间隔 0.6s，避免到位瞬间来回抖
            if act != self._chase_act:
                _now = time.time()
                _prev = self._chase_act
                _dir_flip = ((_prev in ('run_left_chase', 'run_right_chase', 'left_walk', 'right_walk'))
                             and act in ('run_left_chase', 'run_right_chase', 'left_walk', 'right_walk'))
                if not _dir_flip and _now < getattr(self, '_chase_hold_until', 0.0):
                    return
                self._chase_act = act
                self._chase_hold_until = _now + 0.6
                # 轻量切换：不 bigju_enter、不重置状态时长；专用动作只播奔跑中段
                self.workers['Animation'].bigju_chase_act(act)
                self.bigju_log('steer %s dx=%d' % (act, dx))
        except Exception as e:
            import traceback
            try:
                with open(os.path.join(basedir, 'data', 'chase_error.log'), 'a', encoding='utf-8') as f:
                    f.write(time.strftime('%H:%M:%S ') + traceback.format_exc() + '\n')
            except Exception:
                pass
            print('bigju chase tick failed:', e)
            self.bigju_stop_chase()

    def bigju_stop_chase(self):
        try:
            self._chase_active = False
            if hasattr(self, '_chase_timer'):
                self._chase_timer.stop()
            # V0.07 防闪烁：追击专用动作收尾用轻量切换回 walk，不 bigju_enter
            # 重播整段动画、不重置状态时长（walk 时长被重置会让猫卡在走路态）。
            anim = self.workers['Animation']
            if not getattr(anim, '_bigju_walk_lock', False):
                anim.bigju_chase_act('right_walk' if 'right_walk' in anim.pet_conf.act_dict else 'left_walk')
            anim.resume()
            self.bigju_log('chase stop')
            # 追击中攒够的神秘点击在此补播；若神秘状态正显示则继续等它结束
            self._flush_pending_mystery()
        except Exception as e:
            print('bigju chase stop failed:', e)

    def bigju_say(self, kind=None):
        """show a random line for the current mood"""
        import json as _json
        try:
            if not hasattr(self, '_bigju_lines'):
                path = os.path.join(basedir, 'res/role', settings.petname, 'note/dialogues.json')
                with open(path, 'r', encoding='utf-8') as f:
                    self._bigju_lines = _json.load(f)
                self._bigju_recent = []
            if kind is None:
                kind = getattr(self, 'bigju_state', None) or 'idle'
            pool = self._bigju_lines.get(kind) or self._bigju_lines.get('idle') or []
            if not pool:
                return
            line = random.choice(pool)
            recent = getattr(self, '_bigju_recent', [])
            for _ in range(4):
                if line not in recent[-20:]:
                    break
                line = random.choice(pool)
            recent.append(line)
            self._bigju_recent = recent[-40:]
            bubble = {'message': line, 'bubble_type': 'bigju', 'icon': None,
                      'countdown': None, 'start_audio': None, 'end_audio': None}
            self.register_bubbleText(bubble)
        except Exception as e:
            print('bigju say failed:', e)

    def bigju_food_say(self, item_name):
        """吃某样食物时飘出该食物的专属随机台词；没配组则返回 False 走通用气泡。"""
        import json as _json
        try:
            if not hasattr(self, '_bigju_lines'):
                path = os.path.join(basedir, 'res/role', settings.petname, 'note/dialogues.json')
                with open(path, 'r', encoding='utf-8') as f:
                    self._bigju_lines = _json.load(f)
                self._bigju_recent = []
            if item_name in self._bigju_lines:
                self.bigju_say(item_name)
                return True
        except Exception as e:
            print('bigju food say failed:', e)
        return False

    def bigju_idle_say(self):
        """every couple of minutes, maybe say something fitting the mood"""
        # 神秘物品/状态随机出现：和闲聊共用 2 分钟计时器，带冷却，不打扰睡觉
        self._bigju_mystery_check()
        if random.random() > 0.45:
            return
        state = getattr(self, 'bigju_state', None)
        key = {'sleep': 'sleep_idle', 'lick': 'lick', 'walk': 'walk', 'run': 'run'}.get(state, 'idle')
        self.bigju_say(key)

    def _bigju_mystery_check(self):
        """按 res/神秘物品/mystery_config.json 的概率赠送神秘物品并飘专属气泡。

        配置驱动：用户以后加新神秘物品只改 json + 放图标，不用改代码。
        冷却按实例内存计时，重启后重置；不写存档，避免污染进度。
        """
        try:
            cfg = load_mystery_config()
            if not cfg or not cfg.get('items'):
                return
            if getattr(self, 'bigju_state', None) == 'sleep':
                return
            now = time.time()
            if now - getattr(self, '_bigju_mystery_last', 0) < float(cfg.get('cooldown_sec', 1800)):
                return
            if random.random() > float(cfg.get('chance', 0.12)):
                return
            pool = [it for it in cfg['items'] if it.get('name') in settings.items_data.item_dict]
            if not pool:
                return
            weights = [float(it.get('weight', 1)) for it in pool]
            picked = random.choices(pool, weights=weights, k=1)[0]
            name = picked['name']
            settings.pet_data.change_item(name, item_num=int(picked.get('count', 1)))
            self._bigju_mystery_last = now
            self.refresh_bag.emit()
            lines = picked.get('lines') or []
            if lines:
                bubble = {'message': random.choice(lines),
                          'bubble_type': picked.get('bubble_type', 'bigju'),
                          'icon': None, 'countdown': None,
                          'start_audio': None, 'end_audio': None}
                self.register_bubbleText(bubble)
            self.bigju_log('mystery gift: %s' % name)
        except Exception as e:
            print('bigju mystery check failed:', e)

    # ================= 大橘 V0.04：神秘状态（狼外婆） =================
    # 不可手动选择：没有菜单项、不进 random_act。开局 30 分钟保护期内绝不出现。
    # 两种触发都加了低概率：
    #   1) 600 秒滚动窗口内累计点击 100 次后仅 6% 命中；
    #   2) 每 4 小时（墙钟时间，写入 data/bigju_mystery_state.json）仅 8% 命中。
    # 命中后持续 5 秒；同一时间只有一只猫，显示期间隐藏常规动画 label。
    # 与追鼠标/趴窗沿互斥：占用中先挂起，结束后补播；期间不启动追击/趴窗沿。
    # 图片按「常规显示尺寸 × 3」缩放，随缩放设置联动。
    # 测试钩子（仅显式设环境变量时生效）：BIGJU_MYSTERY_INTERVAL_SEC /
    # BIGJU_MYSTERY_CLICKS / BIGJU_MYSTERY_DURATION_SEC / BIGJU_MYSTERY_SCALE /
    # BIGJU_MYSTERY_STARTUP_GRACE_SEC / BIGJU_MYSTERY_CHANCE / BIGJU_MYSTERY_TIMER_CHANCE
    def _setup_mystery_state(self):
        try:
            cfg = load_mystery_state_config()
            if not cfg or not cfg.get('states'):
                return
            if not hasattr(self, '_mystery_clicks'):
                self._mystery_clicks = deque()
            else:
                # V0.04：开局/重置时不得残留上一次的点击积累
                self._mystery_clicks.clear()
            if not hasattr(self, '_mystery_state_timer'):
                self._mystery_state_timer = QTimer(self)
                self._mystery_state_timer.setSingleShot(True)
                self._mystery_state_timer.timeout.connect(self._on_mystery_timed)
            if not hasattr(self, '_mystery_hide_timer'):
                self._mystery_hide_timer = QTimer(self)
                self._mystery_hide_timer.setSingleShot(True)
                self._mystery_hide_timer.timeout.connect(self._hide_mystery_state)
            overlay = getattr(self, '_mystery_overlay', None)
            if overlay is not None:
                overlay.hide()
            else:
                self._mystery_overlay = None
            self._mystery_active = False
            self._mystery_pending = None
            self._mystery_started_at = time.time()
            cfg = cfg or {}
            self._mystery_startup_grace = float(os.environ.get(
                'BIGJU_MYSTERY_STARTUP_GRACE_SEC', cfg.get('startup_grace_sec', 1800)))
            self._schedule_mystery_timed()
        except Exception as e:
            print('bigju mystery state setup failed:', e)

    def _mystery_state_record(self, last_timed_ts=None):
        """神秘状态的墙钟记录在独立小文件里，不污染宠物进度存档。"""
        import json as _json
        path = os.path.join(basedir, 'data', 'bigju_mystery_state.json')
        record = {}
        try:
            if os.path.isfile(path):
                with open(path, 'r', encoding='utf-8') as f:
                    record = _json.load(f) or {}
            if last_timed_ts is not None:
                record['last_timed_ts'] = float(last_timed_ts)
                with open(path, 'w', encoding='utf-8') as f:
                    _json.dump(record, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return record

    def _schedule_mystery_timed(self):
        try:
            cfg = load_mystery_state_config() or {}
            interval = float(os.environ.get(
                'BIGJU_MYSTERY_INTERVAL_SEC',
                (cfg.get('timer_trigger') or {}).get('interval_sec', 10800)))
            now = time.time()
            record = self._mystery_state_record()
            last = float(record.get('last_timed_ts', 0) or 0)
            if last <= 0:
                last = now
                self._mystery_state_record(last)
            grace = max(0.0, float(getattr(
                self, '_mystery_startup_grace', cfg.get('startup_grace_sec', 1800))))
            elapsed_startup = now - float(getattr(self, '_mystery_started_at', now))
            grace_remain = max(0.0, grace - elapsed_startup)
            remain = max(grace_remain, interval - (now - last))
            self._mystery_state_timer.start(max(1, int(remain * 1000)))
            self.bigju_log('mystery state next in %.0fs (grace %.0fs)' % (
                remain, grace_remain))
        except Exception as e:
            print('bigju mystery schedule failed:', e)

    def _on_mystery_timed(self):
        now = time.time()
        cfg = load_mystery_state_config() or {}
        trigger = cfg.get('timer_trigger') or {}
        grace = max(0.0, float(getattr(
            self, '_mystery_startup_grace', cfg.get('startup_grace_sec', 1800))))
        started = float(getattr(self, '_mystery_started_at', now))
        if now - started < grace:
            wait = max(1, int((grace - (now - started)) * 1000))
            self._mystery_state_timer.start(wait)
            self.bigju_log('mystery state timer held by startup grace %.0fs' % (grace,))
            return
        # 追鼠标/神秘/趴窗沿进行中：顺延 10 秒重试，不消耗这次定时机会
        if (getattr(self, '_chase_active', False)
                or getattr(self, '_mystery_active', False)
                or getattr(self, '_perch_active', False)):
            self.bigju_log('mystery state timer deferred (chase/perch/state active)')
            self._mystery_state_timer.start(10000)
            return
        chance = float(os.environ.get(
            'BIGJU_MYSTERY_TIMER_CHANCE', trigger.get('chance', 0.08)))
        self._mystery_state_record(now)
        if random.random() > chance:
            self.bigju_log('mystery state timer missed (chance %.3f)' % chance)
            self._schedule_mystery_timed()
            return
        self._show_mystery_state('timer')
        self._schedule_mystery_timed()

    def _bigju_mystery_click(self):
        try:
            cfg = load_mystery_state_config() or {}
            trigger = cfg.get('click_trigger') or {}
            window = float(os.environ.get('BIGJU_MYSTERY_WINDOW_SEC', trigger.get('window_sec', 600)))
            threshold = int(os.environ.get('BIGJU_MYSTERY_CLICKS', trigger.get('clicks', 100)))
            now = time.time()
            grace = max(0.0, float(getattr(
                self, '_mystery_startup_grace', cfg.get('startup_grace_sec', 1800))))
            started = float(getattr(self, '_mystery_started_at', now))
            if now - started < grace:
                return
            clicks = getattr(self, '_mystery_clicks', None)
            if clicks is None:
                clicks = deque()
                self._mystery_clicks = clicks
            while clicks and now - clicks[0] > window:
                clicks.popleft()
            clicks.append(now)
            # 累计达标后还要过一次低概率；不论立即出现、挂起还是没命中，都从零计数
            if len(clicks) >= threshold:
                clicks.clear()
                chance = float(os.environ.get(
                    'BIGJU_MYSTERY_CHANCE', trigger.get('chance', 0.06)))
                if random.random() > chance:
                    self.bigju_log('mystery state click missed (chance %.3f)' % chance)
                    return
                if (getattr(self, '_chase_active', False)
                        or getattr(self, '_mystery_active', False)
                        or getattr(self, '_perch_active', False)):
                    self._mystery_pending = 'click'
                    self.bigju_log('mystery state deferred (chase/perch/state active)')
                else:
                    self._show_mystery_state('click')
        except Exception as e:
            print('bigju mystery click failed:', e)

    def _flush_pending_mystery(self):
        """追击/上一次神秘状态结束后补播挂起的神秘状态。"""
        if not getattr(self, '_mystery_pending', None):
            return
        if (getattr(self, '_chase_active', False)
                or getattr(self, '_mystery_active', False)
                or getattr(self, '_perch_active', False)):
            return
        reason = self._mystery_pending
        self._mystery_pending = None
        self._show_mystery_state(reason)

    def _show_mystery_state(self, reason='timer'):
        try:
            # 与追鼠标/趴窗沿互斥：占用中先挂起，绝不两只猫同屏
            if (getattr(self, '_chase_active', False)
                    or getattr(self, '_mystery_active', False)
                    or getattr(self, '_perch_active', False)):
                self._mystery_pending = reason
                return
            cfg = load_mystery_state_config() or {}
            states = cfg.get('states') or []
            if not states:
                return
            weights = [float(s.get('weight', 1)) for s in states]
            state = random.choices(states, weights=weights, k=1)[0]
            img_name = state.get('image') or ''
            pix = QPixmap(os.path.join(basedir, 'res', '神秘状态', img_name))
            if pix.isNull():
                self.bigju_log('mystery state image missing: %s' % img_name)
                return
            mult = float(os.environ.get('BIGJU_MYSTERY_SCALE', cfg.get('scale', 3.0)))
            box_w = max(1, int(self.pet_conf.width * settings.tunable_scale * mult))
            box_h = max(1, int(self.pet_conf.height * settings.tunable_scale * mult))
            pix = pix.scaled(box_w, box_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)

            if getattr(self, '_mystery_overlay', None) is None:
                overlay = QLabel(None)
                flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
                overlay.setWindowFlags(flags)
                overlay.setAttribute(Qt.WA_TranslucentBackground)
                self._mystery_overlay = overlay
            self._mystery_overlay.setPixmap(pix)
            self._mystery_overlay.resize(pix.size())
            # 常规猫先退场：同一时间只显示一只猫（神秘状态本身是放大版）
            self.label.hide()
            if getattr(self, 'scene_props', None) is not None:
                self.scene_props.set_suppressed(True)
            self._mystery_active = True
            self._mystery_pending = None
            self._mystery_overlay.show()
            self._mystery_overlay.raise_()
            # 必须先 show 再定位：隐藏窗口时 move 不生效，浮层会停在默认位置
            self._reposition_mystery_overlay()

            lines = state.get('lines') or []
            if lines:
                bubble = {'message': random.choice(lines), 'bubble_type': 'bigju',
                          'icon': None, 'countdown': None,
                          'start_audio': None, 'end_audio': None}
                # 气泡放在大图上方，否则会被 3 倍高的神秘状态压住
                overlay = self._mystery_overlay
                self.setup_bubbleText.emit(
                    bubble, overlay.x() + overlay.width() // 2,
                    overlay.y() + max(24, int(overlay.height() * 0.12)))
            duration = float(os.environ.get('BIGJU_MYSTERY_DURATION_SEC', cfg.get('duration_sec', 5)))
            self._mystery_hide_timer.start(max(1, int(duration * 1000)))
            self.bigju_log('mystery state: %s (%s) %.0fs x%.1f' % (
                state.get('name', ''), reason, duration, mult))
        except Exception as e:
            print('bigju mystery show failed:', e)

    def _hide_mystery_state(self):
        try:
            overlay = getattr(self, '_mystery_overlay', None)
            if overlay is not None:
                overlay.hide()
            self._mystery_active = False
            # 神秘状态消失后常规猫回归（动画线程一直在跑，帧始终是最新的）
            if hasattr(self, 'label'):
                self.label.show()
            if getattr(self, 'scene_props', None) is not None:
                self.scene_props.set_suppressed(False)
            self.bigju_log('mystery state end')
            self._flush_pending_mystery()
        except Exception as e:
            print('bigju mystery hide failed:', e)

    def _reposition_mystery_overlay(self):
        """神秘状态贴着宠物脚底居中；宠物移动/缩放时跟着走。

        多屏时必须以「宠物当前所在屏幕」为边界，不能用启动时的
        current_screen：否则猫在右屏、浮层被夹到左屏，看起来像神秘状态没出现。
        """
        overlay = getattr(self, '_mystery_overlay', None)
        if overlay is None:
            return
        w, h = overlay.width(), overlay.height()
        x = self.pos().x() + self.width() // 2 - w // 2
        y = self.pos().y() + self.height() - h
        geo = self.current_screen
        try:
            pet_foot = QPoint(self.pos().x() + self.width() // 2,
                              self.pos().y() + self.height())
            for screen in QApplication.screens():
                if screen.geometry().contains(pet_foot):
                    geo = screen.geometry()
                    break
        except Exception:
            pass
        raw_x, raw_y = x, y
        x = max(geo.left(), min(x, geo.right() - w))
        y = max(geo.top(), min(y, geo.bottom() - h))
        if os.environ.get('BIGJU_MYSTERY_DEBUG'):
            screens = [(s.name(), s.geometry().getRect()) for s in QApplication.screens()]
            self.bigju_log('mystery pos pet=%s size=%sx%s geo=%s raw=%s,%s final=%s,%s screens=%s' % (
                (self.pos().x(), self.pos().y()), self.width(), self.height(),
                geo.getRect(), raw_x, raw_y, x, y, screens))
        overlay.move(x, y)

    # ============================================================
    # 大橘：趴窗沿行为（定时随机 → 烟雾瞬移到前台窗口上沿 → 跟随 → 返回）
    # 与追鼠标/神秘状态互斥；用户右键、拖拽、开面板会中断返回。
    # ============================================================
    def _setup_perch(self):
        try:
            cfg = load_perch_config() or {}
            self._perch_cfg = cfg
            self._perch_active = False
            self._perch_origin = None
            self._perch_hwnd = None
            self._perch_smoke = getattr(self, '_perch_smoke', None)
            self._perch_fade = getattr(self, '_perch_fade', None)
            if not hasattr(self, '_perch_check_timer'):
                self._perch_check_timer = QTimer(self)
                self._perch_check_timer.timeout.connect(self._perch_check)
            if not hasattr(self, '_perch_follow_timer'):
                self._perch_follow_timer = QTimer(self)
                self._perch_follow_timer.timeout.connect(self._perch_follow)
            if not hasattr(self, '_perch_hide_timer'):
                self._perch_hide_timer = QTimer(self)
                self._perch_hide_timer.setSingleShot(True)
                self._perch_hide_timer.timeout.connect(self._perch_return)
            if bool(os.environ.get('BIGJU_PERCH_ENABLE', '1') == '1') and cfg.get('enable', True):
                interval = float(os.environ.get(
                    'BIGJU_PERCH_CHECK_SEC', cfg.get('check_interval_sec', 600)))
                self._perch_check_timer.start(max(1, int(interval * 1000)))
                self.bigju_log('perch setup: check every %.0fs prob %.2f' % (
                    interval, float(cfg.get('trigger_probability', 0.35))))
        except Exception as e:
            print('bigju perch setup failed:', e)

    def _perch_busy(self):
        """是否有其它高优先状态占用猫（追击/神秘/拖拽/面板）。"""
        if getattr(self, '_chase_active', False) or getattr(self, '_mystery_active', False):
            return True
        if getattr(self, 'is_follow_mouse', False) or getattr(self, '_bigju_drag_pending', False):
            return True
        if getattr(settings, 'draging', 0):
            return True
        return False

    def _perch_check(self, force=False):
        """定时抽样 / 手动触发：无其它状态时触发；拿不到目标就静默跳过。

        force=True 为右键「去窗口上沿」手动入口：跳过概率抽样，但仍保留
        busy 互斥（追击/神秘/拖拽/面板时不打断用户当前交互）。
        """
        if getattr(self, '_perch_active', False) or self._perch_busy():
            return
        cfg = self._perch_cfg or {}
        if not force:
            prob = float(os.environ.get(
                'BIGJU_PERCH_PROB', cfg.get('trigger_probability', 0.5)))
            if random.random() > prob:
                return
        # V0.04：候选窗口必须先通过严格贴顶坐标校验，避免挑中「上沿太靠顶」
        # 的窗口后在 _perch_start 里才被拒绝，表现为连续多次不触发。
        # V0.07：行走区间也要可映射（窗口太窄无法行走时跳过）。
        def _valid(t):
            rect = t.get('rect_physical')
            if self._perch_logical_rect(rect) is None:
                return False
            # V0.07：行走区间也要可映射（窗口太窄无法行走时跳过）。
            # 兼容旧测试桩：桩对象没有该方法时沿用 V0.06 的单校验。
            bounds_fn = getattr(self, '_perch_walk_bounds', None)
            return bounds_fn is None or bounds_fn(rect) is not None

        target = bigju_pick_perch_target(cfg, validator=_valid)
        if not target:
            self.bigju_log('perch check: no eligible foreground window')
            return
        self._perch_start(target)

    def _perch_screen_index(self, rect_physical):
        """窗口中心落在哪个物理显示器（跨屏判定用，不受猫被顶出屏幕影响）。"""
        monitors = bigju_get_monitors_physical()
        l, t, r, b = rect_physical
        return bigju_find_monitor_index((l + r) / 2.0, (t + b) / 2.0, monitors)

    def _perch_logical_rect(self, rect_physical):
        """窗口物理矩形 → 猫脚底严格贴合窗口可见上沿的 Qt 逻辑落点 (x,y)。

        V0.04 严格模式：脚底 y 必须等于窗口 top 映射后的逻辑 y，不允许再
        clamp 出一个「差不多」的位置；若窗口太贴顶、猫会整只跑到屏幕外，
        则判定该窗口当前不合格并返回 None，交给调用方安全返回。
        x 方向仍优先落在窗口宽度内，并保证整只猫在目标屏幕内。
        """
        if not rect_physical:
            return None
        cfg = self._perch_cfg or {}
        monitors = bigju_get_monitors_physical()
        screens = [s.geometry().getRect() for s in QApplication.screens()]
        l, t, r, b = rect_physical
        cx, cy = (l + r) / 2.0, (t + b) / 2.0
        idx = bigju_find_monitor_index(cx, cy, monitors)
        if idx is None or idx >= len(monitors) or not screens:
            return None
        # 物理屏索引 ≠ Qt 屏索引（尤其副屏）；按显示器几何重新匹配。
        li = bigju_match_logical_screen(monitors[idx], screens)
        if li is None or li >= len(screens):
            return None
        sl, st, sw, sh = screens[li]
        foot = bigju_physical_to_logical(cx, t, monitors, screens)
        left = bigju_physical_to_logical(l, t, monitors, screens)
        right = bigju_physical_to_logical(r, t, monitors, screens)
        if foot is None or left is None or right is None:
            return None
        foot_x, foot_y = foot
        win_l, win_r = sorted((left[0], right[0]))
        min_foot = win_l + 3
        max_foot = win_r - 3
        if min_foot <= max_foot:
            foot_x = max(min_foot, min(foot_x, max_foot))
        else:
            # 窗口比猫还窄：只能取窗口中线，仍然算贴合上沿
            foot_x = (win_l + win_r) / 2.0
        # V0.04 严格贴顶：按当前帧「最后一个不透明像素」对齐，而不是按
        # 窗口透明底边对齐；否则素材自带底部留白会让猫悬空几像素。
        bottom_pad = 0
        try:
            img = getattr(settings, 'current_img', None)
            if img is not None:
                bottom_pad = self._content_bottom(img) * float(
                    getattr(settings, 'tunable_scale', 1.0) or 1.0)
        except Exception:
            bottom_pad = 0
        # 抗锯齿/窗体边框会留下 1~2 物理像素缝，按逻辑像素补一点重叠。
        overlap = 0.0
        try:
            overlap = max(0.0, float(cfg.get('top_overlap_px', 1)))
        except Exception:
            overlap = 1.0
        x = int(round(foot_x - self.width() / 2.0))
        y = int(round(foot_y - self.height() + bottom_pad + overlap))
        x = max(sl, min(x, sl + sw - self.width()))
        final_foot_x = x + self.width() / 2.0
        if final_foot_x < win_l - 4 or final_foot_x > win_r + 4:
            return None
        if cfg.get('strict_top_alignment', True):
            if foot_y < st or foot_y > st + sh:
                return None
            if y < st:
                # 顶部没有足够空间，宁可跳过也不做「看着像贴上了」的偏移
                if cfg.get('require_full_pet_above_window', True):
                    return None
                y = st
        return (x, y)

    def _perch_walk_bounds(self, rect_physical):
        """V0.07：窗口上沿的「可走区间」(left_x, right_x, foot_y) 逻辑坐标。

        猫脚底贴窗口上沿，左右各留 edge_margin_px；区间太窄（< min_range_px）
        则判定窗口不适合行走，返回 None 让挑选逻辑换下一个窗口。
        """
        if not rect_physical:
            return None
        pos = self._perch_logical_rect(rect_physical)
        if pos is None:
            return None
        cfg = (self._perch_cfg or {}).get('walk') or {}
        if not isinstance(cfg, dict) or not cfg.get('enable', True):
            return None
        monitors = bigju_get_monitors_physical()
        screens = [s.geometry().getRect() for s in QApplication.screens()]
        l, t, r, b = rect_physical
        left = bigju_physical_to_logical(l, t, monitors, screens)
        right = bigju_physical_to_logical(r, t, monitors, screens)
        if left is None or right is None:
            return None
        win_l, win_r = sorted((left[0], right[0]))
        try:
            margin = max(0.0, float(cfg.get('edge_margin_px', 6)))
            min_range = max(0.0, float(cfg.get('min_range_px', 60)))
        except Exception:
            margin, min_range = 6.0, 60.0
        pet_w = float(self.width() or 1)
        left_x = win_l + margin
        right_x = win_r - pet_w - margin
        # V0.07 关键修复：跨屏窗口（如横跨主/副屏的桌宠容器）的物理上沿经
        # 分屏映射后 left/right 会落到不同 Qt 逻辑屏，区间跨屏会让猫在两个
        # 坐标系间来回打摆（每 0.5s 换向一次）。这里把区间严格限制在猫落地
        # 所在的那一个逻辑屏内，宁可走短一点也不跨屏。
        landing_screen = None
        for i, (sl, st, sw, sh) in enumerate(screens):
            if sl <= pos[0] <= sl + sw and st <= pos[1] <= st + sh:
                landing_screen = (sl, st, sw, sh)
                break
        if landing_screen is not None:
            sl, st, sw, sh = landing_screen
            left_x = max(left_x, sl + margin)
            right_x = min(right_x, sl + sw - pet_w - margin)
        # 脚底 y 用映射结果：落点 y + 猫高 - 底padding ≈ 窗口上沿。
        foot_y = pos[1] + self.height()
        if right_x - left_x < min_range:
            return None
        return (left_x, right_x, foot_y)

    def _perch_effect_ms(self):
        """V0.04：烟雾时长（默认 3000ms），与淡入淡出分开可测。"""
        cfg = self._perch_cfg or {}
        value = os.environ.get(
            'BIGJU_PERCH_EFFECT_MS',
            cfg.get('smoke_duration_ms', cfg.get('fade_duration_ms', 3000)))
        try:
            return max(1, int(value))
        except Exception:
            return 3000

    def _perch_set_no_sleep(self, enabled):
        """趴窗沿开始/结束时切换动画线程的睡眠禁令。"""
        try:
            worker = (getattr(self, 'workers', None) or {}).get('Animation')
            if worker is not None and hasattr(worker, 'bigju_set_no_sleep'):
                worker.bigju_set_no_sleep(bool(enabled))
        except Exception as e:
            self.bigju_log('perch no-sleep toggle failed: %r' % e)

    def _perch_start(self, target):
        try:
            if self._perch_busy():
                return
            cfg = self._perch_cfg or {}
            pos = self._perch_logical_rect(target.get('rect_physical'))
            if pos is None:
                self.bigju_log('perch start: cannot map to logical coords')
                return
            self._perch_active = True
            self._perch_origin = self.pos()
            self._perch_hwnd = target.get('hwnd')
            self._perch_landing = pos
            self._perch_home_screen = self._perch_screen_index(target.get('rect_physical'))
            # V0.07：记录窗口上沿可走区间，落地后猫在里面左右行走。
            bounds = self._perch_walk_bounds(target.get('rect_physical'))
            self._perch_walk_range = (bounds[0], bounds[1]) if bounds else None
            self._perch_foot_y = bounds[2] if bounds else pos[1] + self.height()
            self._perch_turn_cd = 0.0
            # V0.04：趴窗沿期间绝不出现睡觉态，进入瞬间就从睡眠切到行走。
            self._perch_set_no_sleep(True)
            # V0.07：锁定 walk 状态，杜绝 idle/舔爪/睡觉让猫站着不动。
            worker = (getattr(self, 'workers', None) or {}).get('Animation')
            if worker is not None and hasattr(worker, 'bigju_lock_walk'):
                worker.bigju_lock_walk('right_walk')
            # V0.05：地面道具不跟着猫飞到窗口上，趴窗沿期间临时隐藏。
            if getattr(self, 'scene_props', None) is not None:
                self.scene_props.set_suppressed(True)
            self.bigju_log('perch start hwnd=%s title=%s landing=%s' % (
                self._perch_hwnd, target.get('title'), pos))
            fade = int(os.environ.get(
                'BIGJU_PERCH_FADE_MS', cfg.get('fade_duration_ms', 3000)))
            self._perch_fade_out_then(lambda: self._perch_teleport_and_in(fade), fade)
        except Exception as e:
            print('bigju perch start failed:', e)
            self._perch_reset()

    def _perch_fade_out_then(self, callback, fade_ms):
        """猫原地淡出，同时起点冒烟；结束后执行 callback。"""
        try:
            if self._perch_smoke is None:
                self._perch_smoke = BigjuSmokeOverlay(None, self._perch_cfg)
            self._perch_smoke.burst(
                self.pos().x() + self.width() / 2,
                self.pos().y() + self.height(), self._perch_effect_ms())
            if self._perch_fade is not None:
                try:
                    self._perch_fade.stop()
                except Exception:
                    pass
            self._perch_fade = QPropertyAnimation(self, b'windowOpacity', self)
            self._perch_fade.setDuration(max(1, fade_ms))
            self._perch_fade.setStartValue(1.0)
            self._perch_fade.setEndValue(0.0)
            self._perch_fade.finished.connect(callback)
            self._perch_fade.start()
        except Exception as e:
            print('bigju perch fade out failed:', e)
            callback()

    def _perch_teleport_and_in(self, fade_ms):
        """瞬移到落点、冒烟、淡入，随后进入跟随并安排返回。"""
        try:
            if not getattr(self, '_perch_active', False):
                return
            pos = getattr(self, '_perch_landing', None)
            if pos is not None:
                self.move(pos[0], pos[1])
            if self._perch_smoke is not None:
                self._perch_smoke.burst(
                    self.pos().x() + self.width() / 2,
                    self.pos().y() + self.height(), self._perch_effect_ms())
            self._perch_fade = QPropertyAnimation(self, b'windowOpacity', self)
            self._perch_fade.setDuration(max(1, fade_ms))
            self._perch_fade.setStartValue(0.0)
            self._perch_fade.setEndValue(1.0)
            self._perch_fade.start()
            interval = float(os.environ.get(
                'BIGJU_PERCH_FOLLOW_MS', (self._perch_cfg or {}).get('follow_interval_ms', 100)))
            self._perch_follow_timer.start(max(50, int(interval)))
            cfg = self._perch_cfg or {}
            dmin = float(os.environ.get(
                'BIGJU_PERCH_DURATION_MIN', cfg.get('perch_duration_min_sec', 45)))
            dmax = float(os.environ.get(
                'BIGJU_PERCH_DURATION_MAX', cfg.get('perch_duration_max_sec', 90)))
            dur = random.uniform(min(dmin, dmax), max(dmin, dmax))
            self._perch_hide_timer.start(max(1, int(dur * 1000)))
            self.bigju_log('perch landed at %s, stay %.0fs' % (pos, dur))
        except Exception as e:
            print('bigju perch teleport failed:', e)
            self._perch_return()

    def _perch_retarget(self):
        """目标窗口关闭/最小化/失效时，先尝试换一个仍合格的窗口继续趴着。

        V0.04 多窗口优化：临时弹窗（百度网盘提示、通知窗等）可能刚落上去就消失，
        直接返回会让用户觉得功能闪一下就失败。这里排除旧 hwnd 再选一个；
        找不到合格窗口才走正常烟雾返回。
        """
        try:
            old = getattr(self, '_perch_hwnd', None)
            target = bigju_pick_perch_target(
                self._perch_cfg or {}, exclude_hwnds=[old] if old else None,
                validator=lambda t: self._perch_logical_rect(
                    t.get('rect_physical')) is not None)
            if not target:
                return False
            pos = self._perch_logical_rect(target.get('rect_physical'))
            if pos is None:
                return False
            self._perch_hwnd = target.get('hwnd')
            self._perch_landing = pos
            self._perch_home_screen = self._perch_screen_index(target.get('rect_physical'))
            bounds = self._perch_walk_bounds(target.get('rect_physical'))
            self._perch_walk_range = (bounds[0], bounds[1]) if bounds else None
            self._perch_foot_y = bounds[2] if bounds else pos[1] + self.height()
            self._perch_turn_cd = 0.0
            self.move(pos[0], pos[1])
            if getattr(self, '_perch_smoke', None) is not None:
                self._perch_smoke.burst(
                    self.pos().x() + self.width() / 2,
                    self.pos().y() + self.height(), self._perch_effect_ms())
            self.bigju_log('perch retarget -> hwnd=%s title=%s landing=%s' % (
                self._perch_hwnd, target.get('title'), pos))
            return True
        except Exception as e:
            self.bigju_log('perch retarget failed: %r' % e)
            return False

    def _perch_follow(self):
        """已隐藏窗口仍可被 move；跟随目标窗口矩形，目标失效则返回。"""
        if not getattr(self, '_perch_active', False):
            self._perch_follow_timer.stop()
            return
        hwnd = getattr(self, '_perch_hwnd', None)
        info = bigju_read_window(hwnd)
        if not info or not info.get('visible') or info.get('minimized') or not bigju_is_window(hwnd):
            self.bigju_log('perch target gone -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        rect = bigju_get_visible_rect(hwnd)
        if not rect or rect[2] - rect[0] < 100 or rect[3] - rect[1] < 80:
            self.bigju_log('perch target resized too small -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        cfg = self._perch_cfg or {}
        fs = cfg.get('fullscreen') or {}
        mx = cfg.get('maximized') or {}
        if (fs.get('exclude', True) and bigju_is_fullscreen(
                rect, None, int(fs.get('margin_px', 2)))):
            self.bigju_log('perch target became fullscreen -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        if (mx.get('exclude', True) and bigju_is_maximized(
                rect, None, int(mx.get('margin_px', 2)))):
            self.bigju_log('perch target became maximized -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        # 目标窗口中心是否跨到别的物理屏；跨屏则中止跟随返回（避免跟着窗口满屏乱跑）
        cur_screen = self._perch_screen_index(rect)
        if (cur_screen is not None
                and getattr(self, '_perch_home_screen', None) is not None
                and cur_screen != self._perch_home_screen):
            self.bigju_log('perch target moved to other screen -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        # V0.07：y 跟随窗口上沿，x 不强制归位——走路帧的 frame_move 自然累积，
        # 猫在窗口上沿区间内来回行走。只有窗口几何变化时才 move，避免逐帧
        # move 抢 Z 序重现 V0.06 的闪烁。
        bounds = self._perch_walk_bounds(rect)
        if bounds is None:
            self.bigju_log('perch target top has no room -> try retarget')
            if not self._perch_retarget():
                self._perch_return()
            return
        left_x, right_x, foot_y = bounds
        self._perch_walk_range = (left_x, right_x)
        self._perch_foot_y = foot_y
        cur = self.pos()
        new_x = cur.x()
        # x 只做温和钳制防跑飞；触边换向统一在 _move_customized 的走路帧里做，
        # 避免两处同时换向造成打摆。
        new_x = max(left_x, min(new_x, right_x))
        # y 跟随窗口上沿；x 中间过程交给走路帧推进，这里不覆盖。
        new_y = int(round(foot_y - self.height()))
        if new_y != cur.y() or new_x != cur.x():
            self.move(int(round(new_x)), new_y)

    def _perch_same_screen(self, pos):
        """落点是否与原落点同属一个 Qt 逻辑屏。"""
        try:
            p1, p2 = QPoint(*getattr(self, '_perch_landing', (0, 0))), QPoint(*pos)
            for s in QApplication.screens():
                if (s.geometry().contains(p1) and s.geometry().contains(p2)):
                    return True
            return False
        except Exception:
            return True

    def _perch_return(self):
        """烟雾淡出 → 回到原坐标 → 淡入，恢复可交互。"""
        if not getattr(self, '_perch_active', False):
            return
        try:
            self._perch_follow_timer.stop()
            self._perch_hide_timer.stop()
            cfg = self._perch_cfg or {}
            fade = int(os.environ.get(
                'BIGJU_PERCH_FADE_MS', cfg.get('fade_duration_ms', 3000)))
            origin = getattr(self, '_perch_origin', None)
            self._perch_fade_out_then(lambda: self._perch_restore(origin, fade), fade)
            self.bigju_log('perch return -> origin %s' % (origin,))
        except Exception as e:
            print('bigju perch return failed:', e)
            self._perch_reset()

    def _perch_restore(self, origin, fade_ms):
        try:
            if origin is not None:
                self.move(origin.x(), origin.y())
            if self._perch_smoke is not None:
                self._perch_smoke.burst(
                    self.pos().x() + self.width() / 2,
                    self.pos().y() + self.height(), self._perch_effect_ms())
            self._perch_fade = QPropertyAnimation(self, b'windowOpacity', self)
            self._perch_fade.setDuration(max(1, fade_ms))
            self._perch_fade.setStartValue(0.0)
            self._perch_fade.setEndValue(1.0)
            self._perch_fade.start()
            self._perch_reset()
            self.bigju_log('perch restored')
        except Exception as e:
            print('bigju perch restore failed:', e)
            self._perch_reset()

    def _perch_reset(self):
        self._perch_active = False
        self._perch_hwnd = None
        self._perch_origin = None
        self._perch_walk_range = None
        # 睡眠禁令只在趴窗沿期间有效，返回后立即恢复夜间作息。
        self._perch_set_no_sleep(False)
        # V0.07：解除走路锁，状态机恢复正常随机；否则猫会永远左右走。
        worker = (getattr(self, 'workers', None) or {}).get('Animation')
        if worker is not None and hasattr(worker, 'bigju_unlock_walk'):
            worker.bigju_unlock_walk()
        if getattr(self, 'scene_props', None) is not None and not getattr(self, '_mystery_active', False):
            self.scene_props.set_suppressed(False)
        try:
            self._perch_follow_timer.stop()
            self._perch_hide_timer.stop()
        except Exception:
            pass
        self.setWindowOpacity(1.0)

    def _perch_interrupt(self):
        """用户主动交互（右键/拖拽/开面板）：立即中断并返回。"""
        for attr in ('_perch_lift_anim', '_perch_drop_anim'):
            anim = getattr(self, attr, None)
            if anim is not None:
                try:
                    anim.stop()
                except Exception:
                    pass
        self._perch_drop_busy = False
        if getattr(self, '_perch_active', False):
            self.bigju_log('perch interrupted by user')
            self._perch_return()

    # ============================================================
    # V0.05：趴窗沿点击提起 → 高处落下
    # 下方有合格窗口且落差安全：落到该窗口上沿并继续趴着；
    # 无窗口/落差过大：扣好感度并返回原活动区。
    # ============================================================
    def _perch_lift_cfg(self):
        cfg = (self._perch_cfg or {}).get('lift_click') or {}
        return cfg if isinstance(cfg, dict) else {}

    def _perch_lift_click_enabled(self):
        return bool(self._perch_lift_cfg().get('enable', True))

    def _perch_lift_target(self, lift_y):
        """返回 (target, drop_height, failed_reason)。target 为 None 表示失败。"""
        cfg = self._perch_cfg or {}
        lift_cfg = self._perch_lift_cfg()
        try:
            max_h = float(os.environ.get(
                'BIGJU_PERCH_MAX_DROP', lift_cfg.get('max_drop_height_px', 900)))
        except Exception:
            max_h = 900.0
        exclude_cls = set(cfg.get('exclude_classes', []) or [])
        exclude_titles = set(cfg.get('exclude_titles', []) or [])
        # V0.06：提起落下要落到「下方另一个窗口」，必须排除猫当前趴着的
        # 窗口，否则提起 420px 后最近的候选就是原窗口，落下等于原地弹回，
        # 用户看不到「提到高处落到下方窗口」的效果。
        current_hwnd = getattr(self, '_perch_hwnd', None)
        fs = cfg.get('fullscreen') or {}
        mx = cfg.get('maximized') or {}

        def _collect(skip_current):
            out = []
            monitors = bigju_get_monitors_physical()
            try:
                min_ratio = float(cfg.get('min_on_screen_ratio', 0.75))
            except Exception:
                min_ratio = 0.75
            for hwnd in bigju_enum_top_windows():
                info = bigju_read_window(hwnd)
                if not info or not info.get('visible') or info.get('minimized'):
                    continue
                if skip_current and current_hwnd is not None and hwnd == current_hwnd:
                    continue
                if info.get('cls') in exclude_cls or info.get('title') in exclude_titles:
                    continue
                rect = bigju_get_visible_rect(hwnd)
                if not rect or rect[2] - rect[0] < 100 or rect[3] - rect[1] < 80:
                    continue
                # V0.07：提起落下同样排除超出屏幕的透明浮层，避免落到半空。
                if bigju_rect_on_screen_ratio(rect, monitors) < min_ratio:
                    continue
                if fs.get('exclude', True) and bigju_is_fullscreen(
                        rect, monitors, int(fs.get('margin_px', 2))):
                    continue
                if mx.get('exclude', True) and bigju_is_maximized(
                        rect, monitors, int(mx.get('margin_px', 2))):
                    continue
                pos = self._perch_logical_rect(rect)
                if pos is None:
                    continue
                drop_h = int(pos[1] - lift_y)
                if drop_h < 60:
                    continue
                # V0.07：优先落到「正下方」窗口——猫当前 x 落在该窗口水平范围内
                # 的排在前面，其次才按落差从小到大。避免提到高处后落到隔壁窗口。
                screens = [s.geometry().getRect() for s in QApplication.screens()]
                wl = bigju_physical_to_logical(rect[0], rect[1], monitors, screens)
                wr = bigju_physical_to_logical(rect[2], rect[1], monitors, screens)
                cat_x = self.pos().x()
                if wl and wr:
                    lo, hi = sorted((wl[0], wr[0]))
                    aligned = 0 if (lo - 20 <= cat_x <= hi + 20) else 1
                    center_dist = 0 if aligned == 0 else min(abs(cat_x - lo), abs(cat_x - hi))
                else:
                    aligned, center_dist = 1, 100000
                out.append((aligned, center_dist, drop_h, hwnd, info.get('title', ''), pos, rect))
            out.sort(key=lambda item: (item[0], item[1], item[2]))
            return [tuple(x[2:]) for x in out]

        # 第一优先：落到「下方另一个窗口」，这样用户能看到真正的位置变化。
        # 回退：若屏幕上只有当前这一个可落窗口，允许落回它（原地弹下），
        # 避免单窗口场景被误判成「下方没有窗口」而每次都扣好感度。
        candidates = _collect(True) or _collect(False)
        if not candidates:
            return None, None, 'no window below'
        drop_h, hwnd, title, pos, rect = candidates[0]
        if drop_h > max_h:
            return None, drop_h, 'drop too high'
        return {'hwnd': hwnd, 'title': title, 'pos': pos, 'rect': rect}, drop_h, None

    def _perch_lift_drop(self):
        if not getattr(self, '_perch_active', False) or self._perch_busy():
            return
        cfg = self._perch_lift_cfg()
        try:
            lift_h = float(os.environ.get('BIGJU_PERCH_LIFT_H', cfg.get('lift_height_px', 420)))
        except Exception:
            lift_h = 420.0
        try:
            lift_ms = int(os.environ.get('BIGJU_PERCH_LIFT_MS', cfg.get('lift_duration_ms', 450)))
            drop_ms = int(os.environ.get('BIGJU_PERCH_DROP_MS', cfg.get('drop_duration_ms', 900)))
        except Exception:
            lift_ms, drop_ms = 450, 900
        start = self.pos()
        screen = self.current_screen
        # V0.06：旧写法 clamp 到 screen.top()+60，猫趴在屏幕顶部窗口时
        # (y≈76) 只能抬升 16px，用户完全看不到「提到高空」。现在允许把
        # 猫提到屏幕上方、只保留半个身位在屏幕内，保证抬升幅度明显可见。
        lift_y = max(screen.top() - self.height() // 2, int(start.y() - lift_h))
        lift_pos = QPoint(start.x(), lift_y)
        target, drop_h, failed = self._perch_lift_target(lift_y)
        self._perch_follow_timer.stop()
        self._perch_hide_timer.stop()
        self._perch_drop_busy = True
        self.bigju_log('perch lift click: start=%s lift_y=%s target=%s drop=%s reason=%s' % (
            (start.x(), start.y()), lift_y,
            target.get('hwnd') if target else None, drop_h, failed))

        def _start_drop():
            end = QPoint(target['pos'][0], target['pos'][1]) if target else QPoint(
                getattr(self, '_perch_origin', start).x(),
                getattr(self, '_perch_origin', start).y())

            def _finish():
                self._perch_drop_anim = None
                if target is not None:
                    self._perch_finish_lift(target, drop_h)
                else:
                    self._perch_fail_lift(failed or 'no target')

            anim = QPropertyAnimation(self, b'pos', self)
            anim.setDuration(max(1, drop_ms))
            anim.setStartValue(self.pos())
            anim.setEndValue(end)
            anim.setEasingCurve(QEasingCurve.InQuad)
            anim.finished.connect(_finish)
            self._perch_drop_anim = anim
            anim.start()

        anim = QPropertyAnimation(self, b'pos', self)
        anim.setDuration(max(1, lift_ms))
        anim.setStartValue(start)
        anim.setEndValue(lift_pos)
        anim.setEasingCurve(QEasingCurve.OutQuad)
        anim.finished.connect(_start_drop)
        self._perch_lift_anim = anim
        anim.start()

    def _perch_finish_lift(self, target, drop_h):
        try:
            self._perch_lift_anim = None
            self._perch_drop_anim = None
            self._perch_drop_busy = False
            self._perch_hwnd = target['hwnd']
            self._perch_landing = target['pos']
            self._perch_home_screen = self._perch_screen_index(target['rect'])
            if self._perch_smoke is not None:
                self._perch_smoke.burst(
                    self.pos().x() + self.width() / 2,
                    self.pos().y() + self.height(), self._perch_effect_ms())
            interval = float(os.environ.get(
                'BIGJU_PERCH_FOLLOW_MS', (self._perch_cfg or {}).get('follow_interval_ms', 100)))
            self._perch_follow_timer.start(max(50, int(interval)))
            cfg = self._perch_cfg or {}
            dmin = float(os.environ.get('BIGJU_PERCH_DURATION_MIN', cfg.get('perch_duration_min_sec', 30)))
            dmax = float(os.environ.get('BIGJU_PERCH_DURATION_MAX', cfg.get('perch_duration_max_sec', 60)))
            self._perch_hide_timer.start(max(1, int(random.uniform(min(dmin, dmax), max(dmin, dmax)) * 1000)))
            self.bigju_log('perch drop landed hwnd=%s title=%s drop=%spx' % (
                target['hwnd'], target['title'], drop_h))
        except Exception as e:
            self.bigju_log('perch drop finish failed: %r' % e)
            self._perch_reset()

    def _perch_fail_lift(self, reason):
        try:
            cfg = self._perch_lift_cfg()
            try:
                penalty = int(os.environ.get('BIGJU_PERCH_DROP_PENALTY', cfg.get('penalty_fv', 6)))
            except Exception:
                penalty = 6
            old_fv = int(getattr(settings.pet_data, 'fv', 0))
            new_fv = max(0, old_fv - max(0, penalty))
            level = 0
            for i, threshold in enumerate(settings.LVL_BAR):
                if new_fv >= threshold:
                    level = i
            settings.pet_data.change_fv(new_fv, level)
            self.fvchange(level)
            self.bigju_say('perch_drop')
            if self._perch_smoke is not None:
                self._perch_smoke.burst(
                    self.pos().x() + self.width() / 2,
                    self.pos().y() + self.height(), self._perch_effect_ms())
            self.bigju_log('perch drop failed (%s), fv -%s (%s -> %s)' % (
                reason, penalty, old_fv, new_fv))
        except Exception as e:
            self.bigju_log('perch drop penalty failed: %r' % e)
        finally:
            self._perch_drop_busy = False
            self._perch_reset()

    def bigju_reset_runtime_states(self):
        """V0.04 存档重置配套：清掉所有临时/隐藏状态，回到常规猫。

        存档页的「重新开始」只重置数据；这里额外保证：
        追击/神秘状态/趴窗沿/睡眠禁令/烟雾浮层/点击积累都不会跨重置残留，
        并按新一轮开局保护期重新排程神秘状态。
        """
        try:
            if getattr(self, '_chase_active', False):
                self.bigju_stop_chase()
            if hasattr(self, '_mystery_hide_timer'):
                self._mystery_hide_timer.stop()
            if hasattr(self, '_mystery_state_timer'):
                self._mystery_state_timer.stop()
            overlay = getattr(self, '_mystery_overlay', None)
            if overlay is not None:
                overlay.hide()
            self._mystery_active = False
            self._mystery_pending = None
            if hasattr(self, '_mystery_clicks'):
                self._mystery_clicks.clear()
            if hasattr(self, 'label'):
                self.label.show()
            origin = getattr(self, '_perch_origin', None)
            if getattr(self, '_perch_active', False):
                if origin is not None:
                    self.move(origin.x(), origin.y())
                self._perch_reset()
            else:
                self._perch_set_no_sleep(False)
            smoke = getattr(self, '_perch_smoke', None)
            if smoke is not None and hasattr(smoke, 'stop'):
                smoke.stop()
            # V0.05：场景道具也属于进度的一部分，重置后地面恢复空无一物。
            if getattr(self, 'scene_props', None) is not None:
                self.scene_props.clear()
            self.setWindowOpacity(1.0)
            self._bigju_mystery_last = 0
            self._mystery_state_record(time.time())
            self._setup_mystery_state()
            self.bigju_log('runtime states reset')
        except Exception as e:
            self.bigju_log('runtime states reset failed: %r' % e)

    def _on_bigju_state(self, state_name):
        self.bigju_state = state_name
        self.bigju_drag_hits = 0
        self.bigju_log('state=%s at %s' % (state_name, time.strftime('%H:%M:%S')))

    def _on_bigju_frame(self, act_name, frame_no, facing):
        """Each animated frame: keep outfits and scene props in sync."""
        self.outfit_frame.emit(act_name, frame_no, facing)
        try:
            self.scene_props.on_frame(act_name)
        except Exception:
            pass

    def _outfit_interact(self, act_name):
        # 交互链动作（拖拽/抚摸/喂食等）只有一帧接触点，用帧号 0
        self.outfit_frame.emit(act_name, 0, '')

    def _toggle_outfit(self, name, on):
        """穿搭菜单单项开关：更新 settings 并通知主程序增删佩戴物。

        只有角色包声明过的佩戴物、且接触点表存在时才写入持久化，
        否则会出现「勾上了但下次启动没戴上」的幽灵状态。
        """
        if not getattr(settings, 'OUTFIT_ENABLED', False):
            return
        if name not in [n for n, _ in outfit_entries(self.pet_conf)]:
            return
        if on:
            contacts = os.path.join(basedir, 'res', 'role', self.curr_pet_name, 'outfit_contacts.json')
            if not os.path.exists(contacts):
                self.bigju_log('outfit: %s 缺少 outfit_contacts.json，暂不穿戴' % name)
                act = getattr(self, '_outfit_actions', {}).get(name)
                if act is not None:
                    act.setChecked(False)
                return
            if name not in settings.active_accessories:
                settings.active_accessories.append(name)
        else:
            if name in settings.active_accessories:
                settings.active_accessories.remove(name)
        settings.save_settings()
        self.bigju_log('outfit: %s -> %s' % (name, 'on' if on else 'off'))
        self.outfit_toggle.emit(name, on)

    def _clear_outfits(self):
        """取消全部穿戴：脱下所有佩戴物、清空持久化勾选，并把菜单勾同步取消。"""
        for name, _ in outfit_entries(self.pet_conf):
            act = getattr(self, '_outfit_actions', {}).get(name)
            if act is not None:
                act.setChecked(False)
        if settings.active_accessories:
            settings.active_accessories = []
        settings.save_settings()
        self.outfit_clear.emit()
        self.bigju_log('outfit: 取消全部穿戴')

    def mouseMoveEvent(self, event):
        """
        鼠标移动事件, 左键且绑定跟随, 移动窗体
        :param event:
        :return:
        """
        
        if Qt.LeftButton and self.is_follow_mouse:
            self.move(event.globalPos() - self.mouse_drag_pos)

            self.mouse_moving = True
            self.setCursor(self.cursor_dragged)

            # 大橘：真正开始拖动时才启动 mousedrag 交互（单击不闪帧）
            if getattr(self, '_bigju_drag_pending', False):
                self._bigju_drag_pending = False
                self.workers['Interaction'].start_interact('mousedrag')

            if settings.mouseposx3 == 0:
                
                settings.mouseposx1=QCursor.pos().x()
                settings.mouseposx2=settings.mouseposx1
                settings.mouseposx3=settings.mouseposx2
                settings.mouseposx4=settings.mouseposx3

                settings.mouseposy1=QCursor.pos().y()
                settings.mouseposy2=settings.mouseposy1
                settings.mouseposy3=settings.mouseposy2
                settings.mouseposy4=settings.mouseposy3
            else:
                #mouseposx5=mouseposx4
                settings.mouseposx4=settings.mouseposx3
                settings.mouseposx3=settings.mouseposx2
                settings.mouseposx2=settings.mouseposx1
                settings.mouseposx1=QCursor.pos().x()
                #mouseposy5=mouseposy4
                settings.mouseposy4=settings.mouseposy3
                settings.mouseposy3=settings.mouseposy2
                settings.mouseposy2=settings.mouseposy1
                settings.mouseposy1=QCursor.pos().y()

            if settings.onfloor == 1:
                if settings.set_fall:
                    settings.onfloor=0
                settings.draging=1
                self.workers['Animation'].pause()
                self.workers['Interaction'].start_interact('mousedrag')
            

            event.accept()
            #print(self.pos().x(), self.pos().y())

    def mouseReleaseEvent(self, event):
        """
        松开鼠标操作
        :param event:
        :return:
        """
        if event.button()==Qt.LeftButton:

            self.is_follow_mouse = False
            #self.setCursor(QCursor(Qt.ArrowCursor))
            self.setCursor(self.cursor_default)

            #print(self.mouse_moving, settings.onfloor)
            if settings.onfloor == 1 and not self.mouse_moving:
                # 大橘：按下时若只暂停了动画而没真正拖动，先补回 resume
                if getattr(self, '_bigju_drag_pending', False):
                    self._bigju_drag_pending = False
                    settings.draging = 0
                    self.workers['Animation'].resume()
                self.patpat()

            else:

                # 大橘：没拖动过的单击（如戳睡觉的猫），不触发掉落，恢复动画
                if getattr(self, '_bigju_drag_pending', False):
                    self._bigju_drag_pending = False
                    settings.draging = 0
                    self.workers['Animation'].resume()
                    self.mouse_moving = False
                    return

                anim_area = QRect(self.pos() + QPoint(self.width()//2-self.label.width()//2, 
                                                      self.height()-self.label.height()), 
                                  QSize(self.label.width(), self.label.height()))
                intersected = self.current_screen.intersected(anim_area)
                area = intersected.width() * intersected.height() / self.label.width() / self.label.height()
                if area > 0.5:
                    pass
                else:
                    for screen in settings.screens:
                        if screen.geometry() == self.current_screen:
                            continue
                        intersected = screen.geometry().intersected(anim_area)
                        area_tmp = intersected.width() * intersected.height() / self.label.width() / self.label.height()
                        if area_tmp > 0.5:
                            self.switch_screen(screen)
                    

                if settings.set_fall:
                    settings.onfloor=0
                    settings.draging=0
                    settings.prefall=1
                    self._rebound_left = 3

                    settings.dragspeedx=(settings.mouseposx1-settings.mouseposx3)/2*settings.fixdragspeedx
                    settings.dragspeedy=(settings.mouseposy1-settings.mouseposy3)/2*settings.fixdragspeedy
                    settings.mouseposx1=settings.mouseposx3=0
                    settings.mouseposy1=settings.mouseposy3=0

                    if settings.dragspeedx > 0:
                        settings.fall_right = True
                    else:
                        settings.fall_right = False

                else:
                    settings.draging=0
                    self._move_customized(0,0)
                    settings.current_img = self.pet_conf.default.images[0]
                    self.set_img()
                    self.workers['Animation'].resume()
            self.mouse_moving = False


    def _init_widget(self) -> None:
        """
        初始化窗体, 无边框半透明窗口
        :return:
        """
        if settings.on_top_hint:
            if platform == 'win32':
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.SubWindow | Qt.NoDropShadowWindowHint)
            else:
                # SubWindow not work in MacOS
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        else:
            if platform == 'win32':
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.SubWindow | Qt.NoDropShadowWindowHint)
            else:
                # SubWindow not work in MacOS
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)

        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.repaint()
        # 是否跟随鼠标
        self.is_follow_mouse = False
        self.mouse_drag_pos = self.pos()

    def ontop_update(self):
        if settings.on_top_hint:
            if platform == 'win32':
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.SubWindow | Qt.NoDropShadowWindowHint)
            else:
                # SubWindow not work in MacOS
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        else:
            if platform == 'win32':
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.SubWindow | Qt.NoDropShadowWindowHint)
            else:
                # SubWindow not work in MacOS
                self.setWindowFlags(Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
                
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.show()


    def _init_ui(self):
        # The Character ----------------------------------------------------------------------------
        self.label = QLabel(self)
        self.label.setScaledContents(True)
        self.label.setAlignment(Qt.AlignBottom | Qt.AlignHCenter)
        self.label.installEventFilter(self)
        #self.label.setStyleSheet("border : 2px solid blue")

        # system animations
        self.sys_src = _load_all_pic('sys')
        self.sys_conf = PetConfig.init_sys(self.sys_src) 
        # ------------------------------------------------------------------------------------------

        # Hover Timer --------------------------------------------------------
        self.status_frame = QFrame()
        vbox = QVBoxLayout()
        vbox.setContentsMargins(0,0,0,0)
        vbox.setSpacing(0)

        # 番茄时钟
        h_box3 = QHBoxLayout()
        h_box3.setContentsMargins(0,0,0,0)
        h_box3.setAlignment(Qt.AlignBottom | Qt.AlignHCenter)
        self.tomatoicon = QLabel(self)
        self.tomatoicon.setFixedSize(statbar_h,statbar_h)
        image = QPixmap()
        image.load(os.path.join(basedir, 'res/icons/Tomato_icon.png'))
        self.tomatoicon.setScaledContents(True)
        self.tomatoicon.setPixmap(image)
        self.tomatoicon.setAlignment(Qt.AlignBottom | Qt.AlignRight)
        h_box3.addWidget(self.tomatoicon)
        self.tomato_time = RoundBarBase(fill_color="#ef4e50", parent=self) #QProgressBar(self, minimum=0, maximum=25, objectName='PetTM')
        self.tomato_time.setFormat('')
        self.tomato_time.setValue(25)
        self.tomato_time.setAlignment(Qt.AlignCenter)
        self.tomato_time.hide()
        self.tomatoicon.hide()
        h_box3.addWidget(self.tomato_time)

        # 专注时间
        h_box4 = QHBoxLayout()
        h_box4.setContentsMargins(0,status_margin,0,0)
        h_box4.setAlignment(Qt.AlignBottom | Qt.AlignHCenter)
        self.focusicon = QLabel(self)
        self.focusicon.setFixedSize(statbar_h,statbar_h)
        image = QPixmap()
        image.load(os.path.join(basedir, 'res/icons/Timer_icon.png'))
        self.focusicon.setScaledContents(True)
        self.focusicon.setPixmap(image)
        self.focusicon.setAlignment(Qt.AlignBottom | Qt.AlignRight)
        h_box4.addWidget(self.focusicon)
        self.focus_time = RoundBarBase(fill_color="#47c0d2", parent=self) #QProgressBar(self, minimum=0, maximum=0, objectName='PetFC')
        self.focus_time.setFormat('')
        self.focus_time.setValue(0)
        self.focus_time.setAlignment(Qt.AlignCenter)
        self.focus_time.hide()
        self.focusicon.hide()
        h_box4.addWidget(self.focus_time)

        vbox.addStretch()
        vbox.addLayout(h_box3)
        vbox.addLayout(h_box4)

        self.status_frame.setLayout(vbox)
        #self.status_frame.setStyleSheet("border : 2px solid blue")
        self.status_frame.setContentsMargins(0,0,0,0)
        #self.status_box.addWidget(self.status_frame)
        #self.status_frame.hide()
        # ------------------------------------------------------------

        #Layout_1 ----------------------------------------------------
        self.layout = QVBoxLayout()
        self.layout.setContentsMargins(0,0,0,0)

        self.petlayout = QVBoxLayout()
        self.petlayout.addWidget(self.status_frame)

        image_hbox = QHBoxLayout()
        image_hbox.setContentsMargins(0,0,0,0)
        image_hbox.addStretch()
        image_hbox.addWidget(self.label, Qt.AlignBottom | Qt.AlignHCenter)
        image_hbox.addStretch()

        self.petlayout.addLayout(image_hbox, Qt.AlignBottom | Qt.AlignHCenter)
        self.petlayout.setAlignment(Qt.AlignBottom | Qt.AlignHCenter)
        self.petlayout.setContentsMargins(0,0,0,0)
        self.layout.addLayout(self.petlayout, Qt.AlignBottom | Qt.AlignHCenter)
        # ------------------------------------------------------------

        self.setLayout(self.layout)
        # ------------------------------------------------------------


        # 初始化背包
        #self.items_data = ItemData(HUNGERSTR=settings.HUNGERSTR, FAVORSTR=settings.FAVORSTR)
        settings.items_data = ItemData(HUNGERSTR=settings.HUNGERSTR, FAVORSTR=settings.FAVORSTR)
        #self._init_Inventory()
        #self.showing_comp = 0

        # 客制化光标
        self.cursor_user = self.cursor()
        system_cursor_size = 32
        if os.path.exists(os.path.join(basedir, 'res/icons/cursor_default.png')):
            self.cursor_default = QCursor(QPixmap("res/icons/cursor_default.png").scaled(system_cursor_size, system_cursor_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.cursor_default = self.cursor_user
        if os.path.exists(os.path.join(basedir, 'res/icons/cursor_clicked.png')):
            self.cursor_clicked = QCursor(QPixmap("res/icons/cursor_clicked.png").scaled(system_cursor_size, system_cursor_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.cursor_clicked = self.cursor_user
        if os.path.exists(os.path.join(basedir, 'res/icons/cursor_dragged.png')):
            self.cursor_dragged = QCursor(QPixmap("res/icons/cursor_dragged.png").scaled(system_cursor_size, system_cursor_size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.cursor_dragged = self.cursor_user

    '''
    def _init_Inventory(self):
        self.items_data = ItemData(HUNGERSTR=settings.HUNGERSTR, FAVORSTR=settings.FAVORSTR)
        self.inventory_window = Inventory(self.items_data)
        self.inventory_window.close_inventory.connect(self.show_inventory)
        self.inventory_window.use_item_inven.connect(self.use_item)
        self.inventory_window.item_note.connect(self.register_notification)
        self.inventory_window.item_anim.connect(self.item_drop_anim)
        self.addItem_toInven.connect(self.inventory_window.add_items)
        self.acc_withdrawed.connect(self.inventory_window.acc_withdrawed)
        self.fvlvl_changed_main_inve.connect(self.inventory_window.fvchange)
    '''


    def _set_menu(self, pets=()):
        """
        Option Menu
        """
        #menu = RoundMenu(self.tr("More Options"), self)
        #menu.setIcon(FIF.MENU)

        # Select action
        self.act_menu = RoundMenu(self._pending(self.tr("Select Action")))
        self.act_menu.setIcon(QIcon(os.path.join(basedir,'res/icons/jump.svg')))

        # V0.03(2026-11-24)：按用户要求移除「选择动作 → Follow Cursor（跟随鼠标）」入口。
        # 追鼠标功能保留，但改由「1 秒内连点 7 次」触发（见 mousePressEvent）。
        # 旧 stop_trackMouse 信号仍可能在交互链收尾时发出，处理方法已改成安全空实现。

        acts_config = settings.act_data.allAct_params[settings.petname]
        self.select_acts = [ _build_act(k, self.act_menu, self._show_act) for k,v in acts_config.items()
                             if v['unlocked'] and k != '饿晕了']
        if self.select_acts:
            self.act_menu.addActions(self.select_acts)

        #menu.addMenu(self.act_menu)


        # Launch pet/partner -- removed in 大橘 edition (single character)
        self.companion_menu = None

        # Change Character -- removed in 大橘 edition (single character)
        self.change_menu = None

        # Drop on/off
        '''
        if settings.set_fall == 1:
            self.switch_fall = Action(QIcon(os.path.join(basedir,'res/icons/on.svg')),
                                      self.tr('Allow Drop'), menu)
        else:
            self.switch_fall = Action(QIcon(os.path.join(basedir,'res/icons/off.svg')),
                                      self.tr("Don't Drop"), menu)
        self.switch_fall.triggered.connect(self.fall_onoff)
        '''
        #menu.addAction(self.switch_fall)

        
        # Visit website - feature deprecated
        '''
        web_file = os.path.join(basedir, 'res/role/sys/webs.json')
        if os.path.isfile(web_file):
            web_dict = json.load(open(web_file, 'r', encoding='UTF-8'))

            self.web_menu = RoundMenu(self.tr("Website"), menu)
            self.web_menu.setIcon(QIcon(os.path.join(basedir,'res/icons/website.svg')))

            web_acts = [_build_act_param(name, web_dict[name], self.web_menu, self.open_web) for name in web_dict]
            self.web_menu.addActions(web_acts)
            menu.addMenu(self.web_menu)
        '''
            
        #menu.addSeparator()
        #self.menu = menu
        #self.menu.addAction(Action(FIF.POWER_BUTTON, self.tr('Exit'), triggered=self.quit))


    def _perch_manual(self):
        """右键「去窗口上沿」：强制触发一次趴窗沿行走（跳过概率，仍查 busy）。"""
        try:
            self._perch_check(force=True)
        except Exception as exc:
            self.bigju_log('perch manual error: %s' % exc)

    def _check_update_manual(self):
        """右键「检查更新」：只读 GitHub 版本，确认后才打开发布页。"""
        try:
            from DyberPet import update_manager
            update_manager.check_update(parent=self, manual=True)
        except Exception as exc:
            self.bigju_log('update check error: %s' % exc)

    def _update_fvlock(self):

        # Update selectable animations
        acts_config = settings.act_data.allAct_params[settings.petname]
        for act_name, act_conf in acts_config.items():
            if act_conf['unlocked']:
                if act_name not in [acti.text() for acti in self.select_acts]:
                    new_act = _build_act(act_name, self.act_menu, self._show_act)
                    self.act_menu.addAction(new_act)
                    self.select_acts.append(new_act)
            else:
                if act_name in [acti.text() for acti in self.select_acts]:
                    act_index = [acti.text() for acti in self.select_acts].index(act_name)
                    self.act_menu.removeAction(self.select_acts[act_index])
                    self.select_acts.remove(self.select_acts[act_index])


    def _set_Statusmenu(self):

        # Character Name
        self.statusTitle = QWidget()
        hboxTitle = QHBoxLayout(self.statusTitle)
        hboxTitle.setContentsMargins(0,0,0,0)
        self.nameLabel = CaptionLabel(self.curr_pet_name, self)
        setFont(self.nameLabel, 14, QFont.DemiBold)
        #self.nameLabel.setFixedWidth(75)

        daysText = self.tr(" (Fed for ") + str(settings.pet_data.days) +\
                   self.tr(" days)")
        self.daysLabel = CaptionLabel(daysText, self)
        setFont(self.daysLabel, 14, QFont.Normal)

        hboxTitle.addStretch(1)
        hboxTitle.addWidget(self.nameLabel, Qt.AlignLeft | Qt.AlignVCenter)
        hboxTitle.addStretch(1)
        hboxTitle.addWidget(self.daysLabel, Qt.AlignRight | Qt.AlignVCenter)
        #hboxTitle.addStretch(1)
        self.statusTitle.setFixedSize(225, 25)

        # # Status Title
        # hp_tier = settings.pet_data.hp_tier
        # statusText = self.tr("Status: ") + f"{settings.TIER_NAMES[hp_tier]}"
        # self.statLabel = CaptionLabel(statusText, self)
        # setFont(self.statLabel, 14, QFont.Normal)

        # Level Badge
        lvlWidget = QWidget()
        h_box0 = QHBoxLayout(lvlWidget)
        h_box0.setContentsMargins(0,0,0,0)
        h_box0.setSpacing(5)
        h_box0.setAlignment(Qt.AlignCenter)
        lvlLable = CaptionLabel(self.tr("Level"))
        setFont(lvlLable, 13, QFont.Normal)
        lvlLable.adjustSize()
        lvlLable.setFixedSize(43, lvlLable.height())
        self.lvl_badge = LevelBadge(settings.pet_data.fv_lvl)
        h_box0.addWidget(lvlLable)
        #h_box0.addStretch(1)
        h_box0.addWidget(self.lvl_badge)
        h_box0.addStretch(1)
        lvlWidget.setFixedSize(250, 25)

        # Hunger status
        hpWidget = QWidget()
        h_box1 = QHBoxLayout(hpWidget)
        h_box1.setContentsMargins(0,0,0,0) #status_margin,0,0)
        h_box1.setSpacing(5)
        h_box1.setAlignment(Qt.AlignCenter) #AlignBottom | Qt.AlignHCenter)
        hpLable = CaptionLabel(self.tr("Satiety"))
        setFont(hpLable, 13, QFont.Normal)
        hpLable.adjustSize()
        hpLable.setFixedSize(43, hpLable.height())
        self.hpicon = QLabel(self)
        self.hpicon.setFixedSize(icons_wh,icons_wh)
        image = QPixmap()
        image.load(os.path.join(basedir, 'res/icons/HP_icon.png'))
        self.hpicon.setScaledContents(True)
        self.hpicon.setPixmap(image)
        self.hpicon.setAlignment(Qt.AlignCenter) #AlignBottom | Qt.AlignRight)
        h_box1.addWidget(hpLable)
        h_box1.addStretch(1)
        h_box1.addWidget(self.hpicon)
        #h_box1.addStretch(1)
        self.pet_hp = DP_HpBar(self, minimum=0, maximum=100, objectName='PetHP')
        self.pet_hp.hp_updated.connect(self._hp_updated)
        h_box1.addWidget(self.pet_hp)
        h_box1.addStretch(1)

        # favor status
        fvWidget = QWidget()
        h_box2 = QHBoxLayout(fvWidget)
        h_box2.setContentsMargins(0,0,0,0) #status_margin,0,0)
        h_box2.setSpacing(5)
        h_box2.setAlignment(Qt.AlignCenter) #Qt.AlignBottom | Qt.AlignHCenter)
        fvLable = CaptionLabel(self.tr("Favor"))
        setFont(fvLable, 13, QFont.Normal)
        fvLable.adjustSize()
        fvLable.setFixedSize(43, fvLable.height())
        self.emicon = QLabel(self)
        self.emicon.setFixedSize(icons_wh,icons_wh)
        image = QPixmap()
        image.load(os.path.join(basedir, 'res/icons/Fv_icon.png'))
        self.emicon.setScaledContents(True)
        self.emicon.setPixmap(image)
        #self.emicon.setAlignment(Qt.AlignBottom | Qt.AlignRight)
        h_box2.addWidget(fvLable, Qt.AlignHCenter | Qt.AlignTop)
        h_box2.addStretch(1)
        h_box2.addWidget(self.emicon)
        self.pet_fv = DP_FvBar(self, minimum=0, maximum=100, objectName='PetEM')
        self.pet_fv.fv_updated.connect(self._fv_updated)

        self.pet_hp.hptier_changed.connect(self.hpchange)
        self.pet_fv.fvlvl_changed.connect(self.fvchange)
        h_box2.addWidget(self.pet_fv)
        h_box2.addStretch(1)

        self.pet_hp.init_HP(settings.pet_data.hp, sys_hp_interval) #2)
        self.pet_fv.init_FV(settings.pet_data.fv, settings.pet_data.fv_lvl)
        self.pet_hp.setFixedSize(145, 15)
        self.pet_fv.setFixedSize(145, 15)

        # Status Widget
        self.statusWidget = QWidget()
        StatVbox = QVBoxLayout(self.statusWidget)
        StatVbox.setContentsMargins(0,5,30,10)
        StatVbox.setSpacing(5)
        
        #StatVbox.addWidget(self.statusTitle, Qt.AlignVCenter)
        StatVbox.addStretch(1)
        #StatVbox.addWidget(self.daysLabel)
        StatVbox.addWidget(hpWidget, Qt.AlignLeft | Qt.AlignVCenter)
        StatVbox.addWidget(fvWidget, Qt.AlignLeft | Qt.AlignVCenter)
        StatVbox.addStretch(1)
        #statusWidget.setLayout(StatVbox)
        #statusWidget.setContentsMargins(0,0,0,0)
        self.statusWidget.setFixedSize(250, 70)
        
        self.StatMenu = RoundMenu(parent=self)
        self.StatMenu.addWidget(self.statusTitle, selectable=False)
        self.StatMenu.addSeparator()
        #self.StatMenu.addWidget(self.statLabel, selectable=False)
        self.StatMenu.addWidget(lvlWidget, selectable=False)
        self.StatMenu.addWidget(self.statusWidget, selectable=False)
        #self.StatMenu.addWidget(fvbar, selectable=False)
        self.StatMenu.addSeparator()

        #self.StatMenu.addMenu(self.menu)
        self.StatMenu.addActions([
            #Action(FIF.MENU, self.tr('More Options'), triggered=self._show_right_menu),
            Action(QIcon(os.path.join(basedir,'res/icons/dashboard.svg')), self.tr('Dashboard'), triggered=self._show_dashboard),
            Action(QIcon(os.path.join(basedir, 'res/icons/Dashboard/backpack.svg')),
                   self._pending(self.tr('背包')), triggered=self._show_backpack),
            Action(FIF.SHOPPING_CART, self.tr('商店'), triggered=self._show_shop),
            Action(FIF.CAFE, self.tr('喂食'), triggered=self._popup_feed_menu),
            Action(FIF.PIN, self.tr('去窗口上沿'), triggered=self._perch_manual),
            Action(FIF.UPDATE, self.tr('检查更新'), triggered=self._check_update_manual),
            Action(QIcon(os.path.join(basedir,'res/icons/SystemPanel.png')), self.tr('System'), triggered=self._show_controlPanel),
        ])

        # bigju outfit: 穿搭子菜单（测试阶段特性；settings.OUTFIT_ENABLED = False 即整体不出现）
        self._outfit_actions = {}
        if getattr(settings, 'OUTFIT_ENABLED', False):
            entries = outfit_entries(self.pet_conf)
            if entries:
                self.outfit_menu = RoundMenu(self._pending(self.tr('穿搭')), self.StatMenu)
                # 与其他子菜单一致要带图标（crown.svg 是包里现成的配饰类图标）
                self.outfit_menu.setIcon(QIcon(os.path.join(basedir, 'res/icons/crown.svg')))
                for name, entry in entries:
                    act = Action(entry.get('display', name), self.outfit_menu, checkable=True)
                    act.setChecked(name in settings.active_accessories)
                    act.triggered.connect(lambda on, n=name: self._toggle_outfit(n, on))
                    self.outfit_menu.addAction(act)
                    self._outfit_actions[name] = act
                self.outfit_menu.addSeparator()
                # 取消穿戴：一次把身上所有佩戴物脱下（测试阶段最常用的收口操作）
                self.outfit_menu.addAction(
                    Action(FIF.REMOVE, self.tr('取消全部穿戴'), triggered=self._clear_outfits))
                self.StatMenu.addMenu(self.outfit_menu)
        self.StatMenu.addSeparator()

        self.StatMenu.addMenu(self.act_menu)
        self.StatMenu.addSeparator()
        
        self.StatMenu.addActions([
            Action(FIF.POWER_BUTTON, self.tr('Exit'), triggered=self.quit),
        ])


    # def _update_statusTitle(self, hp_tier):
    #     statusText = self.tr("Status: ") + f"{settings.TIER_NAMES[hp_tier]}"
    #     self.statLabel.setText(statusText)


    def _pending(self, text):
        """给还没最终完成的功能名后面挂一个（待更新）。

        穿搭 / 选择动作 / 背包 这三块在交付版里都还是半成品：穿戴图是占位图、
        动作集合与自定义动作编辑还没最终化、物品栏的物品与掉落也没定稿。
        名字上挂备注，用户就不会按成品的样子去找功能。
        写法与本包里其它自加文案一致（中文字面量作为源文本，不走 langs.ts 翻译）。
        """
        return '%s%s' % (text, self.tr('（待更新）'))


    def _show_Staus_menu(self):
        """
        展示右键菜单
        :return:
        """
        # 光标位置弹出菜单
        self.StatMenu.popup(QCursor.pos()-QPoint(0, self.StatMenu.height()-20))

    def _add_pet(self, pet_name: str):
        pet_acc = {'name':'pet', 'pet_name':pet_name}
        #self.setup_acc.emit(pet_acc, int(self.current_screen.topLeft().x() + random.uniform(0.4,0.7)*self.screen_width), self.pos().y())
        # To accomodate any subpet that always follows main, change the position to top middle pos of pet
        self.setup_acc.emit(pet_acc, int( self.pos().x() + self.width()/2 ), self.pos().y())

    def open_web(self, web_address):
        try:
            webbrowser.open(web_address)
        except:
            return
    '''
    def freeze_pet(self):
        """stop all thread, function for save import"""
        self.stop_thread('Animation')
        self.stop_thread('Interaction')
        self.stop_thread('Scheduler')
        #del self.threads, self.workers
    '''
    
    def refresh_pet(self):
        # stop animation thread and start again
        self.stop_thread('Animation')
        self.stop_thread('Interaction')

        # Change status
        self.pet_hp.init_HP(settings.pet_data.hp, sys_hp_interval) #2)
        self.pet_fv.init_FV(settings.pet_data.fv, settings.pet_data.fv_lvl)

        # Change status related behavior
        #self.workers['Animation'].hpchange(settings.pet_data.hp_tier, None)
        #self.workers['Animation'].fvchange(settings.pet_data.fv_lvl)

        # Animation config data update
        settings.act_data._pet_refreshed(settings.pet_data.fv_lvl)
        self.refresh_acts.emit()

        # cancel default animation if any
        '''
        defaul_act = settings.defaultAct[self.curr_pet_name]
        if defaul_act is not None:
            self._set_defaultAct(self, defaul_act)
        self._update_fvlock()
        # add default animation back
        if defaul_act in [acti.text() for acti in self.defaultAct_menu.actions()]:
            self._set_defaultAct(self, defaul_act)
        '''

        # Update BackPack
        #self._init_Inventory()
        self.refresh_bag.emit()
        self._set_menu(self.pets)
        self._set_Statusmenu()
        self._set_tray()

        # restart animation and interaction
        self.runAnimation()
        self.runInteraction()
        
        # restore data system
        settings.pet_data.frozen_data = False

        # Compensate items if any
        self._setup_compensate()
    

    def _change_pet(self, pet_name: str) -> None:
        """
        改变宠物
        :param pet_name: 宠物名称
        :return:
        """
        if self.curr_pet_name == pet_name:
            return
        
        # close all accessory widgets (subpet, accessory animation, etc.)
        self.close_all_accs.emit()

        # stop animation thread and start again
        self.stop_thread('Animation')
        self.stop_thread('Interaction')

        # reload pet data
        settings.pet_data._change_pet(pet_name)

        # reload new pet
        self.init_conf(pet_name)

        # Change status
        self.pet_hp.init_HP(settings.pet_data.hp, sys_hp_interval) #2)
        self.pet_fv.init_FV(settings.pet_data.fv, settings.pet_data.fv_lvl)

        # Change status related behavior
        #self.workers['Animation'].hpchange(settings.pet_data.hp_tier, None)
        #self.workers['Animation'].fvchange(settings.pet_data.fv_lvl)

        # Update Backpack
        #self._init_Inventory()
        self.refresh_bag.emit()
        self.refresh_acts.emit()

        self.change_note.emit()
        self.repaint()
        self._setup_ui()

        self.runAnimation()
        self.runInteraction()

        self.workers['Scheduler'].send_greeting()
        # Compensate items if any
        self._setup_compensate()
        # Due to Qt internal behavior, sometimes has to manually correct the position back
        pos_x, pos_y = self.pos().x(), self.pos().y()
        QTimer.singleShot(10, lambda: self.move(pos_x, pos_y))

    def init_conf(self, pet_name: str) -> None:
        """
        初始化宠物窗口配置
        :param pet_name: 宠物名称
        :return:
        """
        self.curr_pet_name = pet_name
        settings.petname = pet_name
        settings.tunable_scale = settings.scale_dict.get(pet_name, 1.0)
        pic_dict = _load_all_pic(pet_name)
        self.pet_conf = PetConfig.init_config(self.curr_pet_name, pic_dict) #settings.size_factor)
        
        self.margin_value = 0 #0.1 * max(self.pet_conf.width, self.pet_conf.height) # 用于将widgets调整到合适的大小
        # Add customized animation
        settings.act_data.init_actData(pet_name, settings.pet_data.hp_tier, settings.pet_data.fv_lvl)
        self._load_custom_anim()
        settings.pet_conf = self.pet_conf

        # Update coin name and image according to the pet config
        if self.pet_conf.coin_config:
            coin_config = self.pet_conf.coin_config.copy()
            if not coin_config['image']:
                coin_config['image'] = settings.items_data.default_coin['image']
            settings.items_data.coin = coin_config
        else:
            settings.items_data.coin = settings.items_data.default_coin.copy()

        # Init bubble behavior manager
        self.bubble_manager = BubbleManager()
        self.bubble_manager.register_bubble.connect(self.register_bubbleText)

        # 大橘 edition: occasional chatter for the current mood
        self.bigju_chat_timer = QTimer(self)
        self.bigju_chat_timer.timeout.connect(self.bigju_idle_say)
        self.bigju_chat_timer.start(120 * 1000)

        # 神秘状态（狼外婆）：不可手动选择，仅点击累计/3 小时定时触发
        self._setup_mystery_state()

        # 趴窗沿：定时随机烟雾瞬移到前台窗口上沿并跟随
        self._setup_perch()

        self._set_menu(self.pets)
        self._set_Statusmenu()
        self._set_tray()


    def _load_custom_anim(self):
        acts_conf = settings.act_data.allAct_params[settings.petname]
        for act_name, act_conf in acts_conf.items():
            if act_conf['act_type'] == 'customized' and act_name not in self.pet_conf.custom_act:
                # generate new Act objects for cutomized animation
                acts = []
                for act in act_conf.get('act_list', []):
                    acts.append(self._prepare_act_obj(act))
                accs = []
                for act in act_conf.get('acc_list', []):
                    accs.append(self._prepare_act_obj(act))
                # save the new animation config with same format as self.pet_conf.accessory_act
                self.pet_conf.custom_act[act_name] = {"act_list": acts,
                                                      "acc_list": accs,
                                                      "anchor": act_conf.get('anchor_list',[]),
                                                      "act_type": act_conf['status_type']}

    def _prepare_act_obj(self, actobj):
        
        # if this act is a skipping act e.g. [60, 20]
        if len(actobj) == 2:
            return actobj
        else:
            act_conf_name = actobj[0]
            act_idx_start = actobj[1]
            act_idx_end = actobj[2]+1
            act_repeat_num = actobj[3]
            new_actobj = self.pet_conf.act_dict[act_conf_name].customized_copy(act_idx_start, act_idx_end, act_repeat_num)
            return new_actobj

    def updateList(self):
        self.workers['Animation'].update_prob()

    def _addNewAct(self, act_name):
        acts_config = settings.act_data.allAct_params[settings.petname]
        act_conf = acts_config[act_name]

        # Add to pet_conf
        acts = []
        for act in act_conf.get('act_list', []):
            acts.append(self._prepare_act_obj(act))
        accs = []
        for act in act_conf.get('acc_list', []):
            accs.append(self._prepare_act_obj(act))
        self.pet_conf.custom_act[act_name] = {"act_list": acts,
                                                "acc_list": accs,
                                                "anchor": act_conf.get('anchor_list',[]),
                                                "act_type": act_conf['status_type']}
        # update random action prob
        self.updateList()
        # Add to menu
        if act_conf['unlocked']:
            select_act = _build_act(act_name, self.act_menu, self._show_act)
            self.select_acts.append(select_act)
            self.act_menu.addAction(select_act)
    
    def _deleteAct(self, act_name):
        # delete from self.pet_config
        self.pet_conf.custom_act.pop(act_name)
        # update random action prob
        self.updateList()

        # delete from menu
        act_index = [acti.text() for acti in self.select_acts].index(act_name)
        self.act_menu.removeAction(self.select_acts[act_index])
        self.select_acts.remove(self.select_acts[act_index])


    def _setup_ui(self):

        #bar_width = int(max(100*settings.size_factor, 0.5*self.pet_conf.width))
        bar_width = int(max(100, 0.5*self.pet_conf.width))
        bar_width = int(min(200, bar_width))
        self.tomato_time.setFixedSize(bar_width, statbar_h-5)
        self.focus_time.setFixedSize(bar_width, statbar_h-5)

        self.reset_size(setImg=False)

        settings.previous_img = settings.current_img
        settings.current_img = self.pet_conf.default.images[0] #list(pic_dict.values())[0]
        settings.previous_anchor = [0, 0] #settings.current_anchor
        settings.current_anchor = [int(i*settings.tunable_scale) for i in self.pet_conf.default.anchor]
        self.set_img()
        self.border = self.pet_conf.width/2

        
        # 初始位置
        #screen_geo = QDesktopWidget().availableGeometry() #QDesktopWidget().screenGeometry()
        screen_width = self.screen_width #screen_geo.width()
        work_height = self.screen_height #screen_geo.height()
        x = self.current_screen.topLeft().x() + int(screen_width*0.8) - self.width()//2
        y = self.current_screen.topLeft().y() + work_height - self.height()
        self.move(x,y)
        if settings.previous_anchor != settings.current_anchor:
            self.move(self.pos().x() - settings.previous_anchor[0] + settings.current_anchor[0],
                      self.pos().y() - settings.previous_anchor[1] + settings.current_anchor[1])
            #self.move(self.pos().x()-settings.previous_anchor[0]*settings.tunable_scale+settings.current_anchor[0]*settings.tunable_scale,
            #          self.pos().y()-settings.previous_anchor[1]*settings.tunable_scale+settings.current_anchor[1]*settings.tunable_scale)

    '''
    def eventFilter(self, object, event):
        return
    
        if event.type() == QEvent.Enter:
            self.status_frame.show()
            return True
        elif event.type() == QEvent.Leave:
            self.status_frame.hide()
        return False
    '''

    def _set_tray(self) -> None:
        """
        设置最小化托盘
        :return:
        """
        if self.tray is None:
            self.tray = SystemTray(self.StatMenu, self) #QSystemTrayIcon(self)
            self.tray.setIcon(QIcon(os.path.join(basedir, 'res/icons/icon.png')))
            self.tray.show()
        else:
            self.tray.setMenu(self.StatMenu)
            self.tray.show()

    def reset_size(self, setImg=True):
        #self.setFixedSize((max(self.pet_hp.width()+statbar_h,self.pet_conf.width)+self.margin_value)*max(1.0,settings.tunable_scale),
        #                  (self.margin_value+4*statbar_h+self.pet_conf.height)*max(1.0, settings.tunable_scale))
        self.setFixedSize( int(max(self.tomato_time.width()+statbar_h,self.pet_conf.width*settings.tunable_scale)),
                           int(2*statbar_h+self.pet_conf.height*settings.tunable_scale)
                         )

        #self.label.setFixedWidth(self.width())

        # 初始位置
        #screen_geo = QDesktopWidget().availableGeometry() #QDesktopWidget().screenGeometry()
        screen_width = self.screen_width #screen_geo.width()
        work_height = self.screen_height #screen_geo.height()
        x = self.pos().x() + settings.current_anchor[0]
        if settings.set_fall:
            y = self.current_screen.topLeft().y() + work_height-self.height()+settings.current_anchor[1]
        else:
            y = self.pos().y() + settings.current_anchor[1]
        # make sure that for all stand png, png bottom is the ground
        #self.floor_pos = work_height-self.height()
        self.floor_pos = self.current_screen.topLeft().y() + work_height - self.height()
        self.move(x,y)
        self.move_sig.emit(self.pos().x()+self.width()//2, self.pos().y()+self.height())

        if setImg:
            self.set_img()

    def set_img(self): #, img: QImage) -> None:
        """
        为窗体设置图片
        :param img: 图片
        :return:
        """
        #print(settings.previous_anchor, settings.current_anchor)
        if settings.previous_anchor != settings.current_anchor:
            self.move(self.pos().x()-settings.previous_anchor[0]+settings.current_anchor[0],
                      self.pos().y()-settings.previous_anchor[1]+settings.current_anchor[1])

        width_tmp = int(settings.current_img.width()*settings.tunable_scale)
        height_tmp = int(settings.current_img.height()*settings.tunable_scale)

        # HighDPI-compatible scaling solution
        # self.label.setScaledContents(True)
        self.label.setFixedSize(width_tmp, height_tmp)
        self.label.setPixmap(settings.current_img) #QPixmap.fromImage(settings.current_img))
        # previous scaling soluton
        #self.label.resize(width_tmp, height_tmp)
        #self.label.setPixmap(QPixmap.fromImage(settings.current_img.scaled(width_tmp, height_tmp,
        #                                                                 aspectMode=Qt.KeepAspectRatio,
        #                                                                 mode=Qt.SmoothTransformation)))
        self.image = settings.current_img

    def _compensate_rewards(self):
        self.compensate_rewards.emit()
        # Note user if App updates available
        if settings.UPDATE_NEEDED:
            self.register_notification("system",
                                       self.tr("App update available! Please check System - Settings - Check Updates for detail."))

    def register_notification(self, note_type, message):
        self.setup_notification.emit(note_type, message)


    def _content_top(self, pm):
        """第一行不透明像素的 y（图像坐标），用来让气泡贴着角色头顶而不是画布顶"""
        try:
            img = pm.toImage().convertToFormat(QImage.Format_Alpha8)
            w, h = img.width(), img.height()
            bpl = img.bytesPerLine()
            data = bytes(img.constBits())
            for y in range(h):
                base = y * bpl
                for x in range(0, w, 2):
                    if data[base + x] > 8:
                        return y
            return 0
        except Exception:
            return 0

    def _content_bottom(self, pm):
        """最后一行不透明像素距画布底部的留白（图像坐标）。

        趴窗沿必须对齐「角色可见脚底」而不是透明的窗口底边；素材帧底部
        普遍留 0~7px 透明边，直接按窗口高度放置会看到几像素悬空。
        """
        try:
            img = pm.toImage() if hasattr(pm, 'toImage') else pm
            img = img.convertToFormat(QImage.Format_Alpha8)
            w, h = img.width(), img.height()
            bpl = img.bytesPerLine()
            data = bytes(img.constBits())
            for y in range(h - 1, -1, -1):
                base = y * bpl
                for x in range(0, w, 2):
                    if data[base + x] > 8:
                        return h - 1 - y
            return h
        except Exception:
            return 0

    def register_bubbleText(self, bubble_dict:dict):
        # 气泡尾巴与角色头顶的净距离：固定扣掉气泡自带的内边距/尾巴高度，
        # 再按当前缩放留一点缝，保证任何大小下都贴着但不压角色。
        gap = max(2, int(10 * settings.tunable_scale) - 12)
        top_px = self._content_top(settings.current_img)
        pos_x = self.pos().x() + self.width() // 2
        pos_y = (self.pos().y() + self.height()
                 + int(top_px * settings.tunable_scale) - gap)
        self.setup_bubbleText.emit(bubble_dict, pos_x, pos_y)

    def _process_greeting_mssg(self, bubble_dict:dict):
        self.bubble_manager.add_usertag(bubble_dict, 'end', send=True)

    def register_accessory(self, accs):
        self.setup_acc.emit(accs, self.pos().x()+self.width()//2, self.pos().y()+self.height())


    def _change_status(self, status, change_value, from_mod='Scheduler', send_note=False):
        # Check system status
        if from_mod == 'Scheduler' and is_system_locked() and settings.auto_lock:
            print("System locked, skip HP and FV changes")
            return
        if status not in ['hp','fv']:
            return
        elif status == 'hp':
            
            diff = self.pet_hp.updateValue(change_value, from_mod)

        elif status == 'fv':
            
            diff = self.pet_fv.updateValue(change_value, from_mod)

        if send_note:

            if diff > 0:
                diff = '+%s'%diff
            elif diff < 0:
                diff = str(diff)
            else:
                return
            if status == 'hp':
                message = self.tr('Satiety') + " " f'{diff}'
            else:
                message = self.tr('Favorability') + " " f'{diff}' #'好感度 %s'%diff
            self.register_notification('status_%s'%status, message)
        
        # Periodically triggered events
        if status == 'hp' and from_mod == 'Scheduler': # avoid being called in both hp and fv
            # Random Bubble
            if random.uniform(0, 1) < settings.PP_BUBBLE:
                self.bubble_manager.trigger_scheduled()

            # Auto-Feed removed in 大橘 edition: the old threshold check was always true
            # (hp<=AUTOFEED_THRESHOLD*HP_INTERVAL = 120 while HP max is 100), which silently
            # ate the first backpack food every minute. Feed 大橘 via the right-click menu.

    def _hp_updated(self, hp):
        self.hp_updated.emit(hp)

    def _fv_updated(self, fv, fv_lvl):
        self.fv_updated.emit(fv, fv_lvl)


    def _change_time(self, status, timeleft):
        if status not in ['tomato','tomato_start','tomato_rest','tomato_end',
                          'focus_start','focus','focus_end','tomato_cencel','focus_cancel']:
            return

        if status in ['tomato','tomato_rest','tomato_end','focus','focus_end']:
            self.taskUI_Timer_update.emit()

        if status == 'tomato_start':
            self.tomato_time.setMaximum(25)
            self.tomato_time.setValue(timeleft)
            self.tomato_time.setFormat('%s min'%(int(timeleft)))
            #self.tomato_window.newTomato()
        elif status == 'tomato_rest':
            self.tomato_time.setMaximum(5)
            self.tomato_time.setValue(timeleft)
            self.tomato_time.setFormat('%s min'%(int(timeleft)))
            self.single_pomo_done.emit()
        elif status == 'tomato':
            self.tomato_time.setValue(timeleft)
            self.tomato_time.setFormat('%s min'%(int(timeleft)))
        elif status == 'tomato_end':
            self.tomato_time.setValue(0)
            self.tomato_time.setFormat('')
            #self.tomato_window.endTomato()
            self.taskUI_task_end.emit()
        elif status == 'tomato_cencel':
            self.tomato_time.setValue(0)
            self.tomato_time.setFormat('')

        elif status == 'focus_start':
            if timeleft == 0:
                self.focus_time.setMaximum(1)
                self.focus_time.setValue(0)
                self.focus_time.setFormat('%s min'%(int(timeleft)))
            else:
                self.focus_time.setMaximum(timeleft)
                self.focus_time.setValue(timeleft)
                self.focus_time.setFormat('%s min'%(int(timeleft)))
        elif status == 'focus':
            self.focus_time.setValue(timeleft)
            self.focus_time.setFormat('%s min'%(int(timeleft)))
        elif status == 'focus_end':
            self.focus_time.setValue(0)
            self.focus_time.setMaximum(0)
            self.focus_time.setFormat('')
            #self.focus_window.endFocus()
            self.taskUI_task_end.emit()
        elif status == 'focus_cancel':
            self.focus_time.setValue(0)
            self.focus_time.setMaximum(0)
            self.focus_time.setFormat('')

    def use_item(self, item_name):
        # Check if it's pet-required item
        if item_name == settings.required_item:
            reward_factor = settings.FACTOR_FEED_REQ
            self.close_bubble.emit('feed_required')
        else:
            reward_factor = 1

        # V0.05：可放置物品（空碗/毯子）先在地面生成道具，再决定是否继续普通交互。
        if getattr(self, 'scene_props', None) is not None and self.scene_props.use_item(item_name):
            self.bigju_log('scene prop placed: %s' % item_name)
            self.refresh_bag.emit()
            if item_name == '绿色毯子':
                # 购买使用后立刻展示一次绑定睡姿，之后由 sleep 权重随机。
                try:
                    worker = (getattr(self, 'workers', {}) or {}).get('Animation')
                    if worker is not None and not getattr(worker, '_bigju_no_sleep', False):
                        worker.bigju_force_act('sleep', 'sleep_blanket', 30)
                except Exception:
                    pass
            self.bigju_say('idle')
            return

        # 食物
        if settings.items_data.item_dict[item_name]['item_type']=='consumable':
            # 所有喂食入口（右键菜单 + 背包「使用」）都在这里计数，
            # 否则从背包喂上一级食品不会推进 feed 型解锁条件
            settings.pet_data.record_feed(item_name)
            try:
                slot = self.scene_props.fill(item_name) if getattr(self, 'scene_props', None) else None
                if slot:
                    self.bigju_log('scene prop filled: %s -> %s' % (slot, item_name))
            except Exception:
                pass
            self.workers['Animation'].pause()
            self.workers['Interaction'].start_interact('use_item', item_name)
            # 食物专属随机台词（dialogues.json 里以物品名为键）；缺组才退回通用 feed_done
            if not self.bigju_food_say(item_name):
                self.bubble_manager.trigger_bubble('feed_done')

        # 附件物品
        elif item_name in self.pet_conf.act_name or item_name in self.pet_conf.acc_name:
            self.workers['Animation'].pause()
            self.workers['Interaction'].start_interact('use_clct', item_name)

        # 对话物品
        elif settings.items_data.item_dict[item_name]['item_type']=='dialogue':
            if item_name in self.pet_conf.msg_dict:
                accs = {'name':'dialogue', 'msg_dict':self.pet_conf.msg_dict[item_name]}
                x = self.pos().x() #+self.width()//2
                y = self.pos().y() #+self.height()
                self.setup_acc.emit(accs, x, y)
                return

        # 系统附件物品
        elif item_name in self.sys_conf.acc_name:
            accs = self.sys_conf.accessory_act[item_name]
            x = self.pos().x()+self.width()//2
            y = self.pos().y()+self.height()
            self.setup_acc.emit(accs, x, y)
        
        # Subpet
        elif settings.items_data.item_dict[item_name]['item_type']=='subpet':
            pet_acc = {'name':'subpet', 'pet_name':item_name}
            x = self.pos().x()+self.width()//2
            y = self.pos().y()+self.height()
            self.setup_acc.emit(pet_acc, x, y)
            return

        else:
            pass

        # 鼠标挂件 - currently gave up :(
        '''
        elif item_name in self.sys_conf.mouseDecor:
            accs = {'name':'mouseDecor', 'config':self.sys_conf.mouseDecor[item_name]}
            x = self.pos().x()+self.width()//2
            y = self.pos().y()+self.height()
            self.setup_acc.emit(accs, x, y)
        '''
        
        # 使用物品 改变数值
        self._change_status('hp', 
                            int(settings.items_data.item_dict[item_name]['effect_HP']*reward_factor),
                            from_mod='inventory', send_note=True)
        
        if item_name in self.pet_conf.item_favorite:
            self._change_status('fv',
                                int(settings.items_data.item_dict[item_name]['effect_FV']*self.pet_conf.item_favorite[item_name]*reward_factor),
                                from_mod='inventory', send_note=True)

        elif item_name in self.pet_conf.item_dislike:
            self._change_status('fv', 
                                int(settings.items_data.item_dict[item_name]['effect_FV']*self.pet_conf.item_dislike[item_name]*reward_factor),
                                from_mod='inventory', send_note=True)

        else:
            self._change_status('fv', 
                                int(settings.items_data.item_dict[item_name]['effect_FV']*reward_factor),
                                from_mod='inventory', send_note=True)

    def add_item(self, n_items, item_names=[]):
        self.addItem_toInven.emit(n_items, item_names)

    def patpat(self):
        # 摸摸动画
        if self.click_count >= 7:
            self.bubble_manager.trigger_bubble("pat_frequent")
        elif self.workers['Interaction'].interact != 'patpat':
            if settings.focus_timer_on:
                self.bubble_manager.trigger_bubble("pat_focus")
            else:
                self.workers['Animation'].pause()
                self.workers['Interaction'].start_interact('patpat')

        # 概率触发浮动的心心
        prob_num_0 = random.uniform(0, 1)
        if prob_num_0 < sys_pp_heart:
            try:
                accs = self.sys_conf.accessory_act['heart']
            except:
                return
            x = QCursor.pos().x() #self.pos().x()+self.width()//2 + random.uniform(-0.25, 0.25) * self.label.width()
            y = QCursor.pos().y() #self.pos().y()+self.height()-0.8*self.label.height() + random.uniform(0, 1) * 10
            self.setup_acc.emit(accs, x, y)

        elif prob_num_0 < settings.PP_COIN:
            # Drop random amount of coins（V0.08：走专用信号，0 元交易不再误触发）
            self.randomCoin.emit()

        elif prob_num_0 > sys_pp_item:
            self.addItem_toInven.emit(1, [])
            #print('物品掉落！')

        if prob_num_0 > sys_pp_audio:
            #随机语音
            if random.uniform(0, 1) > 0.5:
                # This will be deprecated soon
                self.register_notification('random', '')
            else:
                self.bubble_manager.trigger_patpat_random()

    def item_drop_anim(self, item_name):
        if item_name == 'coin':
            accs = {"name":"item_drop", "item_image":[settings.items_data.coin['image']]}
        else:
            item = settings.items_data.item_dict[item_name]
            accs = {"name":"item_drop", "item_image":[item['image']]}
        x = self.pos().x()+self.width()//2 + random.uniform(-0.25, 0.25) * self.label.width()
        y = self.pos().y()+self.height()-self.label.height()
        self.setup_acc.emit(accs, x, y)



    def quit(self) -> None:
        """
        关闭窗口, 系统退出
        :return:
        """
        settings.pet_data.save_data()
        settings.pet_data.frozen()
        self.stop_thread('Animation')
        self.stop_thread('Interaction')
        self.stop_thread("Scheduler")
        self.stopAllThread.emit()
        self.close()
        sys.exit()

    def stop_thread(self, module_name):
        self.workers[module_name].kill()
        self.threads[module_name].terminate()
        self.threads[module_name].wait()
        #self.threads[module_name].wait()

    def follow_mouse_act(self):
        sender = self.sender()
        if settings.onfloor == 0:
            return
        if sender.text()==self.tr("Follow Cursor"):
            sender.setText(self.tr("Stop Follow"))
            self.MouseTracker = MouseMoveManager()
            self.MouseTracker.moved.connect(self.update_mouse_position)
            self.get_positions('mouse')
            self.workers['Animation'].pause()
            self.workers['Interaction'].start_interact('followTarget', 'mouse')
        else:
            sender.setText(self.tr("Follow Cursor"))
            self.MouseTracker._listener.stop()
            self.workers['Interaction'].stop_interact()

    def get_positions(self, object_name):

        main_pos = [int(self.pos().x() + self.width()//2), int(self.pos().y() + self.height() - self.label.height())]

        if object_name == 'mouse':
            self.send_positions.emit(main_pos, self.mouse_pos)

    def update_mouse_position(self, x, y):
        self.mouse_pos = [x, y]

    def stop_trackMouse(self):
        """V0.03：跟随鼠标菜单入口已移除，保留空实现兼容 Interaction 的旧收尾信号。"""
        return

    '''
    def fall_onoff(self):
        #global set_fall
        sender = self.sender()
        if settings.set_fall==1:
            sender.setText(self.tr("Don't Drop"))
            sender.setIcon(QIcon(os.path.join(basedir,'res/icons/off.svg')))
            settings.set_fall=0
        else:
            sender.setText(self.tr("Allow Drop"))
            sender.setIcon(QIcon(os.path.join(basedir,'res/icons/on.svg')))
            settings.set_fall=1
    '''

    def _show_controlPanel(self):
        self.show_controlPanel.emit()

    def _show_dashboard(self):
        self.show_dashboard.emit()

    def _show_shop(self):
        self.show_shop.emit()

    def _show_backpack(self):
        self.show_backpack.emit()

    # ---------------- 大橘: quick feed ----------------
    def _popup_feed_menu(self):
        """右键「喂食」→ 就地弹出食物列表，点哪个喂哪个"""
        try:
            menu = RoundMenu(self.tr('选择食物'), parent=self)
            items = settings.pet_data.items or {}
            added = 0
            for item_name, data in items.items():
                info = settings.items_data.item_dict.get(item_name, {})
                if info.get('item_type') != 'consumable':
                    continue
                if isinstance(data, (list, tuple)):
                    # pet_data.items[item] = (格子序号, 数量)
                    num = data[1] if len(data) > 1 else 0
                else:
                    num = int(data or 0)
                if num <= 0:
                    continue
                # 未解锁食品一概不出现（连名字都不剧透）
                if not bigju_is_unlocked(info, settings.pet_data, settings.petname):
                    continue
                icon = self._item_icon(info)
                label = '%s  ×%d' % (item_name, num)
                act = Action(icon, label)
                act.triggered.connect(lambda checked=False, n=item_name: self.feed_item(n))
                menu.addAction(act)
                added += 1
            if not added:
                empty = Action(FIF.CAFE, self.tr('背包里没有食物'))
                empty.setEnabled(False)
                menu.addAction(empty)
            menu.popup(QCursor.pos())
            self.bigju_log('feed menu %d items' % added)
        except Exception as e:
            self.bigju_log('feed menu error: %r' % e)

    def _item_icon(self, info):
        image = info.get('image') if isinstance(info, dict) else None
        # items_config 里的 image 可能已经被加载成 QPixmap，也可能是文件名
        if isinstance(image, QPixmap):
            return QIcon(image)
        if isinstance(image, QIcon):
            return image
        if isinstance(image, str) and image:
            for sub in ('Default', info.get('mod', ''), ''):
                p = image if os.path.isabs(image) else os.path.join(basedir, 'res', 'items', sub, image)
                if p and os.path.exists(p):
                    return QIcon(p)
        return FIF.CAFE.icon()

    def feed_item(self, item_name):
        info = settings.items_data.item_dict.get(item_name, {})
        if info.get('item_type') != 'consumable':
            return
        if not bigju_is_unlocked(info, settings.pet_data, settings.petname):
            self.bigju_log('feed blocked (locked) %s' % item_name)
            return
        cur = settings.pet_data.items.get(item_name) or 0
        if isinstance(cur, (list, tuple)):
            cur = cur[1] if len(cur) > 1 else 0
        if int(cur) <= 0:
            return
        settings.pet_data.change_item(item_name, item_change=-1)
        self.refresh_bag.emit()
        self.use_item(item_name)
        self.bigju_log('feed %s' % item_name)

    '''
    def show_compday(self):
        sender = self.sender()
        if sender.text()=="显示陪伴天数":
            acc = {'name':'compdays', 
                   'height':self.label.height(),
                   'message': "这是%s陪伴你的第 %i 天"%(settings.petname,settings.pet_data.days)}
            sender.setText("关闭陪伴天数")
            x = self.pos().x() + self.width()//2
            y = self.pos().y() + self.height() - self.label.height() - 20 #*settings.size_factor
            self.setup_acc.emit(acc, x, y)
            self.showing_comp = 1
        else:
            sender.setText("显示陪伴天数")
            self.setup_acc.emit({'name':'compdays'}, 0, 0)
            self.showing_comp = 0
    '''

    def show_tomato(self):
        if self.tomato_window.isVisible():
            self.tomato_window.hide()

        else:
            self.tomato_window.move(max(self.current_screen.topLeft().y(),self.pos().x()-self.tomato_window.width()//2),
                                    max(self.current_screen.topLeft().y(),self.pos().y()-self.tomato_window.height()))
            self.tomato_window.show()

        '''
        elif self.tomato_clock.text()=="取消番茄时钟":
            self.tomato_clock.setText("番茄时钟")
            self.workers['Scheduler'].cancel_tomato()
            self.tomatoicon.hide()
            self.tomato_time.hide()
        '''

    def run_tomato(self, nt):
        self.workers['Scheduler'].add_tomato(n_tomato=int(nt))
        self.tomatoicon.show()
        self.tomato_time.show()
        settings.focus_timer_on = True

    def cancel_tomato(self):
        self.workers['Scheduler'].cancel_tomato()

    def change_tomato_menu(self):
        self.tomatoicon.hide()
        self.tomato_time.hide()
        settings.focus_timer_on = False

    
    def show_focus(self):
        if self.focus_window.isVisible():
            self.focus_window.hide()
        
        else:
            self.focus_window.move(max(self.current_screen.topLeft().y(),self.pos().x()-self.focus_window.width()//2),
                                   max(self.current_screen.topLeft().y(),self.pos().y()-self.focus_window.height()))
            self.focus_window.show()


    def run_focus(self, task, hs, ms):
        if task == 'range':
            if hs<=0 and ms<=0:
                return
            self.workers['Scheduler'].add_focus(time_range=[hs,ms])
        elif task == 'point':
            self.workers['Scheduler'].add_focus(time_point=[hs,ms])
        self.focusicon.show()
        self.focus_time.show()
        settings.focus_timer_on = True

    def pause_focus(self, state):
        if state: # 暂停
            self.workers['Scheduler'].pause_focus()
        else: # 继续
            self.workers['Scheduler'].resume_focus(int(self.focus_time.value()), int(self.focus_time.maximum()))


    def cancel_focus(self):
        self.workers['Scheduler'].cancel_focus(int(self.focus_time.maximum()-self.focus_time.value()))

    def change_focus_menu(self):
        self.focusicon.hide()
        self.focus_time.hide()
        settings.focus_timer_on = False


    def show_remind(self):
        if self.remind_window.isVisible():
            self.remind_window.hide()
        else:
            self.remind_window.move(max(self.current_screen.topLeft().y(),self.pos().x()-self.remind_window.width()//2),
                                    max(self.current_screen.topLeft().y(),self.pos().y()-self.remind_window.height()))
            self.remind_window.show()

    ''' Reminder function deleted from v0.3.7
    def run_remind(self, task_type, hs=0, ms=0, texts=''):
        if task_type == 'range':
            self.workers['Scheduler'].add_remind(texts=texts, time_range=[hs,ms])
        elif task_type == 'point':
            self.workers['Scheduler'].add_remind(texts=texts, time_point=[hs,ms])
        elif task_type == 'repeat_interval':
            self.workers['Scheduler'].add_remind(texts=texts, time_range=[hs,ms], repeat=True)
        elif task_type == 'repeat_point':
            self.workers['Scheduler'].add_remind(texts=texts, time_point=[hs,ms], repeat=True)
    '''

    def show_inventory(self):
        if self.inventory_window.isVisible():
            self.inventory_window.hide()
        else:
            self.inventory_window.move(max(self.current_screen.topLeft().y(), self.pos().x()-self.inventory_window.width()//2),
                                    max(self.current_screen.topLeft().y(), self.pos().y()-self.inventory_window.height()))
            self.inventory_window.show()
            #print(self.inventory_window.size())

    '''
    def show_settings(self):
        if self.setting_window.isVisible():
            self.setting_window.hide()
        else:
            #self.setting_window.move(max(self.current_screen.topLeft().y(), self.pos().x()-self.setting_window.width()//2),
            #                        max(self.current_screen.topLeft().y(), self.pos().y()-self.setting_window.height()))
            #self.setting_window.resize(800,800)
            self.setting_window.show()
    '''

    '''
    def show_settingstest(self):
        self.settingUI = SettingMainWindow()
        
        if sys.platform == 'win32':
            self.settingUI.setWindowFlags(
                Qt.FramelessWindowHint | Qt.SubWindow | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        else:
            self.settingUI.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint)
        self.settingUI.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        cardShadowSE = QtWidgets.QGraphicsDropShadowEffect(self.settingUI)
        cardShadowSE.setColor(QColor(189, 167, 165))
        cardShadowSE.setOffset(0, 0)
        cardShadowSE.setBlurRadius(20)
        self.settingUI.setGraphicsEffect(cardShadowSE)
        
        self.settingUI.show()
    '''

    def runAnimation(self):
        # Create thread for Animation Module
        self.threads['Animation'] = QThread()
        self.workers['Animation'] = Animation_worker(self.pet_conf)
        self.workers['Animation'].moveToThread(self.threads['Animation'])

        # Connect signals and slots
        self.threads['Animation'].started.connect(self.workers['Animation'].run)
        self.workers['Animation'].sig_setimg_anim.connect(self.set_img)
        self.workers['Animation'].sig_move_anim.connect(self._move_customized)
        self.workers['Animation'].sig_bigju_state.connect(self._on_bigju_state)
        self.workers['Animation'].sig_repaint_anim.connect(self.repaint)
        self.workers['Animation'].acc_regist.connect(self.register_accessory)
        self.workers['Animation'].sig_bigju_frame.connect(self._on_bigju_frame)

        # Start the thread
        self.threads['Animation'].start()
        self.threads['Animation'].setTerminationEnabled()


    def hpchange(self, hp_tier, direction):
        self.workers['Animation'].hpchange(hp_tier, direction)
        self.hptier_changed_main_note.emit(hp_tier, direction)
        #self._update_statusTitle(hp_tier)

    def fvchange(self, fv_lvl):
        if fv_lvl == -1:
            self.fvlvl_changed_main_note.emit(fv_lvl)
        else:
            self.workers['Animation'].fvchange(fv_lvl)
            self.fvlvl_changed_main_note.emit(fv_lvl)
            self.fvlvl_changed_main_inve.emit(fv_lvl)
            self._update_fvlock()
            self.lvl_badge.set_level(fv_lvl)
        self.refresh_acts.emit()
        self.bubble_manager.trigger_bubble(bb_type="fv_lvlup")

    def runInteraction(self):
        # Create thread for Interaction Module
        self.threads['Interaction'] = QThread()
        self.workers['Interaction'] = Interaction_worker(self.pet_conf)
        self.workers['Interaction'].moveToThread(self.threads['Interaction'])

        # Connect signals and slots
        self.workers['Interaction'].sig_setimg_inter.connect(self.set_img)
        self.workers['Interaction'].sig_move_inter.connect(self._move_customized)
        self.workers['Interaction'].sig_act_finished.connect(self.resume_animation)
        self.workers['Interaction'].sig_interact_note.connect(self.register_notification)
        self.workers['Interaction'].acc_regist.connect(self.register_accessory)
        self.workers['Interaction'].query_position.connect(self.get_positions)
        self.workers['Interaction'].stop_trackMouse.connect(self.stop_trackMouse)
        self.workers['Interaction'].sig_interact_frame.connect(self._outfit_interact)
        self.send_positions.connect(self.workers['Interaction'].receive_pos)

        # Start the thread
        self.threads['Interaction'].start()
        self.threads['Interaction'].setTerminationEnabled()

    def runScheduler(self):
        # Create thread for Scheduler Module
        self.threads['Scheduler'] = QThread()
        self.workers['Scheduler'] = Scheduler_worker()
        self.workers['Scheduler'].moveToThread(self.threads['Interaction'])

        # Connect signals and slots
        self.threads['Scheduler'].started.connect(self.workers['Scheduler'].run)
        self.workers['Scheduler'].sig_settext_sche.connect(self.register_notification) #_set_dialogue_dp)
        self.workers['Scheduler'].sig_setact_sche.connect(self._show_act)
        self.workers['Scheduler'].sig_setstat_sche.connect(self._change_status)
        self.workers['Scheduler'].sig_focus_end.connect(self.change_focus_menu)
        self.workers['Scheduler'].sig_tomato_end.connect(self.change_tomato_menu)
        self.workers['Scheduler'].sig_settime_sche.connect(self._change_time)
        self.workers['Scheduler'].sig_addItem_sche.connect(self.add_item)
        self.workers['Scheduler'].sig_setup_bubble.connect(self._process_greeting_mssg)

        # Start the thread
        self.threads['Scheduler'].start()
        self.threads['Scheduler'].setTerminationEnabled()



    def _move_customized(self, plus_x, plus_y):

        #print(act_list)
        #direction, frame_move = str(act_list[0]), float(act_list[1])
        pos = self.pos()
        new_x = pos.x() + plus_x
        new_y = pos.y() + plus_y

        # V0.07 趴窗沿专用位移：走路帧只沿窗口上沿区间推进，不经过
        # limit_in_screen（后者按 current_screen 钳制，跨屏窗口会把落在
        # 副屏的猫硬拉回主屏，造成 0/-172 来回打摆）。触边换向走专用锁。
        if getattr(self, '_perch_active', False):
            wr = getattr(self, '_perch_walk_range', None)
            if wr is not None:
                left_x, right_x = wr
                if new_x < left_x or new_x > right_x:
                    new_x = max(left_x, min(new_x, right_x))
                    worker = (getattr(self, 'workers', None) or {}).get('Animation')
                    now = time.time()
                    cfg = (((self._perch_cfg or {}).get('walk')) or {})
                    cd = 0.6
                    try:
                        cd = float(cfg.get('turn_cooldown_sec', 0.6))
                    except Exception:
                        pass
                    if (worker is not None and hasattr(worker, 'bigju_perch_walk_turn')
                            and now - getattr(self, '_perch_turn_cd', 0.0) >= cd):
                        turned = worker.bigju_perch_walk_turn(plus_x)
                        if turned:
                            self._perch_turn_cd = now
                            self.bigju_log('perch edge turn -> %s at x=%.0f [%.0f,%.0f]' % (
                                turned, new_x, left_x, right_x))
            self.move(int(round(new_x)), int(round(new_y)))
            return

        # 正在下落的情况，可以切换屏幕
        if settings.onfloor == 0:
            floor_y = self.floor_pos + settings.current_anchor[1]
            rebound = getattr(self, '_rebound_left', 0)
            # 落地前先弹一下：把下落速度按恢复系数反向，模拟弹性落地
            if new_y > floor_y and settings.dragspeedy > 4 and rebound > 0:
                self._rebound_left = rebound - 1
                settings.dragspeedy = -min(settings.dragspeedy * 0.50, 20.0)
                settings.dragspeedx = max(-6.0, min(6.0, settings.dragspeedx * 0.90))
                new_y = floor_y
            # 落地情况
            elif new_y > floor_y:
                settings.onfloor = 1
                self._rebound_left = 0
                new_x, new_y = self.limit_in_screen(new_x, new_y)
            # 在空中
            else:
                anim_area = QRect(self.pos() + QPoint(self.width()//2-self.label.width()//2, 
                                                      self.height()-self.label.height()), 
                                  QSize(self.label.width(), self.label.height()))
                intersected = self.current_screen.intersected(anim_area)
                area = intersected.width() * intersected.height() / self.label.width() / self.label.height()
                if area > 0.5:
                    pass
                    #new_x, new_y = self.limit_in_screen(new_x, new_y)
                else:
                    switched = False
                    for screen in settings.screens:
                        if screen.geometry() == self.current_screen:
                            continue
                        intersected = screen.geometry().intersected(anim_area)
                        area_tmp = intersected.width() * intersected.height() / self.label.width() / self.label.height()
                        if area_tmp > 0.5:
                            self.switch_screen(screen)
                            switched = True
                    if not switched:
                        new_x, new_y = self.limit_in_screen(new_x, new_y)

        # 正在做动作的情况，局限在当前屏幕内
        else:
            old_x = new_x
            new_x, new_y = self.limit_in_screen(new_x, new_y, on_action=True)
            # 大橘：走到/跑到当前屏幕边就自动回头（不顶墙，也不卡在屏幕缝上原地踏步）
            if new_x != old_x and plus_x != 0 and not getattr(self, '_chase_active', False):
                self.bigju_turn_at_edge(plus_x)

        self.move(new_x, new_y)


    def bigju_turn_at_edge(self, plus_x):
        """贴到当前屏幕边界：把正在演的移动动作就地换成反方向那一段。

        - 不重进状态、不重置状态时长（旧写法走 bigju_force_act，会把 walk 的
          12-18 分钟重新计时，于是猫永远留在走路状态里顶墙）。
        - 追鼠标时不接管：那条链要一直对着光标，撞边由 bigju_chase_tick 的
          seam 保持态处理（原地等光标，绝不跨屏）。
        - 0.8s 冷却：防止位置仍被钳制时连续几 tick 反复换向打摆。
        - V0.06：趴窗沿/提起落下期间猫被 follow timer 钉在窗口上沿，walk
          帧的位移会被 limit_in_screen 误判成「撞屏幕边」，于是每 0.8s
          一次 left_walk↔right_walk 横跳，视觉上就是频繁闪烁。此时禁止换向。
        """
        if getattr(self, '_perch_active', False) or getattr(self, '_perch_drop_busy', False):
            return
        try:
            now = time.time()
            if now - getattr(self, '_bigju_turn_cd', 0.0) < 0.8:
                return
            self._bigju_turn_cd = now
            nxt = self.workers['Animation'].bigju_turn_act()
            if nxt:
                self.bigju_log('edge turn -> %s (push dx=%d)' % (nxt, plus_x))
        except Exception as e:
            self.bigju_log('edge turn failed: %r' % e)


    def switch_screen(self, screen):
        old_h = self.screen_height
        self.current_screen = screen.geometry()
        settings.current_screen = screen
        self.screen_geo = screen.availableGeometry() #screenGeometry()
        self.screen_width = self.screen_geo.width()
        self.screen_height = self.screen_geo.height()
        self.floor_pos = self.current_screen.topLeft().y() + self.screen_height -self.height()
        self._scale_for_screen(old_h, self.screen_height)

    def _scale_for_screen(self, old_h, new_h):
        """跨屏时按屏幕可用高度等比缩放，保证不同分辨率下视觉大小一致"""
        try:
            if not old_h or not new_h:
                return
            ratio = new_h / old_h
            if abs(ratio - 1.0) < 0.03:
                return
            ratio = max(0.5, min(2.0, ratio))
            new_scale = max(0.2, min(1.6, settings.tunable_scale * ratio))
            if abs(new_scale - settings.tunable_scale) < 0.01:
                return
            settings.tunable_scale = new_scale
            settings.scale_dict[settings.petname] = new_scale
            self.init_conf(self.curr_pet_name)
            self.reset_size()
            settings.save_settings()
            self.bigju_log('screen scale %s -> %.2f' % (ratio, new_scale))
        except Exception as e:
            self.bigju_log('scale_for_screen failed: %r' % e)


    def limit_in_screen(self, new_x, new_y, on_action=False):
        # 大橘：整个窗口必须完整落在当前屏幕内，绝不允许一半在这屏一半在另一屏
        # 超出当前屏幕左边界
        if new_x < self.current_screen.topLeft().x():
            new_x = self.current_screen.topLeft().x()
            if not on_action:
                settings.dragspeedx = -settings.dragspeedx * settings.SPEED_DECAY
                settings.fall_right = not settings.fall_right

        # 超出当前屏幕右边界
        elif new_x + self.width() > self.current_screen.topLeft().x() + self.screen_width:
            new_x = self.current_screen.topLeft().x() + self.screen_width - self.width()
            if not on_action:
                settings.dragspeedx = -settings.dragspeedx * settings.SPEED_DECAY
                settings.fall_right = not settings.fall_right

        # 超出当前屏幕上边界
        if new_y+self.height()-self.label.height()//2 < self.current_screen.topLeft().y():
            #surpass_y = 'Top'
            new_y = self.current_screen.topLeft().y() + self.label.height()//2 - self.height()
            if not on_action:
                settings.dragspeedy = abs(settings.dragspeedy) * settings.SPEED_DECAY

        # 超出当前屏幕下边界
        elif new_y > self.floor_pos+settings.current_anchor[1]:
            #surpass_y = 'Bottom'
            new_y = self.floor_pos+settings.current_anchor[1]

        return new_x, new_y


    def _show_act(self, act_name):
        self.workers['Animation'].pause()
        self.workers['Interaction'].start_interact('actlist', act_name)
    '''
    def _show_acc(self, acc_name):
        self.workers['Animation'].pause()
        self.workers['Interaction'].start_interact('anim_acc', acc_name)
    '''
    def _set_defaultAct(self, act_name):

        if act_name == settings.defaultAct[self.curr_pet_name]:
            settings.defaultAct[self.curr_pet_name] = None
            settings.save_settings()
            for action in self.defaultAct_menu.menuActions():
                if action.text() == act_name:
                    action.setIcon(QIcon(os.path.join(basedir, 'res/icons/dot.png')))
        else:
            for action in self.defaultAct_menu.menuActions():
                if action.text() == settings.defaultAct[self.curr_pet_name]:
                    action.setIcon(QIcon(os.path.join(basedir, 'res/icons/dot.png')))
                elif action.text() == act_name:
                    action.setIcon(QIcon(os.path.join(basedir, 'res/icons/dotfill.png'))) #os.path.join(basedir, 'res/icons/check_icon.png')))

            settings.defaultAct[self.curr_pet_name] = act_name
            settings.save_settings()


    def resume_animation(self):
        self.workers['Animation'].resume()
    
    def _mightEventTrigger(self):
        # Update date
        settings.pet_data.update_date()
        # Update companion days
        daysText = self.tr(" (Fed for ") + str(settings.pet_data.days) +\
                   self.tr(" days)")
        self.daysLabel.setText(daysText)




def _load_all_pic(pet_name: str) -> dict:
    """
    加载宠物所有动作图片
    :param pet_name: 宠物名称
    :return: {动作编码: 动作图片}
    """
    img_dir = os.path.join(basedir, 'res/role/{}/action/'.format(pet_name))
    images = os.listdir(img_dir)
    return {image.split('.')[0]: _get_q_img(img_dir + image) for image in images}

def _get_q_img(img_path: str) -> QPixmap:
    """
    将图片路径加载为 QPixmap
    :param img_path: 图片路径
    :return: QPixmap
    """
    #image = QImage()
    image = QPixmap()
    image.load(img_path)
    return image

def _build_act(name: str, parent: QObject, act_func, icon=None) -> Action:
    """
    构建改变菜单动作
    :param pet_name: 菜单动作名称
    :param parent 父级菜单
    :param act_func: 菜单动作函数
    :return:
    """
    if icon:
        act = Action(icon, name, parent)
    else:
        act = Action(name, parent)
    act.triggered.connect(lambda: act_func(name))
    return act

def _build_act_param(name: str, param: str, parent: QObject, act_func) -> Action:
    """
    构建改变菜单动作
    :param pet_name: 菜单动作名称
    :param parent 父级菜单
    :param act_func: 菜单动作函数
    :return:
    """
    act = Action(name, parent)
    act.triggered.connect(lambda: act_func(param))
    return act


