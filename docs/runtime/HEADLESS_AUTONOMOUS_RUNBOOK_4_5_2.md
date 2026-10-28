# Headless 自动执行与能力晋级（Stellaris 4.5.2）

本入口复用生产 `ExecutionBroker → NativeRuntimeBackend → NativeRuntimeClient`，
再进入原有 `CGameIdler` 请求队列、Native Provider、Builder 和 Session Post。
`headless_validation.py` 只负责场景、证据及测量；没有第二套 Command Registry、
构造器或原生队列。已有自动场景覆盖科研启动、科研取消和普通新建建筑；当前还可
通过同一公共账本复用 Phase II 的通用契约，在当前原生对象上重新绑定参数并验证。

本入口选择性复用 Astra 的 `fd9d28aab17bafe3613bfb6cc1daf8578cb43c78` 成果，
不覆盖其独立工作树，也不把原有 M1–M4 验收数字当作新增覆盖。下文 controller-19
信息是原始集成来源；本次实际运行以新的部署清单、源码哈希及独立证据目录为准。

## 固定身份与依赖

- Linux ELF Build ID：`121ecb516cbc5f1d39917fbcc36620534384e2c2`。
- ELF SHA256：`1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`。
- Headless 使用 M1/M2 已验证的 `a4b81339ba1f25b33e7e01aee822dd7b307744f7`；
  本轮不需要修改其源码。GPL-3.0 来源及既有修改保留在该仓库。
- 实验 SDK fingerprint：`6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`。
  必须同时使用对应的 `recovered_linux_sdk.hpp` 和 `.json`，不能只依据版本号匹配。
- 依赖：Python 3.11+、OGAS Python 依赖、CMake、C++20 编译器、Xvfb、Mesa。
- 本轮 Phase II 集成来自 controller-19 的实际源码快照，归档 SHA256：
  `f832765c33037147d09a294dbaf04580cb54f34d11933da65b23541ac1e9613c`。
  它当时尚未合并，因此没有虚构上游 commit；本分支保留了导入及适配。

## 构建并启动

以下变量指向独立数据盘目录。`R`、`RUN`、构建目录和证据输出目录都必须是本次实验所有。
既有安装只读，已有正常游戏的 PID、端点及配置不参与此流程。

```bash
R=/media/nostalgia/data_disk1/experiments/ogas-headless-m3-m4-20261021
OGAS="$R/worktrees/OGAS"
TOOLS="$OGAS/services/stellaris_native_runtime/tools"
SDK="$R/sdk"
GAME=/media/nostalgia/data_disk1/experiments/ogas-headless-20261020/game
HEADLESS=/media/nostalgia/data_disk1/experiments/ogas-headless-20261020/builds/headless-disconnect.so
PY=/home/nostalgia/iag-native-broker-venv/bin/python
RUN="$R/work/new-run"                 # 必须不存在；选取独占 TCP 端口

cmake -S "$OGAS/services/stellaris_native_runtime" -B "$R/builds/runtime-new" \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo -DIAG_NATIVE_RUNTIME_BUILD_TESTS=ON \
  -DIAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="$SDK/recovered_linux_sdk.hpp"
cmake --build "$R/builds/runtime-new" --parallel 1
ctest --test-dir "$R/builds/runtime-new" --output-on-failure
cmake -S "$OGAS/services/stellaris_native_runtime/research" -B "$R/builds/capture-new" \
  -DIAG_STELLARIS_RESEARCH_BUILD_TESTS=ON \
  -DIAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="$SDK/recovered_linux_sdk.hpp"
cmake --build "$R/builds/capture-new" \
  --target iag_stellaris_command_probe_4_5_2 iag_command_probe_4_5_2_test --parallel 1
ctest --test-dir "$R/builds/capture-new" -R command_probe --output-on-failure

"$PY" "$TOOLS/headless_experiment.py" start --run-dir "$RUN" --game "$GAME" \
  --headless-library "$HEADLESS" \
  --runtime-library "$R/builds/runtime-new/libiag_stellaris_native_runtime.so" \
  --probe-library "$R/builds/capture-new/libiag_stellaris_command_probe_4_5_2.so" \
  --save /absolute/path/to/disposable.sav --port 18805 --timeout 14400

"$PY" "$TOOLS/headless_validation.py" --run-dir "$RUN" \
  --sdk "$SDK/recovered_linux_sdk.json" --output "$R/evidence/new-run"
```

启动器验证二进制身份，将共享库复制到该次运行的私有目录，并建立独立 HOME、
Xvfb、Runtime socket、控制端口、日志及原生存档目录。记录 PID、启动 ticks 和 exe；
每次操作复核三者。替换源码或重新构建不会改变已经加载的库。

## 自动流程与边界

1. 从 Runtime 的真实 SDK catalog 发现可用 native-domain Provider，读取当前国家、
   世界、日期和 Runtime instance；从原生存档提取科技语义区域。
2. 取消科研没有候选时，先发现并启动一个合法科研，独立确认其活动状态，然后取消。
3. 对最多 16 个有界候选复用同一加载实例。科研完成验证后立即取消，以恢复前置状态。
4. 建筑优先扫描当前真实对象。没有合法候选时，默认依次推进 30、180、180 天，
   每次确认日期差及原生暂停字段并保存快照，再重新生成参数、调用原生 IsValid。
5. 日期预算耗尽后可选择 `--scenario-save /absolute/native.sav` 指定的下一快照。
   当前 pinned Headless 每进程只支持一次加载；快照切换会停止确定的旧实验 PID，
   在新的 `-sN` 目录启动。它不是廉价的进程内 reload，计时包含完整启动成本。
6. `--commands` 可选择这三个已恢复操作的子集；`--step-days` 后不传值可关闭推进。
   `--candidates N` 限制候选数量；这些上限表示本轮搜索预算，不表示其余状态不可达。

`pause` 文本确认不作为暂停证据。驱动读取 `state.clock.paused`，必要时发送
空格并执行两个帧，再读字段。真实 Command 仍通过 Session 正常生命周期执行；
不会直接调用 Execute。科研后置条件来自 Runtime 的原生活动研究列表；建筑后置条件
来自独立的原生保存结果，必须出现一个新的、目标语义匹配且实际属于队列的条目。

日志缺失的启动瞬间会等待，端口检查允许已退出监听器遗留的 TIME_WAIT，同时拒绝
活跃监听器。存档切换失败后旧世界已经退出时，可用新的输出目录恢复选定快照：

```bash
"$PY" "$TOOLS/headless_validation.py" --run-dir "$RUN" \
  --restore-save /absolute/path/to/selected.sav \
  --sdk "$SDK/recovered_linux_sdk.json" --output "$R/evidence/restored"
```

仍在运行的同一实例使用 `--session /absolute/path/to/session-UUID.json` 继续；该文件
位于上次输出目录，含私有 token。日期以重新观察的原生日期更新，世界、instance 和
进程寿命必须保持一致。不同输出目录不会绕开同一实例的 `capabilities.sqlite`。
存在未知执行结果时，不能新建 request ID 重投，也不能靠推进日期绕过限制。
应保留原 request、capture、保存结果并使用同一证据账本完成 reconciliation。

## 生产侧消费

公共 `NativeCapabilityStore` 保存阶段与原始证据；`NativeRuntimeTool`、
`ActionRegistry` 和 `ExecutionBroker` 消费相同的 manifest。科研和建筑使用
`ResearchNativeDomainProvider`；Phase II 的市场、限制星系和空舰队模板路径仍使用
同文件中的 `PhaseTwoCapabilityProvider`。二者共用存储、客户端和生产 Backend。

| 阶段 | 执行资格 |
|---|---|
| static_recovered / candidate_generated | 无 |
| native_valid | 参数来源已恢复且一次可靠原生验证通过，即注册通用 Action；调用时重新绑定并校验当前参数 |
| live_verified | 已测操作范围有真实效果证据；目标当前状态仍须重新校验 |
| execution_pending / accepted_unverified / indeterminate | 不自动重投 |

正常游戏可通过 `build_execution_broker(..., native_capabilities=provider)` 或已使用的
`capability_broker(provider)` 接入同一公共 Broker。普通游戏不需要 Headless 控制代码。
传入它自己的 Runtime client、当前状态 reader、capture window 和本地能力账本，
在目标 PID 重新生成并验证候选，再向公共 Registry 发布该候选的执行资格。
不能把 Headless 的地址、world identity、token 或旧日期候选复制到正常游戏执行。

一次完整的原生合法性、Session 接受、执行 dispatch 和独立后置条件足以晋级。
目前建筑只支持 `ordinary_new_building`：确切的 32-byte `CBuildableBuilding`、
空 old-building ref，以及完整外层 Command。升级、替换或其他拥有型 payload
不继承此证据。科研参数来自实际技术定义和原生 Provider；国家是调用参数，不是
能力身份。具体调用仍须重新发现合法候选，并使用对应国家的效果查询。

`--seed-ledger /absolute/capabilities.sqlite3` 通过 SQLite backup 复制现有证据和
通用契约；旧进程的候选引用和未决请求不在新世界重放。`--generic-rounds N` 在
同一引擎内进行有界扩展和自然推进，使用现有 `PhaseTwoCapabilityProvider`、
候选准备和 Broker；没有 Headless 专属 Registry、Builder 或原生队列。
生成的 Action 在 `native_valid` 时即公开，不等待效果验证。只有有明确效果查询的
候选才由实验调度自动提交；其余可调用能力保留准确的较低证据等级。

`confirmed_by_packet` 是既有通用 ExecutionResult 的兼容枚举；此入口的
`backend_id=native_runtime`、Session capture 和原生状态才是证据，不代表注入网络包。

## 输出与性能

每次新目录含 `discovery.json`、不可覆盖的 `responses/`、`executions/`、
`timings.jsonl`、`summary.json` 或 `failure.json`，以及私有 session 文件。
每个世界的账本在 run 根目录；原生存档及 SHA256 在 `run/saves/`。
Raw 证据保持原样，修正说明与汇总另写文件。

计时区分启动、LaunchSave、场景推进、候选生成/原生验证、Session Post、执行
dispatch 观察、效果读取、后置条件判断及存档持久化。嵌套 wall-time 不能相加；
native_us 仅表示游戏线程内调用。科研优化复用了 Post 前后的原生状态读数，减少
重复 RPC；前后读数仍位于真实 Post 两侧。存档、GUI 状态和游戏线程调度成本应
与微秒级构造/IsValid 分开报告。

未知 Command 的业务后置条件和前置动作仍需要恢复。本入口不会由任意 IsValid=true
猜测效果，也不宣称对全部 351 种 Command 进行无条件自主执行。扩大覆盖时继续
扩展现有 Provider 和语义效果查询，保留已恢复的 SDK/Builder/队列。

## 全目录分片与 Human AI

`headless_validation.py --catalog-rounds N --worker-index I --worker-count K`
使用 `headless_frontier.py` 对完整 SDK 目录作稳定、不重叠的类型分片。成功注册的
`native_valid` / `live_verified` 类型退出主搜索，与证据来自哪个国家无关。
原生 bounded resolver、已有 correlated Provider 和 constraint codec 共用原 SDK、
Builder 及游戏线程队列，不需要为每个 Command 增加 C++ Action。

各实例须使用独立 run、socket、端口、HOME、存档和控时锁；
`--capability-ledger` 可指向同一 `NativeCapabilityStore` SQLite 文件。通用合同共享，
具体候选、引用、未决请求仍严格绑定各自 PID/start ticks/world/Runtime。按实测峰值
预留内存，不能仅按 CPU 核数启动实例。新库只在新实例加载，不热替换已映射库。

默认在绑定后的冻结 Headless 夹具中检查 Human AI。精确 ELF 的
`AccessCheatManager` 和 `CToggleHumanAI::Execute` 证明其两个进程级状态位；
它们不是持久化 Country 能力。仅在实际设置为 OFF 且没有未决启动意图时，调用
已有 Headless `console ToggleHumanAI`，随后重读原生设置。控制台原生 handler
自行构造并调用 `PostCommandToSession`；OGAS 不直接调用 Execute 或写状态内存。
`--no-human-ai` 可显式保留被动玩家夹具。读取或启用失败会留下准确缺口，不能
阻断其他 AI 国家的研究。控制台文本、状态位、执行捕获和自主行为是不同证据。

自然捕获入口按当前 world 筛选，不按 `country=0` 筛选。完整 owning payload 或
多 Country 字段尚不能确定 actor 时，保留原记录和未归因标记，不能冒认为玩家样本。
全目录循环继续消费这个入口；它不只读取玩家国家的 bounded 候选。

`headless_scenarios.py` 根据真实存档对象库存和当前原生结果给出有界场景选择。
调度器沿既有 `Engine.advance/reload` 消费可证实的推进或替代存档，再绑定新世界；
缺少调用者输入、ABI 或语义并不意味着推进日期就能解决。原始存档不修改。
`OUTPUT/STOP` 在当前原生工作窗口结束后生效；未知副作用不因新输出目录、
新国家或新日期而获得自动重试资格。

### 2026-10-21 的观测

用户提供的三个开局夹具分别为地球联合国、人类联邦、人类方舟国家，实际版本均为
4.5.2、日期均为 2200.01.01。原正常游戏已由用户退出，不再作为存活捕获源。
首批两个 Headless 实例的原生 session 状态确认为 `human_ai=false`。经原生控制台
Producer 启用后，两实例均取得 `CToggleHumanAI` 的 Session/Execute 捕获，首月推进
又分别观测到玩家国家 15 / 7 条自然执行记录，并同时观测到多个其他 AI 国家。
这不提升普通 Command 的生产证据等级，也不证明所有 AI 路径已覆盖。

该轮还暴露出国家枚举反复生成整个能力 manifest、反序列化其他进程历史候选的
侧车开销。当前实现缓存同一映射 Runtime 的不可变 actor-binding 元数据，并在
SQLite 中先按进程寿命筛选候选，再执行完整上下文校验。没有削弱版本、权限或
对象生命周期 gate。独立原始记录、失败的手工 save 目录请求及修正归档均保留在
私有 Phase II evidence root，不将本地路径冒充公开下载证据。

后续分片在切换场景时曾遇到 loopback 控制端口 `EADDRINUSE`。该次失败发生在
新进程启动预检，不是 Native Command 异常。旧 PID 完全退出后，新场景使用新分配
的空闲端口，而不是立即复用旧连接的端口；实际端口以新 `session.json` 为准。
恢复前仍须核对 started/completed 和未决提交，不能盲目重放。正常运行的另一分片
不为此停止。相关跨国家样本传递、Human AI 开启/不重复切换及场景端口回归已加入
既有测试体系；mock 测试、原生状态位和实际自主行为仍分别记证。

同轮还修复了场景路径 `str`/`Path` 比较和跨轮次的旧 run/session 选择：后续轮次
跟随实际引擎目录和准确的 session 文件，不按随机 UUID 的字典序选择 grant。
成功加载的输入夹具哈希进入已有场景历史，避免重新绑定后重复选择同一输入。
修正版两个分片已实际完成新场景加载、Human AI 再确认及后续 catalog 报告；这证明
调度续跑，不等同于对这些 Command 的真实效果验证。

### 从对象取得执行国家

没有显式 `CCountry` 字段不代表 Command 没有执行主体。精确 4.5.2 ELF 的
`CFleet::GetControllerRef`（`0x2916560`，`8b8748040000c3`）返回完整的国家引用；
现有移动 Action 已使用同一 getter。通用研究链现可对只有一个普通 `CFleet`
引用的结构选择 `fleet_controller.<field>`，不为每个 Command 或国家新建适配器。
这不会解除其他字段的参数关系、非恒真谓词和生命周期要求。

Python 从当前数据库解析舰队和控制国家并检查读取稳定性；原生 approve / Post
再次解析完整引用，复核控制者与实际调用国家一致。单次 approval 也绑定该国家。
候选身份包含实际执行国家，通用能力合同身份不包含国家值。Broker 调用不同参数时
仍重新构造、检查归属并调用原生 IsValid，不复用旧实例的合法性。

这需要实际加载的 revision 9 Runtime 在 manifest 中明确声明
`command_parameter_or_fleet_controller`。旧版只支持显式国家字段的 Runtime 不会
暴露新增派生 actor 合同。新库先离线构建及回归，只能在新隔离进程中加载；安全
交接须先确认旧控制器停止、请求全部配对、无原生异常和本上下文未决提交，保存
实际当前世界，再使用新的目录和模块副本。旧证据与 checkpoint 不跨世界改写。

### 全目录约束候选的实际接线

全目录循环现将已有 `plan_constraints` 的有界结果传给 `probe_frontier_round`，
而不只运行 native-domain / legacy 独立池。每轮最多规划 16 个尚未覆盖的类型，
共用该冻结窗口的对象查询缓存；沿用原 planner、客户端、Builder 和游戏线程队列。
旧路径耗尽场景预算不会耗尽此前尚未尝试的 constraint 路径预算。

已有原生归属查询可将 Country 与受控舰队、拥有的殖民地、空舰队模板及其引用数组
关联起来。每个候选的关系证据分别绑定完整参数摘要、精确 SDK 和场景，不把第一组
参数的证明复用于其他组合。数组每个成员在实际 Broker 调用前重新检查完整引用
和归属。未知对象关系、独立定义池以及 owning ABI 缺口仍不获得关系证明。

文本只有在 SDK 的构造/Producer 证据将字段识别为调用者文本时才接收本研究程序
显式提供的测试文本，不能仅凭字段叫 `name` 填值。当前日期来自冻结原生状态，
不是墙钟日期。正常原生规则拒绝仍是候选结果，不是结构恢复失败。

### 共享对象归属与引用数组

revision 10 的 `command_parameter_or_object_country` 沿同一公共能力链支持单个
类型化引用字段及引用数组，不再只处理普通 `CFleet` 字段。精确 4.5.2 的原生
getter/setter 与类型化 Serializer 共同证明 `CLeader`、`CArmy`、`CPopFaction`、
`CPlanet` 的当前国家关系；`CShip` 通过完整 Fleet 引用及已有控制者查询取得国家。
setter 只提供指令签名及字段语义证据，观察器不调用 setter、不写入对象。

Python 查询与原生 approve / Post 分别复核数据库成员、完整 generation、精确指令
签名及当前归属。数组的每一项必须属于实际调用国家；空数组、混合归属、过期引用
或未知类型不能借此取得执行许可。单次 approval 绑定完整参数和调用国家；国家值
仍不是通用能力身份。旧 `fleet_controller.*` 合同保留，旧 Runtime 不会因侧车更新
而暴露需要新绑定方式的合同。

现有 constraint planner 直接复用这些归属域，不为每个 Command 增加适配器。
未知定义关联、其他 actorless 结构、历史归属字段及 owning ABI 缺口仍须独立恢复。
原生 IsValid、关系证据、当前对象归属和后置效果仍是不同检查，不能相互替代。

激活新 transport 时先让所有读取共享能力账本的旧控制器在 STOP 边界退出，核对
请求配对、异常和当前上下文未决状态，再逐台保存实际世界并启动新隔离实例。
新实例各加载一次新 Runtime 和已有精确版本 Probe，不热替换。旧世界未决请求仍
保留在原上下文；新目录或新 PID 不使它们获得重投资格。

侧车的只读参数归属查询还可覆盖 `CSector`、`CSituation`、`CConstructionQueue`
及经当前队列成员关系解析的 `CConstructionQueueItem`。队列项的 `paying_country`
不是这里使用的 owner。该查询层与原生 derived-actor 支持范围不同：带显式 Country
的 Command 可以复用查询，但旧映射库不因此获得新类型的 actorless 提交能力。
两层分别检查，不能只因 Python 查到了国家就注册原生尚不能提交的执行契约。

共享账本中的证据等级与当前 Provider 的可调用路径应分别统计。巡检发现五个既有
`native_valid` 合同仍缺少 `CPopJob`、`CMission`、`CResolution`、`CStarbase` 或
`CPopGroup` 的调用前关系查询；原生合法性证据不删除、不降级，但不能将其注册数
全部宣称为当前可执行数。Resolution 等全局目标应恢复真实上下文，不猜测所有权。
离线修正版沿既有 `execution_available` 标记表达缺口，并阻止无查询路径的自动
提交；查询已实现的 `native_valid` 不等待效果证据。此修正在 source-40 部署后完成，
尚未加载到该轮控制器，后续在安全边界接续，不热替换当前游戏模块。

### Source-42 接续

source-42 已将上述可用性标记与三条共享关系接入：Starbase 经驻守 Ship 的控制者，
PopJob / PopGroup 经 Colony 的载体所有者。Colony 的 Planet 与 Ship 两种 variant
分别核对原生分派、接口偏移、虚表和 getter；Ship 载体取 Fleet owner，不混用
controller。完整引用、稳定读取及 Country 当前 Colony 列表共同检查，未知虚表拒绝。
普通 Colony 候选继续走已有国家列表，避免对全体载体重复扫描。

source-41 曾通过测试但未部署；部署前发现并修正了该查询优先级问题，原档保留。
source-40 两控制器的 3248 / 3414 次请求全部配对后安全停止，保存真实世界，再逐台
接入新隔离实例。source-42 复用原样 Runtime39 / Probe29，没有热替换或扩大原生
derived-actor 类型。三类既有合同的调用检查路径已接通；这不自动增加效果验证数。
Mission 与 Resolution 仍需真实操作角色，不能将 operator / proposer 当作调用者所有权。

后期夹具扫描已找到精确版本匹配但启用额外 Mod 的存档；尚未核对实际内容兼容性，
不加载。巡检必须同时检查游戏推进与验证器的真实工作量，不能仅凭进程存活宣称健康。
当前长轮次会冻结世界执行多轮验证；下一次安全续跑可复用已有有界 CLI 调整轮次与
推进天数，不改变用户的游戏速度，也不在当前查询窗口中从外部强行推进时间。

### 非所有权角色查询

下一侧车版本复用同一候选与调用检查入口，区分 Mission 的 operator / issuer / 未分配
operator 候选，以及 Resolution 的共同体成员角色。不把这些目标改写成玩家所有，
也不把角色投影当成完整合法性：具体任务规则、容量、投票权、冷却等仍由当前原生
IsValid 检查。成员列表与目标均检查完整 generation、边界、重复和读取稳定性。

投票验证器已证实存在绕过普通检查的布尔分支。普通能力范围将该字段固定为 false，
按精确 validator 与 SDK offset/type 识别，不靠英文名字猜测。候选生成、注册及
调用前复核共同保留该约束，不以一次强制合法结果开放普通操作。

安全接续时仍保存真实当前世界、使用新目录和新隔离进程。可沿已有 CLI 采用每周期
8 次 catalog round / 推进 360 日，避免持续冻结在早期场景；不改变游戏速度。
从旧不可变 checkpoint 的 tried_fixtures 哈希排除已经加载过的备选夹具，而不把旧
world 的对象引用或未决请求恢复到新进程。Probe43 的缓冲预留只在新进程启动时启用，
不得热替换，历史掉记录计数按旧 PID 保留。

### 有界场景重试

场景预算不应成为早期状态的永久退役条件。后续修正版在每个 Command / 路线的
30 分钟窗口内最多探索八个新的实质状态；同一状态已有的候选上限、关闭标记和退避
仍生效。日期本身变化不重开候选，未知历史时间戳保守占用预算，不删除历史记录。
`native_valid` / `live_verified` 成功类型仍退出主搜索，未决提交和原生异常仍阻止
不安全重试。这是既有 CatalogFrontier 的选择规则，不是第二套队列。

source-44 的只读巡检确认两个分片分别有 106 / 126 个未覆盖类型的至少一条路线
触及原永久上限；其中包含结构或参数仍未恢复的命令，不能将这个数字当成预计新增
可用能力。source-45 的两个 Python 文件修正已完成离线与服务器侧回归；部署情况
以最新纯数字 deployment 和实际运行源 manifest 为准，不能用本地源码推定已激活。

### 共享集合成员与上下文

source-46 的只读查询沿 Country 的 Colony → District → Zone → Building 完整引用链
提供普通建筑候选，并检查实际建筑定义的 owner type 为零。外部 Holding 及其他
owner type 不因此获得支持。建筑定义数据库复用现有原生建筑 Provider 的精确目录，
不假定生成 SDK 已包含该目录。空 Zone 槽只跳过 null full-ref，非空过期引用仍拒绝。

ShipDesign 候选来自当前国家设计集合的准确 full-ref 成员，只包括 owner type 零。
不能把同名设计、Federation 或 Community 设计自动当作本国设计。集合、对象、定义
和父级关系都进行有界及稳定性检查；这些查询不扩展 native derived-actor 类型。

既有 Planner 在消耗原生候选限额前，过滤已经证明与 supplied Colony 不匹配的建筑
组合；UNKNOWN 不当作 false 或合法。每组参数仍独立绑定来源证据，Broker 调用前
再次查询当前成员和上下文，再走原生 IsValid。建筑 disabled bit 的后置查询已根据
精确 Execute/SetDisabled 指令加入原有 scalar-effect 机制，不直接调用 Execute。

source-45 两分片已经记录超过八个实质状态、且旧尝试过期后的新选择，滚动预算有
真实运行证据。source-46 还避免对同一 SDK 已确认的不完整布局重复做 legacy 生命周期
诊断；保留首次构造证据和完整目录条目，不关闭其他已具备条件的探索路线。

本轮七个 Python 文件的修改先离线、再服务器侧测试，Runtime39 / Probe43 / SDK 不变。
部署仍须等待 STOP 安全边界、请求配对和当前上下文无 pending，保存实际世界后用新
隔离父进程接续，禁止热替换。14 个静态相关类不是 14 个新增原生成功；注册、调用路径、
当前参数合法性和真实效果继续分别统计。

source-46 已在 deployment-19/20 的两个新隔离进程激活；source-45 的 2448 / 3773 次
请求配对后停止，实际进展世界另存为新夹具，旧证据完整保留。首轮自动新增建筑降级、
建筑启停、删除舰船设计和拆除建筑四类合同。建筑启停已经由公共 Broker 自动提交一次，
通过唯一 Session/Execute clone 及同日期下 disabled bit 的 false → true 变化自动晋级。
这不证明其他三类的真实效果，也不证明重新启用时的所有脚本后果。

21:06 UTC 实际账本为 87 类 Command、89 个 Action 合同、531 个绑定原生正向候选，
14 类具有实机效果证据；两个 Provider 各暴露 89 条调用路径。类型、合同和候选不是
同一计数。该轮独立复核还重读保留的原始捕获前缀及 SHA，核对 post/accepted/execute
序号 64/65/66 和不同 allocation 的唯一关联，未重发命令。

跨新 PID 不得直接使用旧完整 discovery checkpoint 绕过身份校验。当前交接保存世界和
公共合同，但部分搜索历史在新父进程重新建起；后续可单独复用 SDK 绑定的 frontier
历史，不带入 pending、stream offsets 或可执行对象引用。另一个真实共享缺口是 legacy
scoped-ID 候选已能原生通过，而 guarded codec 尚未复用该 scoped resolver，仍按 enum
域拒绝 u32。后续应复用现有成员查询并补回归，不能放开任意 unsigned 字段。

### 2026-10-21 21:43 UTC：Scoped-ID 共享修复仅离线就绪

`sdk_probe.cpp` 的 guarded codec 已复用原 `ScopedBindingFor` / `EnumerateScoped`，
以生成元数据中的 Country 字段 offset 解析完整引用，再验证当前成员和
`lookup(country,id)==object`。不依赖字段名、参数顺序或玩家国家，不把 scoped ID
当作可截断的 TPdxRef；仍保留 256 成员/lookup、4096 定义扫描预算、显式 scalar
域及既有版本、暂停、类型、生命周期和 Post 权限检查。三个原有 identity recipe
共涉及七种 SDK Command，不是七项新增实机能力。

最终待激活包为 `sources-48-offline.json`，远端目录
`/tmp/ogas-phase2-20261021-01/controller-48-offline`；Runtime 的 probe revision 为 11，
codec 仍为 2，SDK 不变。Linux SHA 为
`cc63175148e31beca7b151a72e14b801e46ffe33da1d3a26fff1d7311faf59ec`。
Linux/Windows 各四项 CTest、352 项工具回归（8 skip，其中两项 wire 另行启用通过）、
162 项 execution pytest 和 64 subtests、15 项 launcher（1 skip）及 Ruff/编译检查通过。
六个外部工具夹具仍未验证。首版 source47 与追加 scalar 域保护的 source48 全部保留。
Provider 通过现有 loaded catalog 标识此支持；旧 codec 保留证据但不冒称可提交 scoped
合同。每次实际调用仍重新验证当前参数，IsValid=true 不替代实机效果证据。

当前两个实例仍是 deployment20 的 source46 / Runtime39 / Probe43，未加载上述新库，
未为小修改重启。等待有价值的正常安全交接窗口再激活，先核对 STOP、请求配对、
当前 pending 和实际进展存档；不得重放旧请求或绕过完整 checkpoint 的同 PID/world
校验。frontier-only 历史跨父进程复用尚未实现，不应误认为已解决。

21:43 UTC 自动新增 `join_community_command` 和 `token_0_197`（`CPinMissionCommand`），
精确参数及原生生命周期独立审核无误。当前为 91 类、93 合同、535 个绑定原生正向候选，
两个实际 Provider 均有 93 条调用路径，live 效果类型仍为 14。1,013 / 3,115 次请求配对，
无未配对或原生异常；不把这两类 native_valid 升为效果成功，也不重复测试已成功类型。

### 2026-10-21 22:35 UTC：搜索历史续接与 Scoped-ID 已激活

source-49 在原 `CatalogFrontier` 上增加 `--frontier-history`，没有建立新的队列。
它与完整 `--discovery-checkpoint` 互斥，启动前检查精确 SDK、Build ID、分片和
16 MiB 上限。只携带游标、滚动预算时间、静态布局缺口和搜索选择历史，不携带
旧对象引用、参数 bindings、请求、capture offset、授权 token、生产覆盖或 pending。
历史 IsValid 正向记录不计作当前原生证据。codec 或相关搜索策略变化时重新开放
参数路线，但不清空滚动预算；完整 checkpoint 的同 PID/world/Runtime 校验保持不变。

每个安全 cycle 可在原完整 checkpoint 旁另写不可覆盖的
`frontier-search-history.json`。当前上下文 pending、native suspension 都会阻止
可迁移导出；投影过大只跳过投影，不丢弃完整 checkpoint 或停止其余研究。

source-46 两父进程在 STOP 边界退出，3652 / 6233 次请求全部配对且无原生异常。
实际世界另存至 `fixtures-recovery-49`，旧存档、checkpoint 和所有失败记录保留。
两个搜索投影分别为 1145962 / 1942595 字节，保留游标 53 / 29；新父进程没有
接收旧完整 checkpoint 或未决请求。

deployment-21/22 已启动 source-49 + Runtime48（revision11/codec2）+ Probe43。
库路径中的 `offline` 是构建时名称，不能据此误判当前仍未加载。371 文件、native48
编译源、实际库 SHA、唯一映射及每进程一次 ready 已复核，没有热替换或重复注入。
两实例的真实 frontier 报告均已确认历史导入，且没有用历史正向结果授予执行资格。

22:35 UTC 首轮独立审核已确认自动新增 `token_0_198`、`token_0_332`、
`token_0_338`、`cancel_project_command` 四种 native_valid 合同，调用国家包含
0、1 与完整引用 16777219。Factory/VTable/Size、填参、非恒真 IsValid、Destroy、
冻结日期与原始请求证据逐项匹配。静态影响七类不等于七类已经成功；这四类也尚未
取得新的效果证据，不能计入 live_verified。

新增 17 项离线回归。完整结果为 369 工具测试（8 skip）、162 execution pytest
及 64 subtests、15 launcher（1 skip），Ruff、编译和 diff 检查通过；服务器聚焦
135 项（1 个外部夹具 skip）。source-49 相对 source-48 仅四个 Python 文件变化，
因此沿用已逐项核验的 Runtime48 Linux/Windows 各四项 CTest 和两项真实 wire 证据，
没有虚构一次新的 native 构建。六个外部工具夹具仍未验证。诊断脚本的执行环境与
嵌套报告路径修正前后证据均保留，不将只读诊断问题误报为原生异常。

22:37 UTC 后续快照为 100 类 Command / 102 合同 / 544 绑定正向候选，两实际
Provider 各有 102 条调用路径且 reference query gaps 为空。相对 21:43 的九类新增
包括自然样本的隐形开启、支持/反对提案，以及六类 scoped-ID；后者已再加入
`token_0_203` 与 `research_project_command`，六类独立审核均无误。
`token_0_336` 尚未计入正向集合，不能按静态影响面凑数。live 效果仍为 14 类，
旧世界四条 accepted_unverified 不变。314 / 377 请求配对、两实例首周期完成，
该快照无未配对、failure 或原生异常。

22:41 两个已完成 cycle 均已自动再导出 revision11 搜索投影，分别 1224878 /
2023739 字节，未带出旧会话身份或可执行参数。第一次 feature 诊断误读报告 envelope
且遇到尚在写入的文件；修正版已证明两侧导入。后一次共享扫描预算先被 worker0
消耗，不代表 worker1 丢失历史。导出诊断最初对 summary SDK 字段的假设也已根据
真实输入修正。所有只读诊断失败、预算不足及修正版原件都保留，不改游戏或重发请求。

### 2026-10-21 23:17 UTC：共享 Colony / Starbase 原生 Actor 查询

source-50 将已有精确版本的只读关系接入共享 `NativeObjectCountryRef`，没有新增
逐命令 Action。CColony 经 Planet/Ship variant、分派表、secondary vptr、owner virtual
和完整引用取得归属，再核对 Country 当前 Colony 成员；Ship 载体使用 Fleet owner
`+0x44c`，不是 controller `+0x448`。CStarbase 经 station Ship 的 controller virtual
再复用 Ship → Fleet controller。只读投影不调用 getter/setter。8 组编译指令签名及
variant/vtable 链与精确 4.5.2 ELF 匹配。静态影响三个单引用 Command 形状，不等于
三个已经取得正向验证。

原 Manifest 新增 `object_country_types`，缺少该字段的旧库只按原六类处理。
注册、Store 暴露及 Provider prepare 均核对当前已加载库实际声明；旧库不能因同一个
actor_binding 字符串而误报支持 Colony/Starbase。保留原 native_valid 证据，调用时
仍重新检查完整引用、真实归属、构造、IsValid、单人授权和生命周期。

source-50 相对 source-49 改动 13 个源码/测试文件，SDK 指纹不变。Linux、Windows
各四项 CTest 通过；完整离线回归为 371 工具测试（8 skip）、163 execution pytest
及 66 subtests、15 launcher（1 skip），Ruff、compile、diff 检查通过。新 Windows
fixture 的两项真实 Python/C++ wire 测试明确启用并通过，六个外部夹具仍未验证。
服务器另有 69 项聚焦测试通过。缺失工具的测试 API 预期及审计缺失键假设的修正
前后原件保留，不将这些离线问题归为 native 异常。

旧实例交接前自动新增 `remove_support_for_proposed_resolution_command`，actor 为
完整引用 59。source-49 七类独立来源审核均无误，累计 101 类 / 103 合同 / 545 绑定
正向候选 / 14 live 效果类型。新增类型仅 native_valid，没有实际提交或效果晋级。

source-49 在 STOP 边界安全结束，2890 / 2909 请求全部配对，无原生异常及当前上下文
未决效果。实际世界另存 `fixtures-recovery-50`，搜索投影 2020944 / 2808141 字节，
保留游标 123 / 197，不带旧请求或可执行引用。deployment-23/24 已用新隔离父进程、
新游戏加载 source-50 / Runtime50（revision12/codec2）/ 原 Probe43。目录名中的
offline 是构建来源，不代表当前未激活。371 文件、实际库 SHA、唯一映射及每游戏一次
ready 已核验，没有热替换。加载期快照不算验证器已取得进展，也不算新增 Command。

23:31 UTC 两个 source-50 控制器已各完成两周期，694 / 707 请求全部配对，无未配对、
failure 或原生异常。共享库为 103 类 / 105 合同 / 547 绑定正向候选 / 14 live 类型，
两个实际公共 Provider 各暴露 105 条调用路径，reference query gaps 为空，均声明八类
actor 查询。新 Colony 路径已自动注册 `increase_planetary_ascension_tier`（actor 1）；
持续探索另新增 `defensive_platforms_upgrade_design`（完整 actor 引用 16777221）。
两类的参数哈希、Factory/VTable/size、非恒真 IsValid、Destroy、冻结日期、原始请求
及 planner 关系证明均通过独立审核；没有新的 Post/效果声明。两侧真实报告也均证明
revision11 搜索历史导入 revision12，未复用历史正向资格。当前进程已记录范围内的
capture 为 11599 / 11680、drops0，不代表历史全零；旧损失及四条旧世界未决请求保留。
当时可用内存约 13.7 GiB、磁盘约 94 GiB，短 CPU 采样不作为因果开销结论。

## 2026-10-22 00:27 UTC：Source51 仅离线待激活

实际部署仍为 deployment24 / source50 / Runtime50 revision12 / Probe43；本轮没有
STOP、换父进程、重启、热替换或重复注入。原实例自动新增 `destroy_district_command`
（actor53，自然样本）和 `change_leader_assignment_command`（actor14，catalog 路线）。
独立累计四类来源审核无误；新增两类仅 native_valid，没有新 Post/效果声明。共享状态为
105 Command 类型 / 107 Action 合同 / 549 绑定正向候选 / 14 live 类型，两实际 Provider
各暴露 107 条调用路径，query gaps 为空。两控制器各完成 12 周期，4472 / 4510 请求
全配对，无 failure、未配对或原生异常。四条旧世界 accepted_unverified 保留。

source51 只改六个 Python 源码/测试文件，尚未激活。共享定义关系查询由精确 ELF 的
`CColony::GetPopJob`（42386176）、`CPopJob::Initialize`、typed Serializer 和既有
UI Producer 交叉确认：Colony 的 Jobs full-ref 列表 0x38/0x44 → CPopJob definition
0x18，并核对 backlink 0x1b0、当前 typed DB、完整 generation、重复、边界及稳定性。
Planner 先使用实际成员定义域，再在候选预算之前剪枝跨上下文组合；每个参数 tuple
独立绑定 proof。注册及 Broker 调用前重新查当前关系，不把一次成功套用到全局定义池。
按类型和对象关系复用，不按 Command 名称或国家编写分支。全351静态盘点目前影响
`set_favorite_job_command` 一种形状，另43种定义参数形状仍缺关系，不能计为实机覆盖。

冻结 manifest 为 BASE/sources-51-offline.json，archive SHA 为
`7151c5afb4b18251058e1ffa50f3b183244532ec24fb6e343ff164eb0053151e`，371 文件已在
BASE/controller-51-offline 校验。所有 C++/SDK 与 native50 编译输入相同，不需要新库。
完整离线回归为378工具测试（8skip）、163 execution pytest+66subtests、15launcher
（1skip），Ruff/compile/diff通过；服务器119聚焦测试（1外部SDK夹具skip）。native50
原 Linux/Windows CTest 与 wire 证据沿用，不虚报新构建。初期重复测试 helper 名导致的
失败及修正原件保留。下一有价值的正常安全交接窗口再激活 Python 改动，勿为此小改立即
重启仍在增加能力的 source50。交接继续保留实际进度、搜索投影及全部未决请求原件。

## 2026-10-22 双轨实际部署与故障边界

最新实际部署为旧 DATA/evidence/frontier-deployment-25.json，source53，375 个输入。
旧 source50 经 STOP/drain 后保存实际 CoM/Nomad 世界及搜索历史，再正常退出；旧 worker0
是 CoM、worker1 是 Nomad，不按编号假定帝国。新工作和证据目录为
`/home/nostalgia/ogas-p2d-20261022`，共享 ledger 仍在旧 DATA，旧数据原件未清理。

UNE 父进程3946645/start94946092、游戏3946675/start94946376，work/une-01、
evidence/une-discovery-01。继续全351单分片发现，每周期2 catalog rounds，实际状态
以最新 session/checkpoint 为准。06:44 UTC 已完成32周期，2536请求全配对，无 failure。
不要为了新研究、文档或报告而打断此轨。

CoM 原父3937190已退出，游戏3937247/start94896692仍保留，work/com-01、
evidence/com-playable-01。351 Watch 在首次显式推进前已编译；实际完成9次每日351项
评估、8个完整step1配对，10种Command取得真实提交、唯一clone关联及效果证据。
这些主要是既有live类型，不增加10个新live。day000008 的 step 已到2300.11.10，
随后 native status 超时，advance-completed 缺失；后来 Headless state 只读请求也超时。
这不是已恢复的健康双轨，也不能仅归因于 SSH。对应 native 写保持隔离，不重放此步，
不热替换、不伪装换父进程接管、不在尚未持久化实际世界时强行重启。

实际 CWTools/Content/ELF知识已接通在线 plan_constraints：351项、378脚本（1解析
错误保留UNKNOWN）、54当前typed状态投影、26规则路径、21guards，绑定精确有效内容。
source51 的 Colony Jobs/JobType 上下文已包含于53，不再只是离线待激活。当前仍未验收
普通OGAS面向LLM的实时可用工具/参数入口、更多共享效果读取及真实跨日先不满足后合法
的触发证据，不能以合同数量代替正常游玩闭环。

Source55/60 续接修正目前仅离线：完成逻辑验收不再停止每日当前参数查询；纯status超时
最多3次只读重查，不重试Post或step；watch-history只携带精确存档哈希绑定的已完成/
未决intent和原请求ID，不携带旧参数、对象指针、token或新world资格。Source60每次本日
提交后、下一step前保存真实世界和intent checkpoint。恢复副本只能声称其确切保存时点，
不能冒充已无损恢复未保存日期。不要将这些改动热应用到仍映射source53的实例。

06:44独立review为114 Command类型/116合同/669绑定正向候选/14live类型快照。
该旧review的CPU百分比错误使用固定2秒作为跨扫描区间分母，不采用其CPU值；RSS、请求、
文件SHA和配对检查仍有效。后续采样按各进程实际单调时钟差计算，不制造因果开销结论。

## Serialization-driven 构造增量路线

见 [完整研究记录](SERIALIZATION_NATIVE_CONSTRUCTION_4_5_2.md)。精确4.5.2入口是
CreateCommand(bytes,size) RVA0x3c9fe00，经native token Factory和CReader::Read。
当前inline对象抓包不是CBin字节，不能直接作为Reader输入；4.4.6载荷也不直接重放。

Source58 的非提交比较 Runtime 只在独立临时引擎加载一次，原UNE/CoM映射不变。
启动前实际可用内存14244171776字节，对照7GiB预计峰值和6GiB余量；加载后仍有约7GiB。
原生Writer生成78/108/147字节的真实body，三个类型均Reader构造、重序列化完全一致、
调用原生析构，两类B IsValid=true。建筑A在该场景native_invalid，不据结构成功宣称
实际可执行。另四个复杂代表按参数源或生命周期缺口拒绝，没有强行构造。临时游戏保持
2200.01.01、没有实验Post/step，结束后正常停止；不能据此声称主CoM故障已修复。

原始证据位于新ROOT/evidence/serialization-4.5.2-20261022-01/，archive-60.tar.gz
包含原始body、完整响应、静态汇编、build与capture，manifest记录SHA256；仍为私有研究
资料，不冒充已公开下载。首次比较只能从已经填参的A对象取得Writer数据，尚未解锁新的
复杂类型，因此没有新增序列化生产backend或Action。后续优先在正常新Probe加载时捕获
实际CreateCommand输入，以自然Producer提供复杂样本；不热替换，也不开放LLM任意hex。

Source60为后续离线快照377输入，archive SHA
`02908078017bbd489f3f2e55eb66e777aa2e9cff8c04e0937c713a70f39b2702`。
Linux四CTest及修正后Windows四CTest通过，两项Python/C++ wire明确启用并通过。
本地完整回归397工具测试（8skip）、165 execution pytest+68subtests、15launcher
（1skip），Ruff/compile/diff通过；6个外部工具夹具仍未验证。最初Ninja未在PATH以及
MSVC对多余16字节align填充的报错、修正至原callsite证实的8字节alignment记录全部保留，
不是native游戏故障。Source60库SHA为
`c3712780783f572d2465fbe5fe28d2c31a10b406788b4fe20baa950a71894ebf`，从未映射到游戏。

07:19 UTC 最后独立快照：UNE已到2246.02.01，47周期、3798请求全配对，无failure；
共享114类/116合同/14live不变。相对05:20以前真实event证据的差集只有
`set_favorite_job_command`，是source51共享定义关系在CoM Watch实际激活的结果。
07:26独立audit已匹配CoM day8的原始started/completed、准确参数哈希、SDK、Factory/
VTable/size、非恒真谓词、析构、冻结日期及planner proof，未提交、未冒充效果验证。
主CoM仍故障隔离。该次CPU采样已用各进程实际单调时间差，不能混用旧错误分母报告。

## 2026-10-22 18:12 UTC：高速增量 Watch 实际部署

本节取代前述 source53-only 和 source60“从未映射”的当前状态描述，历史原件不改。
详见 [增量 Watch 实现与量度](INCREMENTAL_COMMAND_WATCH_4_5_2.md)。原始第九步卡住已
经实际父进程只读寄存器/栈证据定位到 CShipGraphics::RenderShip 浮点循环，不是Factory；
没有证明NaN来源。source66已完成两次真实精确存档自动恢复，旧未知Post/Step均未重放。
恢复只代表保存时点，不冒充无损恢复未保存的一天。

source67在同一冻结world/date、无Post/Step的比较中：冻结source53 resolver及World代码
用264.7958秒/262次验证，优化cold16.3688秒、warm12.4898秒，各12次验证，且没有漏掉
对照可执行类型。共享当前Broker/planner/已核验规则，不是两套完整历史安装的比较。
随后40天共14040次逻辑Watch、40次完整step1；评估均值/P95 14.07/16.68秒，不含存档/
推进。存档均值3.17秒，step RPC 0.52秒，整日循环估计21.33秒。缓存命中92.94%、1328次
依赖失效。不要把21.20倍解析路径加速说成每日整圈、所有场景或长期性能倍数。

source67随后因新科技缺少开局领域映射而Python退出，原生与Headless仍响应；当前
2301.01.05已实际保存，SHA
`c1844ef4c5a2042201b05246443baa6b761d4c8b6b80a223e9a439702f049945`。所有dispatch已明确
完成/拒绝、当前context无pending后正常交接，精确意图从tick64续接，不回day0。source68
已加入当前native科研列表及已核验CWTools定义的area来源，冲突/未知单候选留证跳过。
source68在bind前发现view命令文本ok但实际仍system133，正确拒绝继续，0实验Post/Step。
只读settle和重复view不成功；现有Headless镜头平移hold Right 2f加view galaxy实测成功，
date、game tick、暂停、速度不变。source69只在已知冻结系统视图下使用这一次有界视觉
回退，未知状态、clock变化或既有按键按住时拒绝；不点击、不改内存/显示/系统配置。

实际部署是 DATA/evidence/frontier-deployment-26.json（纯数字），部署SHA
`2bfb8e30ae1d3aef9d034bc54f4bd44760bce4066f06c2fe2aab76f97481bb536`。本次为混合来源：

- UNE：BASE/controller-53-dual-track，375输入，原样Runtime50 revision12/Probe43；
  父288983/start98559509、game289042/start98559773、ROOT/work/une-03，port39451。
- CoM：BASE/controller-69-watch-engine，378输入，原样Runtime60 revision13/Probe43；
  父406863/start99341123、game406899/start99341302、ROOT/work/com-08，port60989。

这些PID只是实际快照，后续读取各launch/session和恢复实例，不写死。CoM source69的
archive SHA为`2006b86272e70852f257342766a04168e1466fb54a5347f92dffed003e646165`。Runtime60
SHA为`c3712780783f572d2465fbe5fe28d2c31a10b406788b4fe20baa950a71894ebf`，与UNE Runtime50
不同。部署审核逐项核对375/378文件、准确映射SHA、各1个runtime ready、当前pending空；
没有热替换/重复注入。UNE每cycle持久化同一grant多份session回执，不等于多次绑定或加载。
初次审核将回执数误当唯一实例的失败原件、修正版均保留，非native异常。

18:12 CoM已完成35天，每天351项且各有唯一step1完成，0恢复/0failure，最近当前进程
drop0；历史损失不清零。UNE完成38周期，未被此优化中断，并自动新增原生合法
`activate_astral_action_command`（actor3，非玩家国家）。这不是实机效果晋级。共享快照
115类型/117合同/15live类型，不能替代当前参数可解析数或实际Post数。旧4条GUI world
accepted_unverified仍保留。90天完成及同进程长程续跑必须读实际completed/longrun marker，
不能据启动成功或空评估集报通过。

source69本地423工具测试（8skip）、166 execution+68subtests、15launcher（1skip）及
Ruff/compile/diff通过；服务器181聚焦（1skip）。原生输入未变，不新编译，未验证的6个
外部工具夹具不计通过；2个默认关闭wire沿用native60同输入的明确启用证据。
普通OGAS Application/LLM实时tool入口仍未最终验收，不宣称整体正常游玩已全部完成。
定时任务已更新上述专项检查，保留原PAUSED状态；远端detached控制器独立继续运行。

## 2026-10-23: Architect-Directed Execution and Body Capture

The current engineering round follows OGAS-001 through OGAS-009, with009
overriding the older no-body-construction restriction. See
[Body-First Command Construction](BODY_FIRST_COMMAND_CONSTRUCTION_4_5_2.md)
for the capture/inspection implementation and its incomplete GO checklist.
No new nested-layout or assignment adapters are authorized pending that result.

The OGAS-001 CoM continuation produced40 distinct terminal observed/live types,
not40 new live effects.68 requests reached the new `execution_observed` tier,
two reconfirmed existing effects,13 remain accepted with insufficient unique
correlation, and one native Execute incident is retained as indeterminate.
All original guards remain; Execute dispatch is not an after-return witness.
The incident contract is quarantined without erasing its prior native validity.
Exact pre-Post saves, completed intents and unknown intents were preserved in
the new-world continuation. Three all351 daily checks and three unique step1
operations completed. Its final2306.01.03 save was verified before normal STOP.

The new Probe's `--capture-command-bodies` option is startup-only and requires
an explicit library. `--serialized-body-research` independently arms a supporting
Runtime's non-submitting diagnostic. Scenario restarts preserve only the options
recorded by the prior owned session; neither flag arms an existing live process.
The frozen source75 runtime and probe builds passed Linux four plus two CTests;
the corresponding Windows Runtime passed four CTests. These are distinct from
the old native60/Probe43 mappings; no hot replacement occurred.

The corrected source72 capture completed30 exact one-day steps,367 complete
native Writer bodies,39 types and14 Architect gameplay-gap types. It does not
establish replay legality or effects. The first driver stale-date rejection,
source74 Creator-anchor compatibility rejection, and source75 pre-launch hash
transcription error are retained separately from native failures. The last of
these occurred before any new game or Reader request. Build receipts now supply
the exact library hashes to the corrected experiment driver. Do not interpret
these Python/preflight outcomes as evidence against native deserialization.

Production Application/LLM tool composition (OGAS-002), body-first GO/Phase2,
the full actor-gap retest and a sharded throughput comparison remain unfinished.
The shared coordination deliveries identify implemented stages and outstanding
acceptance separately; no overall normal-gameplay completion is declared.

The corrected source75 run completed62 Reader requests over31 types: all31
round-tripped exactly,18 had current-state positive predicates, and saved
gamestate bytes were unchanged. It performed no experimental Post or day step.
The later truncated-body safety test produced a real native re-Write SIGSEGV,
not a caught parser exception. The affected disposable process is isolated and
the last safe save retained. Synthesized/untrusted bodies are NO-GO; the opt-in
diagnostic must not be mistaken for a fault-isolating sandbox or production tool.
See the body-first note for exact artifacts and the independent preserved
source74 preflight versus source75 native-failure distinction.

## Second Review: OGAS-010 and OGAS-012

Follow the second Architect review rather than the old exact-pre-Post replay
criterion. The isolated revision15 Reader diagnostic enforces explicit native
Writer provenance and IsValid-first handling for untrusted bodies. The corrected
four-byte Buildable case returned false, skipped Writer and destroyed; the
subsequent345 distinct-body fidelity census completed without Post or Step.
The disposable instance has a verified stopped receipt. See
`BODY_FIRST_COMMAND_CONSTRUCTION_4_5_2.md` and the OGAS-010 stage delivery for
measurement scope, hashes, retained failures and outstanding acceptance work.
Never hot-replace a library or resume an uncertain submission from these tests.

OGAS-012 static work runs alongside OGAS-010; native evaluation needs a new
disposable engine slot and yields to OGAS-010. Reuse explicit-country native
availability predicates and domain enumerators, not UI widgets or a global
observer switch. Availability is candidate information, not another admission
gate. No dynamic purity/cost or production affordance result follows from a
static signature inventory. Existing research/building Providers, Broker,
shared Store and game-thread queue remain the execution backbone.

## OGAS-013 Stage Handoff

Use the latest OGAS-013 amendments, not the historical seed-signature inventory
or full-body correlation digest. Runtime16 and its companion Probe provide
independent native Writer/Creator member-scope digests, excluding the complete
`0x1f3` header. Exact framing and the345-body Python/C++ parity check are in
`BODY_FIRST_COMMAND_CONSTRUCTION_4_5_2.md`.

The eight-type new-request experiment posted all eight current tuples, but
upgraded none: matching member digests did not establish Creator-return/Execute
allocation equality or the existing required event order. Keep all eight
accepted-unverified; do not replay, reinterpret them as failed Posts, or rewrite
historical receipts. Preserve the measured header differences and the raw
chain in the architecture request. There is no new production body-first tool.

Both temporary OGAS-013 engines were stopped immediately after their bounded
runs. A subsequent read-only audit confirmed each game, Python parent and Xvfb
absent, all4/86 started requests paired, and no cleanup signal sent to another
project. The earlier completed passive capture engine was also stopped normally
after its safe checkpoint was verified. Do not describe these stopped engines
as a continuing UNE/CoM discovery deployment. Any next native experiment needs
an explicit new isolated launch and the retained save/identity checks; the
current stage does not leave a memory-consuming background test behind.

OGAS-012's new exact-ELF bounded call-graph artifacts replace the seed table as
the static discovery method. All351 validators plus906 verified submit sites
are roots. Decision-call associations cover239/293 scope-eligible gameplay types
and56/62 Architect gap types. These are candidates, not qualified callable or
pure availability functions. Indirect edges and budget gaps remain explicit;
an absent mapping never means `no_player_affordance`. The two AI auto-design
Producer sites attest `EDesignOwner{0}`; the UI Producer remains dynamic.
Typed collection loops are retained as unqualified enumerator candidates.

The informational null-write census labels auto-design a hazard candidate and
the other292 gameplay types unknown, not safe. It changes no admission gate.
The read-only singleton observation is attached to the original quarantined
contract. Detailed English reports, immutable manifests, tests, first-failure
receipts and reproduction scripts are in the three new shared stage deliveries.

## OGAS-014 Handoff

Follow the corrected Reader -> Update Clone -> first-dispatch identity chain,
not the superseded Reader==Execute assumption above. Probe88 observes the Clone
return at0x3d52427 and dispatcher IsValid return at0x3ca841f. Fixed body events
remain3840 bytes. Require independent pre-Post/Creator member hashes, exact
world/date/type/thread, unique links, no Creator/Clone address reuse within a
link, and the first dispatcher pass within30 seconds. S==Execute is incidental.
Eight new isolated Broker requests reached execution_observed; all221 old
receipts, including25 accepted-unverified, remain unchanged. Never replay them.

Runtime93/revision17 adds only two optional diagnostic families on the existing
armed Reader lane. The static qualified tier is not a production tool registry.
The two native matrices cover two current countries and32 tuples,128 actual
predicate calls, no Post/Step and identical before/after gamestate/random state.
Use the Reader's actual definition namespace: the tradition Reader's token0x41
selects global0x572efe0, not the merged ascension/tradition pools. The first
refused matrix and a separate cancelled Python-regex startup remain preserved.

See `OGAS_014_CLONE_AND_AFFORDANCE_4_5_2.md` for exact binaries, source manifests,
raw sequences, cost/contingency tables, native reasons and all evidence paths.
Leaf predicate true did not imply Reader IsValid true. There is no new admission
gate, widget/observer invocation or synthesized-body production GO. The broader
OGAS-010/012 work and ordinary Application/Harness readiness are not complete.
All temporary games, parents and Xvfb are stopped before this stage's handoff;
do not describe these experiments as a continuing discovery deployment.

## OGAS-002 Production Composition Stage 1

The shared Provider, native World, controlled operator and Reader/Clone receipt
logic now reside under `src/iag/stellaris/execution`; tools import that platform
implementation. The normal FleetConversationAgent made two real current-instance
Posts through the production toolbox: one execution_observed and one live_verified.
All229 older receipts remain unchanged. The temporary engine is stopped; there
is no continuing UNE/CoM deployment in this stage.

The actual Agent run used source101, Runtime93/revision17 and Probe88, all once
per isolated game. Subsequent tests and gap-scheduling fixes are not retroactive
claims about loaded source101. No C++/SDK or native library was changed.
See `OGAS_002_NATIVE_PLAY_STAGE1_4_5_2.md` for exact evidence and open items.

A separate R730 loopback inference service now has an actual262144-token model
context across the22GiB2080Ti and20GiB3080, using layer distribution and Q8 KV.
A56037-token input and structured tool call passed. The two gameplay Posts
preceded this server switch. Keep model-service configuration separate from
native-session identity and trusted Application grants; never reuse stopped
game references merely because an inference endpoint remains healthy.

## Continuous Acquisition And Play

Use the existing validator's `--mode playable --daily-discovery --continuous`
entry point for combined daily bounded acquisition plus all-351 Watch. Discovery
shares the current frozen window and cannot Post, apply a suggested scene or
advance time. The Watch submits through the normal Broker, then advances exactly
one day. Continuous segment boundaries save exact intent history without an
engine restart; reporting is not a reason to stop the loop.

Current immutable deployment evidence is under
`/home/nostalgia/ogas-p2d-20261022/evidence/acquisition-105-01-launch.json`.
Source105 and the separate bounded Agent experiment use Runtime93/revision17 and
Probe88, one load each per isolated process. Follow each actual session/PID/start/
world/instance rather than historical worker numbers. Source103 stopped normally
after three evaluated/advanced days; its final continuation and handoff audit are
retained. Six pending old-world receipts remain fenced by exact-save intent history.

See `OGAS_015_CONTINUOUS_ACQUISITION_4_5_2.md`. Do not count dispatch-only as an
effect or seven-day acceptance as complete. R730's Qwen27B 256K model service is
separate from native authority. Application grants must cover the actual assigned
contract risk classes; an empty grant-filtered catalog is not native illegality.

## Source113 Continuation And Constructor Qualification

Use the actual `acquisition-113-02-launch.json` in
`/home/nostalgia/ogas-p2d-20261022/evidence/`, not the preceding source105 paths,
for the current continuous engine. It uses immutable source113, Runtime113
revision18 (`1c885299278aefcfb3f5e3b57dfea5601f8157ed8aeae61db36958a85c3e1570`)
and unchanged Probe88. Each is loaded once in a new process. The exact save is
the audited 2389.05.19 source105 continuation, not a reset to an opening fixture.
The two old-world uncertain receipts plus all inherited intents stay suppressed.

The bounded startup constructor experiment has completed without a Post or Step.
It proved native constructor validity for three Command types and nine exact Writer
round trips, not new production Actions. Ordinary acquisition/Watch proceeds in
the same game after this experiment and still advances exactly one day only
after all daily submissions. Read the stage report for the two pre-game/native-
independent Python failures and reference-array correction; never hot-reload a
Python parent or native library to conceal them. Offline schema preflight now
checks 316 bindings before a launch. Unknown native outcomes remain isolating.

The previous `agent-105-01` engine reached its configured 7,200-second watchdog
during the read-only matrix; its game, parent and Xvfb are absent. Its five Qwen
Posts remain dispatch evidence, not effects or a completed matrix. New date-
interleaving Agent runs are independent comparisons, with their own journals,
worlds and bounded cleanup. A confirmed Step followed by a stale-date status
error is not a missing Step; the existing PhaseTwoOperator performs current-date
refresh and must be reused. Do not replay either old Post or Step.

The SDK and constructor profiles are also readable inside shared coordination
at `deliveries/OGAS-016/stage-20261024-01/native-inputs/`. Keep the Git checkout
clean; these are explicit, hash-indexed research inputs outside Git, not build
caches or credentials. Shared source synchronization and actual nostalgia/
workspacefs read/write receipts accompany the English stage delivery.

The next Python-only source correction records oversized gap-ingestion reports
as unconsumed budget deferrals rather than terminating acquisition. It does not
hide wrong-SDK, malformed-JSON or native errors, grant coverage from unread data,
or retry an unknown request. Both Watch and catalog callers use the same helper.
Keep source113's active parent immutable; this correction requires a later normal
exact-save/search/intent handoff, not an in-place import or native reload.

The bounded `agent-date-111-02` experiment completed exactly one confirmed day
and saved 2306.01.01, but Qwen only inspected/recommended and requested approval:
zero native request rows. All three owned processes were verified absent. This
does not dynamically prove date-reprepared submission. Its initial exit-audit
helper expected `before` in the completed Step envelope; the corrected audit
reads the immutable started envelope. No Step was repeated to repair the audit.
`agent-date-113-03` is a separate bounded comparison from that exact final save,
with an explicit delegated objective, ordinary six-action Fleet grants, unchanged
production source113 and fresh refs. Do not infer its outcome from a launch PID;
read its own summary, receipts, date journal and final process cleanup.

## Validation Incident Recovery

Source113 is no longer running: the native constraint validation at logical
day27 timed out on `end_senate_session_command` at 12:17:41 UTC. The isolate/stop
boundary executed; do not revive its PID, complete the unknown request, or retry
its tuple. No evidence establishes a crash or OOM. Nine prior all-351 days and
nine Steps completed. The original unmatched validation remains preserved.

The new launch is `evidence/acquisition-114-01-launch.json`, with frozen
`/tmp/ogas-phase2-20261021-01/controller-114-recovery` and the same Runtime113 and
Probe88 hashes. Four Python inputs differ from source113; C++ and SDK do not.
The signed 6ff5518 budget deferral is activated only in this new parent. Use
`evidence/acquisition-114-recovery/audit.json` for exact save, suppression and
search-history identities. The selected native 2389.05.28 save SHA is
`125f7c3c73b51726b2c0cd74d895f266ba3f3505b5b5267362d5d16ea5e4aea0`.

The recovery reuses the existing 409-intent suppression projection and safe
search-only history. Two operations later than the full day26 checkpoint are
conservatively pending in the new projection, even though their old-world
dispatch receipts are terminal. The latest save does not prove the last Post's
effect is present. Start at logical tick27, not by repeating the confirmed
day26 Step. Old requests, references, offsets and native validity do not migrate.

An explicit evidence-backed type incident excludes the failed command in the
existing catalog gap schedule, natural candidate validation and Watch resolver.
This is a temporary native-safety isolation, not an inferred gameplay condition
or a new admission gate. It still receives a logical Watch assessment every day.
The guarded new process must show real binding and paired evaluation/Step progress;
a loading PID or Runtime ready log alone is insufficient. The original reports,
read-only audit correction and unknown validation remain intact.

The independent Agent113-03 game completed and was released. Six model calls,
one confirmed day and zero Posts demonstrate the still-open current-state fact
composition gap, not a successful date-reprepared Agent action. Its final native
save and transcript are retained for a later ordinary Application correction.

## Native Query Qualification, 2026-10-24

OGAS-017 prioritizes D2 before the next Agent current-state round. The independent
source117 and source118 experiments have completed and released their owned game,
parent and Xvfb processes. Source118/Runtime118 revision20 is an experimental
build, not a hot replacement of the continuing source114 acquisition instance.
Read `NATIVE_OBJECT_QUERY_4_5_2.md` for the exact profile, new World consumer,
bounded batch protocol, measured latency and remaining migration boundaries.

Both experiments used the unchanged Agent113-03 final native save SHA
`cb1fa355eec00552443d953e4445344e7ef476a9d98d1492ba8235bd09201eaa`.
There were no Steps, Command Posts or new capability registrations. The first
experiment paired 31 requests and the batch comparison paired 52. Native save
gamestate hashes agreed before/after; old request identities were not replayed.
The four-object batch averaged 1.183 s versus 2.738 s for four single requests,
not a full-Watch or Agent success claim.

Evidence resides under `/home/nostalgia/ogas-p2d-20261022/evidence/` as
`native-query-117-01`, `native-query-118-01`, their build/audit records and the
two evidence archives. The shared OGAS-016 stage delivery includes those archives
without private session grant files. Preserve them and use a new run directory
for another experiment. Runtime118 SHA256 is
`89dd1e19ff6a042f4b4062823afce44f0e8a3c1d2e5a1f633ebc1d95c0af7bc2`.

At the independent 15:57 UTC acquisition114 snapshot, 30 all-351 daily checks and
30 single-day Steps had completed, with 6,785 paired requests and no unmatched
request. Its two accepted-unverified intents remain suppressed. Daily evaluation
was still 272.423 s; no query-plane speedup is attributed to that old process.
Follow later health evidence rather than treating this as a fixed current count.

## Current Qualification Boundary, 2026-10-25

Do not interpret the older source114 sections as the current deployment. The
ongoing acquisition124 parent/game retain their original source124/Runtime123
mapping. Re-read their actual session, PID start times, daily journals and
continuation before acting; process existence alone is not progress. The
21:58 UTC read-only audit observed all 351 Watches evaluated at logical day378
and a confirmed step from 2390.05.19 to 2390.05.20, with day379 underway. That is
a dated observation, not a fixed current date or a new-code deployment.

The source184 Watch/Fleet qualification uses unchanged Runtime168 revision35
and Probe88 in new isolated processes. Run185 and its foreign-owner follow-up
completed with no Post or Step and released the temporary game and Xvfb. Never
reuse their read grants, world identities or references. Their raw experiments
are under `evidence/watch-183-s2-01-qualification/` and
`evidence/watch-185-s2-01-qualification/` in the existing experiment root.

Before adopting the two-phase Watch at a normal safe continuation boundary:
- Preserve the exact save, intent suppression, full old checkpoint and search
  projection; do not transfer executable references or unknown requests.
- Use the frozen source manifest and existing Runtime binary identities, not
  the moving workspace or the historical directory number alone.
- Preserve R0/R5 world, instance, date, Post counter, pause and capture checks.
  Retry a changed read phase once; a second mismatch authorizes no Post or Step.
- Only an authenticated `semantic_batch_budget_not_started` response may receive
  a new validation ID. Journal the non-execution and successor before sending.
  Never retry unknown native results; isolate the affected native work.
- Interpret semantic-batch raw attempts separately from actual IsValid calls.
  Run185 has 564 actual IsValid results and one exhausted provider index; its
  35 explicit budget cancellations are retained, not counted as native false.
- Keep Fleet roles `member_of` pending the controlled-completeness ruling.
  The new kind-2 owner-manager evidence does not itself approve authority.

The two-phase S2 evaluation met the scoped Watch thresholds: planning 65.460 s,
validation including evidence 87.340 s, total 153.117 s; gameplay census coverage
136 checked/57 positive. This does not complete the remaining OGAS-019/020 hard
criteria or authorize a hot replacement of acquisition124. See the English
Fleet completeness question and follow-up in the shared coordination requests;
the companion archives copy raw evidence and frozen source, rather than merely
citing paths unavailable to the Architect.

## Continuation Authority and Qualification State, 2026-10-26

The Human Operator has transferred architectural review to the executor. Do
not wait for Claude or create new requests addressed to her. Original task
criteria and the final Fleet Owner/Controller ruling remain binding. Technical
decisions and their evidence are maintained in
`OGAS_019_020_DECISIONS_20261026.md`; this is not an acceptance-standard change.

The acquisition124 deployment described above ended itself at 18:56:22 UTC
after reaching its evidence-volume reserve. Its children were released. Do not
call it a running acquisition engine or restart it from a save without
reconciling the final Step and intent journals. No historical evidence was
deleted, and the disk reserve was not lowered.

The current bounded matrix experiments use the data-disk experiment root
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021`. Source251 and
Runtime233 revision43/Probe88 are frozen inputs to resettle255 and building257.
Re-read their own `bound.json`, paired requests, failure/completion records and
PID-checked finalizers. Prepared batch entries are not all in-flight native
requests. A slow historical Python oracle is not a native timeout.

Source260/Runtime260 revision44 adds an explicit research-only native shipyard
selector. It has built on both platforms but, at this documented checkpoint,
has not been loaded. Use only a new isolated process for qualification, not a
replacement library in either matrix process. Ordinary D2 serialization does
not invoke it. It is not yet a production parameter source.

Resource decisions use current MemAvailable, process RSS, disk and swap-in/out,
not old PID snapshots or historical swap occupancy alone. At 21:39 UTC two games
were active and roughly 8 GiB was available; a third game was deliberately not
started. Wait for a normal experiment finalizer to release its slot. Preserve
all three user fixtures and all native saves made by the current experiments.

Sector246, market250 and their unsuccessful harness predecessors have copied,
hash-verified raw archives. Resettle255 and building257 results are not final
seven-type acceptance. In particular, do not turn the PopGroup database inverse
into a membership source: same-world Writer/save evidence identifies the S1
omissions as killed, zero-sized objects. Further S2 evidence remains required.

## Current Continuation Boundary, 2026-10-28

Later original-world Resettle closure and six-actor oracle evidence supersede
the preceding in-progress observations. Use `OGAS_019_020_DECISIONS_20261026.md`
for exact files and limits. Do not repeat native operations to repair an
evidence-reader assumption or experiment bookkeeping assertion.

The latest frozen Python is `controller-399-role-inference` under the existing
`/tmp/ogas-phase2-20261021-01` base, with `sources-399-role-inference.json`
(732 inputs). It preserves qualified Fleet control domains during learning and
refines only erroneous positive-only actor-root restrictions. Runtime289
revision45 and Probe88 are unchanged; never replace or reinject a live library.

Watch383 is stopped and paired, with a full evaluation followed by a preserved
count-assertion failure. Watch402 is the new final-source S2 qualification.
Follow its actual PID/start/session, evaluated/completed or failed records,
and stopped record. Neither run authorizes Post/Step. Its owned-process
finalizer must release the temporary engine; a loading PID is not a result.

The shared source contains separately authorized frontend work. Native sync
must preserve those tracked/untracked files and their hashes. Interrupted and
completed SFTP copies are distinct artifacts; a partial transfer is never
accepted raw evidence. Do not resume disk-stopped Acquisition124 without its
original Step/save/intent reconciliation or import another world's refs/grants.

Watch402 has since completed and released parent/game/Xvfb. Its 671 request
pairs close, with no Post or Step. All numerical Watch bounds pass (planning
86.136996 s, validation 76.344885 s, total 165.432391 s), retaining 145 checked
and 62 positive gameplay types. Use raw406 and comparison404, not the earlier
loading snapshot. This completed qualification does not restart Acquisition124.
