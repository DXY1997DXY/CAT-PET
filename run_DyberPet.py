import sys
from sys import platform
import ctypes
from tendo import singleton
import os
import json
import time
from DyberPet.utils import read_json
from DyberPet.DyberPet import PetWidget
from DyberPet.Notification import DPNote
from DyberPet.Accessory import DPAccessory, outfit_entries

from PySide6.QtWidgets import QApplication
from PySide6 import QtCore
from PySide6.QtCore import Qt, QLocale, QTimer, QDateTime, QDate, Signal, QTime

from qfluentwidgets import  FluentTranslator, setThemeColor
from DyberPet.DyberSettings.DyberControlPanel import ControlMainWindow
from DyberPet.Dashboard.DashboardUI import DashboardMainWindow

try:
    size_factor = 1 #ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100
except:
    size_factor = 1

import DyberPet.settings as settings
from DyberPet.conf import bigju_is_unlocked


# For translation:
# pylupdate5 langs.pro
# lrelease langs.zh_CN.ts

# For .exe:
# Now we use pyinstaller 6.5.0
# pyinstaller --noconsole --icon="000.ico" --hidden-import="pynput.mouse._win32" --hidden-import="pynput.keyboard._win32" run_DyberPet.py

# For Mac:
# pyinstaller --windowed --icon 000.icns --add-data="res:res" --add-data="DyberPet:DyberPet" --hidden-import="pynput.mouse._darwin" --hidden-import="pynput.keyboard._darwin" run_DyberPet.py


class DyberPetApp(QApplication):
    date_changed = Signal(QDate)

    def __init__(self, *args, **kwargs):
        super(DyberPetApp, self).__init__(*args, **kwargs)

        self.setQuitOnLastWindowClosed(False)
        screens = self.screens()
        primary_screen = self.primaryScreen()

        if primary_screen in screens:
            screens.insert(0, screens.pop(screens.index(primary_screen)))
        else:
            screens.insert(0, primary_screen)

        # internationalization
        fluentTranslator = FluentTranslator(QLocale(settings.language_code))
        self.installTranslator(fluentTranslator)
        self.installTranslator(settings.translator)
        if settings.themeColor:
            setThemeColor(settings.themeColor)
        

        # Pet Object
        self.p = PetWidget(screens=screens)

        # Notification System
        self.note = DPNote()

        # Accessory System
        self.acc = DPAccessory()

        # System Panel
        self.conp = ControlMainWindow()

        # Dashboard
        self.board = DashboardMainWindow()

        # Midnight Timer
        self.current_date = QDate.currentDate()
        self.set_midnight_timer()

        # Signal Links
        self.__connectSignalToSlot()

        # V0.08 新手礼包：每 60 秒检查限时赠品是否到期（首次启动开始计时）
        self.gift_timer = QTimer(self)
        self.gift_timer.timeout.connect(self._check_newbie_gift_expiry)
        self.gift_timer.start(60000)

        # bigju outfit: 启动时穿戴已激活的佩戴物
        self._init_outfits()

        # GitHub 版本检查：只读线上 Release，发现版本不一致时提示，用户手动确认后才行动。
        from DyberPet import update_manager
        self._update_manager = update_manager
        QTimer.singleShot(3000, self._auto_check_update)

        # 更新完成后自动弹出新手大礼包领取窗（仅弹一次）。
        QTimer.singleShot(1200, self._auto_show_newbie_gift)

    def _auto_check_update(self):
        """启动后的自动“检查”动作；不会下载、不会覆盖、不会上传。"""
        try:
            self._update_manager.check_update(parent=self.p, manual=False, notify=True)
        except Exception:
            pass

    def _auto_show_newbie_gift(self):
        """V0.09：下载/更新到本版本后首次运行弹出一次独立礼包窗；领过永久不再弹。

        判定依据是存档的 claimed_version 版本标记，而不是一次性的更新标记文件：
        全新安装、或从旧版本（含旧逻辑已领过）更新上来的用户都会弹一次；
        领取后写入版本标记，之后任何版本都不再赠送。
        """
        try:
            from DyberPet.conf import newbie_gift_should_offer, clear_newbie_gift_pending
            if not newbie_gift_should_offer(settings.pet_data):
                clear_newbie_gift_pending()
                return
            from DyberPet.newbie_gift_ui import show_newbie_gift_dialog
            # 以桌宠为定位锚点，弹窗会落在屏幕角落，不覆盖角色。
            dialog = show_newbie_gift_dialog(self.p)
            dialog.claimed.connect(self._on_newbie_gift_claimed)
        except Exception:
            pass

    def _on_newbie_gift_claimed(self, ok, message):
        """领取后刷新背包与商店，让新发放的物品马上可见。"""
        if not ok:
            return
        try:
            self.board.backpackInterface.refresh_bag()
            self.board.shopInterface.refresh_shop()
        except Exception:
            pass

    def _check_newbie_gift_expiry(self):
        """新手礼包的限时道具到期后自动回收，并刷新背包/商店。"""
        try:
            changed = settings.pet_data.check_newbie_gift_expiry()
        except Exception:
            changed = False
        if not changed:
            return
        try:
            self.board.backpackInterface.refresh_bag()
            self.board.shopInterface.refresh_shop()
        except Exception:
            pass

    # ============ bigju outfit：试穿系统（测试阶段）============
    # 启动时按 settings.active_accessories 穿上；菜单里的勾选与「取消全部穿戴」走同一条通道。
    # 总开关：settings.OUTFIT_ENABLED；逐帧贴合点：res/role/<角色>/outfit_contacts.json。

    def _outfit_log(self, msg, err=False):
        """测试阶段的诊断口：出错一定写 data/outfit.log；过程日志只在
        环境变量 BIGJU_OUTFIT_DEBUG=1 时写，避免每次启动都往文件里堆。"""
        if not err and os.environ.get('BIGJU_OUTFIT_DEBUG', '') != '1':
            return
        try:
            with open(os.path.join(settings.basedir, 'data', 'outfit.log'), 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S ') + msg + '\n')
                f.flush()
        except Exception:
            pass

    def _outfit_contacts(self):
        """按角色读一次并缓存逐帧接触点表；缺失或损坏返回 None（不穿戴，不影响其它功能）。"""
        pet_name = self.p.curr_pet_name
        cached = getattr(self, '_outfit_contacts_cache', None)
        if cached and cached[0] == pet_name:
            return cached[1]
        path = os.path.join(settings.basedir, 'res', 'role', pet_name, 'outfit_contacts.json')
        if not os.path.exists(path):
            self._outfit_log('contacts missing: %s' % path, err=True)
            return None
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            self._outfit_log('contacts read failed: %r' % e, err=True)
            return None
        self._outfit_contacts_cache = (pet_name, data)
        return data

    def _outfit_anchor(self):
        """佩戴物窗口的初始锚点：主窗水平中心 + 底边（与 DyberPet.get_positions 同一语义）。"""
        return self.p.pos().x() + self.p.width() // 2, self.p.pos().y() + self.p.height()

    def _init_outfits(self):
        if not getattr(settings, 'OUTFIT_ENABLED', False):
            self._outfit_log('outfit disabled by settings')
            return
        contacts = self._outfit_contacts()
        if not contacts:
            return
        pos_x, pos_y = self._outfit_anchor()
        for name, entry in outfit_entries(self.p.pet_conf):
            if name in settings.active_accessories:
                self._outfit_log('setup %s at %s' % (name, self.p.curr_pet_name))
                self.acc.setup_outfit(entry, contacts, pos_x, pos_y)

    def _apply_outfit_toggle(self, name, on):
        if not getattr(settings, 'OUTFIT_ENABLED', False):
            return
        if not on:
            self.acc.remove_outfit(name)
            return
        contacts = self._outfit_contacts()
        if not contacts:
            return
        for n, entry in outfit_entries(self.p.pet_conf):
            if n == name:
                pos_x, pos_y = self._outfit_anchor()
                self.acc.setup_outfit(entry, contacts, pos_x, pos_y)
                return
        self._outfit_log('toggle on unknown outfit: %s' % name, err=True)

    def _clear_outfits(self):
        """取消全部穿戴：把身上佩戴物全部脱下（勾选已在菜单侧清空并持久化）。"""
        gone = self.acc.clear_outfits()
        self._outfit_log('cleared all, was wearing: %s' % (gone or 'nothing'))

    def _refresh_outfits(self):
        """换角色/改尺寸后重新按当前勾选穿戴（旧佩戴物先全部脱下）。"""
        self.acc.clear_outfits()
        self._init_outfits()

    def __connectSignalToSlot(self):
        # Main Widget - others
        self.p.setup_notification.connect(self.note.setup_notification)
        self.p.setup_bubbleText.connect(self.note.setup_bubbleText)
        self.p.change_note.connect(self.note.change_pet)
        self.p.change_note.connect(self.conp.charCardInterface._finishStateTooltip)
        self.p.close_bubble.connect(self.note.close_bubble)
        self.p.hptier_changed_main_note.connect(self.note.hpchange_note)
        self.p.fvlvl_changed_main_note.connect(self.note.fvchange_note)
        self.p.setup_acc.connect(self.acc.setup_accessory)
        self.p.move_sig.connect(self.acc.send_main_movement)
        self.p.move_sig.connect(self.note.send_main_movement)
        self.p.close_all_accs.connect(self.acc.closeAll)
        self.p.outfit_frame.connect(self.acc.update_outfit_pose)
        self.p.outfit_toggle.connect(self._apply_outfit_toggle)
        self.p.outfit_clear.connect(self._clear_outfits)

        # System Widgets - others
        self.conp.settingInterface.ontop_changed.connect(self.acc.ontop_changed)
        self.conp.settingInterface.scale_changed.connect(self.acc.reset_size_sig)

        self.conp.settingInterface.ontop_changed.connect(self.p.ontop_update)
        self.conp.settingInterface.scale_changed.connect(self.p.reset_size)
        self.conp.settingInterface.lang_changed.connect(self.p.lang_changed)
        self.p.change_note.connect(self.conp.settingInterface._update_scale)

        self.conp.charCardInterface.change_pet.connect(self.p._change_pet)
        # 换角色后身上要按新角色的接触点表重新穿（放在 _change_pet 之后，
        # 这样 pet_conf 已经换成新角色的了）
        self.conp.charCardInterface.change_pet.connect(self._refresh_outfits)
        self.p.show_controlPanel.connect(self.conp.show_window)

        self.conp.gamesaveInterface.refresh_pet.connect(self.p.refresh_pet)
        # 换存档（读档 / 重新开始）之后，面板上的状态卡要按新进度重建：
        # refresh_pet 只重启动作线程，不会回头改 Dashboard 里缓存的等级与状态。
        self.conp.gamesaveInterface.save_switched.connect(self.board.statusInterface._changePet)
        self.conp.gamesaveInterface.progress_reset.connect(self._on_progress_reset)

        # Dashboard - others
        self.p.show_dashboard.connect(self.board.show_window)
        self.p.show_backpack.connect(self._show_backpack)
        self.p.show_shop.connect(self._show_shop)
        # 商店：买/卖改存档，再同步背包与商店卡片；等级变化时解锁对应 fv_lock
        self.board.shopInterface.buyItem.connect(self._shop_deal)
        self.board.shopInterface.sellItem.connect(self._shop_deal)
        self.p.fvlvl_changed_main_inve.connect(self.board.shopInterface.fvchange)
        self.note.noteToLog.connect(self.board.statusInterface._addNote)
        self.p.hp_updated.connect(self.board.statusInterface.StatusCard._updateHP)
        self.p.fv_updated.connect(self.board.statusInterface.StatusCard._updateFV)
        self.p.change_note.connect(self.board.statusInterface._changePet)
        self.board.statusInterface.changeStatus.connect(self.p._change_status)
        self.p.stopAllThread.connect(self.board.statusInterface.stopBuffThread)

        self.acc.acc_withdrawed.connect(self.board.backpackInterface.acc_withdrawed)
        self.board.backpackInterface.use_item_inven.connect(self.p.use_item)
        self.board.backpackInterface.item_note.connect(self.p.register_notification)
        self.board.backpackInterface.item_drop.connect(self.p.item_drop_anim)
        self.p.fvlvl_changed_main_inve.connect(self.board.backpackInterface.fvchange)
        self.p.addItem_toInven.connect(self.board.backpackInterface.add_items)
        self.p.compensate_rewards.connect(self.board.backpackInterface.compensate_rewards)
        self.p.refresh_bag.connect(self.board.backpackInterface.refresh_bag)
        self.p.addCoins.connect(self.board.backpackInterface.addCoins)
        # V0.08：随机掉币专用入口；背包右键售卖走商店统一结算
        self.p.randomCoin.connect(self.board.backpackInterface.dropRandomCoins)
        self.board.backpackInterface.sellRequested.connect(self.board.shopInterface._sellItem)

        # Midnight Trigger
        self.date_changed.connect(self.p._mightEventTrigger)

    def _show_backpack(self):
        """右键「背包」：打开角色面板并切到背包页"""
        try:
            self.board.switchTo(self.board.backpackInterface)
        except Exception:
            pass
        self.board.show_window()

    def _show_shop(self):
        """右键「商店」：打开角色面板并切到商店页"""
        try:
            self.board.switchTo(self.board.shopInterface)
        except Exception:
            pass
        self.board.show_window()

    def _shop_deal(self, item_name, num):
        """商店成交后改存档并刷新两侧 UI（sellItem 的 num 已带负号）。"""
        info = settings.items_data.item_dict.get(item_name, {})
        if num > 0 and not bigju_is_unlocked(info, settings.pet_data, settings.petname):
            return  # 未解锁食品禁止买入（界面按钮已禁用，这里是兜底）
        settings.pet_data.change_item(item_name, item_change=num)
        self.board.backpackInterface.refresh_bag()
        self.board.shopInterface._updateItemNum(item_name)
        self.board.shopInterface.refresh_shop()

    def _on_progress_reset(self):
        """V0.04：存档重置/读回后清临时状态并同步所有面板。"""
        try:
            self.p.bigju_reset_runtime_states()
        except Exception:
            pass
        try:
            settings.active_accessories = []
            settings.save_settings()
            self._refresh_outfits()
        except Exception:
            pass
        try:
            self.board.backpackInterface.refresh_bag()
            self.board.shopInterface.refresh_shop()
            self.board.statusInterface._changePet()
        except Exception:
            pass

    def set_midnight_timer(self):
        now = QDateTime.currentDateTime()
        midnight = QDateTime(QDate.currentDate().addDays(1), QTime(0, 0, 0))  # Next midnight
        msecs_until_midnight = now.msecsTo(midnight)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.check_date)
        self.timer.start(msecs_until_midnight)
    
    def check_date(self):
        new_date = QDate.currentDate()
        if new_date != self.current_date:
            self.current_date = new_date
            self.date_changed.emit(new_date)
        self.set_midnight_timer()  # Reset the timer for the next midnight


        


if platform == 'win32':
    basedir = ''
else:
    basedir = os.path.dirname(__file__)

if __name__ == '__main__':

    # 上次已下载好的更新：先让辅助脚本在进程退出后覆盖文件并自动重启。
    try:
        from DyberPet import update_manager
        if update_manager.has_pending_update():
            update_manager.launch_apply_helper()
            sys.exit(0)
    except Exception:
        pass

    # Avoid multiple process
    try:
        me = singleton.SingleInstance()
    except:
        sys.exit()


    # Create App
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    #QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    #QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)

    app = DyberPetApp(sys.argv)
    app.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)

    sys.exit(app.exec())


