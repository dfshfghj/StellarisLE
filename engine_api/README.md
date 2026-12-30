# Engine API

| op | 名称 | 说明 |
|---|---|---|
| 1 | `OP_PING` | 任意字节，原样回显 |
| 2 | `OP_HELLO` | 版本、玩家国家、日期等元信息 |
| 3 | `OP_CATALOG` | 引擎数据库静态 catalog |
| 4 | `OP_SNAPSHOT` | 紧凑状态快照 |
| 5 | `OP_EXECUTE` | 单动作执行，返回 ActionResult v1 |
| 6 | `OP_LIST_ACTIONS` | 动作签名与参数表 |
| 7 | `OP_EXECUTE_BATCH` | 批量动作 |
| 8 | `OP_OBSERVE` | JSON `{"country_ids":[...]}` -> Observation |
| 9 | `OP_QUERY_MASK` | JSON `{"country_id":0,"domain":"research"}` -> 动态掩码 |
| 10 | `OP_ADVANCE` | JSON `{"days"/"until_day","timeout_ms","speed","stop_on_popup","pause_after"}` |
| 11 | `OP_CHECKPOINT` | JSON `{"id"?}` -> 逻辑检查点 |
| 12 | `OP_RESTORE` | JSON `{"id"}` -> 恢复逻辑检查点 |
| 13 | `OP_POLL_EVENTS` | JSON `{"country_ids"?}` -> 事件/popup/gate 信号 |
| 14 | `OP_CONTROLLER_CONFIG` | JSON -> 设置控制模式、领域、gate、episode、trajectory |
| 15 | `OP_CONTROLLER_STATUS` | JSON `{}` -> controller/trace/receipt/native 命令状态 |
| 16 | `OP_CONTROLLER_POLL` | JSON `{"timeout_ms":N}` -> 待决策请求 |
| 17 | `OP_CONTROLLER_SUBMIT` | JSON `{"request_id":N,"actions":[...]}` -> 提交策略动作 |
| 18 | `OP_TRACE_QUERY` | JSON `{"clear","type","limit","enable"}` |
| 19 | `OP_RECEIPTS_QUERY` | JSON `{"request_id"?}` -> 动作/命令回执 |
| 20 | `OP_ACTION_CATALOG` | JSON `{}` -> 88 个动作及参数语义/成熟度 |
| 21 | `OP_TRAJECTORY_QUERY` | JSON `{"clear","type","limit","enable","file"}` |
| 22 | `OP_ENV_RESET` | JSON `{"episode_id"?,"clear_controllers","clear_trace","clear_trajectory"}` |
| 23 | `OP_CANDIDATES` | JSON `{"country_id":0}` -> candidate providers |
| 24 | `OP_SAVEGAME` | JSON `{"name":"demo"}` -> 进程内异步入队保存 |
| 25 | `OP_LOADSAVE` | JSON `{"path":"save games/.../x.sav","wait_ms":0}` -> 进程内读档 |
| 26 | `OP_OBSERVE_FLEETS` | JSON `{"country_ids":[1,2]}` -> 舰队观察 |
| 27 | `OP_SHIP_ATTRIBUTES` | JSON `{"ship_ids":[916,919]}` -> 逐舰修正后属性（闪避/硬化/逐武器射程/射角/伤害/冷却/命中/穿透等，主线程原生计算） |
| 28 | `OP_CONSOLE` | JSON `{"line":"..."}` -> 执行控制台命令（`CConsole::RunCommandNow`） |
| 29 | `OP_SET_PAUSED` | JSON `{"paused":bool,"speed"?:1..5}` -> 暂停/继续并可选设置速度 |
| 30 | `OP_MAIN_MENU` | JSON `{"wait_ms"?}` -> 退出到主菜单（`DoResign`） |
| 31 | `OP_NEW_GAME` | JSON `{"design"?:ptr,"wait_ms"?}` -> 从主菜单快速开始新游戏（0/缺省为随机帝国） |
| 32 | `OP_QUIT` | JSON `{}` -> 干净退出游戏进程 |

ActionResult、Observation、Candidates 字段和动作参数表见[`API.md`](API.md).