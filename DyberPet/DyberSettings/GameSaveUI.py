#coding:utf-8
#from qfluentwidgets import (SettingCardGroup, SwitchSettingCard, HyperlinkCard,InfoBar,
#                            ComboBoxSettingCard, ScrollArea, ExpandLayout, FluentTranslator)
import os
import json
from datetime import datetime

from qfluentwidgets import (ScrollArea, ExpandLayout, SettingCardGroup, InfoBar, FlowLayout,
                            PushSettingCard, PushButton, RoundMenu, Action, MessageBox,
                            InfoBarPosition, TransparentToolButton)

from qfluentwidgets import FluentIcon as FIF
from PySide6.QtCore import Qt, Signal, QUrl, QStandardPaths, QLocale, QSize
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QWidget, QLabel, QApplication, QFileDialog, QSizePolicy, QHBoxLayout, QSpacerItem

from .custom_utils import DyberToolBottonCard, QuickSaveCard, SaveCardGroup, LineEditDialog
from DyberPet import save_manager as sm
import DyberPet.settings as settings
basedir = settings.BASEDIR
module_path = os.path.join(basedir, 'DyberPet/DyberSettings/')

from sys import platform


class SaveInterface(ScrollArea):
    """ Gaem Save interface """
    freeze_pet = Signal(name='freeze_pet')
    refresh_pet = Signal(name='refresh_pet')
    # 换了存档（读档 / 新游戏）之后，面板上的状态卡片要重建；主程序接过去刷新。
    save_switched = Signal(name='save_switched')
    # V0.04：进度被重置/读回后，清掉追击、神秘状态、趴窗沿等临时状态。
    progress_reset = Signal(name='progress_reset')

    def __init__(self, sizeHintDyber, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("SaveInterface")
        self.sizeHintDyber = (sizeHintDyber[0]-100, sizeHintDyber[1])

        self.scrollWidget = QWidget()
        self.expandLayout = ExpandLayout(self.scrollWidget)

        # panel title
        self.headerWidget = QWidget(self)
        self.headerWidget.setFixedWidth(sizeHintDyber[0]-165)
        self.panelLabel = QLabel(self.tr("Game Save"), self.headerWidget)
        self.panelLabel.setSizePolicy(QSizePolicy.Maximum, self.panelLabel.sizePolicy().verticalPolicy())
        self.panelLabel.adjustSize()
        self.panelHelp = TransparentToolButton(QIcon(os.path.join(basedir, 'res/icons/question.svg')), self.headerWidget)
        self.panelHelp.setFixedSize(25,25)
        self.panelHelp.setIconSize(QSize(25,25))
        self.headerLayout = QHBoxLayout(self.headerWidget)
        self.headerLayout.setContentsMargins(0, 0, 0, 0)
        self.headerLayout.setSpacing(0)

        self.headerLayout.addWidget(self.panelLabel, Qt.AlignLeft | Qt.AlignVCenter)
        spacerItem1 = QSpacerItem(10, 20, QSizePolicy.Fixed, QSizePolicy.Minimum)
        self.headerLayout.addItem(spacerItem1)
        self.headerLayout.addWidget(self.panelHelp, Qt.AlignLeft | Qt.AlignVCenter)
        spacerItem2 = QSpacerItem(10, 20, QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.headerLayout.addItem(spacerItem2)

        
        # 存档位根目录交给 save_manager 统一定位：程序目录下的 Saves\（跟着整个文件夹一起备份，
        # 又不在 data\ 里，不会被「整目录覆盖式更新」冲掉）；首次使用时会把旧的
        # 文档/DyberPet/Saves 复制过来，用户以前的存档不会消失。
        self.quickSaveDir = sm.saves_root()

        self.__initToolsLayout()
        self.__initQuickSaveLayout()       
        self.__initWidget()


    def __initToolsLayout(self):
        """存档操作：新游戏 / 备份到文件夹 / 从文件夹读回 / 打开存档文件夹。

        文案直接写中文（与 CharCardUI 等页面同一做法）：这些是新句子，
        langs.zh_CN.ts 里没有对应条目，写英文句子会在中文界面里露出英文。"""
        self.ToolsGroup = SettingCardGroup(
            self.tr('存档操作'), self.scrollWidget)

        self.newGameCard = PushSettingCard(
            self.tr('重新开始'), FIF.CANCEL,
            self.tr('从初始状态开始养成'),
            self.tr('经验、等级、饱食度、猫币、背包物品与任务进度全部回到初始状态，\n'
                    '角色外观与显示偏好保持不变；当前进度会先自动备份。'),
            parent=self.ToolsGroup
        )
        self.exportCard = PushSettingCard(
            self.tr('选择文件夹'), FIF.SAVE,
            self.tr('把当前存档备份到文件夹'),
            self.tr('复制整组存档文件（进度 / 动作配置 / 任务 / 设置 / 版本号），'
                    '换机或大改前手动留一份。'),
            parent=self.ToolsGroup
        )
        self.importCard = PushSettingCard(
            self.tr('选择文件夹'), FIF.FOLDER,
            self.tr('从文件夹读回存档'),
            self.tr('读取上面备份出来的文件夹，或任何一份完整存档。'
                    '读回前同样会先自动备份当前进度。'),
            parent=self.ToolsGroup
        )
        self.openFolderCard = PushSettingCard(
            self.tr('打开'), FIF.FOLDER,
            self.tr('打开存档文件夹'),
            self.tr('存档位与自动备份都在：\n%s' % self.quickSaveDir),
            parent=self.ToolsGroup
        )

        self.ToolsGroup.addSettingCards(
            [self.newGameCard, self.exportCard, self.importCard, self.openFolderCard])


    def __initQuickSaveLayout(self):

        self.QuickSaveGroup = SaveCardGroup(
            self.tr("Quick Save"), self.sizeHintDyber, self.scrollWidget)

        self.saveCardList = []
        for iCard in range(6):
            folder = os.path.join(self.quickSaveDir, str(iCard))
            folder = os.path.normpath(folder)
            if os.path.exists(folder):
                # Get all saves subfolder
                allSaves = get_child_folder(folder, relative=True)
                # Check all saves integrity
                good_saves = []
                for save in allSaves:
                    if save.startswith("broken"):
                        continue
                    save_good = check_quicksave_folder(folder, save)
                    if save_good:
                        good_saves.append(save)
                    else:
                        old_path = os.path.join(folder, save)
                        new_path = os.path.join(folder, f"broken_{save}")
                        os.rename(old_path, new_path)
                # Sort passed saves by name
                good_saves = sorted(good_saves, key=int)
                # Make sure save names are ordered like 0,1,2,..
                final_saves = []
                for i, save in enumerate(good_saves):
                    if str(i) != save:
                        old_path = os.path.join(folder, save)
                        new_path = os.path.join(folder, str(i))
                        os.rename(old_path, new_path)
                    final_saves.append(str(i))

                if len(final_saves) > 0:
                    jsonPath = [iSave for iSave in final_saves if iSave.startswith(str(len(final_saves)-1))][0]
                    jsonPath = os.path.join(folder, jsonPath)
                    card = QuickSaveCard(iCard, jsonPath=jsonPath, parent=self.QuickSaveGroup)
                else:
                    card = QuickSaveCard(iCard, parent=self.QuickSaveGroup)
            else:
                card = QuickSaveCard(iCard, parent=self.QuickSaveGroup)

            self.QuickSaveGroup.addSaveCard(card)
            self.saveCardList.append(card)


    def __initWidget(self):
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 75, 0, 20)
        self.setWidget(self.scrollWidget)
        self.setWidgetResizable(True)

        # initialize style sheet
        self.__setQss()

        # initialize layout
        self.__initLayout()
        self.__connectSignalToSlot()

    def __initLayout(self):
        self.headerWidget.move(50, 20)

        # add setting card group to layout
        self.expandLayout.setSpacing(28)
        self.expandLayout.setContentsMargins(60, 10, 60, 0)
        self.expandLayout.addWidget(self.ToolsGroup)
        self.expandLayout.addWidget(self.QuickSaveGroup)


    def __setQss(self):
        """ set style sheet """
        self.scrollWidget.setObjectName('scrollWidget')
        self.panelLabel.setObjectName('settingLabel')

        theme = 'light' #if isDarkTheme() else 'light'
        with open(os.path.join(basedir, 'res/icons/system/qss/', theme, 'setting_interface.qss'), encoding='utf-8') as f:
            self.setStyleSheet(f.read())

    def __connectSignalToSlot(self):
        """ connect signal to slot """
        self.panelHelp.clicked.connect(self._showInstruction)
        self.newGameCard.clicked.connect(self.__onNewGameClicked)
        self.exportCard.clicked.connect(self.__onExportClicked)
        self.importCard.clicked.connect(self.__onImportClicked)
        self.openFolderCard.clicked.connect(self.__onOpenFolderClicked)

        for i in range(len(self.saveCardList)):
            self.saveCardList[i].saveClicked.connect(self.__onCardSaveClicked)
            self.saveCardList[i].loadinClicked.connect(self.__onCardLoadinClicked)
            self.saveCardList[i].rewriteClicked.connect(self.__onCardSaveClicked)
            self.saveCardList[i].deleteClicked.connect(self.__onCardDeleteClicked)
            self.saveCardList[i].backtraceClicked.connect(self.__onCardBackClicked)

    # ------------------------------------------------------------------ 共用动作

    def _safety_backup(self):
        """任何会覆盖当前进度的操作之前，先自动备份一份。

        备份失败不挡用户的操作，但要说出来——这台机器上真的发生过
        「一次更新把上午的养成弄丢」，自动备份就是给那种时候留的后路。"""
        path, code = sm.safety_snapshot()
        if code != 0:
            self.__showSystemNote(
                self.tr('自动备份没有成功，建议先用「把当前存档备份到文件夹」手动留一份。'), 1)
        return path

    def _reload_conf_data(self):
        """act_data / task_data 的文件被替换后，内存里的对象必须重读，
        否则界面上还是上一份存档的动作解锁与任务计数。"""
        try:
            with open(settings.act_data.file_path, 'r', encoding='utf-8') as f:
                settings.act_data.allAct_params = json.load(f)
            settings.act_data.init_actData(settings.act_data.current_pet,
                                           settings.pet_data.hp_tier,
                                           settings.pet_data.fv_lvl)
        except Exception as e:
            self.__showSystemNote(self.tr('动作配置重新载入失败：%r' % e), 1)
        try:
            settings.task_data.init_data()
        except Exception as e:
            self.__showSystemNote(self.tr('任务数据载入失败：%r' % e), 1)

    def _restore_folder(self, folder):
        """把一份完整存档读回当前进度：先自动备份，再写文件，再换内存，最后刷新。"""
        data_file = os.path.join(folder, 'pet_data.json')
        if not os.path.exists(data_file):
            self.__showSystemNote(
                self.tr('这个文件夹里没有 pet_data.json，不是一份完整存档。'), 2)
            return False
        try:
            save_dict = json.load(open(data_file, 'r', encoding='UTF-8'))
        except Exception:
            self.__showSystemNote(self.tr('pet_data.json 读不出来（文件已损坏）。'), 2)
            return False

        # 角色名取 pet_data.current_pet：settings.petname 只有在桌宠载入后才会有值，
        # 单靠它在没有桌宠的场合（测试/异常启动）会拿到空字符串。
        petname = settings.pet_data.current_pet
        if not settings.pet_data.check_save_integrity(save_dict, petname):
            self.__showSystemNote(self.tr('这份存档的格式与当前版本不兼容，未做任何改动。'), 2)
            return False

        self._safety_backup()

        # 1) 文件层：动作解锁与每日任务也要跟着回来（旧代码只还原 pet_data.json）
        code = sm.restore(folder)
        if code != 0:
            self.__showSystemNote(self.tr('存档文件写回失败，当前进度未改动。'), 2)
            return False

        # 2) 内存层。keep_days=False：读档要的是那份存档自己的天数，
        #    不是本机当前天数（那是旧「导入角色」的语义）。
        settings.pet_data.frozen()
        if not settings.pet_data.transfer_save(save_dict, petname, keep_days=False):
            settings.pet_data.frozen_data = False
            self.__showSystemNote(self.tr('读档失败，当前进度未改动。'), 2)
            return False
        self._reload_conf_data()

        self.refresh_pet.emit()      # 重启动作线程，并在结束时解除写入冻结
        self.save_switched.emit()    # 面板上的状态卡片重建
        self.progress_reset.emit()   # 清掉追击/神秘/趴窗沿等临时状态
        self.__showSystemNote(self.tr('已读回这份存档。'), 0)
        return True

    # ------------------------------------------------------------------ 存档操作

    def __onNewGameClicked(self):
        """从初始状态开始养成。"""
        title = self.tr('要从初始状态重新开始吗？')
        content = self.tr("""• 经验、等级、饱食度、好感度、猫币、背包物品、任务进度都会回到初始值
• 追击、神秘状态、趴窗沿等临时状态会立即清除，并重新计算开局保护期
• 外观、台词、显示偏好不受影响；当前进度会先自动备份到 safety 目录""")
        if not self.__showMessageBox(title, content):
            return

        self._safety_backup()

        # 冻结期间 save_data() 会被跳过，所以改完内存要先解冻再显式落盘。
        settings.pet_data.frozen()
        try:
            settings.pet_data.reset_progress()
        finally:
            settings.pet_data.frozen_data = False
            settings.pet_data.save_data()

        try:
            settings.act_data.reset_actData(settings.act_data.current_pet, 0)
            settings.task_data.reset()
        except Exception as e:
            self.__showSystemNote(self.tr('重置没有全部完成：%r' % e), 2)

        self.refresh_pet.emit()
        self.save_switched.emit()
        self.progress_reset.emit()
        self.__showSystemNote(self.tr('已经是一个新的开始，之前的进度在自动备份里。'), 0)

    def __onExportClicked(self):
        """把当前存档整组复制到用户选的文件夹。"""
        folder = QFileDialog.getExistingDirectory(
            self, self.tr('选择要备份到的文件夹'), self.quickSaveDir)
        if not folder:
            return
        title = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        dest = os.path.join(folder, '大橘存档 ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S'))
        code = sm.snapshot(dest, title)
        if code == 0:
            self.exportCard.setContent(self.tr('已备份到：%s' % dest))
            self.__showSystemNote(self.tr('已备份，并已逐个文件校验。'), 0)
        elif code == 1:
            self.__showSystemNote(self.tr('存档文件不全，没有完成备份。'), 2)
        else:
            self.__showSystemNote(self.tr('备份没有通过校验，请重试。'), 2)

    def __onImportClicked(self):
        """从任意文件夹读回一份完整存档。"""
        title = self.tr('要读回这个文件夹里的存档吗？')
        content = self.tr("""• 会替换当前的养成进度（读回前会先自动备份当前进度）
• 需要文件夹里有完整的一组存档文件""")
        if not self.__showMessageBox(title, content):
            return
        folder = QFileDialog.getExistingDirectory(
            self, self.tr('选择存档文件夹'), self.quickSaveDir)
        if not folder:
            return
        if self._restore_folder(folder):
            self.importCard.setContent(self.tr('最近读回：%s' % folder))

    def __onOpenFolderClicked(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.quickSaveDir))


    def __onCardSaveClicked(self, cardIndex):
        """ Creat Quick Save """

        # Enter Folder Name
        title = self.tr('Name of the Save')
        if self.saveCardList[cardIndex].jsonPath is None:
            self.saveName = get_foler_name(filename=False)
        else:
            oldTitle = self.saveCardList[cardIndex].cardTitle
            if is_default_time_format(oldTitle):
                self.saveName = get_foler_name(filename=False)
            else:
                self.saveName = oldTitle
        w = LineEditDialog(title, self.saveName, self)
        w.yesButton.setText(self.tr('OK'))
        w.cancelButton.setText(self.tr('Cancel'))
        #w.yesSignal.connect(self.__setSaveName)
        if w.exec():
            self.saveName = w.nameLineEdit.text()
            #pass
        else:
            return

        # Get final folder name and create
        parentFolder = sm.slot_dir(cardIndex)
        os.makedirs(parentFolder, exist_ok=True)
        finalFolder = os.path.join(parentFolder, str(len(sm.slot_history(cardIndex))))

        # 先确保当前进度已经落盘，再整组复制（含 info.txt，卡片按它显示标题）
        settings.pet_data.save_data()
        status_code = sm.snapshot(finalFolder, self.saveName)
        # Notification
        status_mssg = [self.tr('已存到这个存档位。'),
                       self.tr('存档文件不全，没有存成功。'),
                       self.tr('保存没有通过校验，请重试。')]
        status_meth = [0, 2, 2]

        if status_code == 0:

            # Change Save Card UI
            try:
                self.saveCardList[cardIndex]._registerSave(finalFolder)
            except:
                self.__showSystemNote(self.tr('Updating Save card failed!'), 2)
        
        else:
            try:
                sm.delete_tree(finalFolder)
            except:
                pass

        self.__showSystemNote(status_mssg[status_code], status_meth[status_code])


    def __setSaveName(self, saveName):
        self.saveName = saveName


    def __onCardLoadinClicked(self, cardIndex):

        # Confirm
        title = self.tr('读回这个存档位？')
        content = self.tr("""当前进度会被这份存档替换（会先自动备份当前进度）。\n读回的内容包括养成进度、动作解锁与任务进度。""")
        if not self.__showMessageBox(title, content):
            return

        jsonPath = sm.latest_save(cardIndex)
        if not jsonPath:
            self.__showSystemNote(self.tr('这个存档位的目录结构不对，没有可读的存档。'), 2)
            return

        self._restore_folder(jsonPath)


    def __onCardDeleteClicked(self, cardIndex):
        
        # Confirm
        title = self.tr('Are you sure you want to delete the save?')
        content = self.tr("""All history saves in this slot will be deleted, use carefully""")
        if not self.__showMessageBox(title, content):
            return

        # Delete all saves
        status = sm.delete_tree(sm.slot_dir(cardIndex))
        if status:
            self.__showSystemNote(self.tr('Deletion Succeed!'), 0)
        else:
            self.__showSystemNote(self.tr('Error: Deletion Failed!'), 2)
            return

        # Change quick save card UI
        try:
            self.saveCardList[cardIndex]._deleteSave()
        except:
            self.__showSystemNote(self.tr('Updating Save card failed!'), 2)


    def __onCardBackClicked(self, cardIndex):

        # Confirm
        title = self.tr('Are you sure you want to backtrace the save slot?')
        content = self.tr("""It will delete the current save, and backtrace to the last one in this slot.""")
        if not self.__showMessageBox(title, content):
            return

        # Delete current save
        jsonPath = sm.latest_save(cardIndex)
        if not jsonPath:
            self.__showSystemNote(self.tr('Error: Save folder in bad format!'), 2)
            return

        status = sm.delete_tree(jsonPath)
        if status:
            self.__showSystemNote(self.tr("Save backtraced successfully!"), 0)
        else:
            self.__showSystemNote(self.tr('Error: Deleting current save Failed!'), 2)
            return

        # Change Save Card UI
        jsonPath = sm.latest_save(cardIndex)
        if jsonPath:
            try:
                self.saveCardList[cardIndex]._registerSave(jsonPath)
            except:
                self.__showSystemNote(self.tr('Updating Save card failed!'), 2)
                return
        else:  # Card becomes empty
            try:
                self.saveCardList[cardIndex]._deleteSave()
            except:
                self.__showSystemNote(self.tr('Updating Save card failed!'), 2)
                

    def __showMessageBox(self, title, content):

        WarrningMessage = MessageBox(title, content, self)
        WarrningMessage.yesButton.setText(self.tr('OK'))
        WarrningMessage.cancelButton.setText(self.tr('Cancel'))
        if WarrningMessage.exec():
            return True
        else:
            #print('Cancel button is pressed')
            return False

    def __showSystemNote(self, content, type_code):
        """ show restart tooltip """
        notMethods = [InfoBar.success, InfoBar.warning, InfoBar.error]
        notMethods[type_code](
            '',
            content,
            duration=3000,
            position=InfoBarPosition.BOTTOM,
            parent=self.window()
        )

    def _showInstruction(self):
        title = self.tr("存档说明")
        content = self.tr("""这一页管大橘的养成进度。存档都在：
%s

⏺ 存档操作
    - 从初始状态开始养成：经验、等级、好感度、物品、猫币与任务进度回到初始值（点之前会先自动备份）
    - 把当前存档备份到文件夹：复制完整一组存档文件到你选的文件夹，换机或大改前留一份
    - 从文件夹读回存档：读回上面那种文件夹，或任何一份完整存档
    - 打开存档文件夹：在资源管理器里打开上面那个目录

⏺ 存档位（6 个）
    - 空白位上的 + 号：把当前进度存到这个位（可以改存档名）
    - 读取：把这个存档位最近一份存档读回当前进度
    - 覆盖：把当前进度再存一份到这个位（同一个位会保留历次存档，不会互相顶掉）
    - 回溯：删掉这个位最近一份存档，回到上一份
    - 删除：清空这个位的所有存档

⏺ 自动备份
    - 每次读取存档或重新开始之前，都会先往 safety 目录写一份完整快照，保留最近 10 份
    - 想找回更早的进度：打开存档文件夹，进 safety，用「从文件夹读回存档」选它即可

⏺ 哪些算存档
    - pet_data.json（养成进度）、act_data.json（动作解锁）、task_data.json（任务进度）
    - settings.json 与 version 只在「备份到文件夹」里一起复制；读档不改应用设置（缩放、语言、穿戴）""" % self.quickSaveDir)
        self.__showMessageBox(title, content)
        return

    
def get_foler_name(filename=True):

    # Get the current time
    current_time = datetime.now()

    # Format the current time into the desired string format
    if filename:
        formatted_time = current_time.strftime('%Y-%m-%d-%H-%M-%S')
    else:
        formatted_time = current_time.strftime('%Y-%m-%d %H:%M:%S')

    return formatted_time


def get_child_folder(parentFolder, relative=False):
    all_files_and_dirs = os.listdir(parentFolder)
    if relative:
        all_dirs = [os.path.basename(d) for d in all_files_and_dirs if os.path.isdir(os.path.join(parentFolder, d))]
    else:
        all_dirs = [d for d in all_files_and_dirs if os.path.isdir(os.path.join(parentFolder, d))]

    return all_dirs



def is_default_time_format(s):
    try:
        datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        return True
    except ValueError:
        return False



def check_quicksave_folder(folder, subfolder):
    # 1. check if folder name is int
    try:
        save_idx = int(subfolder)
    except:
        return False
    
    # 2. check necessary files integrity (info.txt, pet_data.json)
    info_file = os.path.join(folder, subfolder, 'info.txt')
    info_exists = os.path.exists(info_file)
    data_file = os.path.join(folder, subfolder, 'pet_data.json')
    data_exists = os.path.exists(data_file)
    if info_exists:
        info_check, petname = check_info_file(info_file)
    else:
        info_check, petname = False, False
    data_check = check_data_file(data_file, petname) if data_exists and info_check else False

    if info_check and data_check:
        return True
    else:
        return False


def check_info_file(file):
    info = open(file, 'r', encoding='UTF-8').readlines()
    info = [i.strip() for i in info if i.strip()]
    if len(info) == 2:
        return True, info[0]
    return False, False


def check_data_file(file, petname):
    try:
        allData_params = json.load(open(file, 'r', encoding='UTF-8'))
        pet_data = allData_params.get(petname, {})
    except:
        return False

    if ('HP' in pet_data.keys()) and ('HP_tier' in pet_data.keys()) and ('FV' in pet_data.keys()) and ('FV_lvl' in pet_data.keys()):
        return True
    else:
        return False


def get_latest_save(allSaves):
    """From all the saves' folder name, get the latest save"""
    possible_names = [str(i) for i in range(len(allSaves))]
    good_saves = [int(save) for save in allSaves if save in possible_names]
    if good_saves:
        return str(max(good_saves))
    else:
        return None
