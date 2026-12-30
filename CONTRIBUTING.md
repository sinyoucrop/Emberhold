# 小组协作指南

所有目录由小组共同维护。先用 Issue 记录问题与复现步骤，避免多人同时修改同一处逻辑。每次 Pull Request 尽量只处理一个功能或问题。

## 建立开发环境

在项目根目录运行以下命令。开发依赖包含游戏运行依赖和 Ruff。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
~~~

## 提交前检查

1. 从最新 main 分支创建功能分支，例如 feat/replay 或 fix/target-order。
2. Python 文件名用英文小写和下划线，类名采用大驼峰。保存为 UTF-8，使用四个空格缩进。新增核心函数请用中文说明输入、规则依据和边界情况。
3. 运行格式化检查、静态检查和回归测试。CI 通过 `SDL_VIDEODRIVER=dummy` 与 `PYTHONUTF8=1` 执行无窗口检查；规则变化应补充能复现差异的测试。

~~~powershell
$env:SDL_VIDEODRIVER="dummy"; $env:PYTHONUTF8="1"
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

macOS / Linux 可将上述 Python 路径替换为 `.venv/bin/python`，格式自动修复执行 `ruff format .`。

4. 检查 git status 和 git diff。不要提交虚拟环境、个人战报、缓存或打包产物。打包程序可单独作为发布附件。
5. 在 Pull Request 里写明改动、验证方法与结果。界面改动附截图，数值或智能体改动附 `scripts.balance --map all` 的同布局逐波对照；涉及跨场景或消融评估时可补充 `scripts.scenario_experiment` 或 `scripts.benchmark_report` 结果。合并前检查自动测试结果。

## 定位问题

- 路线穿墙时，先检查 rules.validate 和 Field.routes 使用的可通行格是否一致。
- 预演和实际伤害不一致时，固定防线与编队，比较 Field.simulate 在开启和关闭记录时的结果。
- 回放导致金币变化时，检查界面是否误调用了 Game.launch。回放只应调用 Game.start_play。
