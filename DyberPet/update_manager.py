# coding: utf-8
"""大橘桌面宠物 · GitHub 版本检查与可视化更新器。

行为约定：
1. 只读 GitHub Releases 元数据判断版本是否一致，不执行任何 git push / 发布 / 上传动作。
2. 版本不一致时只弹一个更新弹窗（不再使用右下角提示卡）；「忽略」后本次运行内不再重复。
3. 弹窗内完成下载全过程：真实进度条、暂停/继续（HTTP Range 断点续传）、停止（清理临时文件）、
   失败重试、完成后「立即重启」由辅助脚本在进程退出后覆盖程序文件并自动重启。
4. Saves / 个人存档 / 运行时数据一律不覆盖。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

from PySide6.QtCore import (QObject, QThread, Signal, Qt, QTimer,
                            QMutex, QWaitCondition)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QWidget, QDialog, QLabel,
                               QPushButton, QProgressBar, QFrame,
                               QGraphicsDropShadowEffect,
                               QVBoxLayout, QHBoxLayout)

import DyberPet.settings as settings

# 模块级导入便于测试桩替换；_show_message 用它显示「已是最新版本」等反馈。
from qfluentwidgets import MessageDialog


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
# 待更新标记最长保留 30 分钟；超时视为辅助脚本失败并自动清理，避免启动死锁。
PENDING_MAX_AGE = 30 * 60

# 这些路径永远不允许被更新包覆盖（个人数据与存档）。
PROTECTED_PREFIXES = (
    'saves/',
    'data/pet_data.json',
    'data/task_data.json',
    'data/act_data.json',
    'data/settings.json',
    'data/bigju.log',
    'data/update_error.log',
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
    """简单下载工具（无暂停能力）；先写 .part，成功后再改名。"""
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
    """启动时检查是否有待应用的更新；过期标记自动清理，避免反复拦截启动。"""
    marker = pending_marker_path()
    try:
        if not os.path.isfile(marker):
            return False
        with open(marker, 'r', encoding='utf-8') as fh:
            info = json.load(fh)
        stage = info.get('stage')
        if not stage or not os.path.isdir(stage):
            return False
        created = info.get('created_ts') or 0
        if created:
            try:
                stale = (time.time() - float(created)) > PENDING_MAX_AGE
            except (TypeError, ValueError):
                stale = False
            if stale:
                shutil.rmtree(stage, ignore_errors=True)
                try:
                    os.remove(marker)
                except OSError:
                    pass
                return False
        return True
    except Exception:
        return False


def _write_helper_script(marker_info, pid=None):
    """生成 PowerShell 辅助脚本：等待所有实例退出 → 备份 → 重试覆盖 → 清理标记 → 自动重启。

    旧版只等触发更新的 PID；若同目录还有残留实例占用 exe，Copy-Item 会失败，
    而脚本因 $ErrorActionPreference='Stop' 直接在清理标记前终止，导致下次启动
    被 pending_update.json 反复拦截。这里改为：
    - 等待并强制结束同安装目录下仍占用 exe 的进程；
    - 每个文件复制失败后重试，失败只记录不中止；
    - 用 finally 保证标记与暂存目录一定被清理；
    - 即使部分替换失败也尝试启动程序，避免用户彻底打不开。
    """
    root = app_root()
    exe = os.path.join(root, '大橘.exe')
    script = os.path.join(root, HELPER_SCRIPT)
    log = os.path.join(root, 'data', 'update_error.log')
    pid = os.getpid() if pid is None else pid
    content = """$ErrorActionPreference = 'Stop'
$appPid = {pid}
$root = '{root}'
$stage = '{stage}'
$exe = '{exe}'
$marker = '{marker}'
$log = '{log}'

function Write-UpdateLog {{
    param([string]$Message)
    try {{
        Add-Content -LiteralPath $log -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $Message) -Encoding UTF8 -ErrorAction Stop
    }} catch {{ }}
}}

function Same-Exe-Count {{
    try {{
        return @(Get-CimInstance Win32_Process -Filter "Name='大橘.exe'" | Where-Object {{ $_.ExecutablePath -eq $exe }}).Count
    }} catch {{
        return 0
    }}
}}

function Copy-With-Retry {{
    param([string]$From, [string]$To, [bool]$Recurse)
    for ($i = 0; $i -lt 12; $i++) {{
        try {{
            if ($Recurse) {{
                Copy-Item -LiteralPath $From -Destination $To -Recurse -Force -ErrorAction Stop
            }} else {{
                Copy-Item -LiteralPath $From -Destination $To -Force -ErrorAction Stop
            }}
            return $true
        }} catch {{
            Start-Sleep -Milliseconds 500
        }}
    }}
    Write-UpdateLog ('COPY_FAILED ' + $From + ' -> ' + $To)
    return $false
}}

$script:failures = @()
try {{
    Write-UpdateLog 'APPLY_START'
    # 等待触发更新的进程退出；同时等待同目录的其它实例释放 exe，最多 20 秒。
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {{
        if (-not (Get-Process -Id $appPid -ErrorAction SilentlyContinue) -and (Same-Exe-Count) -eq 0) {{
            break
        }}
        Start-Sleep -Milliseconds 400
    }}
    # 超时后只结束本安装目录下的残留实例，不影响其他目录的猫。
    foreach ($proc in @(Get-CimInstance Win32_Process -Filter "Name='大橘.exe'" -ErrorAction SilentlyContinue | Where-Object {{ $_.ExecutablePath -eq $exe }})) {{
        Write-UpdateLog ('KILL_STUCK ' + $proc.ProcessId)
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }}
    Start-Sleep -Milliseconds 600

    $backup = Join-Path $root ('_update_backup\\' + (Get-Date -Format yyyyMMdd-HHmmss))
    New-Item -ItemType Directory -Force -Path $backup | Out-Null

    Get-ChildItem -LiteralPath $stage -Force | ForEach-Object {{
        $dest = Join-Path $root $_.Name
        if (Test-Path -LiteralPath $dest) {{
            $old = Join-Path $backup $_.Name
            New-Item -ItemType Directory -Force -Path (Split-Path $old) | Out-Null
            if ($_.PSIsContainer) {{
                Get-ChildItem -LiteralPath $dest -Force | ForEach-Object {{
                    Copy-With-Retry -From $_.FullName -To $old -Recurse $true | Out-Null
                }}
            }} else {{
                Copy-With-Retry -From $dest -To $old -Recurse $false | Out-Null
            }}
        }}
        if ($_.PSIsContainer) {{
            if (-not (Test-Path -LiteralPath $dest)) {{
                New-Item -ItemType Directory -Force -Path $dest | Out-Null
            }}
            Get-ChildItem -LiteralPath $_.FullName -Force | ForEach-Object {{
                if (-not (Copy-With-Retry -From $_.FullName -To $dest -Recurse $true)) {{
                    $script:failures += $_.FullName
                }}
            }}
        }} else {{
            if (-not (Copy-With-Retry -From $_.FullName -To $dest -Recurse $false)) {{
                $script:failures += $_.FullName
            }}
        }}
    }}
}} catch {{
    $script:failures += ('FATAL: ' + $_)
}} finally {{
    # 无论替换成功与否都清理标记，避免下次启动被“待应用更新”死锁。
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
    if ($script:failures.Count -gt 0) {{
        Write-UpdateLog ('APPLY_FAILED ' + ($script:failures -join ' | '))
    }} else {{
        Write-UpdateLog 'APPLY_OK'
    }}
    # 即使部分文件替换失败，也尽量把程序拉起来，至少让用户能进主界面。
    if (Test-Path -LiteralPath $exe) {{
        Start-Process -FilePath $exe -WorkingDirectory $root
    }}
}}
""".format(pid=pid, root=_ps_quote(root), stage=_ps_quote(marker_info['stage']),
           exe=_ps_quote(exe), marker=_ps_quote(pending_marker_path()), log=_ps_quote(log))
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
    """可暂停 / 继续 / 停止的后台下载线程。

    暂停时关闭当前连接，继续时用 HTTP Range 从断点续传，因此暂停是真实生效的；
    进度以已接收字节数为准，不是模拟动画。
    """

    progress = Signal(int, int)      # done bytes, total bytes
    paused = Signal()
    resumed = Signal()
    result = Signal(bool, object)    # (True, path) / (False, message)

    def __init__(self, url, dest, parent=None):
        super().__init__(parent)
        self.url = url
        self.dest = dest
        self._mutex = QMutex()
        self._cond = QWaitCondition()
        self._pause = False
        self._stop = False

    def _flag(self, name):
        self._mutex.lock()
        value = getattr(self, name)
        self._mutex.unlock()
        return value

    def pause(self):
        self._mutex.lock()
        changed = not self._stop and not self._pause
        if changed:
            self._pause = True
        self._mutex.unlock()
        if changed:
            self.paused.emit()

    def resume(self):
        self._mutex.lock()
        self._pause = False
        self._cond.wakeAll()
        self._mutex.unlock()
        self.resumed.emit()

    def stop(self):
        self._mutex.lock()
        self._stop = True
        self._pause = False
        self._cond.wakeAll()
        self._mutex.unlock()

    def _wait_while_paused(self):
        """阻塞直到继续或停止；返回 True 表示被要求停止。"""
        self._mutex.lock()
        try:
            while self._pause and not self._stop:
                self._cond.wait(self._mutex)
            return self._stop
        finally:
            self._mutex.unlock()

    @staticmethod
    def _remove_part(part):
        try:
            if os.path.isfile(part):
                os.remove(part)
        except Exception:
            pass

    def run(self):
        """下载主循环。临时文件在 finally 中统一处理：成功改名，其余情况清理。"""
        part = self.dest + '.part'
        succeeded = False
        stopped = False
        message = ''
        try:
            os.makedirs(os.path.dirname(part), exist_ok=True)
            # 重试时从干净的临时文件开始，避免半截数据影响 Range 续传。
            self._remove_part(part)
            offset = 0
            while True:
                if self._flag('_stop'):
                    stopped = True
                    return
                if self._wait_while_paused():
                    stopped = True
                    return

                headers = {'User-Agent': 'CAT-PET-Updater/1.0'}
                if offset:
                    headers['Range'] = 'bytes=%d-' % offset
                req = urllib.request.Request(self.url, headers=headers)
                try:
                    response = urllib.request.urlopen(req, timeout=20)
                except Exception as exc:
                    message = '无法连接下载源：%s' % exc
                    return

                try:
                    status = getattr(response, 'status', 200) or 200
                    length = int(response.headers.get('Content-Length') or 0)
                    if offset and status == 206:
                        total = offset + length
                        mode = 'ab'
                    else:
                        # 服务器不支持断点续传时从头开始，进度条同步归零。
                        offset = 0
                        total = length
                        mode = 'wb'
                        self._remove_part(part)
                    self.progress.emit(offset, total)
                    with open(part, mode) as fh:
                        while True:
                            if self._flag('_stop'):
                                stopped = True
                                return
                            if self._flag('_pause'):
                                break
                            chunk = response.read(64 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            offset += len(chunk)
                            self.progress.emit(offset, total)
                finally:
                    response.close()

                if self._flag('_stop'):
                    stopped = True
                    return
                if self._flag('_pause'):
                    # 等待继续 / 停止；继续时从已落盘字节处发 Range 请求。
                    if self._wait_while_paused():
                        stopped = True
                        return
                    continue
                break

            if offset <= 0:
                message = '下载内容为空'
                return
            os.replace(part, self.dest)
            succeeded = True
        except Exception as exc:
            message = '下载失败：%s' % exc
        finally:
            # 此时不再有写入句柄，删除临时文件是安全的。
            if not succeeded:
                self._remove_part(part)
            if succeeded:
                self.result.emit(True, self.dest)
            elif stopped:
                self.result.emit(False, 'STOPPED')
            else:
                self.result.emit(False, message or '下载失败')


_ACTIVE_WORKERS = []


def _widget_parent(parent):
    """QDialog 的 parent 必须是 QWidget，否则传 None。"""
    return parent if isinstance(parent, QWidget) else None


def place_window_away_from_pet(widget, pet=None, margin=24):
    """把弹窗放到屏幕区域中远离桌宠的一角，避免覆盖角色。

    桌宠是透明置顶浮层，若以它为 parent 或居中被弹窗盖住会影响观感。
    这里选择屏幕四角中与桌宠矩形不相交（或距离最远）的一角作为弹窗落点。
    """
    try:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        w, h = widget.width(), widget.height()
        w = max(w, 200)
        h = max(h, 140)
        corners = [
            (geo.right() - w - margin, geo.top() + margin),      # 右上
            (geo.left() + margin, geo.top() + margin),            # 左上
            (geo.right() - w - margin, geo.bottom() - h - margin),  # 右下
            (geo.left() + margin, geo.bottom() - h - margin),      # 左下
        ]
        pet_rect = None
        if pet is not None and isinstance(pet, QWidget):
            try:
                pet_rect = pet.frameGeometry()
            except Exception:
                pet_rect = None

        def score(x, y):
            rect = None
            try:
                from PySide6.QtCore import QRect
                rect = QRect(x, y, w, h)
            except Exception:
                pass
            if pet_rect is None or rect is None:
                return 0
            if not rect.intersects(pet_rect):
                return 10000
            # 相交时按中心距离打分，越远越好
            dx = (x + w / 2.0) - (pet_rect.x() + pet_rect.width() / 2.0)
            dy = (y + h / 2.0) - (pet_rect.y() + pet_rect.height() / 2.0)
            return -(dx * dx + dy * dy)

        x, y = max(corners, key=lambda p: score(p[0], p[1]))
        widget.move(int(x), int(y))
    except Exception:
        pass


def _show_message(parent, title, content):
    """手动检查「已是最新版本」等简单反馈：无模态对话框，放到角落避免遮住角色。"""
    dialog = MessageDialog(title, content, None)
    dialog.yesButton.setText('知道了')
    dialog.cancelButton.hide()
    try:
        dialog.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        place_window_away_from_pet(dialog, parent if isinstance(parent, QWidget) else None)
    except (AttributeError, TypeError):
        # 测试桩里的假对话框没有这些 Qt 方法，跳过定位即可
        pass
    dialog.exec()


def _fmt_size(value):
    value = int(value or 0)
    if value >= 1024 * 1024:
        return '%.1f MB' % (value / (1024.0 * 1024.0))
    if value >= 1024:
        return '%.1f KB' % (value / 1024.0)
    return '%d B' % value


# 更新弹窗相关状态：同一时刻只保留一个；本次运行内忽略过的远端版本不再自动弹出。
_ACTIVE_DIALOG = None
_IGNORED_REMOTE_TAGS = set()
_LAST_PAYLOAD = None
_LAST_PARENT = None


class UpdateDialog(QDialog):
    """唯一的更新弹窗：提示 → 下载 → 暂停/继续/停止/重试 → 完成重启。"""

    BUTTONS = ('ignoreBtn', 'updateBtn', 'pauseBtn', 'resumeBtn',
               'stopBtn', 'retryBtn', 'closeBtn', 'laterBtn', 'restartBtn')

    def __init__(self, parent=None):
        # 顶层独立窗口：不把桌宠浮层设为 parent，否则 move() 用相对坐标、
        # 弹窗会盖在角色身上。桌宠仅作为定位锚点记录在 _pet_anchor。
        super().__init__(None)
        self._pet_anchor = parent if isinstance(parent, QWidget) else None
        self.setWindowTitle('大橘 · 更新')
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName('updateDialog')
        self.setFixedSize(480, 344)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        card = QFrame(self)
        card.setObjectName('updateCard')
        outer.addWidget(card)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(22)
        shadow.setColor(QGuiApplication.palette().windowText().color())
        shadow.setOffset(0, 3)
        card.setGraphicsEffect(shadow)
        card.setStyleSheet("""
            #updateCard {
                background: #ffffff;
                border: 1px solid #dfe3ea;
                border-radius: 14px;
            }
            QLabel { background: transparent; color: #374151; }
            #titleIcon {
                background: #e8f0ff; color: #2563eb; border-radius: 17px;
                font-size: 22px; font-weight: 700; qproperty-alignment: AlignCenter;
            }
            #updateTitle { color: #111827; font-size: 17px; font-weight: 700; }
            #closeBtn {
                border: none; background: transparent; color: #9ca3af;
                font-size: 18px; min-width: 26px; max-width: 26px; min-height: 26px;
                border-radius: 13px;
            }
            #closeBtn:hover { background: #f3f4f6; color: #374151; }
            #versionBox { background: #f8fafc; border: 1px solid #e8edf3; border-radius: 9px; }
            #versionKey { color: #6b7280; font-size: 12px; }
            #versionValue { color: #1f2937; font-size: 12px; font-weight: 600; }
            #detailLabel { color: #5b6472; font-size: 12px; }
            #statusLabel { color: #6b7280; font-size: 11px; }
            #updateProgressBar {
                border: none; background: #edf1f6; border-radius: 7px;
                height: 14px; text-align: center; color: #1f2937; font-size: 10px;
            }
            #updateProgressBar::chunk { background: #2563eb; border-radius: 7px; }
            QPushButton {
                border-radius: 7px; padding: 7px 16px; font-size: 12px;
                min-height: 20px; background: #f3f4f6; color: #4b5563;
                border: 1px solid #e5e7eb;
            }
            QPushButton:hover { background: #e9ebef; }
            QPushButton[primary="true"] {
                background: #2563eb; color: #ffffff; border: 1px solid #2563eb;
            }
            QPushButton[primary="true"]:hover { background: #1d4ed8; }
        """)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)

        # 标题行
        title_row = QHBoxLayout()
        title_row.setSpacing(11)
        icon = QLabel('↑', card)
        icon.setObjectName('titleIcon')
        icon.setFixedSize(34, 34)
        self._title = QLabel('发现新版本', card)
        self._title.setObjectName('updateTitle')
        self._close = QPushButton('×', card)
        self._close.setObjectName('closeBtn')
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.clicked.connect(self.close)
        title_row.addWidget(icon)
        title_row.addWidget(self._title, 1)
        title_row.addWidget(self._close)
        layout.addLayout(title_row)

        line = QFrame(card)
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet('color:#eef1f5;')
        layout.addWidget(line)

        # 版本信息卡
        version_box = QFrame(card)
        version_box.setObjectName('versionBox')
        vb = QVBoxLayout(version_box)
        vb.setContentsMargins(12, 9, 12, 9)
        vb.setSpacing(4)
        row_local = QHBoxLayout()
        row_remote = QHBoxLayout()
        self._local_label = QLabel('当前版本', version_box)
        self._local_label.setObjectName('versionKey')
        self._local_value = QLabel(settings.VERSION, version_box)
        self._local_value.setObjectName('versionValue')
        self._remote_label = QLabel('最新版本', version_box)
        self._remote_label.setObjectName('versionKey')
        self._remote_value = QLabel('', version_box)
        self._remote_value.setObjectName('versionValue')
        for row, key, value in ((row_local, self._local_label, self._local_value),
                                (row_remote, self._remote_label, self._remote_value)):
            key.setFixedWidth(64)
            row.addWidget(key)
            row.addWidget(value, 1)
            vb.addLayout(row)
        layout.addWidget(version_box)

        self._detail = QLabel('', card)
        self._detail.setObjectName('detailLabel')
        self._detail.setWordWrap(True)
        self._detail.setMinimumHeight(36)
        layout.addWidget(self._detail)

        # 进度区
        self._progress_widget = QWidget(card)
        self._progress_widget.setObjectName('progressWidget')
        pw = QVBoxLayout(self._progress_widget)
        pw.setContentsMargins(0, 0, 0, 0)
        pw.setSpacing(5)
        self._progress = QProgressBar(self._progress_widget)
        self._progress.setObjectName('updateProgressBar')
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setFormat('%p%')
        pw.addWidget(self._progress)
        self._status = QLabel('', self._progress_widget)
        self._status.setObjectName('statusLabel')
        pw.addWidget(self._status)
        layout.addWidget(self._progress_widget)
        self._progress_widget.hide()

        layout.addStretch(1)

        # 按钮行（按状态动态切换）
        self._button_row = QHBoxLayout()
        self._button_row.setSpacing(9)
        self._buttons = {}
        for name in self.BUTTONS:
            button = QPushButton(name, card)
            button.setObjectName(name)
            button.setCursor(Qt.PointingHandCursor)
            button.setProperty('primary', False)
            button.hide()
            self._buttons[name] = button
        layout.addLayout(self._button_row)

        self._state = ''
        self._worker = None
        self._payload = {}
        self._version_key = ''
        self._url = settings.RELEASE_URL
        self._remote_tag = ''

    # ---------- UI 状态 ----------
    def _set_buttons(self, specs):
        for name in self.BUTTONS:
            self._buttons[name].hide()
        while self._button_row.count():
            item = self._button_row.takeAt(0)
            if item.widget():
                item.widget().hide()
        for name, text, callback, primary in specs:
            button = self._buttons[name]
            button.setText(text)
            button.setProperty('primary', bool(primary))
            button.style().unpolish(button)
            button.style().polish(button)
            try:
                button.clicked.disconnect()
            except Exception:
                pass
            button.clicked.connect(callback)
            button.show()
            self._button_row.addWidget(button)

    def show_prompt(self, title, detail, version_key='', payload=None):
        self._state = 'prompt'
        self._version_key = version_key or ''
        self._payload = payload or self._payload or {}
        self._remote_tag = (self._payload.get('tag') or version_key or '')
        self._title.setText(title)
        self._local_value.setText(settings.VERSION)
        self._remote_value.setText(self._remote_tag)
        self._detail.setText(detail)
        self._progress_widget.hide()
        self._set_buttons([
            ('ignoreBtn', '忽略', self._on_ignore, False),
            ('updateBtn', '立即更新', self.begin_download, True),
        ])
        place_window_away_from_pet(self, getattr(self, '_pet_anchor', None))
        self.show()
        self.raise_()
        self.activateWindow()

    def show_error(self, title, message):
        self._state = 'error'
        self._title.setText(title)
        self._detail.setText(message)
        self._progress_widget.show()
        self._set_buttons([
            ('closeBtn', '关闭', self.close, False),
            ('retryBtn', '重试', self.begin_download, True),
        ])

    def show_stopped(self):
        self._state = 'stopped'
        self._title.setText('下载已停止')
        self._detail.setText('临时文件已清理，未改动任何程序文件。')
        self._progress_widget.show()
        self._status.setText('已停止 · 0%')
        self._set_buttons([
            ('closeBtn', '关闭', self.close, False),
            ('retryBtn', '重新下载', self.begin_download, True),
        ])

    def _on_ignore(self):
        if self._version_key:
            _IGNORED_REMOTE_TAGS.add(self._version_key)
        self.close()

    @staticmethod
    def _remove_part(dest):
        part = dest + '.part'
        try:
            if os.path.isfile(part):
                os.remove(part)
        except Exception:
            pass

    # ---------- 下载生命周期 ----------
    def begin_download(self):
        asset = pick_update_asset(self._payload)
        if not asset:
            self.show_error('没有可用的更新包',
                            'Release 里没有找到 zip 资产，请到发布页手动查看。')
            return

        dest = os.path.join(app_root(), UPDATE_DOWNLOAD,
                            os.path.basename(asset.get('url') or '') or 'update.zip')
        self._remove_part(dest)
        self._dest = dest
        self._state = 'downloading'
        self._title.setText('正在下载更新')
        self._local_value.setText(settings.VERSION)
        self._remote_value.setText(self._remote_tag or (self._payload.get('tag') or ''))
        self._detail.setText('正在从 GitHub 下载更新包，完成后可暂停/继续或立即重启生效。')
        self._progress_widget.show()
        self._progress.setValue(0)
        self._progress.setFormat('%p%')
        self._status.setText('正在连接… 0 / 0 B')
        self._set_buttons([
            ('stopBtn', '停止', self.stop_download, False),
            ('pauseBtn', '暂停', self.pause_download, True),
        ])

        worker = _DownloadWorker(asset.get('url'), dest, self)
        self._worker = worker
        worker.progress.connect(self._on_progress)
        worker.result.connect(lambda ok, data, w=worker: self._on_download_done(ok, data, w))
        worker.finished.connect(lambda w=worker: self._discard_worker(w))
        _ACTIVE_WORKERS.append(worker)
        worker.start()

    def _on_progress(self, done, total):
        if self._state not in ('downloading', 'paused'):
            return
        percent = min(100, int(done * 100 / total)) if total else 0
        self._progress.setValue(percent)
        self._progress.setFormat('%p%')
        self._status.setText('已下载 %s / %s' % (_fmt_size(done), _fmt_size(total)) if total
                             else '已下载 %s' % _fmt_size(done))

    def pause_download(self):
        if self._state != 'downloading' or self._worker is None:
            return
        self._worker.pause()
        self._state = 'paused'
        self._status.setText('%s · 已暂停' % self._status.text())
        self._set_buttons([
            ('stopBtn', '停止', self.stop_download, False),
            ('resumeBtn', '继续', self.resume_download, True),
        ])

    def resume_download(self):
        if self._state != 'paused' or self._worker is None:
            return
        self._worker.resume()
        self._state = 'downloading'
        self._status.setText('续传中…')
        self._set_buttons([
            ('stopBtn', '停止', self.stop_download, False),
            ('pauseBtn', '暂停', self.pause_download, True),
        ])

    def stop_download(self):
        if self._worker is not None:
            self._worker.stop()
            self._remove_part(self._worker.dest)
        self.show_stopped()

    def _discard_worker(self, worker):
        if worker in _ACTIVE_WORKERS:
            _ACTIVE_WORKERS.remove(worker)
        if self._worker is worker:
            self._worker = None

    def _on_download_done(self, ok, data, worker):
        if self._worker is not worker or self._state in ('stopped', 'closed'):
            return
        if not ok:
            if data == 'STOPPED':
                self.show_stopped()
            else:
                self.show_error('更新下载失败',
                                '%s\n可点击「重试」重新下载，或关闭弹窗稍后再试。' % data)
            return

        try:
            stage = os.path.join(app_root(), UPDATE_STAGE)
            extract_update_zip(data, stage)
            marker = pending_marker_path()
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, 'w', encoding='utf-8') as fh:
                json.dump({
                    'stage': stage,
                    'package': os.path.basename(data),
                    'tag': self._payload.get('tag') or '',
                    'created': data,
                    'created_ts': time.time(),
                }, fh, ensure_ascii=False, indent=2)
            # 更新完成后，下次启动自动弹出新手大礼包领取窗（仅提示一次）。
            try:
                from DyberPet.conf import mark_newbie_gift_pending
                mark_newbie_gift_pending()
            except Exception:
                pass
        except Exception as exc:
            self.show_error('更新包处理失败',
                            '下载完成但解压失败：%s\n本地文件没有被改动。' % exc)
            return

        self._state = 'ready'
        self._progress.setValue(100)
        self._progress.setFormat('100%')
        self._status.setText('下载完成 · 等待重启')
        self._title.setText('更新已准备就绪')
        self._detail.setText('新版本 %s 已下载并暂存。\n点击「立即重启」完成替换；Saves 存档不会被改动。'
                             % (self._payload.get('tag') or ''))
        self._set_buttons([
            ('laterBtn', '稍后', self.close, False),
            ('restartBtn', '立即重启', self._restart, True),
        ])

    def _restart(self):
        restart_to_apply(self)

    def closeEvent(self, event):
        # 弹窗关闭时若仍在下载，真实停止线程并清理临时文件。
        if self._worker is not None and self._state in ('downloading', 'paused'):
            self._worker.stop()
            self._remove_part(self._worker.dest)
            self._state = 'closed'
        super().closeEvent(event)


def dismiss_update_dialog():
    """关闭当前更新弹窗；不改版本文件，不触发网络动作。"""
    global _ACTIVE_DIALOG
    dialog, _ACTIVE_DIALOG = _ACTIVE_DIALOG, None
    if dialog is not None:
        dialog.close()


def show_update_dialog(title, detail, version_key='', parent=None, payload=None):
    """同一时刻只显示一个更新弹窗，重复触发时复用并更新内容。"""
    global _ACTIVE_DIALOG
    dialog = _ACTIVE_DIALOG
    if dialog is None:
        dialog = UpdateDialog(parent)
        # 记录桌宠锚点用于定位：把弹窗放到屏幕角落，避免盖住角色。
        dialog._pet_anchor = parent if isinstance(parent, QWidget) else None
        _ACTIVE_DIALOG = dialog
    dialog.show_prompt(title, detail, version_key, payload)
    return dialog


def start_auto_update(payload, parent=None, dialog=None):
    """由弹窗驱动下载；payload 为空时给出明确错误。"""
    if not isinstance(dialog, UpdateDialog):
        dialog = show_update_dialog('发现新版本',
                                    '已找到更新包，点击下方按钮开始下载。',
                                    payload.get('tag') or '', parent, payload)
    dialog._payload = payload
    dialog.begin_download()
    return dialog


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

    # 版本不一致只弹一个更新弹窗；是否下载替换完全由用户点「立即更新」决定。
    show_update_dialog(title, detail, remote, parent, payload)
