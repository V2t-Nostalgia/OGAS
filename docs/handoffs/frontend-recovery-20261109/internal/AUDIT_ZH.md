# OGAS 前端恢复内部审计

日期：2026-11-09。本文件仅面向用户，不属于英文 Clean-room 交付包。

## 范围与方法

读取了指定五份文档、当前 Bridge、Electron Main/Preload、Backend Bridge、
PlatformService、Store、相关测试和历史恢复证据。旧 renderer 仅用于辨认历史
功能及其仍然存在的事实，没有复制其实现到交接资料。

本轮未修改任何前后端或测试代码，未启动 Electron、后端、模型或游戏，未提交、
合并、推送或处理现有后台进程。新增文件均在本独立文档目录。
当前 `main` HEAD 为 `9b8a91dd3d9e118c869fb94c83eed2056da53885`，检查时领先
origin/main 23 个提交；大量既有未提交文件保留。

## 历史恢复结论

- 2026-10-26 恢复记录指向基线 `fd975cde1323d2513c7714fd887331de07b58e3a`，
  7 个已跟踪修改与 68 个新文件，共 75 个文件。
- 本次使用 `claude-snapshot-01.json` 内嵌 manifest 对当前 75 个文件逐个计算
  SHA-256：73 个一致，2 个不同。不同的只有 `apps/platform_backend/__main__.py`
  与 `src/iag/platform/service.py`。这说明当前 Bridge 及桌面恢复文件基本仍是当时
  原始字节，不是把今日代码误认为当时实现。
- 历史原始归档仍在；本次没有解压覆盖，也没有重新恢复。逐文件恢复过程、备份和
  历史失败记录仍在 `non-native-20261026/`。
- 相关路径 Git 历史显示 `5cb039c`（2026-10-25）是已提交的非原生桌面集成；
  Claude Bridge 主要工作仍为未提交文件。仅凭 Git log 无法归属后续每一处未提交修改
  的作者和准确日期。
- 无可核实的会话崩溃根因；恢复成功不等于重构完成。

## 当前完成边界

存在：登录与身份流程、启动序列、Shell、Overview、地图、事件中心、主题与声音、
数据轮询、聊天/外交/军事逻辑模块、Main/Preload、Pack 管理、Overlay 控制器、
Python 身份/投影/事件接口及测试源文件。

仍缺失：

1. `apps/desktop/bridge/js/views/command.js`
2. `apps/desktop/bridge/js/views/military.js`
3. `apps/desktop/bridge/js/views/diplomacy.js`
4. `apps/desktop/bridge/js/views/modules.js`
5. `apps/desktop/bridge/js/views/settings.js`
6. `apps/desktop/bridge/overlay.html`
7. `apps/desktop/bridge/docs/PACKS.md`

Shell 仍动态导入五个缺失页面；聊天抽屉也依赖缺失的 command.js。OverlayController
仍以缺失 overlay.html 为目标。不能以逻辑模块存在宣称这些用户流程已完成。
旧 renderer、旧 smoke 测试仍在，和 BRIDGE_INTEGRATION 的“已退休”表述冲突。
打包配置选择 bridge 而不是旧 renderer；旧源码存在并不构成自动回退。

## 已证实的代码问题与风险

### 1. 军事逻辑语法错误仍存在

`bridge/js/logic/military.js:149` 的 `??` 与 `||` 无括号混用。本轮将内容经 stdin
交给 Node 24.19.0 的显式 ES module 语法检查，仍报 SyntaxError。33 个 Bridge
JS 文件中，32 个通过语法检查，1 个失败。没有执行这些模块。

### 2. 隐私契约与后端检查范围不同

以下为静态代码事实，不是本轮发起攻击或动态读取其他帝国所得的结论：

- `bridge.py:260` 的 guard_private 仅在已有 player ID 且请求另一帝国时拒绝。
  未确认身份时没有在此拒绝；之后仍有 require_scope 等其他条件。
- `require_player:254` 只检查 identity 非空，不要求 verified=true。
- HTTP `execution` 无 country_id 时没有玩家 guard，Store 的查询按 session 返回
  所有国家记录（`store.py:182`）。
- `status` 返回当前 session 的 jobs；`jobs/{id}` 只检查 session（identity_inspect
  另有例外），没有 country 过滤；job result 可能包含私有计划和回答。
- events 的读取有 session/player 过滤；显式 seqs/seq 写 read/ack 时直接进入
  mark_events，该函数不再次按 session/player 限定 ID。through_seq 路径不同，先做
  可见事件查询且最多取 500 条。

因此“所有隐私边界已经由后端完整保证”不成立。实际可达性、已有数据泄露范围与
UI 是否会主动请求这些入口，未动态验证。英文资料仅如实描述检查条件和已知缺口，
没有替 Opus 制定修复方案或新验收要求。

### 3. 角色与科研表述存在历史漂移

历史 CONTRACT 将 Research 描述为固定的确定性系统。当前 Harness 存在
research_decision_mode（默认 deterministic），也存在 model 模式，经济角色授权
包含 research；model 模式跳过确定性科研规划。Bridge `_departments` 却无条件
生成 deterministic Research 行。此行不能可靠表明实际配置模式。
最高领袖的 3-5 年战略跨度与唤醒频率也不能混用；当前存在月份频率字段。
这不是要求前端删除科研组件，而是记录原契约与当前事实的差异。

### 4. 文档及协议差异

- Preload 的 dialogs 和 app.info 实际通过 Main 的统一 handle 返回 `{ok,data}`，
  不都是 CONTRACT 表格简写的裸值。backend.state/logs 与 app.windowState 则是裸值。
- overview 科研当前使用 progress_points，界面显示原始点数；历史契约里的 progress
  示例不构成百分比依据。
- startup.ready 只取 backend/store/observation/identity 四项；并非游戏写入就绪。
- CONTRACT 设计光角为 300/145 度；主题数据为 40/225 度。未判定是坐标约定差异
  还是设计漂移。设计背景失焦 10 FPS，当前 ambience 代码 8 FPS。
- 原 pack 格式文档缺失；有容器与内容验证器、有三个主题及官方 cinematic 数据，
  但不是已经完成用户可用的 pack 文档及安装 UI。

## 测试状态与分类

当前新执行的验证仅为只读哈希/文件/源码核对及 33 个 JS 的显式模块语法检查。
普通 `node --check <file>` 曾返回 0，却未能反映该模块错误；显式 module stdin
检查给出可复核错误，本报告不把前者当作通过证据。

2026-10-26 原始日志：Bridge 60 通过、3 失败。失败分别为语法错误、quality
期望 high/medium 不一致、lighting signed-zero 比较。后两项是测试/实现约定不一致，
不能仅凭日志断言实际视觉错误，也不能归咎于服务器环境。

Python 历史 XML 为 83 个计数条目、1 failure、1 skipped；恢复笔记解释为 79
普通测试通过、2 subtests 通过、1 失败、1 跳过。失败是测试期望仅 1 个 save，
却扫描到 263 个；测试仅追加 OGAS_SAVE_ROOTS，没有屏蔽默认本机存档路径，属于
环境隔离假设错误。真实存档验证被 skip。桌面主进程组 12 通过来自恢复笔记，
不是本轮重跑。npm test 的目录发现失败也仅是历史环境证据。

当前测试源未被修复；本轮没有运行会写临时目录/SQLite、启动 HTTP/后端/Electron、
截图、安装依赖或打包的测试。未验证完整 UI、实际 Overlay、NSIS 安装、外部 Matrix、
视觉对比度、4K/多屏与真实帧耗。不存在本轮全量通过或实机验收结论。

## Clean-room 边界与用户裁决事项

英文包仅含描述、必要的 API 字段及来源索引，不含旧前端源码、实现复制或重写步骤。
完整历史设计的语义已在设计参考中保存；原文件保持原位，没有覆盖。

### 后续用户裁决：项目连续性与源码访问

先前审计将原始材料披露列为待用户裁决事项。用户现已明确：本次是继续 2026 年
10 月 26 日中断的 Claude Bridge 重构，不是第二次 Clean-room Reconstruction。
这属于后续裁决，不追溯为 Claude 当年的原始决定。

- `apps/desktop/renderer/**` 是被隔离的旧 Renderer，不得作为 Opus 本次开发的
  设计或实现参考。
- `apps/desktop/bridge/**` 是既有 Claude 重构成果；Opus 已获明确授权直接读取、
  修改、扩展和继续其中全部代码、视觉资源、设计文档、逻辑模块及测试。
- `apps/desktop/src/**` 允许读取和核对接口；是否需要修改取决于实际集成边界。
  相关 Backend Bridge 与 Python 接口允许读取以理解真实契约。
- 原先“未随英文包交付”只描述打包范围，不限制上述源码访问；历史目录所有权
  也不构成 Codex 对 Opus 的现阶段权限管理。不要求放弃已有 Bridge 或推倒重来。

Opus 保持独立设计与实现判断权；本次澄清不指定哪些代码必须保留、重写或删除。

其余需由用户决定而非 Codex 裁决的事项：

- 历史“原生 JS/无依赖”等技术约束在新恢复工作中是否仍沿用。英文包注明其来源，
  没有用它规定 Opus 本次实现路线。
- 当前科研职责与历史 UI 模型、光角数值等冲突如何取舍。原证据并列，不替用户选择。
- 本轮受限未做动态测试；若需要新的运行验收，其范围与副作用需另行明确。

没有向 Opus 发消息，没有安排后续实施，没有调用其他 Agent。
