# 大橘桌面宠物（CAT-PET）

**当前版本：CAT-PET-BETA-V0.07（程序内标识 `beta-v0.07`）**

## 版本声明

本版本为「大橘」专属定制，**仅限个人自用，不作商业用途**。

愿以数据留存形态、以代码延续记忆，让陪伴跨越时间的边界——
这，就是属于大橘的「赛博永生」。

## 下载与安装

- 最新安装包：[GitHub Releases](https://github.com/DXY1997DXY/CAT-PET/releases/latest)
- 完整包 `CAT-PET-BETA-V0.07_full.zip` 解压后得到固定目录 `CAT-PET`（**不带版本号**），运行其中的 `大橘.exe`。
- 养成进度在 `Saves\`。更新只替换程序文件，不会动存档和个人数据。

## 更新机制（V0.07 起）

- 启动后自动读取本仓库最新 Release 的版本号，与本机 `beta-v0.07` 对比。
- 版本不一致时右下角弹非阻塞提示卡；点「忽略」本次运行内不再重复提示同一版本。
- 点「点击更新」后才会联网下载 Release 中的**增量包**（文件名含 `update`），解压到暂存目录。
- 随后点「立即重启」，或下次启动时，辅助脚本会在程序退出后覆盖程序文件并自动重启。
- 只替换程序文件；`Saves\`、`data/pet_data.json`、`data/settings.json` 等个人数据一律不覆盖。
- 程序**不会**在未经点击「点击更新」的情况下自动下载、自动覆盖或上传本地改动。

## 上传纪律（重要）

即使本地目录已经有改动，**没有明确指令**（例如「上传 V0.07」「发布新版」）时：

- 不执行 `git push`
- 不打 tag
- 不创建或更新 Release

只有收到明确发布指令，才会把指定版本推送到本仓库并发布安装包。

## 版本口径

GitHub 版本标识与本地程序子文件夹名**完全一致**，均为 `CAT-PET-BETA-V0.07`；程序内部版本字符串保持 `beta-v0.07`：

| 位置 | 值 |
| --- | --- |
| 本地程序子文件夹 | `CAT-PET-BETA-V0.07` |
| GitHub Release tag / 标题 | `CAT-PET-BETA-V0.07` |
| 完整包解压根目录 | `CAT-PET`（不带版本号，供后续增量替换） |
| 完整包资产 | `CAT-PET-BETA-V0.07_full.zip` |
| 增量包资产 | `CAT-PET-BETA-V0.07_update.zip` |
| `DyberPet/settings.py` → `VERSION` | `beta-v0.07` |
| `data/version` | `beta-v0.07` |

## 源码说明

基于开源项目 DyberPet 定制改造，上游许可见 [LICENSE](LICENSE)。本仓库只包含程序源码与角色资源，不包含个人存档 `Saves\` 和构建产物 `dist\`。
