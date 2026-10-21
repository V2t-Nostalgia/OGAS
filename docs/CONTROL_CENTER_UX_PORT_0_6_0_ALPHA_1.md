<!-- SPDX-FileCopyrightText: 2026 OGAS contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# Iris UX 修复移植记录

日期：2026-10-20。移植开始时 `main` 为
`0c402a226c835d3d31eefbe2a168283517549373`，工作树干净，已包含
`v0.6.0-alpha.1`。本次提交在该版本之后，不移动原签名 Tag、不更改项目版本。

## 来源和适用性

来源为用户提供的 `ogas-ux-review.zip`，439,580 bytes，SHA-256：
`c87506e493be6ce1b02d1a0eb23183334f16d75bff5bd0884ea2dc1c88ce115c`。
包的基线为 `4a04dfe13b13fe7fd1c99d21367b589ffb355922`。
已核对根 README、DELIVERY_REVIEW、manifest 和 SHA256SUMS：88 项文件校验、
18 份 changed-files 的长度/哈希全部一致；这是一致性校验，不是签名认证。

唯一变更来源为完整 `ogas-ux.patch`，SHA-256：
`75d3dd990345eb43e4b13a65a39136e9acc0492d8432039e36e330d76e6fba20`。
没有叠加 `ogas-click-ui-increment.patch`。原补丁排除 README 后的 apply-check
仅在 `index.html` 的旧品牌上下文失败；按当前源码适配后再次检查通过，再实际应用。
没有 reset、clean、覆盖旧工作或改动已有研究证据。

## 选择性移植

完整补丁的 18 个路径中移植 17 个，另补当前移植说明和控制中心开发入口：

| 范围 | 文件 |
| --- | --- |
| 浏览器 | `web/app_v2.js`、`web/index.html`、`web/styles.css`、`web/conversation.css` |
| 服务端 | `apps/control_center/web_console.py` |
| 示例配置 | `agent_config.linux.example.json`、`agent_config.windows.example.json` |
| 回归 | `test_application_agent_routing.py`、`test_execution_modes_console.py`、`test_model_configuration_frontend.py`、`test_browser_console.py`、`requirements-browser.txt` |
| 原研究记录 | 入口退役、UX 验收、上游比较及两份 legacy 审计/清单；显式标注旧基线 |

表内未带目录的浏览器/测试/配置文件位于 `apps/control_center/` 对应子目录。
没有应用包中根 README 或 changed-files/README，正式双语首页、发布说明、审计链接、
版本及元数据保持不变。HTML 的 title、masthead、副标题、聊天 placeholder 保留正式版
OGAS 文案；JavaScript 和服务端既有 OGAS 品牌也保留。未导入研究对照用第三方源码，
未更改生产依赖或引入新前端框架。

复用原实现：轮询快照与编辑草稿分离、稳定 keyed DOM、按战役/Application/请求序号
拒绝过期读取、发送快照与新草稿隔离、失败原文恢复且不自动重发、IME 组合守卫、
历史滚动位置和工具审计呈现。`expected_conversation_id` 在原有会话锁内验证，
省略该参数的旧调用者仍使用原接口。没有另建执行或会话框架。

前端移除截图/屏幕点击控件、事件和校准调用，不删除后端兼容入口。省略执行模式或
旧守卫字段时保留配置；显式保存代理模式不启动代理、开启自治或授予新权限。
暂停与紧急停止仍可用；舰队星系内坐标能力没有被作为屏幕点击删除。

## 本次实际验证

环境：Windows、Python 3.13.5、专用测试环境 Playwright 1.62.0，配套 Chromium
151.0.7922.34（build 1234）。浏览器/依赖安装在忽略的测试目录中，全程未连接游戏。

| 检查 | 当前结果 |
| --- | --- |
| 移植前基线 | 678 项通过，无跳过 |
| 控制台路由、模式保存、模型配置/池和续办专项 | 52 项通过 |
| 独立 Chromium 行为回归 | `IAG_BROWSER_TESTS=1`，27 项实际执行并通过 |
| 全量 Python，含浏览器及既有可选 SDK 集成 | 711 项通过，零跳过，70.668 秒 |
| JS、Python、Ruff | 两个控制台脚本语法、Python 编译及适用的 `E9,F` 检查通过 |
| 真实本机 HTTP 页面 | 两种模式，各至少四次状态读取；GET 全部 200，无页面异常/越界请求，无桌面或 390px 横向溢出 |
| 真实 HTTP 写入临时配置 | 省略模式/守卫保持原值，显式保存 proxy 后不启动、不增权，配置落盘一致 |
| 真实 HTTP 过期发送 | 返回 400；消息记录不变，任务入口未调用 |
| 暂停与紧急停止 | 临时会话的暂停、停止和解除接口通过；没有游戏动作或真实代理调用 |

全量回归同时启用了现有 CWTools、C++ mock 通信往返及完整候选报告通信预检。
`IsValid`/Native/游戏执行没有运行；全量测试中的研究结果为 mock/离线检查。
浏览器组使用全部请求拦截的 fixture；真实 HTTP 复用包内探针并仅适配路径/浏览器选择，
另检查临时配置 POST。服务仅监听随机 loopback 端口，结束后关闭；任务创建及代理
控制器在写入检查中被 mock 并断言未调用，模型指向不可用的 loopback 地址。

输入包、适配补丁、日志、截图、HTTP 探针和结果保留在忽略目录
`.publication/ux-port-20261020-01/`。这些是本机证据路径，不是公开下载承诺。
原修复包的 406/27 仅保留为历史实验，不作为上表当前通过的依据。

## 冲突和剩余边界

相对 `v0.6.0-alpha.1` 未发现执行语义冲突，实际源码差异为品牌/首页上下文。
`src/`、`services/`、Host Bridge、overlay、旧 `app.js`、packet builders、校准
数据和生产动作准入均未修改。旧库存清单冻结在 `4a04dfe`，不能代表当前 4.5.2
的 SDK 或执行覆盖率。

草稿仍是页面内存状态，不承诺刷新/关闭恢复；消息没有新增持久幂等 ID，回执丢失后
人工重发仍可能重复，因此不自动重发。IME 仅验证合成浏览器事件，真实 Windows
输入法、实际 LLM、多人会话和游戏执行不在本次离线验收范围。没有部署服务、启动
真实代理、改动现有配置或执行正式 Release 脚本。
