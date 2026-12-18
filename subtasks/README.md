# Subtasks

`subtasks/` 存放面向 AI 训练 / 评测的可重复运行子任务。每个子任务一个独立子目录，公共能力放在 `common/`，统一入口：

```bash
# 在 Linux 上，建议用带 matplotlib 的 pubpy 运行
cd <repo-root>
/opt/miniconda/envs/pubpy/bin/python -m subtasks combat --help
# 或直接运行子任务模块
/opt/miniconda/envs/pubpy/bin/python -m subtasks.combat.run --help
```

## 目录约定

```text
subtasks/
  __main__.py / cli.py     # 子任务注册与分发：python -m subtasks <name> [args]
  common/
    harness.py             # MCP/Engine 会话、console、推进(自动清弹窗)、observe
    dataset.py             # RunWriter: run 目录、JSON/JSONL 流式落盘、run.log
    framebuffer.py         # 纯 Python RGB 画布（无依赖备用/其它子任务可复用）
    video.py               # ffmpeg 原始帧 -> GIF/MP4
  combat/                  # 星系内舰队战斗数据收集子任务
    config.py / run.py     # 参数与 runner
    render.py              # trajectory JSONL -> GIF/MP4/PNG 可视化
    README.md
  fleet_war/               # 舰队指挥战争子任务（只管舰队，不管经济）
    config.py / run.py / policy.py
    README.md
```

## 新增子任务

1. 新建 `subtasks/<name>/`，提供 `run.py`（`main(argv=None) -> int`）和 `README.md`。
2. 在 `subtasks/cli.py::REGISTRY` 注册：`"<name>": "subtasks.<name>.run"`。
3. 复用 `common.harness.GameSession` / `common.dataset.RunWriter`；输出按 run 目录落盘，至少包含：
   - `run.json`（配置/元数据/结果摘要）
   - 流式日志与 JSONL（逐日/逐样本 flush，避免等结束才输出）
4. 渲染可选：优先使用 `matplotlib`（pubpy）+ `PIL` + `ffmpeg`；没有 matplotlib 时可在子任务里自行适配。

## 运行环境

- Linux 宿主：MCP/Engine API socket 直接可连；
- `pubpy`（`/opt/miniconda/envs/pubpy/bin/python`）包含 `matplotlib`、`PIL`、`numpy`、`torch`；
- `ffmpeg` 在宿主 PATH 中，用于输出 GIF/MP4；
- 训练数据主要看各子任务 run 目录里的 JSONL；每个 run 目录可独立复制/归档。
