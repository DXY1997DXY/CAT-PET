# coding: utf-8
"""大橘桌面宠物 · GitHub 版本检查与手动更新提示。

设计约束（务必保持）：
1. 只读 GitHub Releases 元数据，判断本地版本与线上版本是否一致。
2. 版本不一致时“提示 + 等待用户手动确认”，确认后只打开发布页；不自动下载、不自动覆盖。
3. 本模块不执行任何 git push、Release 发布或文件上传动作。
   本地目录即使有改动，也只有在用户明确要求上传时才会由外部流程推送。
"""

import json
import re
import urllib.request

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QWidget
from qfluentwidgets import MessageDialog

import DyberPet.settings as settings


def normalize_version(value):
    """把 beta-v0.06 / v0.06 / 0.06 统一成 (0, 6) 便于比较。"""
    text = str(value or '').strip().lower()
    text = re.sub(r'^[a-z_\-]+', '', text)
    text = text.lstrip('v')
    nums = re.findall(r'\d+', text)
    return tuple(int(n) for n in nums) if nums else None


def compare_versions(local, remote):
    """返回 1=远端较新，-1=本地较新，0=相同；无法解析时返回 None。"""
    a, b = normalize_version(local), normalize_version(remote)
    if a is None or b is None:
        return None
    size = max(len(a), len(b))
    a = a + (0,) * (size - len(a))
    b = b + (0,) * (size - len(b))
    if a < b:
        return 1
    if a > b:
        return -1
    return 0


def fetch_latest_release(timeout=8):
    """读取 GitHub 最新 Release 元数据；失败返回 (False, 错误信息)。"""
    req = urllib.request.Request(
        settings.RELEASE_API,
        headers={
            'User-Agent': 'CAT-PET-UpdateChecker/1.0',
            'Accept': 'application/vnd.github+json',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read().decode('utf-8'))
        return True, {
            'tag': data.get('tag_name') or '',
            'name': data.get('name') or '',
            'url': data.get('html_url') or settings.RELEASE_URL,
            'notes': (data.get('body') or '').strip(),
        }
    except Exception as exc:
        return False, str(exc)


class _FetchWorker(QThread):
    """后台线程抓 Release，避免启动时卡住桌宠动画。"""

    result = Signal(bool, object)

    def __init__(self, manual=False, notify=True, parent=None):
        super().__init__(parent)
        self.manual = manual
        self.notify = notify

    def run(self):
        ok, payload = fetch_latest_release()
        self.result.emit(ok, payload)


_ACTIVE_WORKERS = []


def _widget_parent(parent):
    """MessageDialog 的 parent 必须是 QWidget，否则传 None。"""
    return parent if isinstance(parent, QWidget) else None


def _show_message(parent, title, content):
    dialog = MessageDialog(title, content, _widget_parent(parent))
    dialog.yesButton.setText('知道了')
    dialog.cancelButton.hide()
    dialog.exec()


def check_update(parent=None, manual=False, notify=True):
    """发起一次版本检查。结果回到主线程后由 _on_result 处理。"""
    if parent is not None and not isinstance(parent, QObject):
        parent = None
    worker = _FetchWorker(manual=manual, notify=notify, parent=parent)
    worker.result.connect(lambda ok, payload: _on_result(worker, ok, payload, parent))
    worker.finished.connect(lambda: _discard_worker(worker))
    _ACTIVE_WORKERS.append(worker)
    worker.start()
    return worker


def _discard_worker(worker):
    if worker in _ACTIVE_WORKERS:
        _ACTIVE_WORKERS.remove(worker)


def _on_result(worker, ok, payload, parent):
    local = settings.VERSION
    if not ok:
        if worker.manual:
            _show_message(parent, '检查更新失败',
                          '没能连上 GitHub，稍后再试。\n错误信息：%s' % payload)
        return

    remote = payload.get('tag') or ''
    relation = compare_versions(local, remote)

    if relation == 0:
        if worker.manual:
            _show_message(parent, '已是最新版本',
                          '当前版本：%s\nGitHub 版本：%s\n暂时没有新版本。' % (local, remote))
        return

    if relation is None:
        # 版本号格式无法比较时仍提示，但只描述“不一致”，不臆测新旧。
        title = '版本不一致'
        detail = '当前版本：%s\nGitHub 版本：%s\n请到发布页确认详情。' % (local, remote)
    elif relation > 0:
        title = '发现新版本'
        detail = '当前版本：%s\nGitHub 版本：%s\n是否前往下载？' % (local, remote)
    else:
        title = '版本不一致'
        detail = '当前版本：%s\nGitHub 版本：%s\n本机版本较新，是否前往发布页查看？' % (local, remote)

    notes = payload.get('notes') or ''
    if notes:
        detail += '\n\n更新说明：\n' + notes[:280] + ('…' if len(notes) > 280 else '')

    if worker.notify and parent is not None and hasattr(parent, 'register_notification'):
        try:
            parent.register_notification('system', '%s（%s → %s）' % (title, local, remote))
        except Exception:
            pass

    dialog = MessageDialog(title, detail, _widget_parent(parent))
    dialog.yesButton.setText('前往下载')
    dialog.cancelButton.setText('稍后再说')
    if dialog.exec() == MessageDialog.Accepted:
        QDesktopServices.openUrl(QUrl(payload.get('url') or settings.RELEASE_URL))
