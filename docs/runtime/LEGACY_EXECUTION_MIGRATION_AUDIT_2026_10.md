<!-- SPDX-FileCopyrightText: 2026 Imperial Auto Governor contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# 旧执行链与原生替代能力审计

> 历史审计：本文及相邻 JSON 清单冻结在下列 `4a04dfe` 基线，不能据此推断
> 当前 4.5.2 的 SDK 覆盖率或生产动作准入。后端迁移建议本轮没有执行，
> 已有版本/权限/证据 gate 不变。当前前端移植验证见
> [移植记录](../CONTROL_CENTER_UX_PORT_0_6_0_ALPHA_1.md)。

审计日期：2026-10-13。源码基线：`4a04dfe13b13fe7fd1c99d21367b589ffb355922`。
本次只在云端读源码、运行离线测试和修改网页体验，没有连接游戏、房主桥或用户服务器。
下文的实机证据均是仓库已有记录，不是本次重新实测。

## 结论与边界

旧执行链目前不能整目录删除。需要分别处理三种不同的职责：

1. **截图、模板守卫与固定坐标点击**：`fixed_click.py` 选择 Windows/X11 实现；
   仍被 `carrier_click` 执行链和控制中心的校准接口使用。
2. **网络会话代理与发包**：`session_proxy.py` 管理可靠流、序号、ACK、命令插入及确认，
   `SessionProxyController` 管理进程和动作提交；经济、舰队及科研仍有实际依赖。
   这条链本身并不要求截图点击，不能与第一类混为一谈。
3. **纯封包/命令体构造工具**：`packet/`、`parse_arm_document` 和
   `_build_request_record` 还被原生动作生成器及两个复杂命令的诊断适配器复用。
   原生 capture-backed 路径重建 `CCommand` 后通过游戏线程提交；它不发送捕获包，也不点击坐标。

按用户追加要求，本次已移除网页的旧点击模式、截图校准、坐标选择、试点按钮与相关事件。
旧配置下，可能触发该链的经济聊天、执行规划、执行式经济巡检、启用自动建设及解除执行锁
不再提供可操作入口；只读规划/巡检、历史记录、暂停与紧急停止仍可使用。
页面提示用户明确选择并保存会话代理，不自动迁移，也不停止已运行的后台任务。
服务端保存时省略旧模式或旧守卫字段将保留当前值，防止删除控件后默认值误改配置。
后端执行实现、权限门槛、校准 API、CLI、自动任务和历史研究证据全部保留。
这是前端入口退役，不是后端功能已经删除；详细增量见
[`CONTROL_CENTER_CLICK_UI_RETIREMENT_2026_10.md`](../CONTROL_CENTER_CLICK_UI_RETIREMENT_2026_10.md)。

## 当前调用链

| 入口/调用者 | 实际依赖与用途 | 直接删除的影响 |
| --- | --- | --- |
| `web_console.py`（API 保留；`app_v2.js` 已无校准调用/旧模式入口） | `/api/calibration/capture`、`commit`、`test` → `fixed_click`；后端配置仍接受 `carrier_click` / `session_proxy` | 直接删除会破坏旧客户端、CLI/后台仍启用的经济执行；本次仅撤下网页入口 |
| `economy_governance/agent_tools.py` | 注入的 `execute_run` 默认来自 `iag_supervisor`；`SessionProxyController.status()` 提供执行就绪状态 | 五类建设/变更的执行及就绪检查受损 |
| `iag_supervisor.execute_run` | `session_proxy` → `arm_and_wait`；`carrier_click` → 固定坐标序列与房主入站改写；显式 Linux NFQUEUE 研究回退 | 经济执行、确认记录和回退功能受损 |
| `fleet_operations/agent_tools.py` | 舰船设计、新舰队模板、增援序列，以及 `execute` 的单动作/顺序动作直接调用 Controller | 舰队、民用船、殖民、星基、陆军等现用能力失效 |
| `research_strategy/agent_tools.py` | 经 Broker 的 `execute_sequence`；`SessionProxyBackend` 解析 `ResearchTarget` 后提交 Controller | 科研开始仍依赖代理；停止也可能走代理 |
| `save_continuations.py` | 新存档续办检查 `execution_mode == session_proxy`，再进入 Application | 新舰队创建等跨存档流程不能仅靠单个原生动作替代 |
| `broker.py` | `SessionProxyBackend`、可选 `NativeRuntimeBackend`；动态 manifest 合并不会自动启用 paired action | 注册能力不等于可执行能力 |
| `protocol_compatibility_control.py`、`run_protocol_compatibility_suite.py` | 离线 `build_action_probe` + 受控联机 Controller | 协议诊断和逐项验收入口失效 |
| `_native_capture_adapter.py` | 从 `session_proxy` 导入 `parse_arm_document` / `_build_request_record` | `configure_ship_automation`、`create_ship_design` 的原生诊断目标无法构造 |
| `generate_capture_actions.py` | 同样复用 parser/builders 与 `OFFLINE_FIXTURE_TARGETS`，差分推导字段补丁 | 25 个生成动作失去可重复生成与一致性检查 |
| `apps/host_bridge/iag_host_interceptor.py` | `packet/` 的建设/升级/替换改写与可靠记录解析 | 房主桥现有入站改写能力失效 |
| `windows_fixed_click.py` | 复用 `x11_fixed_click.py` 的校准、模板评分和读写工具 | 仅删除 X11 文件也会破坏 Windows 路径 |
| `windows_agent_gui.py`、`IAGWindowsAgent.spec` | 代理 worker 分发、冻结打包资源与运行依赖 | 只清理 Python import 图仍不足以安全删包 |

`test_execution_architecture.py` 将经济/舰队的六个旧导入符号冻结为迁移债务；
测试通过表示没有新增越界依赖，不表示这些旧路径已经退出运行。
机器可读的直接 Python 导入与完整 action 清单见
[`LEGACY_EXECUTION_INVENTORY_2026_10.json`](LEGACY_EXECUTION_INVENTORY_2026_10.json)。
它不包含动态 worker/打包引用，须结合上表阅读。

## 逐类替代能力

基线共有 **30 个 semantic action**、**28 个 protocol command**。
原生实现为 3 个直接实现和 25 个生成描述符；另外两个 semantic action 是编排能力，
不能用底层命令数代替功能覆盖率。

| 动作 | 当前生产依赖 | 原生证据/缺口 |
| --- | --- | --- |
| `move_fleet` | Fleet 仍有旧提交路径；registry 列出 proxy/native | 原生直接实现 `live_verified`；注意具体 `SessionProxyBackend.supports` 只支持科研，不能仅凭 registry 的 enabled 字段判定 Broker 可走 proxy |
| `attack_fleet` | Fleet 仍用现有执行链 | 原生直接实现 `live_verified`，registry 启用 native；Application candidate resolver 迁移尚未据此完成 |
| `stop_research` | Research → Broker，可走 proxy/native | 原生直接实现 `live_verified`；仍受配置、manifest、权限和候选检查约束 |
| `build_building`、`upgrade_building`、`replace_building`、`build_district`、`build_zone` | Economy → supervisor → proxy 或 carrier click | 五个生成动作均有存档验证，仍为 `paired_capture`；生产语义解析及拒绝门槛未全完成 |
| `move_fleet_to_coordinate`、`set_orbital_bombardment_stance`、`land_armies`、`repair_fleet`、`upgrade_fleet` | Fleet → Controller | 五个生成动作均有存档验证，仍为 `paired_capture` |
| `recruit_army`、`order_colony_ship_and_colonize` | Fleet → Controller，部分能力有资源预留/跨存档续办 | 两个生成动作有存档验证，仍为 `paired_capture` |
| `build_starbase` | Fleet → Controller | 原生已提交且玩家确认可见订单；缺后续存档后置条件，仍为 `paired_capture` |
| `colonize_with_existing_ship` | 协议构造/候选路径保留 | 仅离线重建证据，实机批次未提交；六项晋升门槛均未完整验证 |
| `upgrade_starbase`、`set_starbase_module`、`set_starbase_building` | Fleet → Controller | 三个生成动作有存档验证，仍为 `paired_capture` |
| `start_research` | Research → Broker → proxy | 生成动作有存档验证，仍为 `paired_capture`；native 尚未成为生产替代 |
| `build_ship`、`configure_ship_automation`、`create_ship_design` | Fleet → Controller | 三个生成动作有存档验证；后两者还依赖私有命令体适配器；全部仍为 `paired_capture` |
| `create_fleet_template`、`add_fleet_template_ship`、`remove_fleet_template_ship`、`reinforce_selected_fleet` | Fleet → Controller/序列 | 四个生成动作有存档验证，仍为 `paired_capture` |
| `create_new_fleet`、`reinforce_fleet_to_target` | 模板/增援编排、资源记账、必要时等待新存档 | 无同名单动作原生替代；必须保留顺序、副作用确认、部分完成与续办语义 |

这 25 个生成动作中，23 个有存档证据，1 个只有玩家可见确认，1 个未实机提交。
依据是 [`CAPTURE_BACKED_NATIVE_ACTIONS_4_4_6.md`](CAPTURE_BACKED_NATIVE_ACTIONS_4_4_6.md)
及对应源码描述符，而非把研究结果视为全量生产支持。

## 替代仍需通过的门槛

- 对每个动作提供从新鲜 semantic target 到后端私有字段的 resolver；
  模型和 Application 不接触 queue/context/record hex。
- 保留候选层的归属、唯一性、容量、资源和存档新鲜度检查。
  已有记录证明 native validator 接受不保证真正产生合法状态变更。
- 补无效 ID、错误权限拒绝证据；一次副作用提交、请求冲突和结果不确定状态不得弱化。
- 对动作取得新的存档后置条件，才能将 pending 标为 confirmed；补齐建站及现有殖民船的缺口。
- 原生生成动作目前限特定 Linux 4.4.6 Build ID；Windows 缺 byte-factory profile，
  新重建路径的多人联机行为未建立。不能因 Linux 离线检查通过而移除 Windows/联机功能。
- 聊天的原生 UI probe 和 PySide overlay 是展示/传输界面，不是游戏动作执行后端，
  不能把它们当成上述动作的替代能力。

## 建议的最小后端迁移顺序（尚未实施）

网页入口已先行撤下。后续应把“完全移除截图/屏幕点击”和“完全移除网络代理”拆成两次验收：
前者可继续使用不依赖截图的 `session_proxy`；后者要先补齐原生生产能力。
两者都需要确认仍使用旧配置的 CLI、后台自动任务及外部 API 客户端，不应直接改默认值冒充迁移。

1. **先拆职责、保持字节一致**：把现有 parser、target、record builders 及相关常量
   移到纯协议构造模块；`session_proxy`、生成器、私有 adapter 均依赖该模块。
   迁移时保留当前调用适配，要求 28 个离线 fixture 与 25 个生成命令体逐字节一致。
   不引入网络、截图或进程副作用；避免把 `packet/` 整体视为可删除的旧实现。
2. **按动作接入生产 resolver**：先选择已有直接原生实现和存档后置条件的动作，
   将对应 Application 从旧 Controller 调用移到 Broker，逐个缩小 architecture allowlist。
   每个动作独立验收其权限、资源、部分完成与存档确认，不批量改 enabled 列表。
3. **补平台与联机证据**：明确最低支持平台/版本，再验证 Windows profile 和多人路径。
   实机执行由用户另行授权；当前云端任务不执行这些步骤。
4. **分开删除两类有副作用实现**：确认所有 `carrier_click` 调用方已显式迁移后，
   再移除校准 API、截图/固定点击实现与对应运行依赖。原生链尚未接管的动作继续使用代理。
   最后只有依赖清单的生产调用、配置、打包、诊断和续办都有替代或明确批准放弃，
   才移除网络注入实现。纯构造器、离线 fixture、必要的命令体适配与历史研究记录继续保留。

## 交给 Iris 与用户的决定

| 决定 | 建议 | 对功能的影响 |
| --- | --- | --- |
| 第一阶段是否允许保留纯协议命令体构造工具？ | 允许，限定为无副作用的 parser/builders | 保留生成复现、诊断及复杂原生命令的构造能力；不等于保留坐标点击或网络注入 |
| 淘汰是否要求 Windows 与多人联机同时保留？ | 在没有替代证据前保留现用路径 | 否则会缩减当前支持范围，必须由用户明确接受 |
| 是否接受按动作逐步迁移？ | 逐项迁移并验收 | 允许尽早改善已具备替代能力的动作，不虚报其余动作完成 |

本次已完成用户授权的前端入口移除；没有删除任何后端动作、改动授权门槛或运行实机迁移。
上述决定只影响后续后端清理，不阻塞本轮网页成果验收。
