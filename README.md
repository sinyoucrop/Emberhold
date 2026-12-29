# 余烬要塞 Emberhold

一款用 Python 和 pygame-ce 编写的离线攻防游戏。玩家在 16×16 的战场上保护炉心。每当玩家锁定布防，电脑就重新选择进攻入口、行军路线和兵种组合。守住六波即获胜。

![余烬要塞布防界面](docs/preview.png)

## 攻城电脑如何决策

智能体在玩家锁定防线后进行**启发式搜索与组合优化**。随机图还会参考本局前几波的公开塔位，在同编队、同伤害时优先走过去火力覆盖较少的路线。三个核心算法各自解决一个问题。

| 经典算法 | 在游戏中解决的问题 | 实现 |
| --- | --- | --- |
| A* 启发式搜索 | 比较距离与火力暴露，分别为普通兵和幽影找路 | [Field.find_route](emberhold/simulation.py) |
| 束搜索（Beam Search） | 按人数逐层组合兵种和路线，每层最多保留 12 队继续扩展 | [plan](emberhold/agent.py) |
| 遗传算法（Genetic Algorithm） | 第 3 波起，在默认预算内交叉、变异并筛选编队，探索提前被剪掉的组合 | [_evolve](emberhold/agent.py) |

广度优先搜索（BFS）检查建造后能否通行。逐拍模拟器负责评估每队能打掉多少生命。战报中的“遗传算法新增”是新试算的不同队伍数，计入本波最多 400 队的额度。

![第 4 波战报显示路线数、推演数和遗传算法新增的编队数](docs/ai-planning.png)

[算法原理与对照实验](docs/algorithms.md) 给出了评分规则、种子、测试结果与复现命令。要快速观察一个混编例子，在安装依赖后运行 `python -m scripts.compare_planners --start 5 --seeds 1`。

## 在 Windows 上运行

本项目在 Windows 11、Python 3.14 和 pygame-ce 2.5.8 下测试。安装 Python 后，在包含 main.py 的项目根目录打开 PowerShell，依次运行以下命令。首次安装依赖需要联网。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
~~~

后续启动只需执行最后一行。游戏优先读取 Windows 的微软雅黑字体。终局战报保存在本机 reports 目录中，点击左上角「档案」或按 F2 即可查看往局。

## 开始一局

坐标从左上角 (0,0) 开始，先列后行。橙色箭头是敌军入口，青色晶体是炉心。默认地形随机。想复现示例，请在开局空盘时通过顶栏切到经典图。开局有 120 金币，先尝试在 (11,6) 和 (11,10) 各放一座狙击塔。前五波每守住一波获得 35 金币，炉心不会自动回血。

| 操作 | 用途 |
| --- | --- |
| 1、2、3、4 | 选择机枪塔、狙击塔、迫击炮、路障 |
| 左键、右键 | 放置所选建筑、取消选择 |
| H、R、Tab | 布防时查看火力覆盖与路线，战后按 Tab 查看统计 |
| B | 布防时试放单座或组合建筑，战报中逐座移除并比较敌军响应 |
| 5、Z | 选择出售并点击建筑返还六成金币、撤销本轮操作 |
| 空格、左右方向键 | 开战或暂停、逐拍查看 |
| F1、F11 | 查看规则、切换全屏 |
| 对比备选路线、重试本波 | 比较两种进攻计划、还原最近一波最初的防线与资金 |

### 试放建筑与战后复盘

布防时按 **B** 打开参谋。选「优选」查看组合，或点击地图比较同一格的建筑。按 **E** 切换节约排序，按 **Tab** 查看各城门的损血明细。只有点击「建造」才会扣钱，组合建造可用 **Z** 一次撤销。

战报中按 **B** 逐座试验移除效果，按 **Tab** 让敌军重新选兵、选路。**Esc** 返回战报。F2 档案也能复盘。详见[两张实机截图、种子 42 演示步骤和 CSV 导出](docs/defense-advisor.md)。

### 战报档案和种子挑战

按 F2 可暂停当前对局并打开档案。左右键翻页，点击「查看战报」进入只读复盘，
可切换波次、按空格回放、逐拍查看或按 Tab 打开统计。Esc 返回上一级，F2 回到原局。
档案使用保存的地形和词条，无法通过校验的文件会标明异常。

在档案列表直接输入 1 至 9 位数字并按回车，或在往局战报选择「同图挑战」。
确认后将替换当前对局，从第一波重新布防。挑战采用当前版本的规则和词条，
旧图无法由种子还原时只提供回放。档案不会将历史快照用于重试。

![战报档案和逐波剩余生命](docs/archive.png)

### 验证电脑是否会换路

在经典图第一波只在 (4,6) 建狙击塔。电脑会从南门派出 3 名斥候。战后点击“重试本波”，将唯一的狙击塔改放到 (4,12)，电脑会改从北门进攻。两次实战均可造成 9 点伤害，而相同队伍走最短路会被全歼。

电脑根据当前公开地图重新规划，不保留跨局学习结果。算法、参数和测试方法见 [智能体与平衡说明](docs/design.md)。

## 代码导航

| 文件或目录 | 内容 |
| --- | --- |
| [main.py](main.py) | 创建窗口、适配缩放、分发输入事件 |
| [emberhold/config.py](emberhold/config.py) | 地图、建筑、兵种、经济和搜索参数 |
| [emberhold/rules.py](emberhold/rules.py) | 建造检查、通路检查、预算与路径校验 |
| [emberhold/simulation.py](emberhold/simulation.py) | 风险图、A* 寻路、逐拍战斗和回放数据 |
| [emberhold/agent.py](emberhold/agent.py) | 束搜索、遗传优化、方案评分、对照方案 |
| [emberhold/game.py](emberhold/game.py) | 布防、回放、战报和重试交互 |
| [emberhold/art.py](emberhold/art.py) | 地图、图标和字体绘制 |
| [emberhold/reports.py](emberhold/reports.py) | 终局数据与 JSON 写入 |
| [scripts](scripts/) 和 [tests](tests/) | 固定布防实验与回归测试 |

## 首波单塔选路实验

在项目根目录运行第一条命令，比较狙击塔放在 (4,6) 和 (4,12) 时的进攻路线。第二条命令逐个塔位测试机枪塔、狙击塔和迫击炮，结果写入新的 CSV 文件。再次导出请更换文件名。

~~~powershell
.\.venv\Scripts\python.exe -m scripts.route_experiment
.\.venv\Scripts\python.exe -m scripts.route_experiment --cell 4 6 --cell 4 12 --all-towers --csv reports/routes.csv
~~~

每次只建一座塔，AI 会重新选兵和选路。每行用同一编队再走一次最短路，损血差等于智能选路损血减去最短路损血。正值表示改道后攻城方造成更多伤害。全队步数相同只显示一个数字，步数不同时按出兵顺序列出。实验只比较首波，无法据此判断整局哪种塔更强。

## 哪个词条改变了胜负

运行 `python -m scripts.modifier_impact --start 1000 --seeds 25 --layouts 机枪 双狙 远程`。
加上 `--json impact.json` 可新建逐波明细文件，已有文件不会被覆盖。

每张地图先检查整套购买队列能否放下，受阻的组合单列。每次只把原局遭遇的一个词条换为常规攻势，
沿用种子、地形、购买顺序和其他波次词条，从头打到终局。这样也能观察悬赏对后续买塔的影响。
胜负变化指从原局到关闭后的变化，生命差按原局减关闭后计算。每次出现单独计数，
同局可能贡献多对，未到达的波次不计入。分组胜率仅描述这些样本，不能直接用于布局排名。

## 验证与打包

在已创建的虚拟环境中运行以下命令。测试使用虚拟显示驱动，不会弹出游戏窗口。

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m scripts.balance
~~~

如果需要重新生成 Windows 试玩程序，在根目录执行以下命令，结果位于 dist/Emberhold.exe。源码变更只在重新打包后才会进入可执行文件。

~~~powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe -m PyInstaller Emberhold.spec
~~~

## 小组协作

按功能创建分支。修改数值时请附上相同布局的前后测试结果。详见 [贡献指南](CONTRIBUTING.md)。提交和 Pull Request 的格式检查与测试配置位于 [.github/workflows/checks.yml](.github/workflows/checks.yml)。
