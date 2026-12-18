# StellarisLE

Learning Environment for Stellaris，基于 Stellaris 4.5.2 Linux

裁剪游戏资产并做无头化之后剩余约 200 MB，部署不依赖桌面环境

## 性能

- 启动用时：约 20 秒
- 内存：约 2–3 GB
- 200 星速度：约 33 days/s
- 1000 星速度：约 6 days/s

## 功能

- 无头化：`LD_PRELOAD` 注入 `lible_obs.so`，以桩替代 GL / X11 / SDL 和部分资产读取，支持加载存档、新建游戏、返回主菜单和退出。
- 进程内桥接：通过 `@le_obs` / `@le_engine` socket 读取游戏状态并执行引擎动作，支持主线程任务队列和性能采样。
- 观测与控制：国家、资源、星球、人口、舰队、舰船设计、科技、事件、市场、外交等读写接口；ActionRegistry 已注册 82 个动作。接口文档见 [`engine_api/API.md`](engine_api/API.md) 。
- MCP 服务：`linux_mcp/` 提供 127 个工具，供 LLM / Agent 直接调用。
- RL / 训练：`engine_api/` 提供快照、Observation、Controller、轨迹采集；`rl/` 提供 Python 客户端和训练环境。
