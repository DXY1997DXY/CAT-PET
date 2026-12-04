import re
import json
import glob
import time
import os.path
from datetime import datetime, timedelta
from sys import platform
from DyberPet.utils import text_wrap, get_child_folder

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

from .utils import get_file_time, find_dir_with_subdir, convert_fv_versions

if platform == 'win32':
    basedir = ''
else:
    #from pathlib import Path
    basedir = os.path.dirname(__file__) #Path(os.path.dirname(__file__))
    #basedir = basedir.parent
    basedir = basedir.replace('\\','/')
    basedir = '/'.join(basedir.split('/')[:-1])


if platform == 'linux':
    configdir = os.path.dirname(os.environ['HOME']+'/.config/DyberPet/DyberPet')
else:
    configdir = basedir

num_hp_states = 4
# Copied from settings.py
LVL_BAR_V1 = [20, 120, 300, 600, 1200, 1800, 2400, 3200]
LVL_BAR = [20] + [120]*200

# 旧食品硬删后的存档折算价：引擎折旧率 0.75 × 旧买价。
# 第一批（V0.03）：汉堡/薯条/果酱 100→75，炸鸡 150→112。
# 第二批（本次）：沙丁鱼 60→45，鳕鱼 85→64，金枪鱼 90→68。
# 只在老存档里还留着这些键时生效，折算后立刻移除，重复启动不会重复发币。
LEGACY_FOOD_REFUND = {
    '汉堡': 75, '薯条': 75, '果酱': 75, '炸鸡': 112,
    '沙丁鱼': 45, '鳕鱼': 64, '金枪鱼': 68,
}


# ---------------------------------------------------------------------------
# 大橘 V0.03：混合解锁规则
# 旧版只有 fv_lock（好感等级）一种门槛；现在食品可以分别用
#   level  : 好感等级 FV_lvl
#   fv     : 好感度数值 FV（不升到下一级也能解锁）
#   feed   : 喂过上一级食品 N 次（计数写在存档 feed_counts）
#   mystery: 神秘赠礼专属，永不进普通商店
# fv_lock 字段保留为「展示用阶梯序号」，旧代码排序/掉落仍兼容。
# ---------------------------------------------------------------------------
def bigju_unlock_rule(item_config):
    rule = (item_config or {}).get('unlock') if isinstance(item_config, dict) else None
    if isinstance(rule, dict) and rule.get('type') in ('none', 'level', 'fv', 'feed', 'mystery'):
        return rule
    return {'type': 'level', 'value': int((item_config or {}).get('fv_lock', 0) or 0)}


def bigju_mystery_cost(item_config):
    """V0.08：神秘物品解锁后的购买价。未配置时返回一个极高的默认价（制造极大难度）。"""
    val = (item_config or {}).get('mystery_cost', 999999) if isinstance(item_config, dict) else 999999
    try:
        return max(1, int(val))
    except (TypeError, ValueError):
        return 999999


# ---------------------------------------------------------------------------
# 大橘 V0.08 初始状态：新手大礼包（待领取）
# 新存档背包为空，礼包以「待领取」状态记录在 newbie_gift，用户主动领取后
# 才把物品放进背包。食品赠品永久保留（正常消耗、售卖会减少）；收藏类道具
# 从领取瞬间起 2 小时内保留，到期自动从背包移除，之后恢复原有解锁条件。
# ---------------------------------------------------------------------------
NEWBIE_GIFT_SECONDS = 2 * 60 * 60
# V0.09：新手礼包按「版本」限定，每个版本只提示一次、只领取一次；
# 领取后写入 claimed_version，之后任何版本都不再赠送。
NEWBIE_GIFT_VERSION = 'beta-v0.09'
_NEWBIE_CATALOG_CACHE = None


def bigju_newbie_gift_catalog():
    """返回 (食品名列表, 限时道具名列表)；配置读取失败时返回空清单。"""
    global _NEWBIE_CATALOG_CACHE
    if _NEWBIE_CATALOG_CACHE is not None:
        return _NEWBIE_CATALOG_CACHE
    food, timed = [], []
    try:
        path = os.path.join(basedir, 'res/items/Default/items_config.json')
        with open(path, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        for name, item in cfg.items():
            if not isinstance(item, dict) or item.get('type') in ('coin', 'scene_state'):
                continue
            if item.get('mystery') or bigju_unlock_rule(item).get('type') == 'mystery':
                continue
            try:
                cost = int(item.get('cost', -1) or -1)
            except (TypeError, ValueError):
                continue
            if cost <= 0:
                continue
            if item.get('type') == 'collection':
                timed.append(name)
            else:
                food.append(name)
    except Exception:
        pass
    _NEWBIE_CATALOG_CACHE = (food, timed)
    return _NEWBIE_CATALOG_CACHE


def newbie_gift_claim_path():
    """更新完成后的领取提示标记：更新器写入，启动检测后弹出领取弹窗并删除。"""
    return os.path.join(basedir, 'data', 'bigju_newbie_gift_pending.json')


def newbie_gift_pending():
    """是否存在「更新完成后提醒领取礼包」标记。"""
    try:
        return os.path.isfile(newbie_gift_claim_path())
    except Exception:
        return False


def mark_newbie_gift_pending():
    try:
        path = newbie_gift_claim_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'pending': True}, fh, ensure_ascii=False)
        return True
    except Exception:
        return False


def clear_newbie_gift_pending():
    try:
        path = newbie_gift_claim_path()
        if os.path.isfile(path):
            os.remove(path)
    except Exception:
        pass


def newbie_gift_claimed(pet_data=None):
    """礼包是否已领取；兼容 PetData 对象 / newbie_gift 字典 / 旧存档 started_at。"""
    gift = pet_data
    if gift is None:
        return False
    if not isinstance(gift, dict):
        gift = getattr(pet_data, 'newbie_gift', None)
    if not isinstance(gift, dict):
        return False
    if gift.get('claimed') is True:
        return True
    return bool(gift.get('started_at'))


def _gift_dict(pet_data):
    """取礼包数据：优先读存档里的权威字典，避免内存属性过期。"""
    if isinstance(pet_data, dict):
        return pet_data
    if pet_data is None:
        return None
    try:
        all_data = getattr(pet_data, 'allData_params', None) or {}
        current = getattr(pet_data, 'current_pet', None)
        entry = all_data.get(current) if current else None
        if isinstance(entry, dict) and isinstance(entry.get('newbie_gift'), dict):
            return entry['newbie_gift']
    except Exception:
        pass
    return getattr(pet_data, 'newbie_gift', None)


def newbie_gift_claimed_version(pet_data=None):
    """领取礼包时写入的版本标记；旧存档没有该字段返回空字符串。"""
    gift = _gift_dict(pet_data)
    if not isinstance(gift, dict):
        return ''
    return str(gift.get('claimed_version') or '')


def newbie_gift_ever_claimed(pet_data=None):
    """是否已被「新版逻辑」领取过（有 claimed_version 即算，之后永久不再赠送）。"""
    return bool(newbie_gift_claimed_version(pet_data))


def newbie_gift_version_claimed(pet_data=None):
    """当前版本 NEWBIE_GIFT_VERSION 是否已领取过。"""
    return newbie_gift_claimed_version(pet_data) == NEWBIE_GIFT_VERSION


def newbie_gift_should_offer(pet_data=None):
    """本次运行是否应弹出领取窗。

    V0.09 规则：全新下载、或从旧版本（含旧逻辑已领过的存档）更新上来的用户，
    首次运行各弹一次；一旦领取就写入 claimed_version，之后任何版本都不再赠送、不再弹。
    """
    return not newbie_gift_ever_claimed(pet_data)


def bigju_gift_active(newbie_gift):
    """限时赠品是否仍在 2 小时有效期内。"""
    if not isinstance(newbie_gift, dict):
        return False
    try:
        started = float(newbie_gift.get('started_at') or time.time())
    except (TypeError, ValueError):
        return True
    return (time.time() - started) < NEWBIE_GIFT_SECONDS


def bigju_has_gift_unlock(item_config, pet_data=None):
    """背包内新手礼包是否允许绕过解锁条件使用（商店仍走正常解锁）。"""
    if not pet_data or not isinstance(item_config, dict):
        return False
    name = item_config.get('name')
    owned = getattr(pet_data, 'items', {}) or {}
    entry = owned.get(name)
    if isinstance(entry, (list, tuple)) and len(entry) > 1:
        qty = int(entry[1] or 0)
    elif isinstance(entry, int):
        qty = entry
    else:
        qty = 0
    if qty <= 0:
        return False
    gift = getattr(pet_data, 'newbie_gift', None)
    if not isinstance(gift, dict):
        all_data = getattr(pet_data, 'allData_params', None) or {}
        pet = getattr(pet_data, 'current_pet', None)
        entry = all_data.get(pet) if pet else None
        if isinstance(entry, dict) and isinstance(entry.get('newbie_gift'), dict):
            gift = entry['newbie_gift']
        else:
            gift = next((e['newbie_gift'] for e in all_data.values()
                         if isinstance(e, dict) and isinstance(e.get('newbie_gift'), dict)), {})
    gift = gift or {}
    if not newbie_gift_claimed(pet_data):
        return False
    if name in (gift.get('food') or []):
        return True
    timed = gift.get('timed') or {}
    if name in timed and int(timed.get(name) or 0) > 0 and bigju_gift_active(gift):
        return True
    return False


def bigju_is_unlocked(item_config, pet_data=None, pet_name=None):
    """统一解锁判定；pet_data 为 None 时只有无门槛物品返回 True。"""
    rule = bigju_unlock_rule(item_config)
    kind = rule.get('type')
    if kind == 'none':
        return True
    if pet_data is None:
        return False
    if kind == 'mystery':
        # 神秘物品：收到过或喂过就算「已解锁」（仅用于展示，仍不可购买）
        owned = getattr(pet_data, 'items', {}) or {}
        counts = getattr(pet_data, 'feed_counts', {}) or {}
        name = (item_config or {}).get('name', '')
        return name in owned or name in counts
    if pet_name and (item_config or {}).get('pet_limit'):
        if pet_name not in item_config['pet_limit']:
            return False
    try:
        if kind == 'level':
            return int(getattr(pet_data, 'fv_lvl', 0) or 0) >= int(rule.get('value', 0))
        if kind == 'fv':
            # v2 每级好感度上限 120、升级后当前进度归零；门槛按累计好感度判定，
            # 否则「好感度达到 320」这类旧文案在新系统里永远无法达成。
            fv_now = int(getattr(pet_data, 'fv', 0) or 0)
            fv_lvl = int(getattr(pet_data, 'fv_lvl', 0) or 0)
            cumulative = fv_now + sum(LVL_BAR[:min(fv_lvl, len(LVL_BAR))])
            return cumulative >= int(rule.get('value', 0))
        if kind == 'feed':
            counts = getattr(pet_data, 'feed_counts', None) or {}
            return int(counts.get(rule.get('food'), 0) or 0) >= int(rule.get('value', 0))
    except Exception:
        return False
    return True


def bigju_unlock_text(item_config):
    """给用户看的解锁条件文案（未解锁卡片本身不显示，仅供属性卡）。"""
    rule = bigju_unlock_rule(item_config)
    kind = rule.get('type')
    value = rule.get('value', 0)
    if kind == 'none':
        return '初始解锁'
    if kind == 'level':
        return '好感等级 Lv.%d' % int(value)
    if kind == 'fv':
        return '好感度达到 %d' % int(value)
    if kind == 'feed':
        return '喂 %s %d 次' % (rule.get('food', ''), int(value))
    if kind == 'mystery':
        return '先获得一次神秘赠礼，之后可用 %s 猫币高价购买' % f"{bigju_mystery_cost(item_config):,}"
    return '未知条件'

class PetConfig:
    """
    宠物配置
    """

    def __init__(self):

        self.petname = None
        self.width = 128
        self.height = 128
        self.scale = 1.0

        self.refresh = 5
        self.interact_speed = 0.02
        self.dropspeed = 1.0
        #self.gravity = 4.0

        self.default = None
        self.up = None
        self.down = None
        self.left = None
        self.right = None
        self.drag = None
        self.fall = None
        self.on_floor = None
        self.focus = None
        self.patpat = None
        #self.subpet = []
        self.act_dict = {}
        self.random_act = []
        self.act_prob = []
        self.act_name = []
        self.act_type = []
        self.act_sound = []
        #self.mouseDecor = {}
        self.accessory_act = {}
        self.acc_name = []
        self.custom_act = {}

        #self.hp_interval = 15
        #self.fv_interval = 15

        self.item_favorite = []
        self.item_dislike = []


    @classmethod
    def init_config(cls, pet_name: str, pic_dict: dict):

        path = os.path.join(basedir, 'res/role/{}/pet_conf.json'.format(pet_name))
        with open(path, 'r', encoding='UTF-8') as f:
            o = PetConfig()
            conf_params = json.load(f)

            o.petname = pet_name
            o.scale = conf_params.get('scale', 1.0)
            o.width = conf_params.get('width', 128) * o.scale
            o.height = conf_params.get('height', 128) * o.scale

            o.refresh = conf_params.get('refresh', 5)
            o.interact_speed = conf_params.get('interact_speed', 0.02) * 1000
            o.dropspeed = conf_params.get('dropspeed', 1.0) #not needed in v0.15+
            #o.gravity = conf_params.get('gravity', 4.0)

            # 
            # 初始化所有动作
            act_path = os.path.join(basedir, 'res/role/{}/act_conf.json'.format(pet_name))
            act_conf = dict(json.load(open(act_path, 'r', encoding='UTF-8')))
            act_dict = {}
            #with open(act_path, 'r', encoding='UTF-8') as f:
            act_dict = {k: Act.init_act(v, pic_dict, o.scale, pet_name, 'role', k) for k, v in act_conf.items()}
            # 大橘 fix(2026-11-24)：追鼠标专用奔跑动作。
            # 原始 run_l/run_r 共 176 帧，含起跑(0-52)、稳定奔跑(56-124)、收尾(128-175)。
            # 追鼠标会反复 force 动作，每次从第 0 帧重播 → 视觉上一直闪过起跑/收尾段。
            # 这里派生只含稳定段的动作，用独立动作名；配饰贴合点也已按同段坐标派生。
            for _src, _dst in (('run_left', 'run_left_chase'), ('run_right', 'run_right_chase')):
                _base = act_dict.get(_src)
                if _base is not None and len(_base.images) > 124:
                    act_dict[_dst] = Act(
                        list(_base.images[56:125]),  # 56..124 稳定奔跑段（69 帧）
                        _dst, _base.act_num, _base.need_move, _base.direction,
                        _base.frame_move, _base.frame_refresh, _base.anchor)
                    # 追鼠标段有自己的帧数组，act_name 必须是新名，否则配饰按旧名取到 176 长度数组会错位
                    act_dict[_dst].act_name = _dst
            o.act_dict = act_dict
            # 载入默认动作
            o.default = act_dict[conf_params['default']]
            o.up = act_dict[conf_params.get('up', 'default')]
            o.down = act_dict[conf_params.get('down', 'default')]
            o.left = act_dict[conf_params.get('left', 'default')]
            o.right = act_dict[conf_params.get('right', 'default')]
            o.drag = act_dict[conf_params['drag']]
            o.fall = act_dict[conf_params['fall']]
            o.prefall = act_dict[conf_params.get('prefall','fall')]
            o.on_floor = act_dict[conf_params.get('on_floor', 'default')]
            o.focus = act_dict[conf_params['focus']] if 'focus' in conf_params.keys() else None

            pat_conf = conf_params.get('patpat', 'default')
            if isinstance(pat_conf, str):
                # only a single action defined for pat
                pat_conf = dict([(i,pat_conf) for i in range(num_hp_states)])
            elif isinstance(pat_conf, dict):
                # pat animation defined separately for each HP tier
                pat_conf = fill_missing_hptier(pat_conf)
            else:
                # in case anything unexpected happens
                pat_conf = dict([(i, 'default') for i in range(num_hp_states)])

            o.patpat = dict([(i, act_dict[pat_conf[i]]) for i in range(num_hp_states)])

            # subpet now is independent from character
            '''
            subpet = conf_params.get('subpet', {})
            for name in subpet:
                subpet[name]['fv_lock'] = subpet[name].get('fv_lock',0)

            o.subpet = subpet
            '''

            
            # 初始化随机动作
            random_act = []
            act_prob = []
            act_name = []
            act_type = []
            act_sound = []

            for act_array in conf_params['random_act']:
                random_act.append([act_dict[act] for act in act_array['act_list']])
                act_prob.append(act_array.get('act_prob', 0.2))
                act_name.append(act_array.get('name', None))
                act_type.append(act_array.get('act_type', [2,1]))
                act_sound.append(act_array.get('sound', []))

            o.random_act = random_act
            if sum(act_prob) == 0:
                o.act_prob = [0] * len(act_prob)
            else:
                o.act_prob = [i/sum(act_prob) for i in act_prob]
            o.act_name = act_name
            o.act_type = act_type
            o.act_sound = act_sound


            # 初始化组件动作
            accessory_act = {}
            acc_name = []
            
            for acc_array in conf_params.get("accessory_act", []):
                act_list = [act_dict[act] for act in acc_array['act_list']]
                acc_list = [act_dict[act] for act in acc_array['acc_list']]
                acc_array['act_list'] = act_list
                acc_array['acc_list'] = acc_list
                acc_array['anchor'] = [i*o.scale for i in acc_array.get('anchor', [0,0])]
                acc_array['sound'] = acc_array.get('sound', [])

                accessory_act[acc_array['name']] = acc_array
                acc_name.append(acc_array['name'])

            o.accessory_act = accessory_act
            o.acc_name = acc_name

            o.custom_act = {}

            # 如果是附属宠物 其和主宠物之间的交互 - v0.3.3 subpet loading switched to another method
            #o.main_interact = conf_params.get("main_interact", {})

            o.item_favorite = conf_params.get('item_favorite', {})
            o.item_dislike = conf_params.get('item_dislike', {})
            

            # 对话列表
            msg_file = os.path.join(basedir, 'res/role/{}/msg_conf.json'.format(pet_name))
            if os.path.isfile(msg_file):
                msg_data = dict(json.load(open(msg_file, 'r', encoding='UTF-8')))

                msg_dict = conf_params.get("msg_dict", {})
                for msg in msg_dict.keys():
                    msg_dict[msg] = msg_data[msg_dict[msg]]

                o.msg_dict = msg_dict
            else:
                o.msg_dict = {}

            # 金币自定义
            if conf_params.get('coin_config', {}):
                coin_config = conf_params.get('coin_config', {})
                coin_name_dict = coin_config.get('name', {})
                coin_name_dict['default'] = 'Coin'

                if coin_config.get('image', None):
                    img_path = os.path.join(basedir, f'res/role/{pet_name}', coin_config['image'])
                    image = _load_item_img(img_path)
                else:
                    image = None
                o.coin_config = {'name':coin_name_dict, 'image':image}
            else:
                o.coin_config = {}

            return o

    @classmethod
    def init_sys(cls, pic_dict: dict):
        path = os.path.join(basedir, 'res/role/sys/sys_conf.json')
        with open(path, 'r', encoding='UTF-8') as f:
            o = PetConfig()
            conf_params = json.load(f)

            o.petname = 'sys'
            o.scale = conf_params.get('scale', 1.0)
            #o.width = conf_params.get('width', 128) * o.scale
            #o.height = conf_params.get('height', 128) * o.scale

            # 
            # 初始化所有动作
            act_path = os.path.join(basedir, 'res/role/sys/act_conf.json')
            act_conf = dict(json.load(open(act_path, 'r', encoding='UTF-8')))
            act_dict = {}
            act_dict = {k: Act.init_act(v, pic_dict, o.scale, 'sys', 'role', k) for k, v in act_conf.items()}

            # 初始化组件动作
            accessory_act = {}
            acc_name = []
            
            for acc_array in conf_params.get("accessory_act", []):
                act_list = [act_dict[act] for act in acc_array['act_list']]
                acc_list = [act_dict[act] for act in acc_array['acc_list']]
                acc_array['act_list'] = act_list
                acc_array['acc_list'] = acc_list
                acc_array['anchor'] = [i*o.scale for i in acc_array['anchor']]
                accessory_act[acc_array['name']] = acc_array
                acc_name.append(acc_array['name'])

            o.accessory_act = accessory_act
            o.acc_name = acc_name

            # 鼠标挂件 - 暂时搁置
            '''
            mouseDecor = {}
            for Decor_array in conf_params.get("mouseDecor", []):
                Decor_array['default'] = [act_dict[act] for act in Decor_array['default']]
                Decor_array['click'] = [act_dict[act] for act in Decor_array['click']]
                #Decor_array['anchor'] = [i*o.scale for i in Decor_array['anchor']]
                mouseDecor[Decor_array['name']] = Decor_array

            o.mouseDecor = mouseDecor
            '''

            return o

    @classmethod
    def init_subpet(cls, pet_name: str, pic_dict: dict):

        path = os.path.join(basedir, 'res/pet/{}/pet_conf.json'.format(pet_name))
        with open(path, 'r', encoding='UTF-8') as f:
            o = PetConfig()
            conf_params = json.load(f)

            o.petname = pet_name
            o.scale = conf_params.get('scale', 1.0)
            o.width = conf_params.get('width', 128) * o.scale
            o.height = conf_params.get('height', 128) * o.scale
            o.interact_speed = conf_params.get('interact_speed', 0.02) * 1000

            # 初始化所有动作
            act_path = os.path.join(basedir, 'res/pet/{}/act_conf.json'.format(pet_name))
            act_conf = dict(json.load(open(act_path, 'r', encoding='UTF-8')))
            act_dict = {}
            act_dict = {k: Act.init_act(v, pic_dict, o.scale, pet_name, 'pet', k) for k, v in act_conf.items()}

            # 载入默认动作
            o.default = act_dict[conf_params['default']]
            o.up = act_dict[conf_params.get('up', 'default')]
            o.down = act_dict[conf_params.get('down', 'default')]
            o.left = act_dict[conf_params.get('left', 'default')]
            o.right = act_dict[conf_params.get('right', 'default')]
            o.drag = act_dict[conf_params.get('drag', 'default')]
            o.fall = act_dict[conf_params.get('fall', 'default')]
            prefall = conf_params.get('prefall', 'fall')
            o.prefall = act_dict.get(prefall, conf_params['default'])
            o.on_floor = act_dict[conf_params.get('on_floor', 'default')]

            pat_conf = conf_params.get('patpat', 'default')
            if isinstance(pat_conf, str):
                # only a single action defined for pat
                pat_conf = dict([(i,pat_conf) for i in range(num_hp_states)])
            elif isinstance(pat_conf, dict):
                # pat animation defined separately for each HP tier
                pat_conf = fill_missing_hptier(pat_conf)
            else:
                # in case anything unexpected happens
                pat_conf = dict([(i, 'default') for i in range(num_hp_states)])

            o.patpat = dict([(i, act_dict[pat_conf[i]]) for i in range(num_hp_states)])
            #o.patpat = act_dict[conf_params.get('patpat', 'default')]

            # Subpet position arguments
            o.follow_main_x = conf_params.get('follow_main_x', True)
            o.follow_main_y = conf_params.get('follow_main_y', False)
            o.anchor_to_main = conf_params.get('anchor_to_main', [])
            
            # Subpet Buff to chars - v0.3.4 moved to item_config
            # o.buff_dict = conf_params.get('buff', {})
         
            # 初始化随机动作
            random_act = []
            act_prob = []
            act_name = []
            act_type = []
            act_sound = []

            for act_array in conf_params['random_act']:
                random_act.append([act_dict[act] for act in act_array['act_list']])
                act_prob.append(act_array.get('act_prob', 0.2))
                act_name.append(act_array.get('name', None))
                act_type.append(act_array.get('act_type', [2,1]))
                act_sound.append(act_array.get('sound', []))

            o.random_act = random_act
            if sum(act_prob) == 0:
                o.act_prob = [0] * len(act_prob)
            else:
                o.act_prob = [i/sum(act_prob) for i in act_prob]
            o.act_name = act_name
            o.act_type = act_type
            o.act_sound = act_sound

            # 和主宠物之间的交互
            o.main_interact = conf_params.get("main_interact", {})

            return o



def fill_missing_hptier(pat_dict):
    pat_dict = dict([(int(k),v) for k,v in pat_dict.items()])
    full_dict = dict([(i, None) for i in range(num_hp_states)])
    full_dict.update(pat_dict)

    first_available_key = min(pat_dict.keys())

    for key in range(first_available_key - 1, -1, -1):
        full_dict[key] = full_dict[key + 1]

    for key in range(first_available_key, num_hp_states):
        if full_dict[key] is None:
            full_dict[key] = full_dict[key - 1]

    return full_dict



def CheckCharFiles(folder):
    """ Check if the character files (under res/role/NAME/) are able to run with no potential error """
    """
    Status Code
        0: Success
        1: pet_conf.json broken or not exist
        2: act_conf.json broken or not exist
        3: action missing "images" attribute
        4: image files missing
        5: default action missing in pet_conf.json
        6: action called by pet_conf.json is missing from act_conf.json
    """
    # Check pet_conf.json and act_conf.json
    try:
        path = os.path.join(folder, 'pet_conf.json')
        pet_conf = json.load(open(path, 'r', encoding='UTF-8'))
    except:
        return 1, None

    try:
        path = os.path.join(folder, 'act_conf.json')
        act_conf = json.load(open(path, 'r', encoding='UTF-8'))
    except:
        return 2, None

    # Check if actions are well-defined, and no missing image files
    error_action = []
    missing_imgs = []
    for action, actDic in act_conf.items():
        if "images" not in actDic.keys():
            error_action.append(action)
            continue
        else:
            images = actDic['images']
            img_dir = os.path.normpath(os.path.join(folder, f'action/{images}'))
            list_images = glob.glob(f'{img_dir}_*.png')
            pattern = re.compile(rf"^{re.escape(images)}_(\d+)\.png$")
            matching_idx = sorted(
                [pattern.match(os.path.basename(file)).group(1) for file in list_images if pattern.match(os.path.basename(file))],
                key=lambda x: int(x)
            )
            padding_width = len(matching_idx[0])
            m = int(matching_idx[0])
            n = int(matching_idx[-1])
            expected_indices = set(range(m, n + 1))
            current_indices = set([int(i) for i in matching_idx])
            missing_indices = expected_indices - current_indices
            missing_indices_padded = sorted(f"{idx:0{padding_width}}" for idx in missing_indices)
            imgMissed = [f'{img_dir}_{i}.png' for i in missing_indices_padded]
            if imgMissed == []:
                pass
            else:
                missing_imgs += imgMissed

    if error_action != []:
        return 3, error_action

    if missing_imgs != []:
        return 4, missing_imgs

    # Check if required actions exist
    reqAct = ['default','drag','fall']
    missAct = [i for i in reqAct if i not in pet_conf.keys()]
    if missAct != []:
        return 5, missAct

    # Check action in pet_conf.json are all defined in act_conf
    actionsKey = ["default", "up", "down", "left", "right", "drag", "fall", "on_floor"]
    actions = [pet_conf[i] for i in actionsKey if i in pet_conf.keys()]

    if "patpat" in pet_conf.keys():
        pat_conf = pet_conf["patpat"]
        if isinstance(pat_conf, str):
            actions.append(pat_conf)
        elif isinstance(pat_conf, dict):
            actions += list(pat_conf.values())

    random_act = pet_conf.get("random_act",[])
    for rndAct in random_act:
        actions += rndAct.get("act_list",[])

    accessory_act = pet_conf.get("accessory_act",[])
    for accAct in accessory_act:
        actions += accAct.get("act_list",[])
        actions += accAct.get("acc_list",[])

    missingActions = [i for i in actions if i not in act_conf.keys()]
    if missingActions != []:
        return 6, missingActions
    
    # Check character items if any
    itemFolder = os.path.join(folder, 'items')
    if os.path.exists(itemFolder):
        statCode, errorList = checkItemMOD(itemFolder)
        if statCode:
            statCode += 6
            return statCode, errorList

    return 0, None




class Act:
    def __init__(self, images=(), act_name=None, act_num=1, need_move=False, direction=None, frame_move=10, frame_refresh=0.04, anchor=[0,0]):
        """
        动作
        :param images: 动作图像
        :param act_num 动作执行次数
        :param need_move: 是否需要移动
        :param direction: 移动方向
        :param frame_move 单帧移动距离
        :param frame_refresh 单帧刷新时间
        """
        self.images = images
        self.act_name = act_name
        self.act_num = act_num
        self.need_move = need_move
        self.direction = direction
        self.frame_move = frame_move
        self.frame_refresh = frame_refresh
        self.anchor = anchor

    @classmethod
    def init_act(cls, conf_param, pic_dict, scale, pet_name, resFolder='role', act_name=None):

        images = conf_param['images']
        img_dir = os.path.join(basedir, 'res/{}/{}/action'.format(resFolder, pet_name))
        list_images = glob.glob(f'{img_dir}/{images}_*.png')
        pattern = re.compile(rf"^{re.escape(images)}_(\d+)\.png$")
        matching_idx = sorted(
            [pattern.match(os.path.basename(file)).group(1) for file in list_images if pattern.match(os.path.basename(file))],
            key=lambda x: int(x)
        )
        img = []
        for i in matching_idx:
            img.append(pic_dict["%s_%s"%(images, i)])

        if scale != 1:
            img = [i.scaled(int(i.width() * scale), 
                            int(i.height() * scale),
                            aspectMode=Qt.KeepAspectRatio,
                            mode=Qt.SmoothTransformation) for i in img]

        act_num = conf_param.get('act_num', 1)
        need_move = conf_param.get('need_move', False)
        direction = conf_param.get('direction', None)
        frame_move = conf_param.get('frame_move', 10) * scale
        frame_refresh = conf_param.get('frame_refresh', 0.5)
        anchor = conf_param.get('anchor', [0,0])
        return Act(img, act_name, act_num, need_move, direction, frame_move, frame_refresh, anchor)
    
    def customized_copy(self, start_idx, end_idx, num_rep):
        imgs = self.images * int(self.act_num)
        imgs = imgs[start_idx:end_idx]
        return Act(imgs, self.act_name, num_rep, self.need_move, self.direction, self.frame_move, self.frame_refresh, self.anchor)


def tran_idx_img(start_idx: int, end_idx: int, pic_dict: dict) -> list:
    """
    转化坐标与图像
    :param start_idx: 开始坐标
    :param end_idx: 结束坐标
    :param pic_dict: 图像dict
    :return: 一个动作所有的图片list
    """
    res = []
    for i in range(start_idx, end_idx + 1):
        res.append(pic_dict[str(i)])
    return res

class EmptyAct:
    def __init__(self, num_images, frame_refresh):
        self.images = [QPixmap()]
        self.act_name = None
        self.act_num = num_images
        self.need_move = False
        self.direction = None
        self.frame_move = 0
        self.frame_refresh = frame_refresh
        self.anchor = [0,0]



"""
Customized Animation:
-------------------------------------------------------------
"ACTNAME": {
    "act_type": "customized",
    "special_act": false,
    "unlocked": true,
    "in_playlist": true,
    "act_prob": 1.0,
    "status_type": [2, 1],
    "act_list": [["act2", 5, 16, 2], ["act3", 0, 20, 5]],
    "acc_list": [null, ["acc0", 0, 20, 5]],
    "anchor_list": [null, [-445,-501]]
}

-------------------------------------------------------------
act_list: List of List. Each List is a act defined in res/role/PETNAME/act_config.json
The elements are:
    - act name
    - act start img index
    - act end img index
    - number of repetition

Please note, start and end are not the original img file index!
It is already multiplied by `act_num`. For example,
This is an act defined in act_conf.json:
"shakehand": {
    "images": "sh",
    "act_num": 3,
    "frame_refresh": 0.06
}
And we have 4 images of sh_{}.png.
The index range of this act defined in data/act_data.json is: [0, 12]
And when users use it to define customized animation in the UI Panel, 
it makes sense to save and use the index data.

! This also means when design accessory animation, 
make sure the `frame_refresh` are the same for the set of act and acc.

-------------------------------------------------------------
Sometimes we have [60, 58] in the `act_list` and `acc_list`:
    - 60 means 60ms blank, not showing anything
    - 58 is the repetition
It is designed to keep act and acc at the same pace (synergic)

-------------------------------------------------------------
acc_list is defined similar to act_list, but keeps the accessory actions, which will be sent to QAccessory
anchor_list is the anchor of each accessory action
"""

class ActData:
    """
    Animation configuration data structure
    """

    def __init__(self, petsList):
        self.petsList = petsList
        self.current_pet = petsList[0]
        self.file_path = os.path.join(configdir, 'data/act_data.json')
        self.allAct_params = self.init_config()

    def init_config(self):
        if os.path.isfile(self.file_path):
            # Check file integrity
            try:
                allAct_params = json.load(open(self.file_path, 'r', encoding='UTF-8'))
                self.fileGood = True
            except:
                #File broken
                allAct_params = {}
                self.fileGood = False
        else:
            allAct_params = {}
            self.fileGood = True
        return allAct_params

    def init_actData(self, petname, hp_tier, fv_lvl):
        self.current_pet = petname
        if self.current_pet not in self.allAct_params.keys():
            # First open this char or never configured
            act_params = self.generate_config(self.current_pet, fv_lvl)
        else:
            act_params = self.allAct_params[self.current_pet]
            # Check if all animations are in act_conf (in case the character has benn updated with more animations)
            act_params = self._check_actlist(petname, act_params, fv_lvl)
        
        # Check FV lock
        act_params = self._check_fvlock(act_params, fv_lvl)
        self.allAct_params[self.current_pet] = act_params

        # Save init and updated config
        self.save_data()

    def reset_actData(self, petname, fv_lvl):
        """把某角色的动作配置回到初始（按 pet_conf 重新生成，解锁状态按新好感度等级算）。"""
        self.allAct_params.pop(petname, None)
        self.init_actData(petname, 3, fv_lvl)

    def _check_actlist(self, petname, act_params, fv_lvl):
        pet_conf_file = os.path.join(basedir, 'res/role/{}/pet_conf.json'.format(petname))
        pet_conf = json.load(open(pet_conf_file, 'r', encoding='UTF-8'))
        all_names_in_conf = []
        for act_conf in pet_conf.get('random_act', []):
            if act_conf['name'] not in act_params:
                act_params[act_conf['name']] = self._get_act_config(act_conf, 'random_act', fv_lvl)
            all_names_in_conf.append(act_conf['name'])

        for act_conf in pet_conf.get('accessory_act', []):
            if act_conf['name'] not in act_params:
                act_params[act_conf['name']] = self._get_act_config(act_conf, 'accessory_act', fv_lvl)
            all_names_in_conf.append(act_conf['name'])

        # remove act in act_params but not in pet_config (could be due to update to the character)
        act_params = {key: value for key, value in act_params.items() if key in all_names_in_conf or value['act_type']=='customized'}

        return act_params

    def _check_fvlock(self, act_params, fv_lvl):
        for actname in act_params.keys():
            if fv_lvl < act_params[actname]["status_type"][1]:
                act_params[actname]["unlocked"] = False
                act_params[actname]["in_playlist"] = False
            elif 0 <= act_params[actname]["status_type"][1] <= fv_lvl:
                if act_params[actname].get('special_act', False):
                    act_params[actname]["unlocked"] = True
                    act_params[actname]["in_playlist"] = False
                else:
                    act_params[actname]["unlocked"] = True
            else:
                act_params[actname]["unlocked"] = False
                act_params[actname]["in_playlist"] = False
        
        return act_params

    def save_data(self):
        with open(self.file_path, 'w', encoding='utf-8') as f:
            json.dump(self.allAct_params, f, ensure_ascii=False, indent=4, separators=(',', ':'))

    def generate_config(self, pet_name, fv_lvl):
        pet_conf_file = os.path.join(basedir, 'res/role', pet_name, 'pet_conf.json')
        pet_conf = json.load(open(pet_conf_file, 'r', encoding='UTF-8'))
        act_params = {}
        for actset in pet_conf.get("random_act", []):
            act_params[actset['name']] = self._get_act_config(actset, "random_act", fv_lvl)
        
        for accset in pet_conf.get("accessory_act", []):
            act_params[accset['name']] = self._get_act_config(accset, "accessory_act", fv_lvl)
        
        return act_params
    
    def _get_act_config(self, actset, act_type, fv_lvl):
        status_type = actset.get('act_type', [2,0])
        # this is a dirty way to filter animations that could be played, 
        # 100 should be replaced with the maximum FV level
        if status_type[1]>100:
            status_type = [-1,-1]
        follow_mouse = actset.get('follow_mouse', False)
        unlocked = 0 <= status_type[1] <= fv_lvl
        
        if follow_mouse or status_type == [-1,-1]:
            act_prob = 0
        else:
            act_prob = actset.get('act_prob', 1.0)

        return {
                "act_type": act_type,
                "special_act": follow_mouse,
                "unlocked": unlocked,
                "in_playlist": unlocked, 
                "act_prob": act_prob,
                "status_type": status_type
                }

    
    def _pet_refreshed(self, fv_lvl):
        act_params = self.allAct_params[self.current_pet]
        act_params = self._check_fvlock(act_params, fv_lvl)
        self.allAct_params[self.current_pet] = act_params
        self.save_data()




class PetData:
    """
    宠物数据创建、读取、存储
    """

    @staticmethod
    def initial_pet_data():
        """初始（新游戏）进度。

        以前这份字面量在 init_data / _change_pet 里抄了三份，改一处就会漏两处，
        「从初始状态开始」也要用它，所以收成唯一一份（键与类型必须与 value_type 一致，
        否则 check_save_integrity 会判定存档格式错误）。"""
        now = datetime.now()
        food, timed = bigju_newbie_gift_catalog()
        # 初始背包为空：礼包必须先领取，领取时才发放物品并开始限时计时。
        return {'HP': -1, 'HP_tier': 3,
                'FV': 0, 'FV_lvl': 0,
                'fv_sys_ver': 'v2',
                'items': {},
                'feed_counts': {},
                'coins': 0,
                'days': 1,
                'last_opened': '%i-%i-%i' % (now.year, now.month, now.day),
                'newbie_gift': {'claimed': False,
                                'claimed_version': '',
                                'started_at': None,
                                'food': food,
                                'timed': {name: 1 for name in timed}}}

    def reset_progress(self):
        """把当前角色的进度回到初始状态（新游戏）。

        只动当前角色，其它角色的数据保留；items/coins/天数全部归零，
        背包与任务面板由调用方通过 refresh_pet 重建。"""
        self.allData_params[self.current_pet] = self.initial_pet_data()
        data_params = self.allData_params[self.current_pet]
        self._check_newbie_gift(data_params)
        self.hp = data_params['HP']
        self.hp_tier = data_params['HP_tier']
        self.fv = data_params['FV']
        self.fv_lvl = data_params['FV_lvl']
        self.items = data_params['items']
        self.feed_counts = data_params.get('feed_counts', {})
        data_params['feed_counts'] = self.feed_counts
        self.coins = data_params['coins']
        self.days = data_params['days']
        self.last_opened = data_params['last_opened']
        self.save_data()
        return data_params.copy()

    def __init__(self, petsList):

        #self.petname = pet_name
        self.hp = 100
        self.hp_tier = 3
        self.fv = 0
        self.fv_lvl = 0
        self.items = {}
        self.coins = 0
        self.frozen_data = False

        self.file_path = os.path.join(configdir, 'data/pet_data.json') #%(self.petname)
        self.petsList = petsList
        self.current_pet = petsList[0]

        self.init_data()

    def init_data(self):

        if os.path.isfile(self.file_path):
            # Check file integrity
            try:
                allData_params = json.load(open(self.file_path, 'r', encoding='UTF-8'))
                self.saveGood = True
            except:
                #File broken (seen by a few users)
                allData_params = {}
                self.saveGood = False


            if self.current_pet in allData_params.keys():
                # Already the new version save structure
                pass

            elif 'HP' in allData_params.keys():
                # Still the old version of save structure
                new_allData_params = {}
                for pet in self.petsList:
                    new_allData_params[pet] = allData_params.copy()

                allData_params = new_allData_params

            else:
                # Already the new version save structure, but pet first loaded
                allData_params[self.current_pet] = self.initial_pet_data()

        
        else:
            # First time using the App
            self.saveGood = True
            allData_params = {}
            for pet in self.petsList:
                allData_params[pet] = self.initial_pet_data()
            
        data_params = allData_params[self.current_pet]
        data_params = self._check_coins(data_params)
        data_params = self._check_items(data_params)
        data_params = self._check_newbie_gift(data_params)
        data_params = self._migrate_removed_food(data_params)
        data_params = self._check_feed_counts(data_params)
        data_params = self._check_fvsys(data_params)
        self.hp = data_params['HP']
        self.hp_tier = data_params['HP_tier']
        self.fv = data_params['FV']
        self.fv_lvl = data_params['FV_lvl']
        self.items = data_params['items']
        self.feed_counts = data_params.get('feed_counts', {})
        data_params['feed_counts'] = self.feed_counts
        self.newbie_gift = data_params.get('newbie_gift', {})
        self.coins = data_params['coins']
        self.days, self.last_opened = self._sumDays(data_params)
        data_params['days'] = self.days
        data_params['last_opened'] = self.last_opened
        allData_params[self.current_pet] = data_params.copy()

        self.allData_params = allData_params

        self.save_data()
        self.value_type = { key: type(data_params[key]) for key in data_params.keys() }
        self.value_type.pop('fv_sys_ver')
        self.value_type.pop('newbie_gift', None)

    def _check_coins(self, data_params):
        if 'coins' not in data_params:
            data_params['coins'] = 0
        return data_params

    def _check_feed_counts(self, data_params):
        """老存档补齐「每种食品喂过几次」计数器，混合解锁规则要用。"""
        counts = data_params.get('feed_counts')
        if not isinstance(counts, dict):
            counts = {}
        data_params['feed_counts'] = {str(k): int(v or 0) for k, v in counts.items()}
        return data_params

    def record_feed(self, item_name):
        """每成功喂一次食物就 +1，持久化到存档；未解锁物品不计。"""
        if self.frozen_data or not item_name:
            return
        counts = getattr(self, 'feed_counts', None)
        if not isinstance(counts, dict):
            counts = {}
            self.feed_counts = counts
        counts[item_name] = int(counts.get(item_name, 0) or 0) + 1
        self.allData_params[self.current_pet]['feed_counts'] = counts
        self.save_data()
    
    def _check_newbie_gift(self, data_params):
        """补齐新手礼包元数据；未领取时不发放/不计时，领取后限时道具到期回收赠送份。"""
        food, timed_names = bigju_newbie_gift_catalog()
        gift = data_params.get('newbie_gift')
        if not isinstance(gift, dict):
            gift = {}
        # 旧存档没有 claimed 字段但有 started_at：视为已领取，保持兼容。
        if 'claimed' not in gift:
            gift['claimed'] = bool(gift.get('started_at'))
        # V0.09：新字段补默认值。旧存档（claimed=True 但无版本标记）保持空，
        # 以便本次更新后还能领取一次 V0.09 礼包；领取时才写入版本标记。
        gift.setdefault('claimed_version', '')
        if not isinstance(gift.get('food'), list) or not gift['food']:
            gift['food'] = food
        timed = gift.get('timed')
        if not isinstance(timed, dict):
            timed = {}
        for name in timed_names:
            timed.setdefault(name, 1)
        gift['timed'] = timed
        data_params['newbie_gift'] = gift

        # 待领取状态：不写 started_at、不发放物品，等用户主动领取。
        if not newbie_gift_claimed(gift):
            gift['started_at'] = None
            return data_params

        try:
            started = float(gift['started_at'] or 0)
        except (TypeError, ValueError):
            started = 0
        if not started:
            gift['started_at'] = time.time()
            return data_params
        if time.time() - started < NEWBIE_GIFT_SECONDS:
            return data_params

        items = data_params.get('items') or {}
        for name, gifted in list(timed.items()):
            entry = items.get(name)
            if entry is None:
                continue
            if isinstance(entry, (list, tuple)):
                idx, num = entry[0], int(entry[1] or 0)
            else:
                idx, num = 0, int(entry or 0)
            remain = num - max(0, int(gifted or 0))
            if remain <= 0:
                items.pop(name, None)
            else:
                items[name] = (idx, remain)
        gift['timed'] = {}
        data_params['items'] = items
        return data_params

    def claim_newbie_gift(self):
        """领取新手大礼包：发放食品与限时道具各一份并从领取瞬间开始计时。

        返回 (ok, message)；重复领取、非当前角色数据异常时给出明确反馈。
        """
        if self.frozen_data:
            return False, '当前存档处于冻结状态，无法领取。'
        data_params = self.allData_params.get(self.current_pet)
        if not isinstance(data_params, dict):
            return False, '没有可用的角色存档。'
        gift = data_params.get('newbie_gift')
        if not isinstance(gift, dict):
            return False, '存档里没有礼包数据。'
        # V0.09：有 claimed_version 标记才算真的领过；旧存档（仅有 claimed/started_at）
        # 视为旧版本奖励，本次更新后允许再领一次，领取后写入版本标记永久不再赠送。
        if newbie_gift_claimed_version(gift):
            return False, '新手大礼包已经领取过了。'

        food = list(gift.get('food') or [])
        timed = gift.get('timed') or {}
        catalog_food, catalog_timed = bigju_newbie_gift_catalog()
        if not food:
            food = catalog_food
        if not timed:
            timed = {name: 1 for name in catalog_timed}

        items = data_params.get('items') or {}
        used = set()
        for entry in items.values():
            if isinstance(entry, (list, tuple)) and entry:
                used.add(int(entry[0]))
            elif isinstance(entry, int):
                used.add(0)
        next_index = 0
        for name in food + list(timed.keys()):
            if name in items:
                continue
            while next_index in used:
                next_index += 1
            items[name] = (next_index, 1)
            used.add(next_index)
            next_index += 1

        gift['claimed'] = True
        gift['claimed_version'] = NEWBIE_GIFT_VERSION
        gift['started_at'] = time.time()
        gift['food'] = food
        gift['timed'] = timed
        data_params['items'] = items
        data_params['newbie_gift'] = gift
        self.items = items
        self.newbie_gift = gift
        self.save_data()
        clear_newbie_gift_pending()
        return True, '新手大礼包已放入背包，限时道具从现在起 2 小时内有效。'

    def check_newbie_gift_expiry(self):
        """运行中由定时器调用；背包发生回收时返回 True，供界面刷新。"""
        data_params = self.allData_params.get(self.current_pet)
        if not isinstance(data_params, dict):
            return False
        before = json.dumps(data_params.get('items') or {}, sort_keys=True, ensure_ascii=False)
        self._check_newbie_gift(data_params)
        after = json.dumps(data_params.get('items') or {}, sort_keys=True, ensure_ascii=False)
        if before == after:
            return False
        self.items = data_params['items']
        self.save_data()
        return True

    def _check_items(self, data_params):
        new_item_params = {}
        new_idx = 1
        for item, value in data_params['items'].copy().items():
            if type(value) == int:
                # old version save data
                idx = new_idx
                num = value
            else:
                # new version save data
                idx, num = value[0], value[1]

            if num <= 0: # remove any non-exist items
                continue
            new_idx += 1
            new_item_params[item] = (idx, num)
        data_params['items'] = new_item_params
        return data_params

    def _migrate_removed_food(self, data_params):
        """旧食品硬删后的存档迁移：按 LEGACY_FOOD_REFUND 折算成猫币并移除旧键。

        硬删 items_config.json 的配置项后，引擎不会自动清理背包里的旧物品；
        这里在读取存档时一次性折算，避免「幽灵物品」。键被 pop 掉后天然幂等。
        """
        old_items = data_params.get('items') or {}
        refund = 0
        moved = 0
        for name, price in LEGACY_FOOD_REFUND.items():
            entry = old_items.pop(name, None)
            if entry is None:
                continue
            if isinstance(entry, (list, tuple)):
                num = int(entry[1]) if len(entry) > 1 else 0
            else:
                num = int(entry)
            if num <= 0:
                continue
            refund += num * price
            moved += num
        if moved:
            data_params['items'] = old_items
            data_params['coins'] = int(data_params.get('coins', 0)) + refund
            print('[bigju] migrated %d removed food(s) -> %d coins' % (moved, refund))
        return data_params

    def _check_fvsys(self, data_params):
        fv_version = data_params.get('fv_sys_ver', 'v1')
        if fv_version == 'v1':
            print('version 1 detected!')
            fv_lvl, fv = convert_fv_versions(data_params['FV'], data_params['FV_lvl'], LVL_BAR_V1, LVL_BAR)
            data_params['FV'] = fv
            data_params['FV_lvl'] = fv_lvl
            data_params['fv_sys_ver'] = 'v2'
        return data_params

    def _sumDays(self, data_params):
        if 'days' in data_params:
            days = data_params['days']
            now = datetime.now()
            lp = data_params['last_opened'].split('-')
            last_opened = datetime(year=int(lp[0]), month=int(lp[1]), day=int(lp[2]),
                                   hour=now.hour, minute=now.minute, second=now.second)
            if (now - last_opened).days == 0:
                # 同一天重复打开
                days = days
                last_opened = '%i-%i-%i'%(now.year, now.month, now.day)
            else:
                days = days + 1
                last_opened = '%i-%i-%i'%(now.year, now.month, now.day)


        # 早已使用 但初次统计陪伴时间
        else:
            ct = os.path.getctime(self.file_path)
            ct = time.strptime(time.ctime(ct))
            ct = time.strftime("%Y-%m-%d", ct).split('-')

            now = datetime.now()
            ct = datetime(year=int(ct[0]), month=int(ct[1]), day=int(ct[2]),
                          hour=now.hour, minute=now.minute, second=now.second)
            time_diff = now - ct
            days = time_diff.days + 1
            last_opened = '%i-%i-%i'%(now.year, now.month, now.day)

        return days, last_opened


    def _change_pet(self, current_pet):
        self.current_pet = current_pet

        if current_pet not in self.allData_params.keys():
            self.allData_params[self.current_pet] = self.initial_pet_data()

        data_params = self.allData_params[self.current_pet]
        data_params = self._check_coins(data_params)
        data_params = self._check_items(data_params)
        data_params = self._check_newbie_gift(data_params)
        data_params = self._migrate_removed_food(data_params)
        data_params = self._check_feed_counts(data_params)
        data_params = self._check_fvsys(data_params)
        self.hp = data_params['HP']
        self.hp_tier = data_params['HP_tier']
        self.fv = data_params['FV']
        self.fv_lvl = data_params['FV_lvl']
        self.items = data_params['items']
        self.feed_counts = data_params.get('feed_counts', {})
        data_params['feed_counts'] = self.feed_counts
        self.newbie_gift = data_params.get('newbie_gift', {})
        self.coins = data_params['coins']
        self.days, self.last_opened = self._sumDays(data_params)
        data_params['days'] = self.days
        data_params['last_opened'] = self.last_opened
        self.allData_params[self.current_pet] = data_params.copy()

        self.save_data()


    def change_hp(self, hp_value, hp_tier=None):
        if self.frozen_data:
            return

        self.hp = hp_value
        if hp_tier is not None:
            self.hp_tier = int(hp_tier)

        self.allData_params[self.current_pet]['HP'] = self.hp
        self.allData_params[self.current_pet]['HP_tier'] = self.hp_tier

        self.save_data()

    def change_fv(self, fv_value, fv_lvl=None):
        if self.frozen_data:
            return

        self.fv = fv_value
        if fv_lvl is not None:
            self.fv_lvl = fv_lvl

        self.allData_params[self.current_pet]['FV'] = self.fv
        self.allData_params[self.current_pet]['FV_lvl'] = self.fv_lvl
        self.save_data()
    
    def change_coin(self, value_change):
        if self.frozen_data:
            return

        self.coins += value_change
        self.allData_params[self.current_pet]['coins'] = self.coins
        self.save_data()

    def change_item(self, item, item_change=None, item_num=None, item_index=None):
        if self.frozen_data:
            return

        if item in self.items.keys():
            new_num = self.items[item][1] + item_change if item_change else item_num
            item_index = self.items[item][0]
        else:
            # 商店买入新物品时只带数量、不带格子序号；背包格序号必须是整数，
            # 否则 _init_items() 的 replace_duplicates_in_list 会拿到 None 而报错。
            if item_index is None:
                used = {v[0] for v in self.items.values()
                        if isinstance(v, (list, tuple)) and len(v) > 0}
                item_index = 0
                while item_index in used:
                    item_index += 1
            new_num = item_change if item_change else item_num

        if new_num <= 0:
            self.items.pop(item)
        else:
            self.items[item] = (item_index, new_num)

        self.allData_params[self.current_pet]['items'] = self.items
        self.save_data()

    def update_item_indices(self, item_names, item_indices):
        if self.frozen_data:
            return
        
        for item, idx in zip(item_names, item_indices):
            self._update_item_index(item, idx)
        
        self.allData_params[self.current_pet]['items'] = self.items
        self.save_data()

    def _update_item_index(self, item, new_index):
        if self.frozen_data:
            return
        
        if item in self.items.keys():
            self.items[item] = (new_index, self.items[item][1])
            self.allData_params[self.current_pet]['items'] = self.items

    def update_date(self):
        self.days, self.last_opened = self._sumDays(self.allData_params[self.current_pet])
        self.allData_params[self.current_pet]['days'] = self.days
        self.allData_params[self.current_pet]['last_opened'] = self.last_opened
        self.save_data()

    def save_data(self):
        if self.frozen_data:
            return

        with open(self.file_path, 'w', encoding='utf-8') as f:
            json.dump(self.allData_params, f, ensure_ascii=False, indent=4)


    def check_save_integrity(self, save_allDict, petname): #, days_info=False):

        if 'HP' in save_allDict:
            # Save to import is from old version
            save_dict = save_allDict
            try:
                check_key_value = all( key in save_dict and isinstance(save_dict[key], self.value_type[key]) for key in self.value_type.keys() )
            except:
                return 0
            if check_key_value:
                return 1
            else:
                return 0

        else:
            # Save to import is from new version
            if petname == 'all':
                for pet, save_dict in save_allDict.items():
                    try:
                        check_key_value = all( key in save_dict and isinstance(save_dict[key], self.value_type[key]) for key in self.value_type.keys() )
                    except:
                        return 0
                    if check_key_value:
                        continue
                    else:
                        return 0
                return 1
            else:
                save_dict = save_allDict.get(petname, None)
                if save_dict is None:
                    return 0
                else:
                    try:
                        check_key_value = all( key in save_dict and isinstance(save_dict[key], self.value_type[key]) for key in self.value_type.keys() )
                    except:
                        return 0
                    if check_key_value:
                        return 1
                    else:
                        return 0


    def transfer_save(self, save_allDict, petname, days_info=False, keep_days=True):
        """把一份 pet_data 结构并入当前存档。

        keep_days=True 是旧「导入角色」语义（保留本机已养的天数）；
        读存档位要的是那份存档自己的天数，必须传 keep_days=False。"""

        try:
            if 'HP' in save_allDict:
                # Save to import is from old version
                save_dict = save_allDict
                if petname == 'all':
                    for pet in self.allData_params.keys():
                        self.transfer_save_toPet(save_dict, pet, keep_days)
                else:
                    self.transfer_save_toPet(save_dict, petname, keep_days)
            else:
                # Save to import is from new version
                if petname == 'all':
                    for pet, save_dict in save_allDict.items():
                        self.transfer_save_toPet(save_dict, pet, keep_days)
                else:
                    save_dict = save_allDict.get(petname, None) #[petname]
                    if not save_dict:
                        return 0
                    self.transfer_save_toPet(save_dict, petname, keep_days)
        except:
            return 0

        with open(self.file_path, 'w', encoding='utf-8') as f:
            json.dump(self.allData_params, f, ensure_ascii=False, indent=4)
        return 1

    def transfer_save_toPet(self, data_params, petname, keep_days=True):

        data_params = self._check_coins(data_params)
        data_params = self._check_items(data_params)
        data_params = self._check_newbie_gift(data_params)
        data_params = self._migrate_removed_food(data_params)
        data_params = self._check_feed_counts(data_params)
        data_params = self._check_fvsys(data_params)

        if petname not in self.allData_params.keys():
            self.allData_params[petname] = data_params.copy()
        else:
            days, last_opened = self.allData_params[petname]['days'], self.allData_params[petname]['last_opened']
            self.allData_params[petname] = data_params.copy()
            if keep_days:
                self.allData_params[petname]['days'] = days
                self.allData_params[petname]['last_opened'] = last_opened
            elif 'days' not in data_params or 'last_opened' not in data_params:
                # 老格式存档没有天数字段，退回当前值，别写出 None
                self.allData_params[petname]['days'] = days
                self.allData_params[petname]['last_opened'] = last_opened

        if petname == self.current_pet:
            data_params = self.allData_params[self.current_pet]
            self.hp = data_params['HP']
            self.hp_tier = data_params['HP_tier']
            self.fv = data_params['FV']
            self.fv_lvl = data_params['FV_lvl']
            self.items = data_params['items']
            self.feed_counts = data_params.get('feed_counts', {})
            self.coins = data_params['coins']
            self.days = data_params['days']
            self.last_opened = data_params['last_opened']


    def frozen(self):
        self.frozen_data = True






class TaskData:
    """
    Data about daily task

    Task Data
    -------------
        history
            History record: List. ('Date', 'Minutes')
        goal
            daily focus time (minute) goal: int
        goal_completed
            bool indicates if daily goal already completed
        n_days
            Number of completed days-in-a-row: int
        tasks_todo
            Dict of task_id: task_text
        tasks_done
            Dict of task_id: task_text
        n_tasks
            Number of completed tasks: int
    

    TO-DO: What if day changed while App is running?
    """

    def __init__(self):
        """
        Task Data Init
        Load / Create task data file
        """

        self.file_path = os.path.join(configdir, 'data/task_data.json')
        self.init_data()
        self.save_data()


    def init_data(self):
        # Load in data
        if os.path.isfile(self.file_path):
            # Check file integrity
            try:
                self.taskData = json.load(open(self.file_path, 'r', encoding='UTF-8'))
                self.stateGood = True
            except:
                #File broken (seen by a few users)
                self.taskData = self._createData()
                self.stateGood = False

        else:
            self.taskData = self._createData()
            self.stateGood = True

        # Check data integrity
        self.taskData = self._checkData(self.taskData)

        # Check if first time open today
        self.checkDate()
        


    def _createData(self):
        return {'history': [],
                'goal': 180,
                'goal_completed': False,
                'n_days': 0,
                'tasks_todo': {},
                'tasks_done': {},
                'n_tasks': 0}


    def reset(self):
        """任务进度回到初始（新游戏用）。走的是首次启动同一条路径：
        先建空数据、再补字段、再按今天重建，不手写第二套结构。"""
        self.taskData = self._checkData(self._createData())
        self.checkDate()
        self.save_data()
        return self.taskData


    def _checkData(self, taskData):
        empty_data = self._createData()
        for k in empty_data.keys():
            if k not in taskData:
                taskData[k] = empty_data[k]

            elif type(taskData[k]) != type(empty_data[k]):
                taskData[k] = empty_data[k]

        return taskData


    def _check_Date(self):
        """ return today_exist, yesterday_exist """
        today_exist, yesterday_exist = False, False
        now = datetime.now()
        self.today = f"{now.year}-{now.month}-{now.day}"
        if self.taskData['history']:
            lp = self.taskData['history'][-1][0].split('-')
            last_opened = datetime(year=int(lp[0]), month=int(lp[1]), day=int(lp[2]),
                                   hour=now.hour, minute=now.minute, second=now.second)
        
            if (now - last_opened).days == 0:
                # Opened in the same day
                today_exist = True
                if len(self.taskData['history']) >= 2:
                    last_2nd = self.taskData['history'][-2][0].split('-')
                    last_2nd_opened = datetime(year=int(last_2nd[0]), month=int(last_2nd[1]), day=int(last_2nd[2]),
                                           hour=now.hour, minute=now.minute, second=now.second)
                    if (now - last_2nd_opened).days == 1:
                        yesterday_exist = True
                    else:
                        yesterday_exist = False
                else:
                    yesterday_exist = False

            elif (now - last_opened).days == 1:
                today_exist, yesterday_exist = False, True
            else:
                today_exist, yesterday_exist = False, False

        return today_exist, yesterday_exist


    def save_data(self):
        with open(self.file_path, 'w', encoding='utf-8') as f:
            json.dump(self.taskData, f, ensure_ascii=False, indent=4)


    def checkDate(self):
        today_exist, yesterday_exist = self._check_Date()
        if not today_exist:
            self.taskData['history'].append((self.today, 0))
            self.taskData['goal_completed'] = False
        if not yesterday_exist:
            self.yesterday = 0
        else:
            self.yesterday = self.taskData['history'][-2][1]

        if self.yesterday < self.taskData['goal'] and not today_exist:
            self.taskData['n_days'] = 0

    def update_progress(self, newVal):
        date_str = self.taskData['history'][-1][0]
        self.taskData['history'][-1] = (date_str, newVal)





class ItemData:
    """
    物品数据的读取
    """

    def __init__(self, HUNGERSTR='Satiety', FAVORSTR='Favorability'):

        #self.file_path = os.path.join(basedir, 'res/items/items_config.json')
        self.item_dict = {}
        #self.item_conf = dict(json.load(open(self.file_path, 'r', encoding='UTF-8')))
        self.reward_dict = {}
        self.HUNGERSTR = HUNGERSTR
        self.FAVORSTR = FAVORSTR
        #self.MODs = []
        self.coin = {}
        self.init_data()
        self.default_coin = self.coin.copy()


    def init_data(self):
        #print("check")
        """ Load in all the item MOD """
        '''
        If one item name appears in more than 1 MOD, latest MOD will overwrite old ones
        '''

        # Load in all the MODs
        #self.item_dict = {k: self.init_item(v, k) for k, v in self.item_conf.items()}
        itemMods = get_child_folder(os.path.join(basedir,'res/items'), relative=False)
        modTimes = [get_file_time(mod) for mod in itemMods]
        paired_list = zip(modTimes, itemMods)
        # Sort the pairs
        sorted_pairs = sorted(paired_list)
        # Extract the sorted elements
        sorted_itemMods = [element for _, element in sorted_pairs]

        # Load subpets
        petItems = get_child_folder(os.path.join(basedir,'res/pet'), relative=False)
        sorted_itemMods += petItems

        # Load items in character folder
        char_item_dirs = find_dir_with_subdir(os.path.join(basedir,'res/role'), 'items')
        sorted_itemMods += char_item_dirs

        mod_configs = []
        for i, itemFolder in enumerate(sorted_itemMods):

            conf_file = os.path.join(itemFolder, 'items_config.json')

            if not os.path.exists(conf_file):
                continue

            info_file = os.path.join(itemFolder, 'info.json')
            if os.path.exists(info_file):
                info = dict(json.load(open(info_file, 'r', encoding='UTF-8')))
                modName = info.get('modName', None)
            else:
                modName = None
            if not modName:
                modName = os.path.basename(itemFolder)

            item_conf = dict(json.load(open(conf_file, 'r', encoding='UTF-8')))
            MOD_dict = {k: self.init_item(v, k, itemFolder, modName) for k, v in item_conf.items()}
            mod_configs.append(MOD_dict)


        # Union and Remove duplicates
        for mod_cnf in mod_configs:
            self.item_dict.update(mod_cnf) #MOD_dict[modKey])

        # Remove duplicates in reward_dict
        for k, v in self.reward_dict.items():
            v = list(set(v))
            self.reward_dict[k] = v

    def init_item(self, conf_param, itemName, itemFolder, modName):
        """
        物品
        :param name: 物品名称
        :param image 物品图片路径
        :param effect_HP: 对饱食度的效果
        :param effect_FV: 对好感度的效果
        :param drop_rate 完成任务后的掉落概率
        :param fv_lock 好感度锁
        :param buff 增益相关
        :param description 物品描述
        """
        name = itemName #conf_param['name']
        image = _load_item_img(os.path.join(itemFolder, conf_param['image']))
        effect_HP = int(conf_param.get('effect_HP', 0))
        
        if effect_HP > 0:
            effect_HP_str = '+%s'%effect_HP
        else:
            effect_HP_str = effect_HP

        effect_FV = int(conf_param.get('effect_FV', 0))
        if effect_FV > 0:
            effect_FV_str = '+%s'%effect_FV
        else:
            effect_FV_str = effect_FV

        drop_rate = float(conf_param.get('drop_rate', 0))
        fv_lock = int(conf_param.get('fv_lock', 1))
        unlock = bigju_unlock_rule(conf_param)
        unlock_text = bigju_unlock_text(conf_param)
        description = text_wrap(conf_param.get('description', ''), 15) #self.wrapper(conf_param.get('description', ''))
        item_type = conf_param.get('type', 'consumable')
        if item_type == 'coin':
            coin_name_dict = conf_param.get('name', {})
            coin_name_dict['default'] = 'Coin'
            self.coin = {'name':coin_name_dict, 'image':image}

        buff = conf_param.get('buff', {})

        if effect_FV==0 and effect_HP==0:
            hint = '{}\n解锁：{}\n\n{}\n'.format(name, unlock_text, description)
        else:
            hint = f"{name}\n解锁：{unlock_text}\n\n{description}\n____________________________________\n\n{self.HUNGERSTR}: {effect_HP_str}\n{self.FAVORSTR}: {effect_FV_str}\n"
        
        buff_description = buff.get('description', '')
        if buff_description:
            hint += f'\n{text_wrap(buff_description, 15)}'
            

        fvs = conf_param.get('fv_reward',[])
        if type(fvs) == int:
            fvs = [fvs]

        if len(fvs) > 0:
            for fv in fvs:
                if fv in self.reward_dict:
                    self.reward_dict[fv].append(name)
                else:
                    self.reward_dict[fv] = []
                    self.reward_dict[fv].append(name)

        pet_limit = conf_param.get('pet_limit', [])
        cost = conf_param.get('cost', 50*(fv_lock+1))

        return {'name': name,
                'image': image,
                'effect_HP': effect_HP,
                'effect_FV': effect_FV,
                'drop_rate': drop_rate,
                'fv_lock': fv_lock,
                'unlock': unlock,
                'unlock_text': unlock_text,
                'hint': hint,
                'item_type': item_type,
                'buff': buff,
                'pet_limit': pet_limit,
                'cost': cost,
                'mystery': bool(conf_param.get('mystery', False)),
                'mystery_cost': bigju_mystery_cost(conf_param),
                'lore': conf_param.get('lore', ''),
                'description': conf_param.get('description', ''),
                'modName':modName
               }

    def wrapper(self, texts):
        n_char = len(texts)
        n_line = int(n_char//10 + 1)
        texts_wrapped = ''
        for i in range(n_line):
            texts_wrapped += texts[(10*i):min((10*i + 10),n_char)] + '\n'
        texts_wrapped = texts_wrapped.rstrip('\n')

        return texts_wrapped


def load_ItemMod(configPath, HUNGERSTR='Satiety', FAVORSTR='Favorability'):
    """ Load item configuration """
    
    item_conf = dict(json.load(open(configPath, 'r', encoding='UTF-8')))
    itemFolder = os.path.dirname(configPath)

    info_file = os.path.join(itemFolder, 'info.json')
    if os.path.exists(info_file):
        info = dict(json.load(open(info_file, 'r', encoding='UTF-8')))
        modName = info.get('modName', None)
    else:
        modName = None
    if not modName:
        modName = os.path.basename(itemFolder)

    return {k: init_item(v, k, itemFolder, modName, HUNGERSTR, FAVORSTR) for k, v in item_conf.items()}


def init_item(conf_param, itemName, itemFolder, modName, HUNGERSTR, FAVORSTR):
    """
    物品
    :param name: 物品名称
    :param image 物品图片路径
    :param effect_HP: 对饱食度的效果
    :param effect_FV: 对好感度的效果
    :param drop_rate 完成任务后的掉落概率
    :param fv_lock 好感度锁
    :param description 物品描述
    """

    name = itemName #conf_param['name']
    image = _load_item_img(os.path.join(itemFolder, conf_param['image']))
    effect_HP = int(conf_param.get('effect_HP', 0))
    
    if effect_HP > 0:
        effect_HP_str = '+%s'%effect_HP
    else:
        effect_HP_str = effect_HP

    effect_FV = int(conf_param.get('effect_FV', 0))
    if effect_FV > 0:
        effect_FV_str = '+%s'%effect_FV
    else:
        effect_FV_str = effect_FV

    drop_rate = float(conf_param.get('drop_rate', 0))
    fv_lock = int(conf_param.get('fv_lock', 1))
    description = text_wrap(conf_param.get('description', ''), 15)
    item_type = conf_param.get('type', 'consumable')

    buff = conf_param.get('buff', {})

    if effect_FV==0 and effect_HP==0:
        hint = '{} {}\n\n{}\n'.format(name,
                                    ' '.join(['⭐']*fv_lock), 
                                    description)
    else:
        hint = f"{name} {' '.join(['⭐']*fv_lock)}\n\n{description}\n____________________________________\n\n{HUNGERSTR}: {effect_HP_str}\n{FAVORSTR}: {effect_FV_str}\n"
    
    buff_description = buff.get('description', '')
    if buff_description:
        hint += f'\n{text_wrap(buff_description, 15)}'
    '''
    fvs = conf_param.get('fv_reward',[])
    if type(fvs) == int:
        fvs = [fvs]

    if len(fvs) > 0:
        for fv in fvs:
            if fv in self.reward_dict:
                self.reward_dict[fv].append(name)
            else:
                self.reward_dict[fv] = []
                self.reward_dict[fv].append(name)
    '''

    pet_limit = conf_param.get('pet_limit', [])
    cost = conf_param.get('cost', 50*(fv_lock+1))
        

    return {'name': name,
            'image': image,
            'effect_HP': effect_HP,
            'effect_FV': effect_FV,
            'drop_rate': drop_rate,
            'fv_lock': fv_lock,
            'hint': hint,
            'item_type': item_type,
            'buff': buff,
            'pet_limit': pet_limit,
            'cost': cost,
            'mystery': bool(conf_param.get('mystery', False)),
            'lore': conf_param.get('lore', ''),
            'description': conf_param.get('description', ''),
            'modName':modName
           }


# 神秘物品随机出现：由配置文件驱动，方便用户以后只改 json 加新物品/新状态。
# 注意：打包版 __file__ 在 _internal 里，资源其实在 exe 同级的 res\，必须用 basedir
MYSTERY_CONFIG = os.path.join(basedir, 'res', '神秘物品', 'mystery_config.json')


def load_mystery_config():
    """读取 res/神秘物品/mystery_config.json；缺失或损坏时返回空配置。"""
    try:
        with open(os.path.normpath(MYSTERY_CONFIG), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            return {}
        return cfg
    except Exception:
        return {}


# 神秘状态（狼外婆等）：不可手动选择，由 DyberPet.PetWidget 的点击/定时触发。
MYSTERY_STATE_CONFIG = os.path.join(basedir, 'res', '神秘状态', 'mystery_state_config.json')


def load_mystery_state_config():
    """读取 res/神秘状态/mystery_state_config.json；缺失或损坏时返回空配置。"""
    try:
        with open(os.path.normpath(MYSTERY_STATE_CONFIG), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


# 趴窗沿行为：烟雾瞬移到前台窗口上沿并跟随；配置驱动，默认关闭可经 json 打开。
PERCH_CONFIG = os.path.join(basedir, 'res', '窗沿行为', 'perch_config.json')


def load_perch_config():
    """读取 res/窗沿行为/perch_config.json；缺失或损坏时返回空配置。"""
    try:
        with open(os.path.normpath(PERCH_CONFIG), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


# V0.05 场景道具：空碗/满碗状态切换、绿色毯子与睡眠动作绑定。
SCENE_PROPS_CONFIG = os.path.join(basedir, 'res', '场景道具', 'scene_props_config.json')


def load_scene_props_config():
    """读取 res/场景道具/scene_props_config.json；缺失或损坏时返回空配置。"""
    try:
        with open(os.path.normpath(SCENE_PROPS_CONFIG), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def checkItemMOD(itemFolder):
    """ Check if the item MOD (under res/items/MODENAME/) are able to be loaded with no potential error """
    """
    Status Code
        0: Success
        1: items_config.json broken or not exist
        2: "image" key missing
        3: missing image files
        4: "pet_limit" is not list
    """

    # Load config file
    configFile = os.path.join(itemFolder,'items_config.json')
    try:
        item_dict = dict(json.load(open(configFile, 'r', encoding='UTF-8')))
    except:
        return 1, None

    # All necessary keys exist
    missingKey = [k for k, v in item_dict.items() if 'image' not in v.keys()]
    if missingKey:
        return 2, missingKey

    # Image should exist
    missingImage = [k for k, v in item_dict.items() if not os.path.exists(os.path.join(itemFolder, v['image']))]
    if missingImage:
        return 3, missingImage

    # pet_limit should be an list
    typeMissmatch = [k for k, v in item_dict.items() if type(v.get('pet_limit', [])) is not list]
    if typeMissmatch:
        return 4, typeMissmatch
    
    return 0, None


def _load_item_img(img_path):

    img_file = img_path #os.path.join(basedir, 'res/items/{}'.format(img_path))
    return _get_q_img(img_file)

def _get_q_img(img_file) -> QPixmap:

    #image = QImage()
    image = QPixmap()
    image.load(img_file)
    return image









