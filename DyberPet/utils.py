import json
import os
import time
import platform
import subprocess
import ctypes

from datetime import datetime
import textwrap as tr
import locale
import bisect

from itertools import accumulate
from PySide6.QtCore import QTime
from glob import glob


def log(*args, **kwargs):
    """
    日志
    :param args:
    :param kwargs:
    :return:
    """
    print(*args, **kwargs)


def read_json(conf_file):
    """
    读取配置
    :param conf_file:
    :return: map
    """
    with open(conf_file, 'r', encoding='UTF-8') as file:
        return json.load(file)


def rename_pet_action(pet_name: str, start_idx: int) -> None:
    """
    根据宠物名, 重命名宠物文件夹下的图片, 从0到n
    :param start_idx: 开始坐标
    :param pet_name: 宠物名称
    :return:
    """
    path = '../res/role/{}/action/'.format(pet_name)
    files = os.listdir(path)
    for i, f in enumerate(files):
        os.rename(path + '/' + f, path + '/' + '{}.png'.format(start_idx + i))


def remove_pet_action(pet_name: str) -> None:
    """
    删除宠物动作
    :param pet_name: 宠物名称
    :return:
    """
    path = '../res/role/{}/action/'.format(pet_name)
    files = os.listdir(path)
    for file in files:
        os.remove(path + '/' + file)



def text_wrap(text, width):
    # Use textwrap to do the initial wrapping
    lines = tr.wrap(text, width)
    
    # Define punctuation that shouldn't appear at the end or start of a line
    prohibited_start = ",.!?;:，。！？；："

    new_lines = []
    for i, line in enumerate(lines):
        if i==0:
            pass
        elif line[0] in prohibited_start:
            lines[i-1] += line[0]
            line = line[1:]
        new_lines.append(line)

    texts_wrapped = '\n'.join(new_lines)
    
    return texts_wrapped


def get_child_folder(parentFolder, relative=False):
    # 目录可能在某些发布包里缺失（例如空目录 res/pet 不会被 ZIP 记录），
    # 这里直接返回空列表，避免启动阶段抛出 FileNotFoundError。
    if not os.path.isdir(parentFolder):
        return []
    all_files_and_dirs = os.listdir(parentFolder)
    if relative:
        all_dirs = [os.path.basename(d) for d in all_files_and_dirs if os.path.isdir(os.path.join(parentFolder, d))]
    else:
        all_dirs = [os.path.join(parentFolder,d) for d in all_files_and_dirs if os.path.isdir(os.path.join(parentFolder, d))]

    return all_dirs




def get_file_time(filePath):
    locale.setlocale(locale.LC_ALL, 'C')
    ct = os.path.getctime(filePath)
    ct = time.strptime(time.ctime(ct))
    fileTime = datetime(year=int(ct[0]), month=int(ct[1]), day=int(ct[2]),
                        hour=int(ct[3]), minute=int(ct[4]), second=int(ct[5]))
    return fileTime



def get_MODs(filePath):
    modNames = []

    itemMods = get_child_folder(filePath, relative=False)
    itemMods = [i for i in itemMods if not os.path.basename(i).startswith('_')] # omit folder name starts with '_'
    modTimes = [get_file_time(mod) for mod in itemMods]
    paired_list = zip(modTimes, itemMods)
    # Sort the pairs
    sorted_pairs = sorted(paired_list)
    # Extract the sorted elements
    sorted_itemMods = [element for _, element in sorted_pairs]

    for i, itemFolder in enumerate(sorted_itemMods):

        if not os.path.exists(os.path.join(itemFolder, 'items_config.json')):
            continue

        info_file = os.path.join(itemFolder, 'info.json')
        if os.path.exists(info_file):
            info = dict(json.load(open(info_file, 'r', encoding='UTF-8')))
            modName = info.get('modName', None)
        else:
            modName = None
        if not modName:
            modName = os.path.basename(itemFolder)

        modNames.append(modName)

    return modNames



def MaskPhrase(phrase):
    def mask_word(word):
        if len(word) <= 3:
            return "?" * len(word)
        else:
            return word[0] + "?" * (len(word) - 2) + word[-1]

    # Splitting the phrase into words and spaces
    words = []
    current_word = ""
    for char in phrase:
        if char.isspace():
            if current_word:  # Add the current word to the list before the space
                words.append(current_word)
                current_word = ""
            words.append(char)  # Add the space as a separate element
        else:
            current_word += char
    if current_word:  # Add the last word if there is one
        words.append(current_word)

    # Mask each word and join back into a phrase
    masked_words = [mask_word(word) if not word.isspace() else word for word in words]
    return ''.join(masked_words)


def _qtime_to_min(input_time):
    return input_time.hour()*60 + input_time.minute()

def _min_to_qtime(input_time):
    new_hour = input_time // 60
    new_minute = input_time % 60

    return QTime(new_hour, new_minute)

convert_dict = {('min', 'qtime'):_min_to_qtime,
                ('qtime', 'min'):_qtime_to_min}

def TimeConverter(input_time, from_format, to_format):
    return convert_dict[(from_format, to_format)](input_time)


def find_dir_with_subdir(parent_dir, sub_dir):
    """Given the parent_dir, find all 'parent_dir/child_dir/sub_dir' and return as a list"""
    
    pcs_dirs = glob(os.path.join(parent_dir, f'**/{sub_dir}/'), recursive=True)
    pcs_dirs = [os.path.normpath(i) for i in pcs_dirs]

    filtered_dirs = []
    for dir_path in pcs_dirs:
        relative_path = os.path.relpath(dir_path, parent_dir)
        depth = relative_path.count(os.sep)
        if depth == 1:
            filtered_dirs.append(dir_path)
    
    return filtered_dirs



class SubPet_Manager:
    """
    Class to manage subpets positions
    Subpet can be on either left or right of the main pet.
    """
    def __init__(self):
        # Dictionary to store subpet name and their anchor_x, subpet width
        # {subpet_name: {'anchor_x': int, 'width': int}}
        self.subpets = {}
        self.default_distance = 30

    def add_subpet(self, subpet_name, width):
        """
        Add a subpet to the manager and automatically calculate its anchor_x.
        :param subpet_name: Name of the subpet
        """
        if not self.subpets:
            new_anchor_x = self.default_distance
        else:
            # Determine the side (left or right) of the subpet by numbers on each side
            left_num = sum(1 for subpet in self.subpets.values() if subpet['anchor_x'] < 0)
            right_num = len(self.subpets) - left_num
            if left_num < right_num:
                # set subpet on the left side
                new_anchor_x = min(0, min(self.subpets.values(), key=lambda x: x['anchor_x'])['anchor_x']) - self.default_distance - width
            else:
                # set subpet on the right side
                rightmost_subpet_name = max(self.subpets, key=lambda x: self.subpets[x]['anchor_x'])
                if self.subpets[rightmost_subpet_name]['anchor_x'] < 0:
                    new_anchor_x = self.default_distance
                else:
                    new_anchor_x = self.subpets[rightmost_subpet_name]['anchor_x'] + self.subpets[rightmost_subpet_name]['width'] + self.default_distance

        self.subpets[subpet_name] = {'anchor_x': new_anchor_x, 'width': width}
        

    def remove_subpet(self, subpet_name):
        """
        Remove a subpet from the manager.
        :param subpet_name: Name of the subpet to be removed
        """
        if subpet_name in self.subpets:
            
            removed_subpet = self.subpets.pop(subpet_name)
            # determine which side the removed subpet is on
            if removed_subpet['anchor_x'] < 0:
                # it is on the left side
                # update the anchor_x of all subpets on its left
                for subpet_name in self.subpets.keys():
                    if self.subpets[subpet_name]['anchor_x'] < removed_subpet['anchor_x']:
                        self.subpets[subpet_name]['anchor_x'] -= removed_subpet['anchor_x']
            else:
                # it is on the right side
                for subpet_name in self.subpets.keys():
                    if self.subpets[subpet_name]['anchor_x'] > removed_subpet['anchor_x']:
                        self.subpets[subpet_name]['anchor_x'] += -removed_subpet['anchor_x'] - removed_subpet['width']

    def update_anchor(self, subpet_name, new_anchor_x):
        """
        Update the anchor position of a subpet.
        :param subpet_name: Name of the subpet
        :param new_anchor_x: The new x-coordinate anchor position of the subpet
        """
        raise NotImplementedError("This method is not implemented yet.")

    def get_anchor(self, subpet_name):
        """
        Get the anchor position of a subpet.
        :param subpet_name: Name of the subpet
        :return: The x-coordinate anchor position of the subpet
        """
        return self.subpets.get(subpet_name, {'anchor_x': None, 'width': None})['anchor_x']


def convert_fv_versions(fv:int, fv_lvl:int, from_fv_bar:list, to_fv_bar:list):
    """
    In case favor system levels are updated. Convert from old fv levels to new levels
    """
    fv_points = sum(from_fv_bar[:fv_lvl]) + fv
    cumulative_sum = list(accumulate(to_fv_bar))
    pos = bisect.bisect_left(cumulative_sum, fv_points)
    if pos == 0:
        return pos, fv_points
    elif pos >= len(cumulative_sum):
        return len(cumulative_sum)-1, to_fv_bar[-1]
    elif cumulative_sum[pos] == fv_points:
        pos += 1
        return pos, fv_points - cumulative_sum[pos-1]
    else:
        return pos, fv_points - cumulative_sum[pos-1]



def is_system_active():
    system = platform.system()

    if system == "Windows":
        try:
            GetTickCount64 = ctypes.windll.kernel32.GetTickCount64
            GetTickCount64.restype = ctypes.c_ulonglong  # Use ctypes.c_ulonglong for ULONGLONG
            uptime_ms = GetTickCount64()
            return uptime_ms > 0
        except Exception as e:
            print("System mode checking failed. Return True")
            return True

    elif system == "Darwin":  # macOS
        try:
            output = subprocess.check_output(["pmset", "-g", "ps"], text=True)
            if "Sleep" not in output:
                return True
            return False
        except Exception as e:
            print("System mode checking failed. Return True")
            return True

    else:
        print("Unsupported platform.")
        return True

def is_system_locked():
    system = platform.system()

    if system == "Windows":
        import ctypes
        user32 = ctypes.windll.User32
        is_locked = (user32.GetForegroundWindow() % 10 == 0)
        return is_locked

    elif system == "Darwin":
        # macOS not implemented yet
        return False

    else:
        # Unsupported platform
        return False


def replace_duplicates_in_list(lst):
    max_int = max(lst)  # Find the maximum integer in the list
    next_int = max_int + 1  # Calculate the next integer to use for replacement
    seen = set()  # Set to track seen numbers
    result = []  # New list to store results

    for num in lst:
        if num in seen:
            # If the number is a duplicate, replace it
            result.append(next_int)
            next_int += 1  # Increment the replacement number
        else:
            # Otherwise, keep the number and mark it as seen
            result.append(num)
            seen.add(num)
    
    return result


# ============================================================
# 大橘：趴窗沿行为所需的 Windows 窗口检测（纯 ctypes，不依赖 pywin32）
# 所有函数在非 Windows / 取不到窗口时安全返回，便于离屏测试。
# 坐标一律为「物理像素」；换成 Qt 逻辑坐标由调用方按屏幕 devicePixelRatio 处理。
# ============================================================

if platform.system() == 'Windows':
    class _BIGJU_RECT(ctypes.Structure):
        _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                    ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
else:
    class _BIGJU_RECT(ctypes.Structure):
        _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                    ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


def bigju_get_foreground_hwnd():
    """当前前台窗口句柄，取不到返回 0。"""
    if platform.system() != 'Windows':
        return 0
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def bigju_read_window(hwnd):
    """读一个窗口的 pid/class/title/可见性/物理矩形；失败返回 None。"""
    if not hwnd or platform.system() != 'Windows':
        return None
    try:
        u = ctypes.windll.user32
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        clsbuf = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, clsbuf, 256)
        titlebuf = ctypes.create_unicode_buffer(512)
        u.GetWindowTextLengthW(hwnd)
        u.GetWindowTextW(hwnd, titlebuf, 512)
        rect = _BIGJU_RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return {
            'hwnd': int(hwnd),
            'pid': int(pid.value),
            'cls': clsbuf.value or '',
            'title': titlebuf.value or '',
            'visible': bool(u.IsWindowVisible(hwnd)),
            'minimized': bool(u.IsIconic(hwnd)),
            'rect_physical': (rect.left, rect.top, rect.right, rect.bottom),
        }
    except Exception:
        return None


def bigju_get_visible_rect(hwnd):
    """DWM 可见边框（物理像素），排除 Win10/11 隐形拉伸边框；失败回退 GetWindowRect。"""
    info = bigju_read_window(hwnd)
    if not info:
        return None
    if platform.system() == 'Windows':
        try:
            rect = _BIGJU_RECT()
            # DWMWA_EXTENDED_FRAME_BOUNDS = 9
            hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
            if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
                return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            pass
    return info['rect_physical']


def bigju_get_monitors_physical():
    """所有显示器的物理像素矩形列表 [(l,t,r,b)]；失败回退主屏。"""
    if platform.system() != 'Windows':
        return []
    out = []
    try:
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(_BIGJU_RECT), ctypes.c_long)

        def _cb(hmon, hdc, lprc, data):
            r = lprc.contents
            out.append((r.left, r.top, r.right, r.bottom))
            return 1

        ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    except Exception:
        out = []
    if not out:
        try:
            u = ctypes.windll.user32
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
            out = [(0, 0, w, h)]
        except Exception:
            pass
    return out


def bigju_is_fullscreen(rect, monitors=None, margin=2):
    """窗口物理矩形是否几乎铺满某个显示器（全屏判定）。"""
    if not rect:
        return False
    l, t, r, b = rect
    w, h = r - l, b - t
    if monitors is None:
        monitors = bigju_get_monitors_physical()
    for ml, mt, mr, mb in monitors:
        if (abs(w - (mr - ml)) <= margin and abs(h - (mb - mt)) <= margin
                and abs(l - ml) <= margin and abs(t - mt) <= margin):
            return True
    return False


def bigju_is_maximized(rect, monitors=None, margin=2):
    """物理矩形是否贴满某显示器的左右上三边（最大化窗口判定）。

    最大化窗口 top 通常为 0，脚底贴上去会把整只猫顶出屏幕，所以 V0.04
    默认把它列为不合格目标；真正全屏仍由 bigju_is_fullscreen 排除。
    """
    if not rect:
        return False
    l, t, r, b = rect
    if monitors is None:
        monitors = bigju_get_monitors_physical()
    for ml, mt, mr, mb in monitors:
        if (l <= ml + margin and t <= mt + margin
                and r >= mr - margin and b > mt + 100
                and (r - l) >= (mr - ml) - margin):
            return True
    return False


def bigju_enum_top_windows():
    """按 Z 序枚举顶层窗口句柄（越靠前越靠上）；非 Windows 返回空列表。"""
    if platform.system() != 'Windows':
        return []
    out = []
    try:
        ENUMWINDOWSPROC = ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, lparam):
            h = int(hwnd or 0)
            if h:
                out.append(h)
            return True

        ctypes.windll.user32.EnumWindows(ENUMWINDOWSPROC(_cb), 0)
    except Exception:
        return []
    return out


def bigju_rect_on_screen_ratio(rect, monitors, min_ratio=0.6):
    """窗口矩形四个角落在任意显示器内的比例；透明浮层/畸形跨屏窗口会偏低。

    用于排除「dsh-pet 桌宠」这类超出屏幕底部的透明浮层：猫趴在它的
    「上沿」时视觉上悬在半空，看着像没落到任何真实窗口上。
    """
    if not rect or not monitors:
        return 0.0
    l, t, r, b = rect
    corners = ((l, t), (r, t), (l, b), (r, b))
    inside = sum(1 for x, y in corners
                 if bigju_find_monitor_index(x, y, monitors) is not None)
    return inside / 4.0


def _bigju_perch_candidate(info, cfg, own, monitors, read_window):
    """对单个窗口做统一过滤；合格时补全 DWM 可见矩形后返回。"""
    if not info:
        return None
    if info.get('pid') == own:
        return None
    if (info.get('cls') or '') in (cfg.get('exclude_classes') or []):
        return None
    if (info.get('title') or '') in (cfg.get('exclude_titles') or []):
        return None
    if not info.get('visible') or info.get('minimized'):
        return None
    hwnd = info.get('hwnd')
    rect = bigju_get_visible_rect(hwnd) if read_window is None else info.get('rect_physical')
    if not rect:
        return None
    if rect[2] - rect[0] < 100 or rect[3] - rect[1] < 80:
        return None
    # V0.07：窗口必须基本落在真实屏幕内，排除超出屏底的透明浮层/畸形窗口，
    # 否则猫会趴在「看不见的上沿」上，视觉上就是悬在半空。
    on_ratio = cfg.get('min_on_screen_ratio', 0.6)
    try:
        on_ratio = float(on_ratio)
    except Exception:
        on_ratio = 0.6
    if on_ratio > 0 and bigju_rect_on_screen_ratio(rect, monitors) < on_ratio:
        return None
    fs = cfg.get('fullscreen') or {}
    if fs.get('exclude', True) and bigju_is_fullscreen(
            rect, monitors, int(fs.get('margin_px', 2))):
        return None
    mx = cfg.get('maximized') or {}
    if mx.get('exclude', True) and bigju_is_maximized(
            rect, monitors, int(mx.get('margin_px', 2))):
        return None
    info = dict(info)
    info['rect_physical'] = rect
    return info


def bigju_pick_perch_target(cfg, own_pid=None, read_window=None, monitors=None,
                            enum_windows=None, exclude_hwnds=None, validator=None):
    """挑选趴窗沿目标：前台优先；前台不合格时按 Z 序找下一个可见窗口。

    纯逻辑函数：read_window / monitors / enum_windows 可注入做离屏测试。
    返回 dict 含 hwnd/pid/cls/title/rect_physical(物理像素)。
    """
    cfg = cfg or {}
    reader = read_window or bigju_read_window
    own = os.getpid() if own_pid is None else own_pid
    if monitors is None:
        monitors = bigju_get_monitors_physical()

    hwnds = []
    fg = bigju_get_foreground_hwnd()
    if fg:
        hwnds.append(fg)
    enum = enum_windows
    if enum is None and cfg.get('scan_visible_windows', True) and platform.system() == 'Windows':
        enum = bigju_enum_top_windows
    if enum is not None:
        try:
            for h in enum() or []:
                h = int(h or 0)
                if h and h not in hwnds:
                    hwnds.append(h)
        except Exception:
            pass
    skip = set(int(h or 0) for h in (exclude_hwnds or []))
    hwnds = [h for h in hwnds if h not in skip]
    if not hwnds:
        return None

    best = None
    for z, hwnd in enumerate(hwnds):
        info = _bigju_perch_candidate(reader(hwnd), cfg, own, monitors, read_window)
        if not info:
            continue
        if validator is not None and not validator(info):
            continue
        info['_z_order'] = z
        info['_foreground'] = (z == 0 and hwnd == fg)
        # 前台窗口始终优先；其余窗口按 Z 序（越靠上越优先）。
        if best is None or (not info['_foreground'] and best['_foreground']):
            best = info
    return best


def bigju_find_monitor_index(px, py, monitors):
    """点 (px,py) 落在哪个物理显示器；找不到返回 None。"""
    for i, (l, t, r, b) in enumerate(monitors or []):
        if l <= px <= r and t <= py <= b:
            return i
    return None


def bigju_match_logical_screen(monitor, screens_logical):
    """按中心点最近原则，把物理显示器匹配到 Qt 逻辑屏索引。"""
    if not screens_logical:
        return None
    ml, mt, mr, mb = monitor
    cx, cy = (ml + mr) / 2.0, (mt + mb) / 2.0
    best, bestd = None, None
    for i, (sl, st, sw, sh) in enumerate(screens_logical):
        d = (cx - (sl + sw / 2.0)) ** 2 + (cy - (st + sh / 2.0)) ** 2
        if bestd is None or d < bestd:
            bestd, best = d, i
    return best


def bigju_physical_to_logical(px, py, monitors, screens_logical):
    """物理像素点 → Qt 逻辑坐标。

    不用全局 /ratio：按所在物理屏的相对比例映射到对应 Qt 逻辑屏，
    这样多屏不同缩放、副屏原点偏移都能正确适配。
    """
    idx = bigju_find_monitor_index(px, py, monitors)
    if idx is None:
        return None
    mon = monitors[idx]
    li = bigju_match_logical_screen(mon, screens_logical)
    if li is None:
        return None
    ml, mt, mr, mb = mon
    sl, st, sw, sh = screens_logical[li]
    if mr == ml or mb == mt:
        return None
    relx = (px - ml) / float(mr - ml)
    rely = (py - mt) / float(mb - mt)
    return (sl + relx * sw, st + rely * sh)


def bigju_is_window(hwnd):
    """句柄是否仍指向有效窗口（窗口被关闭时返回 False）。"""
    if not hwnd or platform.system() != 'Windows':
        return False
    try:
        return bool(ctypes.windll.user32.IsWindow(hwnd))
    except Exception:
        return False
