# Applications

Application 是平台原生的专业能力模块。每个 Application 拥有受严格限制的角色、状态视图、动作类型、规则验证器和模型提示词。

当前内置注册表明确登记：

- `economy_governance`：殖民地建设、资源管理、科技路线、科研计划与研究执行。
- `fleet_operations`：默认关闭的实验性舰队、民用船、殖民、恒星基地、舰船设计与逐舰队编制增援。
- `etc`：native runtime 新工具的显式暂存域，等待最终语义归类；默认不自主执行。

经济与舰队拥有各自的持久会话。科研是经济治理的数据与能力，没有独立 Agent、模型、
会话或调度周期。经济模型直接使用科研工具；所有游戏动作仍经现有执行锁和 Broker 验证。

科研历史身份迁移见 `docs/integration/RESEARCH_ECONOMY_OWNERSHIP_20261114.md`。
旧科研模型配置不得继续加载；只能通过显式离线迁移归档，不能变成隐藏的第二条决策路径。

Python Application 仍必须显式登记。Native runtime 的 `actions/*.cpp` 会自登记
版本化工具清单；尚未归类的贡献默认进入 `etc`，最终归属只改清单/策略，不改 Hook。

跨存档动作通过 `save_continuations.py` 注册固定续接器。模型只记录一次持久意图；新存档
到达后由续接器解析字段并推进状态机，不把纯机械的 ID 解析重新交给模型。
