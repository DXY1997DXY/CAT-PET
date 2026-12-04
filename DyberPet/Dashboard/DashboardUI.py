# coding:utf-8
import sys
import os
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QIcon, QDesktopServices
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (NavigationItemPosition, MessageBox, setTheme, Theme, FluentWindow,
                            NavigationAvatarWidget,  SplitFluentWindow, FluentTranslator)
from qfluentwidgets import FluentIcon as FIF

from .statusUI import statusInterface
from .inventoryUI import backpackInterface
from .shopUI import shopInterface

from sys import platform
import DyberPet.settings as settings
basedir = settings.BASEDIR
module_path = os.path.join(basedir, 'DyberPet/Dashboard/')

'''
if platform == 'win32':
    basedir = ''
    module_path = 'DyberPet/Dashboard/'
else:
    #from pathlib import Path
    basedir = os.path.dirname(__file__) #Path(os.path.dirname(__file__))
    #basedir = basedir.parent
    basedir = basedir.replace('\\','/')
    basedir = '/'.join(basedir.split('/')[:-2])

    module_path = os.path.join(basedir, 'DyberPet/Dashboard/')
'''

class DashboardMainWindow(FluentWindow):

    def __init__(self, minWidth=620, minHeight=600):
        super().__init__()

        # create sub interface
        self.statusInterface = statusInterface(sizeHintdb=(minWidth, minHeight), parent=self)
        self.backpackInterface = backpackInterface(sizeHintdb=(minWidth, minHeight), parent=self)
        self.shopInterface = shopInterface(sizeHintdb=(minWidth, minHeight), parent=self)

        self.initNavigation()
        self.setMinimumSize(minWidth, minHeight)
        self.initWindow()
        self.__connectSignalToSlot()

    def initNavigation(self):
        # add sub interface
        self.addSubInterface(self.statusInterface,
                             QIcon(os.path.join(basedir, "res/icons/Dashboard/progress.svg")),
                             self.tr('Status'))
        self.addSubInterface(self.backpackInterface,
                             QIcon(os.path.join(basedir, "res/icons/Dashboard/backpack.svg")),
                             # 物品栏（含物品、掉落、自动喂食）都还没定稿，名字上挂备注；
                             # 与桌宠右键菜单里的「背包（待更新）」同一写法。
                             self.tr('Backpack') + self.tr('（待更新）'))
        self.addSubInterface(self.shopInterface,
                             FIF.SHOPPING_CART,
                             self.tr('Shop'))

        # 150 装不下「角色背包（待更新）」——实测展开后文字被截成「角色背包（待…」。
        # 导航只在用户点 ☰ 展开时显示文字，窗口本身 930 宽，210 仍然留足内容区。
        self.navigationInterface.setExpandWidth(210)

    def initWindow(self):
        #self.setMinimumSize(minWidth, minHeight)
        #self.resize(1000, 800)
        self.setWindowIcon(QIcon(os.path.join(basedir, "res/icons/dashboard.svg")))
        self.setWindowTitle(self.tr('Dashboard'))

        desktop = QApplication.primaryScreen().availableGeometry() #QApplication.desktop().availableGeometry()
        w, h = desktop.width(), desktop.height()
        self.move(w//2 - self.width()//2, h//2 - self.height()//2)
    
    def __connectSignalToSlot(self):
        self.backpackInterface.addBuff.connect(self.statusInterface._addBuff)
        self.statusInterface.addCoins.connect(self.backpackInterface.addCoins)
        self.backpackInterface.rmBuff.connect(self.statusInterface._rmBuff)
        # 商店的买/卖扣币走背包页同一条入口（含通知与掉落动画开关）
        self.shopInterface.updateCoin.connect(self._shop_coin_changed)
        # V0.08：任何金币变动（含摸猫掉落）都统一同步商店余额与可购买状态
        self.backpackInterface.coinsChanged.connect(self._on_coins_changed)

    def _shop_coin_changed(self, value, note=True, anim=True):
        self.backpackInterface.addCoins(value, note, anim)
        # shopUI 先发 buyItem 再发 updateCoin，金币落定后才刷商店页的数字
        self.shopInterface.coinWidget._updateCoin(settings.pet_data.coins)

    def _on_coins_changed(self, value):
        """金币落盘后的统一同步：商店余额数字永远跟随 settings.pet_data.coins。"""
        try:
            self.shopInterface.coinWidget._updateCoin(int(value))
            # 余额变化可能影响「买得起/买不起」，同步刷新卡片
            self.shopInterface.ShopView._updateAllItemUI()
            for card in getattr(self.shopInterface, 'mysteryCards', []):
                card.refresh()
        except Exception:
            pass

    def show_window(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()

    def closeEvent(self, event):
        event.ignore()  # Ignore the close event
        self.hide()





if __name__ == '__main__':
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)

    # setTheme(Theme.DARK)

    app = QApplication(sys.argv)

    # install translator
    translator = FluentTranslator()
    app.installTranslator(translator)

    w = ControlMainWindow()
    w.show()
    app.exec_()



















