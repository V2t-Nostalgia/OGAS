# Applications

Application 是一组动作的归属域，Broker 按它分配授权和执行后端。

- `registry.py`：内置登记，`economy_governance`、`fleet_operations`、`etc`。
- `native_discovery.py`、`native_selectors.py`、`native_tools.py`：把原生运行库的查询与动作接成工具。

原生运行库的 `actions/*.cpp` 自登记版本化工具清单；尚未归类的进入 `etc`，归属只改清单，不改 Hook。
