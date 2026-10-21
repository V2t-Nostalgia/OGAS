<!-- SPDX-FileCopyrightText: 2026 Imperial Auto Governor contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# 控制中心前端体验修复与云端验收

> 历史交付记录：保留原修复包在 `4a04dfe` 上的结论和 406 项测试数字；
> 文中云端目录、日志及截图是原实验来源，不冒充本仓库中的公开下载。
> 当前源码移植后的 711 项回归及 Windows Chromium 验证见
> [2026-10-20 移植记录](CONTROL_CENTER_UX_PORT_0_6_0_ALPHA_1.md)。

日期：2026-10-13。工作区：`/workspace/imperial-auto-governor`。
初始分支 `work`，HEAD `4a04dfe13b13fe7fd1c99d21367b589ffb355922`，开始时无已有更改。
整个任务只修改和测试云端工作区，没有 push、GitHub 写入、PR、merge、部署，
没有操作用户服务器或游戏。前端实现子任务显式配置为 `gpt-6-astra / max`；
协调会话没有可读取或更改自身模型设置的接口，不将其模型身份当作已验证事实。

## 交付变化

- 页面首先展示战役与聊天；遥测、建设目录和设置通过页内导航访问。
  顶部保留紧急停止和执行锁真实状态，改善留白、对比度、焦点与窄屏排版。
- 轮询快照与输入草稿分离。绑定选择、自动巡检选项、战略紧急状态输入在失焦后
  仍保留未提交值；已不可用的绑定目标明确提示，不能悄悄变成解除绑定。
- 战役、Application、模型池/端点、协议验收命令、代理候选和舰队权限等交互行按稳定 ID 更新，
  遥测变化不会销毁正在点击的节点。待保存权限有明确状态，失败恢复最后确认值。
- 对话读取按战役、Application、视图版本和请求顺序核对；旧响应不能回滚当前视图。
  状态读取也拒绝跨战役变更的旧快照，读取错误保留已显示记录并提供只读重试。
- 聊天草稿按战役与 Application 隔离；发送捕获原文和目标身份，提交期间可继续输入。
  失败原文与新草稿分别保留，恢复不会自动重发可能已产生副作用的请求。
  首次状态加载前不能发送到未知战役，加载期间已经输入的文字仍保留。
- 增加 IME 组合输入守卫，避免确认中文候选时误发送；保留 Enter 发送、Shift+Enter 换行。
  阅读历史时新增消息不拉到底部，提供回到最新按钮，审计展开状态跨刷新保留。
- 工具审计显示消息、工具和运行标识；工具返回成功不标成游戏内已经确认成功。
- 网页发送增加可选的 `expected_conversation_id` 检查：
  在同一会话锁内拒绝旧标签页误投到另一战役。旧调用者不提供此字段时仍保持原接口行为。
- 按追加要求移除旧点击发包的模式、校准面板、专属设置和事件。旧配置显示明确说明，
  不自动切换后端；前端阻止通过经济聊天等入口新发起旧点击，保留暂停与紧急停止。
  服务端保存省略的执行模式/旧点击守卫时保留当前值，防止控件移除后默认值覆盖配置。
  详情及独立增量见[旧点击入口退役说明](CONTROL_CENTER_CLICK_UI_RETIREMENT_2026_10.md)。

保留现有两秒轮询与原生 HTML/CSS/JavaScript；没有新增前端运行依赖或伪流式动画，
没有把 overlay Bearer token 引入浏览器。模型路由、游戏规则、权限判定、执行后端、
动作启用门槛和确认语义均未改动。

## 修复前的实际复现

将原始 HEAD 的网页文件提取到独立目录，以相同 Chromium fixture 测试运行，
最初 9 项为 3 通过、3 失败、3 错误。日志：`browser-baseline.log`。

| 情景 | 修复前观测 |
| --- | --- |
| 改绑定选择并经过三轮刷新 | 未提交 `beta` 被服务器的 `alpha` 覆盖 |
| 发送尚未返回时继续输入 | 等待期间的新草稿在响应后变成空字符串 |
| IME 正在组合时按 Enter | 实际发出了一次消息 POST |
| 鼠标按下 → 轮询更新 → 鼠标抬起 | Application 未切换，测试等待超时 |
| 失败提示与工具审计详情 | 原页面没有本次新增的显式错误/详情控件，相关两项超时 |

基线中 Application/战役延迟响应的初始场景通过，不能据此声称每种竞态都已在旧版复现。
修复后另补同会话倒序、状态请求跨切换、草稿往返和等待期间失败等更严格场景。

## 验证结果

云端环境为 Linux、Python 3.12.14、Node 24.19、
Chromium + Playwright 1.62.0；仓库 CI 配置目标为 Python 3.11 和 Linux/Windows。

| 检查 | 结果 | 证据文件（`/workspace/ogas-evidence/`） |
| --- | --- | --- |
| 修改前完整 Python 测试 | 55 模块 / 373 项通过 | `baseline-python-tests.log` |
| 最新完整适用测试，包含浏览器组 | **56 模块 / 406 项全部通过**，42.812 秒，无跳过 | `click-ui-removal/full-tests.log` |
| Chromium 行为测试 | 最新完整回归中 **27 / 27 通过**；首轮独立运行 21 / 21 通过 | `click-ui-removal/full-tests.log`；首轮 `browser-final.log` |
| 服务端战役发送边界 | 10 项路由测试通过，其中新增 3 项 | `conversation-guard-tests.log` |
| Ruff `E9,F`、Python compileall、两个 JS 文件语法 | 通过 | `click-ui-removal/ruff.log`、`click-ui-removal/python-compile.log`；JS 检查退出码 0 |
| HTML 引用与工作区空白差异检查 | 296 个唯一 ID，10 个本地链接/辅助引用与 271 个 JS ID 引用均存在；`git diff --check` 通过 | `click-ui-removal/static-review.json` |
| Linux native runtime、research CMake 构建 | 首轮通过；CTest 1 / 1 通过；本轮源码未改 | `native-build.log`、`research-build.log`、`native-ctest.log` |
| 生成动作一致性 | `generate_capture_actions.py --check` 验证 25 个动作通过 | 工作区命令输出，生成文件未修改 |
| 全项目 Pyright | **未全绿：247 个既有错误；本次新增 0、消除 0** | `head-pyright.json`、`click-ui-removal/pyright.json`、`click-ui-removal/pyright-comparison.json` |

Pyright 的两个版本均显式使用同一 `.venv/bin/python`。比较按文件、诊断规则、严重度、
文本及出现次数进行，仅忽略仓库绝对路径和移动后的行号；不是只比较总数。
既有问题包含 overlay 的 Qt 类型和多个后端模块的历史诊断，未扩大范围重写这些代码。
测试日志中的 Fontconfig 缓存与 asyncio 慢任务提示没有造成测试失败。

浏览器测试所有请求均由本地 fixture 响应，未知请求直接失败；不会启动游戏动作。
另用真正的 `ConsoleHandler` / `ConsoleService` 和临时空存档目录启动本机 HTTP 服务，
最新探针分别加载旧点击和会话代理配置，浏览器只允许本地 GET，各完成至少四次状态读取。
响应全部 200，页面异常和被阻止请求均为 0，桌面及 390px 宽度无横向溢出。
真实 HTTP 截图中的对话是明确标注的本地验收示例，没有调用模型。

## 复查命令与证据

在已配置的云端工作区执行：

```bash
QT_QPA_PLATFORM=offscreen IAG_BROWSER_TESTS=1 \
  IAG_BROWSER_EVIDENCE=/workspace/ogas-evidence/recheck \
  .venv/bin/python scripts/validation/run_tests.py --quiet

.venv/bin/ruff check --select E9,F src apps scripts
.venv/bin/python -m compileall -q src apps scripts
node --check apps/control_center/web/app.js
node --check apps/control_center/web/app_v2.js
.venv/bin/pyright --pythonpath "$PWD/.venv/bin/python" --outputjson
```

浏览器测试依赖独立放在 `apps/control_center/tests/requirements-browser.txt`；
设置 `IAG_CHROMIUM` 可使用已有 Chromium，或按 Playwright 常规方式安装其 Chromium。
未设置 `IAG_BROWSER_TESTS=1` 的常规 Python 测试会显式跳过浏览器组。

`/workspace/ogas-evidence/` 保存前后截图、日志、固定上游源码/许可与研究哈希。
`click-ui-removal/check_real_http.py` 是最新独立临时 HTTP 验证脚本；运行后关闭服务并清理临时配置。
`head-pyright.json` 来自独立原始 HEAD；早期 `baseline-pyright.json` 在前端工作并行时生成，
不作为原始基线，避免将新增测试的中间诊断误算为历史问题。

推荐先看 `click-ui-removal/screenshots/real-http-carrier_click-desktop.png` 与
`real-http-session_proxy-mobile.png`；该目录另有 fixture 的桌面及 1280/768/390 宽截图，
包含运行中与紧急停止锁定的呈现。前后截图分别保存在 `baseline/` 和 `final/`。
一次补充 HTTP 验证的等待表达式被既有 CSP 拒绝；改为等待 DOM 后重跑成功，
没有为测试放宽 CSP。原失败日志保留为 `real-http-csp-harness-failure.log`。

## 用户验收步骤

1. 在用户自己的验收环境加载工作区差异。修改战役绑定、自动巡检周期、战略文本，
   移开焦点并等待至少六秒；确认值不回退，按钮可点击。仅改变输入即可验收保存稳定性。
2. 在战役 A 的经济和舰队窗口各写一份草稿，再切到战役 B、回到 A，确认恢复对应草稿。
   浏览器测试还覆盖延迟、倒序响应和外部战役切换后的发送拒绝。
3. 使用测试会话验证发送：等待返回时继续输入，新文字应保留；模拟网络失败时原文可恢复，
   页面不会自动重试。状态未知时先核对记录，避免用户手动重复执行。
4. 用实际中文输入法选词/确认，再检查 Enter 与 Shift+Enter；阅读长历史时等待新消息，
   确认阅读位置和审计详情保持，点击回到最新后恢复跟随。
5. 按[追加验收步骤](CONTROL_CENTER_CLICK_UI_RETIREMENT_2026_10.md#用户验收)检查旧入口已移除、
   原配置未自动迁移、显式保存才切换方式、保存失败仍保留草稿。
6. 在桌面及窄屏查看运行状态、执行锁和紧急停止。云端已验证 UI 按钮与 fixture 状态；
   实际游戏停止及建设、舰队、科研动作由用户在其验收环境决定是否进一步验证。

## 已知边界与后续决定

- 聊天草稿保存在当前页面内存中，可抵御自动轮询和战役/Application 切换；
  不承诺浏览器 F5、关闭标签页或崩溃后的持久恢复。本次没有把聊天内容写入浏览器长期存储。
- 网络报错不能证明服务器从未接收消息。本次保留原文、禁止自动重发，
  没有擅改后端为幂等执行协议。
- IME 自动验证使用浏览器合成组合/键盘事件；真实 Windows 输入法、Windows 原生构建、
  游戏内渲染、房主桥/代理联机、实际 LLM 和所有游戏动作未在云端实测。
- 截图/屏幕点击的前端入口已经按追加要求移除；后端旧实现、校准 API 和后台任务仍保留。
  网络代理和纯封包构造仍承担现用功能，未删除或禁用任何底层动作。
  详见[逐项迁移审计](runtime/LEGACY_EXECUTION_MIGRATION_AUDIT_2026_10.md)及
  [机器可读调用清单](runtime/LEGACY_EXECUTION_INVENTORY_2026_10.json)。
  需要用户决定是否保留纯封包构造、Windows/联机支持目标及按动作迁移节奏。
- [上游研究](UI_UPSTREAM_REVIEW_2026_10.md)记录四个成熟项目的准确提交、文件与许可证。
  本次独立实现交互模式，没有把它们的代码或整套框架加入 OGAS。
