# StellarisLE

Learning Environment for Stellaris，基于 Stellaris 4.5.2 Linux

裁剪游戏资产并做无头化之后剩余约 200 MB，部署不依赖桌面环境

## 启动

### 开箱即用包

`min_headless_dlc.zip` 解压后直接运行

```bash
cd min_headless_dlc
./start.sh                 # 启动到主菜单并进入交互提示
./start.sh /path/save.sav  # 加载任意存档并进入交互提示
```

启动后可在提示符下直接输入控制台命令；`/` 开头为启动器命令：

`/save [name]`、`/load <name|path>`、`/pause`、`/resume`、`/speed <1..5>`、`/menu`、`/newgame [design]`、`/status`、`/quit`、`/help`

### 手动安装到自己的游戏目录

二进制和运行环境随 Release 中的`min_headless_*.zip` 发布。需要手动安装时，从 Release 包中取出运行时文件，放到 `stellaris` 二进制所在目录：

```text
<game_dir>/start.sh
<game_dir>/run_inside.sh     # Release: min_headless_dlc/game/run_inside.sh
<game_dir>/lible_obs.so      # Release: min_headless_dlc/game/lible_obs.so
<game_dir>/stub_libs/        # Release: min_headless_dlc/game/stub_libs/
```

然后在游戏目录运行 `./start.sh` 或 `./start.sh /path/save.sav`

## 性能

- 启动用时：约 20 秒
- 内存：约 2 GB
- 200 星：平均 15.9 days/s，CPU占用 5.5 核
- 1000 星：平均 4.8 days/s，CPU占用 7.1 核

![200-star CPU and simulation speed vs game date](.github/assets/performance_200_star.png)

![1000-star CPU and simulation speed vs game date](.github/assets/performance_1000_star.png)

## 功能

- 无头化：`LD_PRELOAD` 注入 `lible_obs.so`，以桩替代 GL / X11 / SDL 和部分资产读取，支持加载存档、新建游戏、返回主菜单和退出。
- 进程内桥接：通过 `@le_obs` / `@le_engine` socket 读取游戏状态并执行引擎动作，支持主线程任务队列和性能采样。
- 观测与控制：国家、资源、星球、人口、舰队、舰船设计、科技、事件、市场、外交等读写接口；ActionRegistry 已注册 82 个动作。接口文档见 [`engine_api/API.md`](engine_api/API.md) 。
- MCP 服务：`linux_mcp/` 提供 127 个工具，供 LLM / Agent 直接调用。
- RL / 训练：`engine_api/` 提供快照、Observation、Controller、轨迹采集；`rl/` 提供 Python 客户端和训练环境。
