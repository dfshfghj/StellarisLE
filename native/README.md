# native/

构建注入库 `.so`

## 目录

| 路径 | 用途 |
|---|---|
| `le_obs/le_obs.c` | 入口 |
| `le_obs/le_obs_core.c` | 日志、故障恢复、内存读写、代码补丁、pacing 跳板、主线程任务队列 |
| `le_obs/le_obs_headless.c` | 实现 headless：插 GL/X11/SDL stub、资产屏蔽 |
| `le_obs/le_obs_perf.c` | 性能优化 |
| `le_obs/le_obs_server.c` | `@le_obs` 文本协议命令、游戏状态辅助、采样 profiler、服务线程 |
| `le_obs/le_obs_api.c` | C ABI，Engine API 使用 |
| `stub_libs/build.sh`、`stub_libs/stub_gl.S`、`stub_libs/stub_x11.S` | headless 用的libGL、libX11 stub，执行 `./build.sh` 编译 |
| `stubs/nakama_stub.c` | 替代 `libnakama-sdk.so`，删除 Paradox 遥测 |
| `stubs/steam_api_stub.c` | 替代 `libsteam_api.so`   |

## 构建

```bash
cd engine_api
./build.sh
```

产物 `engine_api/lible_obs.so`，通过环境变量 `LD_PRELOAD=/game/lible_obs.so` 注入。