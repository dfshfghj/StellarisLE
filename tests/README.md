# tests/

可复用的回归与端到端测试脚本。

## E2E / 实机回归

- `e2e_test.py`：一次启动全量读工具校验 + 65 动作成功/失败用例，流式日志与 JSON 报告
- `controller_e2e_test.py`：Controller 调度、Gate、批量回执、规则策略、恢复与稳定性
- `action_registry_e2e_test.py`：通用 Action Registry 经 Controller AI 执行器的多领域动作验证
- `policy_e2e_test.py`：Observation/Candidates/Planning/策略/Gate/轨迹/环境生命周期
- `rl_engine_test.py`：Engine API 协议、快照、动作、批量与写入回归
- `colony_policy_test.py`、`extra_actions_test.py`：殖民地政策与附加动作验证

## 离线与冒烟测试

- `mcp_contract_test.py`：离线 MCP 契约（工具数/唯一性/schema/stub/错误码）
- `mcp_smoke.py`：MCP 无参工具冒烟
- `offline_model_test.py`：Catalog/TechGraph/Feature/Batch/Model/Policy 离线测试（pubpy torch）
- `bc_smoke.py`：BC smoke 与 checkpoint