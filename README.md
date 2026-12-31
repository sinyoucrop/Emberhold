# 余烬要塞 Emberhold

一款用 Python 和 `pygame-ce` 编写的离线逆塔防游戏。玩家在两张正式地图上布置防塔与路障保护炉心，每当锁定布防，攻城智能体会重新选择进攻入口、行军路线、入场时序与兵种组合。守住六波即获胜。

| 地图 | 标识 | 尺寸 | 炉心、护域与通路 | 初始 / 每波 / 悬赏金币 | 路障上限 | 四档预算范围（新手 → 极难） | 推演上限 |
| --- | --- | :---: | --- | :---: | :---: | --- | ---: |
| **灰壁关隘**（Ashwall Pass） | `pass` | `16×16` | `(15, 8)` · 2 格护域 · 西 3 门 · ≥2 通路 | `144 / +46 / +14` | `6` | `20..60` / `22..68` / `26..76` / `30..86` | `400` |
| **余烬中庭**（Ember Citadel） | `citadel` | `21×21` | `(10, 10)` · 3 格护域 · 四面 4 门 · ≥3 通路 | `224 / +76 / +20` | `12` | `36..108` / `42..120` / `46..130` / `50..140` | `600` |

![余烬中庭（21×21）火力热力图与避火路线实机界面](docs/citadel-preview.png)

## 攻城电脑如何决策

玩家锁定防线后，默认采用**协同 AI**（无跨局训练，仅依据当前公开地图与本局已锁定塔位规划）：

1. **战术热启动**：生成单路满编、多门分兵、迫击炮错峰、穿障夹击、混编钳击、反狙击饱和强冲与重甲+快兵射程外集结模板。
2. **自适应束搜索（Beam Search）**：按人数逐层组合兵种与路线，去重并动态调节束宽（上限 12），防早期饿死深度。
3. **遗传算法（Genetic Algorithm）**：第 3 波解锁幽影后，在共享推演上限内执行交叉、变异与战术感知重组，自动清理孤立单兵 `rally`。
4. **诊断式局部精炼**：依据单次模拟记录的溅射命中、快慢脱节与近核逼近度，对 Top-5 强队定向尝试分兵、错峰、射程外集结与反制换兵。
5. **等待火力空隙**。同一路线可以派先锋诱射，主力停在射程外，等目标塔开火再动。机枪打空弹匣后才有换弹空隙。先锋被截杀时可以补派一人，最多等待 6 拍。所有兵种共用预算，每波另有可用人数上限。

### 课堂演示

选择灰壁关隘、经典地形、标准难度。第一波只在 `(11, 8)` 建一座迫击炮，第二波不加塔。暂停后用方向键看第 24 到 26 拍。金圈标出主力关注的炮塔，先锋中弹后，另一名斥候在炮塔重新装填前冲进炉心。打开战报比较同一路线，取消等待会让这名斥候死于溅射，炉心损血从 9 降到 7。

![第 24 拍，斥候在炮击范围外停步](docs/assault-wave24.png)
![第 26 拍，先锋引炮，主力趁装填推进](docs/assault-wave26.png)

[查看本波战报](docs/assault-result.png) · [先锋被截杀后补派](docs/assault-backup.png) · [读档后重试本波](docs/assault-retry.png)

### 决策模块


| 核心机制 | 解决的问题 | 实现 |
| --- | --- | --- |
| A* 启发式搜索 | 按距离与当前词条火力暴露，生成普通、迫击炮避溅射与幽影穿障路线 | [Field.find_route](emberhold/simulation.py) |
| 协同规划 | 联合搜索兵种、路线、入场延迟与集结编组 | [plan](emberhold/agent.py) |
| 遗传算法重组 | 第 3 波起在预算内交叉变异，补充束搜索盲区 | [_evolve](emberhold/agent.py) |
| 最大流连通与防围城 | 检查炉心护域（2/3 格）、攻击塔 8 邻禁贴（路障例外）、路障上限、全门可达及 ≥2/3 条不共格通路 | [rules.py](emberhold/rules.py) / [terrain.py](emberhold/terrain.py) |

点击顶栏「地图/重开」可在开新局时选择地图、地形模式（随机地形含第 2–6 波词条 / 经典固定地形无词条）以及**四档统一难度条（方案 B）**：

- **新手（`novice`）**：宽松兵力预算，绑定基础直攻 AI（`basic`，仅地面最短路，不启用协同），适合上手与对照。
- **标准（`standard`，默认）**：标准兵力预算 + 完整协同 AI（`tactical`），单塔必败、混搭有损通关。
- **困难（`hard`）**：进阶兵力预算 + 与标准档完全一致的完整协同 AI 及推演参数，压迫感显著增强。
- **极难（`extreme`）**：高压兵力预算 + 与标准档完全一致的完整协同 AI 及推演参数，仅精密布局可惊险守城。

高级用户与实验脚本仍可通过 CLI `--ai-mode` 覆盖底层 AI 策略（`basic` / `standard` / `tactical`），或前往攻防沙盒对三档 AI 做同盘消融对决。

![重新开始与选择地图弹窗：双地图卡片与难度选择历史截图](docs/ai-modes-modal.png)

随机模式还会参考本局前几波的公开塔位，在同编队、同伤害时优先走历次火力覆盖较少的路线。战报中的「遗传算法新增」为新试算的不同编队数，计入本波推演上限。

![第 4 波战报显示路线数、推演数和遗传算法新增的编队数](docs/ai-planning.png)

完整数值、词条表与双地图固定地形平衡基线见 [智能体与平衡说明](docs/design.md)；评分规则、消融对照与复现命令见 [算法原理与对照实验](docs/algorithms.md)。

## 运行与演示启动

本项目基线环境为 Python `3.14` 与 `pygame-ce==2.5.8`（CI 运行于 `windows-latest`，`emberhold/art.py` 已内置 macOS 中文字体回退）。首次安装依赖需联网。

~~~powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
~~~

macOS / Linux 可将上述 Python 路径替换为 `.venv/bin/python`。后续启动只需运行最后一行。终局战报自动保存在本机 `reports/v2/` 目录中，点击左上角「档案」或按 `F2` 即可浏览。

`main.py` 支持以下命令行参数，方便复现与演示（无参时默认打开主标题菜单，传入 `--direct` / `--seed` / `--classic` / `--replay` 可直接进入对应界面）：

| 参数 | 说明 |
| --- | --- |
| `--map {pass,citadel}` | 选择初始地图（默认 `pass`） |
| `--difficulty {novice,standard,hard,extreme}` | 选择四档统一难度：`novice`（新手）、`standard`（标准，默认）、`hard`（困难）或 `extreme`（极难） |
| `--ai-mode {basic,standard,tactical}` | 可选高级覆盖：显式指定底层攻城 AI 策略，默认 `None`（自动跟随 `--difficulty`） |
| `--seed N` | 指定非负随机地形与波次词条种子（与 `--classic` 互斥，跳过主菜单） |
| `--classic` | 使用经典固定地形且无波次词条（与 `--seed` 互斥，跳过主菜单） |
| `--replay PATH` | 直接读取指定战报 JSON 并进入只读复盘视图 |
| `--mute` | 启动时默认静音 |
| `--direct` | 跳过主标题菜单，直接进入对局 |

~~~powershell
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe main.py --map citadel --seed 42 --ai-mode tactical
.\.venv\Scripts\python.exe main.py --map pass --classic --mute
.\.venv\Scripts\python.exe main.py --direct --ai-mode basic
.\.venv\Scripts\python.exe main.py --replay reports\example.json
~~~

## 开始一局与界面特性

坐标从左上角 `(0, 0)` 开始，先列后行。橙色箭头为敌军入口，青色晶体为炉心。默认进入随机地形与波次词条模式；空盘未开战时点击顶栏模式按钮可直接切换随机/经典地形，或通过「地图/重开」切换双地图与 AI 策略。

| 操作 | 用途 |
| --- | --- |
| `1`、`2`、`3`、`4` | 选择机枪塔、狙击塔、迫击炮、路障 |
| `5`、`Z`、`Y` | 选择出售（返还 60% 金币）、撤销本轮操作、重做已撤销操作（另有「清空本波」一键还原开波防线） |
| `L` | 布防时打开防线蓝图面板：浏览 6 套内置预设或自定义蓝图，支持半透明幽灵预览、按预算一键套用与单次撤销 |
| 左键、右键 | 放置所选建筑、取消选择或关闭弹窗 |
| `H`、`R`、`Tab` | 布防时循环切换热力图/避火路线（第 3 波起叠加紫色幽影穿障预测路线）；战报中按 `Tab` 打开单塔输出与整局统计 |
| `B` | 布防时打开布防参谋；战报中逐座移除建筑并复盘敌军响应 |
| `M` | 随时静音或开启程序化音效（点击棋盘右下角 `音效 M` 按钮或在「设置」中调音量） |
| 空格、左右方向键 | 开战或暂停、逐拍前后查看（进度条支持点击跳转任意拍；播放速度支持 `0.5× / 1× / 2× / 4×` 慢放与倍速） |
| `F1`、`F2`、`F11` | 查看玩法说明、打开战报档案与种子挑战、切换全屏 |
| 对比备选路线、重试本波 | 比较实战与对照方案、恢复最近一波开始建造前的防线、金币和生命，保留种子与词条 |

### 主菜单、新手教程、存档、蓝图与攻防沙盒

- **主标题菜单（[emberhold/title_screen.py](emberhold/title_screen.py)）**：无参启动默认进入 1200×808 主界面，支持「继续游戏」、开始新局、新手教程、攻防沙盒、战报档案、生涯战绩、系统设置与退出游戏。
- **6 步可跳过新手教程（[emberhold/tutorial.py](emberhold/tutorial.py)）**：在经典灰壁关隘第 1 波交互引导建塔、开热力图、开战观察改道与战报路线对比；每步均提供「跳过教程 `Esc`」，绝不强制或锁死操作。
- **系统设置与多槽位存档（[emberhold/menus.py](emberhold/menus.py)、[emberhold/settings.py](emberhold/settings.py)、[emberhold/saves.py](emberhold/saves.py)）**：支持音量滑条/静音、默认倍速（含 `0.5×` 慢放）、默认态势、浮动伤害数字、棋盘坐标标尺与高对比度轮廓持久化到 `userdata/settings.json`；支持 1 个自动暂存位 + 3 个手动存档位（波次结算与退出时自动暂存），损坏槽位隔离提示。
- **防线蓝图（[emberhold/blueprints.py](emberhold/blueprints.py)）**：布防阶段按 `L` 打开蓝图面板，内置双地图共 6 套合法预设并支持保存/删除自定义蓝图至 `userdata/blueprints.json`，按当前预算一键落子且只压入一次撤销快照。
- **生涯战绩与成就（[emberhold/career.py](emberhold/career.py)）**：扫描本地 `reports/v2/` 聚合 4 档难度 × 2 地图紧凑战绩矩阵、最高剩余生命、防塔统计与 8 项自动解锁成就徽章（「高压守城」覆盖困难与极难胜局）。
- **攻防沙盒与三档 AI 对决（[emberhold/sandbox.py](emberhold/sandbox.py)）**：自由配置地图、4 档难度、波次、词条、地形与预算，在完全相同的防线上同盘运行基础/标准/完全体三档 AI 并切换路线或逐拍回放。

### 战斗悬停详情与程序化音效

交战播放或暂停时，悬停任意有敌军的格子可在底部状态栏查看实时血量、堆叠明细、`[射程外集结]` 与 `[分批待入场]` 状态；进度条标出青色击杀拍与红色突破拍并支持点击跳转；`重甲强化` 词条下的血条按实际最大生命归一化并贴合黑框。

内置轻量程序化合成音效（[emberhold/audio.py](emberhold/audio.py)），涵盖建造、出售、三类防御塔开火、突破、守波成功、失守与点击，零额外第三方依赖与音频素材；在 `SDL_VIDEODRIVER=dummy` 或无音频设备环境下自动静默降级。

![战斗暂停状态下悬停北门重甲敌军：重甲强化满血 150/150、射程外集结、时间轴击杀与突破标记及音效按钮](docs/combat-hover.png)

### 布防参谋与逐塔复盘

布防时按 `B` 打开参谋。选「优选」查看组合推荐，或点击地图比较同一格的建筑；按 `E` 切换节约排序，按 `Tab` 查看各城门损血明细。只有点击「建造」才会扣钱，组合建造可用 `Z` 一次撤销。

战报中按 `B` 逐座试验移除效果，按 `Tab` 让敌军重新选兵、选路，`Esc` 返回战报。`F2` 档案同样支持复盘。详见 [布防参谋说明与种子 42 复现](docs/defense-advisor.md)。

### 战报档案和种子挑战

新规则使用 `userdata/saves/v2/` 和 `reports/v2/`。旧文件留在原位置，不会自动转换或覆盖。读档后仍可无损重试最近一波。

按 `F2` 可暂停当前对局并打开档案：左右键翻页，点击「查看战报」进入只读复盘，支持切换波次、回放、逐拍查看和 `Tab` 统计。`Esc` 返回上一级，`F2` 回到原局。无法通过校验的文件会标明异常。

在档案列表直接输入 1 至 9 位数字并按回车，或在往局战报选择「同图挑战」，确认后从第一波重新布防。档案使用保存的地形与词条；历史战报仅含锁定快照，不用于「重试本波」。

![战报档案和逐波剩余生命](docs/archive.png)

### 灰壁关隘经典布防预览

早期界面截图仅供定位。现行塔兵克制、库存算法、难度预算和险胜队列见 [战斗规则](docs/design.md)。

![余烬要塞灰壁关隘经典布防界面历史截图](docs/preview.png)

### 验证电脑是否会换路

在灰壁关隘经典图标准档，第一波只在 `(4, 6)` 建狙击塔，电脑会从南门派出四名斥候。重试时改建在 `(4, 12)`，电脑改走北门。两次均能造成 8 点伤害，同队走中门最短路分别造成 4 点和 6 点。

## 代码导航

| 文件或目录 | 内容 |
| --- | --- |
| [main.py](main.py) | 桌面窗口入口、`--map`/`--difficulty`/`--ai-mode`/`--seed`/`--classic`/`--replay`/`--mute`/`--direct` 与缩放事件分发 |
| [emberhold/title_screen.py](emberhold/title_screen.py) | 1200×808 主标题菜单视图、继续游戏状态与键盘/鼠标导航 |
| [emberhold/tutorial.py](emberhold/tutorial.py) | 非强制、每步可跳过的 4 步交互式新手教程覆盖层 |
| [emberhold/menus.py](emberhold/menus.py) | 系统设置弹窗（音量/倍速/态势/辅助显示）与多槽位存读档弹窗 |
| [emberhold/settings.py](emberhold/settings.py) | 用户偏好设置模型与 `userdata/settings.json` 原子读写（零 `pygame` 依赖） |
| [emberhold/saves.py](emberhold/saves.py) | 自动暂存与 3 手动槽位存档序列化、严格确定性校验与状态恢复（零 `pygame` 依赖） |
| [emberhold/blueprints.py](emberhold/blueprints.py) | 双地图 6 套内置防线预设、自定义蓝图持久化与半透明幽灵预览面板 |
| [emberhold/career.py](emberhold/career.py) | 跨战报生涯统计、8 项自动成就数据层与 1200×808 战绩成就视图 |
| [emberhold/sandbox.py](emberhold/sandbox.py) | 同盘三档 AI 对决数据层与 1200×808 交互式攻防沙盒回放视图 |
| [emberhold/config.py](emberhold/config.py) | 双地图规格（`CLASSIC_SPEC`/`CITADEL_SPEC`）、建筑、兵种、经济、指令结构与搜索参数 |
| [emberhold/terrain.py](emberhold/terrain.py) | 经典固定地形与可复现种子随机岩石生成（无 `pygame` 依赖） |
| [emberhold/modifiers.py](emberhold/modifiers.py) | 可复现随机波次词条（浓雾、电磁干扰、重甲强化、强袭增援、暗影突袭、余烬悬赏） |
| [emberhold/rules.py](emberhold/rules.py) | 建造校验、护域与路障上限、全门可达及双不共格通路检查、预算与指令校验 |
| [emberhold/simulation.py](emberhold/simulation.py) | 风险图、A* 多层寻路、逐拍战斗模拟（含迫击炮溅射、延迟入场、射程外集结） |
| [emberhold/agent.py](emberhold/agent.py) | 三档 AI 策略与协同规划（热启动、束搜索、遗传算法、诊断式精炼） |
| [emberhold/defense_memory.py](emberhold/defense_memory.py) | 本局公开布防覆盖记忆，用于随机模式下同编队同伤害路线的平局偏好 |
| [emberhold/tactics.py](emberhold/tactics.py) | 布防态势热力、覆盖率、最弱入口与试放影响预估（无 `pygame` 依赖） |
| [emberhold/defense_probes.py](emberhold/defense_probes.py) | 防线压力测试样本构造，供布防参谋独立评估 |
| [emberhold/advisor.py](emberhold/advisor.py) | 布防参谋单座/组合搜索与节约排序逻辑 |
| [emberhold/advisor_panel.py](emberhold/advisor_panel.py) | 布防参谋界面交互与草稿预览绘制 |
| [emberhold/defense_review.py](emberhold/defense_review.py) | 战后单建筑移除实验（固定原指令或重规划对比） |
| [emberhold/review_panel.py](emberhold/review_panel.py) | 战后逐塔复盘面板绘制与交互 |
| [emberhold/stats.py](emberhold/stats.py) | 波次与整局单塔输出、击杀、耗时等只读统计聚合 |
| [emberhold/analytics.py](emberhold/analytics.py) | 复盘统计视图数据组装与时间轴击杀/突破定位辅助 |
| [emberhold/reports.py](emberhold/reports.py) | 战报 JSON 序列化、兼容性加载与重算校验 |
| [emberhold/archive.py](emberhold/archive.py) | `DesktopGame` 与 `F2` 只读战报档案浏览器、种子挑战 |
| [emberhold/runner.py](emberhold/runner.py) | 无头对局执行与多布局批量评测核心（无 `pygame` 依赖） |
| [emberhold/robustness.py](emberhold/robustness.py) | 跨场景（经典/仅随机地形/完整随机）布防鲁棒性实验核心 |
| [emberhold/audio.py](emberhold/audio.py) | 零依赖轻量程序化合成音效、同拍限流与无头静默降级 |
| [emberhold/art.py](emberhold/art.py) | 1200×808 逻辑画布绘制、图标、热力图与跨平台中文字体回退 |
| [emberhold/game.py](emberhold/game.py) | 布防、战斗播放、悬停敌军详情、战报、弹窗与重试交互状态机 |
| [tests/](tests/) | 无窗口 `unittest` 回归测试套件 |

### 评测、基准与实验脚本（`scripts/`）

| 脚本 | 用途 |
| --- | --- |
| [scripts/balance.py](scripts/balance.py) | 固定顺序布防双地图六波基线测试（`--map {pass,citadel,all}`） |
| [scripts/benchmark_report.py](scripts/benchmark_report.py) | 一键生成双地图四档消融基准与布防参谋对比的 Markdown、JSON 与两张纯矢量 SVG 报告 |
| [scripts/scenario_experiment.py](scripts/scenario_experiment.py) | 多场景（`classic` / `terrain` / `full`）鲁棒性批量评测，输出中文 CSV（见 [实验说明](docs/scenario_experiment.md)） |
| [scripts/tactics_experiment.py](scripts/tactics_experiment.py) | 成对对比关闭与开启协同战术（分兵/错峰/集结）的损血与耗时 |
| [scripts/compare_planners.py](scripts/compare_planners.py) | 同预算比较束搜索与加入遗传优化后的单波伤害（支持 `--map`） |
| [scripts/route_experiment.py](scripts/route_experiment.py) | 首波单塔选路实验，对比智能改道与最短路损血差 |
| [scripts/modifier_impact.py](scripts/modifier_impact.py) | 配对关闭单个已遭遇词条，量化该词条对整局胜负与生命差的影响 |
| [scripts/advisor_experiment.py](scripts/advisor_experiment.py) | 离线对比不建存钱、随机同价与布防参谋推荐（支持 `--map`） |
| [scripts/evaluate.py](scripts/evaluate.py) | 无头多布局/自定义蓝图 JSON 批量评测与战报导出 |
| [scripts/audit_report.py](scripts/audit_report.py) | 离线读取并确定性复算校验战报 JSON，输出审计摘要或单塔明细 |
| [scripts/review_defense.py](scripts/review_defense.py) | 从战报 JSON 导出逐波拆塔实验（`--replan` 可允许 AI 重规划） |

## 常用实验命令

~~~powershell
# 双地图固定地形平衡基线
.\.venv\Scripts\python.exe -m scripts.balance --map all

# 一键消融基准与布防参谋纯矢量 SVG 报告（目录禁止已存在）
.\.venv\Scripts\python.exe -m scripts.benchmark_report --output reports\bench --start 42 --seeds 6 --maps pass citadel --waves 1 3 5

# 多场景鲁棒性评测（支持 classic / terrain / full 与 pass / citadel）
.\.venv\Scripts\python.exe -m scripts.scenario_experiment --mode full --map pass --start-seed 1000 --count 6 --layouts 双狙 机枪 远程 --output reports\full

# 协同战术、遗传规划、单塔选路与词条影响
.\.venv\Scripts\python.exe -m scripts.tactics_experiment --seeds 15
.\.venv\Scripts\python.exe -m scripts.compare_planners --map pass --start 5 --seeds 1
.\.venv\Scripts\python.exe -m scripts.route_experiment --cell 4 6 --cell 4 12 --all-towers --csv reports\routes.csv
.\.venv\Scripts\python.exe -m scripts.modifier_impact --start 1000 --seeds 25 --layouts 机枪 双狙 远程
~~~

`scripts/benchmark_report.py` 会生成 `benchmark_report.md`、`benchmark_data.json`、`ablation_damage.svg` 与 `advisor_comparison.svg`；详见各脚本 `--help` 与 `docs/` 下对应文档。

## 验证与打包

在已创建的虚拟环境中运行以下命令（无窗口、与 CI 一致）：

~~~powershell
$env:SDL_VIDEODRIVER="dummy"; $env:PYTHONUTF8="1"
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m scripts.balance --map all
~~~

如需重新生成 Windows 试玩程序，在根目录执行以下命令，产物位于 `dist/Emberhold.exe`。项目运行时无外部动态导入或额外素材文件，音频与中文字体均由程序化合成或系统字体解析；`Emberhold.spec` 仅打包 `assets/emberhold.ico` 作为 Windows 可执行文件图标。

~~~powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe -m PyInstaller Emberhold.spec
~~~

## 小组协作

按功能创建分支，提交前请完成格式检查与无窗口测试。修改数值或智能体时请附上同一布局的前后逐波对照，界面改动请附实测截图。详见 [贡献指南](CONTRIBUTING.md) 与 [.github/workflows/checks.yml](.github/workflows/checks.yml)。
