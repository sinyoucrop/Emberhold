# 余烬要塞 Emberhold

一款用 Python 和 pygame-ce 编写的离线攻防游戏。玩家在 16×16 的战场上保护炉心。每当玩家锁定布防，电脑就重新选择进攻入口、行军路线和兵种组合。守住六波即获胜。

![余烬要塞布防界面](docs/preview.png)

## 在 Windows 上运行

本项目在 Windows 11、Python 3.14 和 pygame-ce 2.5.8 下测试。安装 Python 后，在包含 main.py 的项目根目录打开 PowerShell，依次运行以下命令。首次安装依赖需要联网。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
~~~

后续启动只需执行最后一行。游戏优先读取 Windows 的微软雅黑字体。终局战报保存在本机 reports 目录中，重新开局后只能在 JSON 文件里查看往局记录。

## 开始一局

坐标从左上角 (0,0) 开始，先列后行。橙色箭头是敌军入口，青色晶体是炉心。开局有 120 金币，先尝试在 (11,6) 和 (11,10) 各放一座狙击塔。前五波每守住一波获得 35 金币，炉心不会自动回血。

| 操作 | 用途 |
| --- | --- |
| 1、2、3、4 | 选择机枪塔、狙击塔、迫击炮、路障 |
| 左键、右键 | 放置所选建筑、取消选择 |
| 5、Z | 选择出售并点击建筑返还六成金币、撤销本轮操作 |
| 空格、左右方向键 | 开战或暂停、逐拍查看 |
| F1、F11 | 查看规则、切换全屏 |
| 对比备选路线、重试本波 | 比较两种进攻计划、还原最近一波最初的防线与资金 |

### 验证电脑是否会换路

第一波只在 (4,6) 建狙击塔。电脑会从南门派出 3 名斥候。战后点击“重试本波”，将唯一的狙击塔改放到 (4,12)，电脑会改从北门进攻。两次实战均可造成 9 点伤害，而相同队伍走最短路会被全歼。

电脑根据当前公开地图重新规划，不保留跨局学习结果。算法、参数和测试方法见 [智能体与平衡说明](docs/design.md)。

## 代码导航

| 文件或目录 | 内容 |
| --- | --- |
| [main.py](main.py) | 创建窗口、适配缩放、分发输入事件 |
| [emberhold/config.py](emberhold/config.py) | 地图、建筑、兵种、经济和搜索参数 |
| [emberhold/rules.py](emberhold/rules.py) | 建造检查、通路检查、预算与路径校验 |
| [emberhold/simulation.py](emberhold/simulation.py) | 风险图、Dijkstra 寻路、逐拍战斗和回放数据 |
| [emberhold/agent.py](emberhold/agent.py) | 束搜索、方案评分、对照方案 |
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
