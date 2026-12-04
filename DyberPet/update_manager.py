# coding: utf-8
"""大橘桌面宠物 · GitHub 版本检查、提示与自动增量更新。

行为约定：
1. 只读 GitHub Releases 元数据判断版本是否一致。
2. 版本不一致时右下角弹非阻塞提示卡；点「忽略」本次运行内不再重复弹同一版本。
3. 点「点击更新」后，自动下载 Release 中的增量补丁包（没有补丁才用完整包），
   解压到暂存目录；用户点「立即重启」或下次启动时，由辅助脚本在进程退出后
   覆盖程序文件并自动重启。Saves / 个人存档 / 运行时数据一律不覆盖。
4. 本模块不执行任何 git push、Release 发布或文件上传动作。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

from PySide6.QtCore import QObject, QThread, Signal, Qt, QUrl, QTimer
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout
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


def app_root():
    """程序根目录：打包后是 exe 所在目录，源码调试时是项目根目录。"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


PENDING_MARKER = 'pending_update.json'
UPDATE_STAGE = '_update_stage'
UPDATE_DOWNLOAD = '_update_download'
HELPER_SCRIPT = 'apply_update.ps1'

# 这些路径永远不允许被更新包覆盖（个人存档与运行时数据）。
PROTECTED_PREFIXES = (
    'saves/',
    'data/pet_data.json',
    'data/task_data.json',
    'data/act_data.json',
    'data/settings.json',
    'data/bigju.log',
    'data/bigju_mystery_state.json',
    'data/bigju_scene_props.json',
    'data/outfit.log',
)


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
        assets = []
        for item in data.get('assets') or []:
            url = item.get('browser_download_url') or ''
            if not url:
                continue
            assets.append({
                'name': item.get('name') or os.path.basename(url),
                'url': url,
                'size': int(item.get('size') or 0),
            })
        return True, {
            'tag': data.get('tag_name') or '',
            'name': data.get('name') or '',
            'url': data.get('html_url') or settings.RELEASE_URL,
            'notes': (data.get('body') or '').strip(),
            'assets': assets,
        }
    except Exception as exc:
        return False, str(exc)


def pick_update_asset(payload):
    """优先选增量包；没有增量包时退回完整包。"""
    assets = [a for a in (payload.get('assets') or [])
              if str(a.get('name') or '').lower().endswith('.zip')]
    for asset in assets:
        name = str(asset.get('name') or '').lower()
        if any(key in name for key in ('update', 'patch', 'increment')):
            return asset
    return assets[0] if assets else None


def download_asset(url, dest, progress=None, timeout=180):
    """下载 Release 资产到 dest；先写 .part，成功后再改名。"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + '.part'
    req = urllib.request.Request(url, headers={'User-Agent': 'CAT-PET-Updater/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as response, open(part, 'wb') as fh:
        total = int(response.headers.get('Content-Length') or 0)
        done = 0
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if progress and total:
                try:
                    progress(int(done * 100 / total))
                except Exception:
                    pass
    os.replace(part, dest)
    return dest


def _common_zip_root(names):
    """完整包解压根目录是 CAT-PET（不带版本号）；增量包没有根目录。"""
    tops = set()
    for name in names:
        name = name.replace('\\', '/').lstrip('/')
        if name:
            tops.add(name.split('/')[0])
    if len(tops) != 1:
        return ''
    top = next(iter(tops)).lower()
    if top == 'cat-pet' or top.startswith('cat-pet-beta-v'):
        return next(iter(tops)) + '/'
    return ''


def extract_update_zip(zip_path, stage_dir):
    """安全解压到暂存目录，跳过个人数据与危险路径。"""
    if os.path.isdir(stage_dir):
        shutil.rmtree(stage_dir, ignore_errors=True)
    os.makedirs(stage_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        names = [info.filename for info in zf.infolist() if not info.is_dir()]
        prefix = _common_zip_root(names)
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace('\\', '/').lstrip('/')
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            low = name.lower()
            if not name or low.startswith(('__macosx/', '.ds_store')):
                continue
            if low.startswith(PROTECTED_PREFIXES):
                continue
            target = os.path.abspath(os.path.join(stage_dir, *name.split('/')))
            if not target.startswith(os.path.abspath(stage_dir) + os.sep):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst)
    return stage_dir


def _ps_quote(value):
    return str(value).replace("'", "''")


def pending_marker_path():
    return os.path.join(app_root(), 'data', PENDING_MARKER)


def has_pending_update():
    """启动时检查是否有待应用的更新。"""
    marker = pending_marker_path()
    try:
        if not os.path.isfile(marker):
            return False
        with open(marker, 'r', encoding='utf-8') as fh:
            info = json.load(fh)
        return bool(info.get('stage')) and os.path.isdir(info['stage'])
    except Exception:
        return False


def _write_helper_script(marker_info, pid=None):
    """生成 PowerShell 辅助脚本：等本进程退出 → 备份旧文件 → 覆盖 → 自动重启。"""
    root = app_root()
    exe = os.path.join(root, '大橘.exe')
    script = os.path.join(root, HELPER_SCRIPT)
    pid = os.getpid() if pid is None else pid
    content = """$ErrorActionPreference = 'Stop'
$appPid = {pid}
while (Get-Process -Id $appPid -ErrorAction SilentlyContinue) {{ Start-Sleep -Milliseconds 400 }}
$root = '{root}'
$stage = '{stage}'
$exe = '{exe}'
$marker = '{marker}'
$backup = Join-Path $root ('_update_backup\\' + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Force -Path $backup | Out-Null
Get-ChildItem -LiteralPath $stage -Force | ForEach-Object {{
    $dest = Join-Path $root $_.Name
    if (Test-Path -LiteralPath $dest) {{
        $old = Join-Path $backup $_.Name
        New-Item -ItemType Directory -Force -Path (Split-Path $old) | Out-Null
        if ($_.PSIsContainer) {{
            Get-ChildItem -LiteralPath $dest -Force | ForEach-Object {{
                Copy-Item -LiteralPath $_.FullName -Destination $old -Recurse -Force
            }}
        }} else {{
            Copy-Item -LiteralPath $dest -Destination $old -Force
        }}
    }}
    if ($_.PSIsContainer) {{
        if (-not (Test-Path -LiteralPath $dest)) {{
            New-Item -ItemType Directory -Force -Path $dest | Out-Null
        }}
        Get-ChildItem -LiteralPath $_.FullName -Force | ForEach-Object {{
            Copy-Item -LiteralPath $_.FullName -Destination $dest -Recurse -Force
        }}
    }} else {{
        Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
    }}
}}
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
Start-Process -FilePath $exe -WorkingDirectory $root
""".format(pid=pid, root=_ps_quote(root), stage=_ps_quote(marker_info['stage']),
           exe=_ps_quote(exe), marker=_ps_quote(pending_marker_path()))
    with open(script, 'w', encoding='utf-8-sig') as fh:
        fh.write(content)
    return script


def launch_apply_helper():
    """启动辅助脚本；调用方随后退出，让脚本有机会覆盖正在占用的 exe。"""
    marker = pending_marker_path()
    try:
        with open(marker, 'r', encoding='utf-8') as fh:
            info = json.load(fh)
    except Exception:
        return False
    script = _write_helper_script(info)
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0x8) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x200)
    try:
        subprocess.Popen(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script],
                         cwd=app_root(), creationflags=flags, close_fds=True)
        return True
    except Exception:
        return False


def restart_to_apply(parent=None):
    """写盘存档后退出；辅助脚本会在进程结束后覆盖文件并自动重启。"""
    try:
        settings.pet_data.save_data()
    except Exception:
        pass
    launch_apply_helper()
    app = QApplication.instance()
    if app is not None:
        QTimer.singleShot(300, app.quit)
    else:
        sys.exit(0)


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


class _DownloadWorker(QThread):
    """后台下载更新包，避免阻塞桌宠动画。"""

    progress = Signal(int)
    result = Signal(bool, object)

    def __init__(self, url, dest, parent=None):
        super().__init__(parent)
        self.url = url
        self.dest = dest

    def run(self):
        try:
            path = download_asset(self.url, self.dest, self.progress.emit)
            self.result.emit(True, path)
        except Exception as exc:
            self.result.emit(False, str(exc))


_ACTIVE_WORKERS = []


def _widget_parent(parent):
    """MessageDialog 的 parent 必须是 QWidget，否则传 None。"""
    return parent if isinstance(parent, QWidget) else None


def _show_message(parent, title, content):
    dialog = MessageDialog(title, content, _widget_parent(parent))
    dialog.yesButton.setText('知道了')
    dialog.cancelButton.hide()
    dialog.exec()


# 右下角提示卡相关状态：同一时刻只保留一张；本次运行内忽略过的远端版本不再自动弹出。
_ACTIVE_TOAST = None
_IGNORED_REMOTE_TAGS = set()
_LAST_PAYLOAD = None
_LAST_PARENT = None


class UpdateToast(QWidget):
    """非阻塞提示卡；默认两个按钮，也可自定义动作。"""

    def __init__(self, title, detail, url, version_key='', parent=None, actions=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setObjectName('updateToast')
        self._url = url or settings.RELEASE_URL
        self._version_key = version_key
        self.setFixedSize(384, 176)
        self.setStyleSheet(
            "#updateToast { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 12px; }"
            "QLabel { background: transparent; }"
            "#toastTitle { color: #1f2937; font-size: 15px; font-weight: 600; }"
            "#toastBody { color: #5b6472; font-size: 12px; }"
            "QPushButton { border-radius: 6px; padding: 6px 14px; font-size: 12px; min-height: 24px; }"
            "#ignoreBtn { background: #f3f4f6; color: #4b5563; border: 1px solid #e5e7eb; }"
            "#ignoreBtn:hover { background: #e9ebef; }"
            "#updateBtn { background: #2563eb; color: #ffffff; border: 1px solid #2563eb; }"
            "#updateBtn:hover { background: #1d4ed8; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)

        title_label = QLabel(title, self)
        title_label.setObjectName('toastTitle')
        layout.addWidget(title_label)

        body = QLabel(detail, self)
        body.setObjectName('toastBody')
        body.setWordWrap(True)
        layout.addWidget(body, 1)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        if actions is None:
            actions = [
                ('忽略', self._on_ignore, False),
                ('点击更新', self._on_update, True),
            ]
        for index, item in enumerate(actions):
            label, callback, primary = item
            button = QPushButton(label, self)
            button.setObjectName('updateBtn' if primary else 'ignoreBtn')
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)

        self._place(parent)

    def _place(self, parent):
        """贴到桌宠所在屏幕的右下角；拿不到屏幕时退回主屏。"""
        screen = None
        if parent is not None and hasattr(parent, 'pos'):
            try:
                screen = QGuiApplication.screenAt(parent.pos())
            except Exception:
                screen = None
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(geo.right() - self.width() - 24, geo.bottom() - self.height() - 24)

    def _on_ignore(self):
        if self._version_key:
            _IGNORED_REMOTE_TAGS.add(self._version_key)
        dismiss_update_toast()

    def _on_update(self):
        """用户明确点了「点击更新」才开始下载/替换。"""
        payload = _LAST_PAYLOAD or {}
        parent = _LAST_PARENT
        start_auto_update(payload, parent)


def dismiss_update_toast():
    """关闭当前提示卡；不改版本文件，也不触发任何网络动作。"""
    global _ACTIVE_TOAST
    toast, _ACTIVE_TOAST = _ACTIVE_TOAST, None
    if toast is not None:
        toast.close()
        toast.deleteLater()


def show_update_toast(title, detail, url, version_key='', parent=None, actions=None):
    """同一时刻只显示一张提示卡，重复触发时替换旧的。"""
    global _ACTIVE_TOAST
    dismiss_update_toast()
    toast = UpdateToast(title, detail, url, version_key, parent, actions)
    _ACTIVE_TOAST = toast
    toast.show()
    return toast


def start_auto_update(payload, parent=None):
    """下载增量包 → 解压暂存 → 提示重启生效。"""
    asset = pick_update_asset(payload)
    if not asset:
        show_update_toast('没有可用的更新包',
                          'Release 里没有找到 zip 资产，请到发布页手动查看。',
                          payload.get('url') or settings.RELEASE_URL, '', parent,
                          [('知道了', dismiss_update_toast, False)])
        return

    dest = os.path.join(app_root(), UPDATE_DOWNLOAD,
                        os.path.basename(asset.get('url') or '') or 'update.zip')
    show_update_toast('正在下载更新', '正在从 GitHub 下载更新包…\n完成后会提示重启生效。',
                      asset.get('url') or settings.RELEASE_URL, '', parent,
                      [('知道了', dismiss_update_toast, False)])

    worker = _DownloadWorker(asset.get('url'), dest, parent if isinstance(parent, QObject) else None)
    worker.result.connect(lambda ok, path: _on_download_done(ok, path, payload, parent))
    worker.finished.connect(lambda: _discard_worker(worker))
    _ACTIVE_WORKERS.append(worker)
    worker.start()


def _on_download_done(ok, path, payload, parent):
    if not ok:
        show_update_toast('更新下载失败',
                          '没能下载更新包：%s\n可稍后重试，或到发布页手动下载。' % path,
                          payload.get('url') or settings.RELEASE_URL, '', parent,
                          [('关闭', dismiss_update_toast, False)])
        return

    try:
        root = app_root()
        stage = os.path.join(root, UPDATE_STAGE)
        extract_update_zip(path, stage)
        marker = pending_marker_path()
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, 'w', encoding='utf-8') as fh:
            json.dump({
                'stage': stage,
                'package': os.path.basename(path),
                'tag': payload.get('tag') or '',
                'created': path,
            }, fh, ensure_ascii=False, indent=2)
    except Exception as exc:
        show_update_toast('更新包处理失败',
                          '下载完成但解压失败：%s\n本地文件没有被改动。' % exc,
                          payload.get('url') or settings.RELEASE_URL, '', parent,
                          [('关闭', dismiss_update_toast, False)])
        return

    show_update_toast('更新已下载',
                      '新版本 %s 已准备好。\n点击「立即重启」替换程序文件；Saves 存档不会被动。' % (payload.get('tag') or ''),
                      payload.get('url') or settings.RELEASE_URL, '', parent,
                      [('稍后', dismiss_update_toast, False),
                       ('立即重启', lambda: restart_to_apply(parent), True)])


def check_update(parent=None, manual=False, notify=True):
    """发起一次版本检查。结果回到主线程后由 _on_result 处理。"""
    global _LAST_PARENT
    if parent is not None and not isinstance(parent, QObject):
        parent = None
    _LAST_PARENT = parent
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
    global _LAST_PAYLOAD
    local = settings.VERSION
    if not ok:
        if worker.manual:
            _show_message(parent, '检查更新失败',
                          '没能连上 GitHub，稍后再试。\n错误信息：%s' % payload)
        return

    _LAST_PAYLOAD = payload
    remote = payload.get('tag') or ''
    relation = compare_versions(local, remote)

    if relation == 0:
        if worker.manual:
            _show_message(parent, '已是最新版本',
                          '当前版本：%s\nGitHub 版本：%s\n暂时没有新版本。' % (local, remote))
        return

    # 本次运行内已经忽略过的远端版本，不再重复打扰。
    if not worker.manual and remote in _IGNORED_REMOTE_TAGS:
        return

    if relation is None:
        title = '版本不一致'
        detail = '当前版本：%s\nGitHub 版本：%s\n请确认后再决定是否更新。' % (local, remote)
    elif relation > 0:
        title = '发现新版本'
        detail = '当前版本：%s\nGitHub 版本：%s\n是否下载并安装更新？' % (local, remote)
    else:
        title = '版本不一致'
        detail = '当前版本：%s\nGitHub 版本：%s\n本机版本较新，是否前往发布页查看？' % (local, remote)

    # 版本不一致只弹右下角卡片；是否下载替换完全由用户点「点击更新」决定。
    show_update_toast(title, detail, payload.get('url') or settings.RELEASE_URL, remote, parent)
