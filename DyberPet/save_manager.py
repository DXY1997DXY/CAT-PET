#coding:utf-8
"""存档位（存档槽）的底层操作：不碰 Qt，能被 build/test_save_stub.py 直接调。

设计约束（都是这仓库里踩过的坑）：
  * 路径一律由调用方给绝对路径或从 settings.BASEDIR 取，绝不用 CWD 相对路径
    （conf.py 与 settings.py 各有一份 configdir，非打包版 conf.py 那份是相对的）。
  * data\\ 是「整目录覆盖更新」的单位（见 更新方法.txt），所以存档位不能放在 data\\ 里，
    否则一次升级就把用户存档覆盖了 —— 这里放程序目录下的 Saves\\。
  * 旧版把存档放在 文档/DyberPet/Saves，用户可能已经有一份：首次使用时复制过来（不删原件）。
  * 任何会覆盖当前进度的操作（读档、新游戏）之前，先写一份自动备份到 Saves\\safety，
    保留最近 SAFETY_KEEP 份。这是为了不再出现「升级把上午的养成弄丢」那种事故。
"""
import hashlib
import json
import os
import shutil
from datetime import datetime

# 游戏进度：读档要整组还原，只还原 pet_data 会让动作解锁/每日任务对不上
GAME_FILES = ('pet_data.json', 'act_data.json', 'task_data.json')
# 快照里额外带上应用设置与版本号，方便整体迁移到另一台机器
SNAPSHOT_FILES = GAME_FILES + ('settings.json', 'version')

SAFETY_DIRNAME = 'safety'
SAFETY_KEEP = 10
SAFETY_TITLE = '自动备份'


# ---------------------------------------------------------------- 路径

def base_dir():
    """程序目录（打包版 = exe 所在目录，源码版 = src\\bigju_v002）。"""
    from DyberPet import settings as _s
    return os.path.abspath(_s.BASEDIR or os.getcwd())


def live_data_dir():
    return os.path.join(base_dir(), 'data')


def saves_root():
    """存档位根目录：程序目录下的 Saves\\。首次使用时把旧的 文档/DyberPet/Saves 复制过来。"""
    root = os.path.join(base_dir(), 'Saves')
    if not os.path.isdir(root):
        old = _legacy_root()
        if old and os.path.isdir(old):
            try:
                shutil.copytree(old, root)
            except OSError:
                os.makedirs(root, exist_ok=True)
        else:
            os.makedirs(root, exist_ok=True)
    return root


def _legacy_root():
    try:
        from PySide6.QtCore import QStandardPaths
        doc = QStandardPaths.locate(QStandardPaths.DocumentsLocation, '',
                                    QStandardPaths.LocateDirectory)
    except Exception:
        doc = ''
    if not doc:
        return ''
    return os.path.normpath(os.path.join(doc, 'DyberPet', 'Saves'))


def slot_dir(index):
    return os.path.normpath(os.path.join(saves_root(), str(index)))


def safety_root():
    return os.path.join(saves_root(), SAFETY_DIRNAME)


def stamp():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------- 读写与校验

def file_md5(path):
    with open(path, 'rb') as f:
        return hashlib.md5(f.read()).hexdigest()


def copy_files(src_dir, dst_dir, files):
    """把 files 从 src 复制到 dst 并逐个 MD5 复核。返回 0 成功 / 1 缺文件 / 2 校验不符。"""
    os.makedirs(dst_dir, exist_ok=True)
    for name in files:
        src = os.path.join(src_dir, name)
        if not os.path.isfile(src):
            return 1
        dst = os.path.join(dst_dir, name)
        shutil.copyfile(src, dst)
    for name in files:
        src = os.path.join(src_dir, name)
        dst = os.path.join(dst_dir, name)
        if not os.path.isfile(dst):
            return 1
        if file_md5(src) != file_md5(dst):
            return 2
    return 0


def snapshot(dst_dir, title, src_dir=None, files=SNAPSHOT_FILES):
    """把当前进度快照到 dst_dir，并写 info.txt（存档位卡片按它显示标题/角色）。"""
    src_dir = src_dir or live_data_dir()
    code = copy_files(src_dir, dst_dir, files)
    if code == 0:
        with open(os.path.join(dst_dir, 'info.txt'), 'w', encoding='utf-8') as f:
            f.write('%s\n%s' % (_current_pet(src_dir, files), title))
    return code


def _current_pet(src_dir, files):
    """info.txt 第一行要写角色文件夹名：从 pet_data.json 的键里取当前角色不可靠
    （一份存档可能含多个角色），这里按 settings.default_pet 读，读不到退回唯一键。"""
    try:
        data = json.load(open(os.path.join(src_dir, 'pet_data.json'), encoding='utf-8'))
        keys = [k for k in data.keys() if isinstance(data[k], dict)]
        if len(keys) == 1:
            return keys[0]
    except Exception:
        pass
    try:
        from DyberPet import settings as _s
        return _s.default_pet
    except Exception:
        return keys[0] if keys else ''


def restore(save_dir, files=GAME_FILES, dst_dir=None):
    """把存档位里的进度写回 data\\。只复制文件；内存里的对象由调用方刷新。"""
    dst_dir = dst_dir or live_data_dir()
    present = [f for f in files if os.path.isfile(os.path.join(save_dir, f))]
    if not present:
        return 1
    return copy_files(save_dir, dst_dir, present)


# ---------------------------------------------------------------- 自动备份

def safety_snapshot(src_dir=None, keep=SAFETY_KEEP):
    """覆盖当前进度之前先留一份。返回 (快照目录, 状态码)。"""
    dst = os.path.join(safety_root(), datetime.now().strftime('%Y-%m-%d-%H-%M-%S'))
    n = 0
    while os.path.exists(dst):          # 同一秒内连续操作时加后缀，别互相覆盖
        n += 1
        dst = dst + '_' + str(n)
    code = snapshot(dst, SAFETY_TITLE, src_dir=src_dir, files=SNAPSHOT_FILES)
    prune_safety(keep)
    return dst, code


def prune_safety(keep=SAFETY_KEEP):
    """只保留最近 keep 份自动备份，返回删掉的目录名。"""
    root = safety_root()
    os.makedirs(root, exist_ok=True)
    entries = sorted([d for d in os.listdir(root)
                      if os.path.isdir(os.path.join(root, d))])
    removed = []
    for d in entries[:-keep] if keep > 0 else entries:
        try:
            shutil.rmtree(os.path.join(root, d))
            removed.append(d)
        except OSError:
            pass
    return removed


def delete_tree(path):
    """删掉一个存档位（或其中一份快照）。返回是否成功。"""
    try:
        shutil.rmtree(path)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 读存档位

def child_dirs(path):
    if not os.path.isdir(path):
        return []
    return sorted([d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))])


def slot_history(index):
    """某个存档位里的历次快照（按编号，最后一个最新）。"""
    names = []
    for d in child_dirs(slot_dir(index)):
        try:
            names.append(int(d))
        except ValueError:
            continue
    return sorted(names)


def latest_save(index):
    hist = slot_history(index)
    return os.path.join(slot_dir(index), str(hist[-1])) if hist else None


def read_meta(save_dir):
    """读一份存档的展示信息；文件不全或格式不对返回 None（卡片就当空位）。"""
    info_file = os.path.join(save_dir, 'info.txt')
    pet_file = os.path.join(save_dir, 'pet_data.json')
    if not (os.path.isfile(info_file) and os.path.isfile(pet_file)):
        return None
    try:
        lines = [l.strip() for l in open(info_file, encoding='utf-8') if l.strip()]
        if len(lines) < 2:
            return None
        pet, title = lines[0], lines[1]
        data = json.load(open(pet_file, encoding='utf-8'))
        if 'HP' in data:                      # 老格式（单角色一份）
            entry = data
        else:
            entry = data.get(pet, {})
        if not isinstance(entry, dict) or 'FV_lvl' not in entry:
            return None
        items = entry.get('items', {}) or {}
        return {
            'pet': pet,
            'title': title,
            'days': entry.get('days', 0),
            'fv_lvl': entry.get('FV_lvl', 0),
            'fv': entry.get('FV', 0),
            'hp': entry.get('HP', -1),
            'hp_tier': entry.get('HP_tier', 3),
            'coins': entry.get('coins', 0),
            'fv_ver': entry.get('fv_sys_ver', 'v1'),
            'items': len(items),
            'has_act': os.path.isfile(os.path.join(save_dir, 'act_data.json')),
            'has_task': os.path.isfile(os.path.join(save_dir, 'task_data.json')),
        }
    except (OSError, ValueError):
        return None
