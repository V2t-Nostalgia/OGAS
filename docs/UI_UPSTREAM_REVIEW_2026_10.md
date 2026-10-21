<!-- SPDX-FileCopyrightText: 2026 Imperial Auto Governor contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# 聊天体验与 harness 上游调研

> 本文随修复包保留，记录旧基线的已有研究，本轮没有重新开展设计调研。
> 包中的第三方上游源码未导入 OGAS，也未成为运行依赖。
> 当前源码移植及验证见[移植记录](CONTROL_CENTER_UX_PORT_0_6_0_ALPHA_1.md)。

核对日期：2026-10-13。OGAS 基线：`4a04dfe13b13fe7fd1c99d21367b589ffb355922`。
下列提交从公开源码页面的 `currentOid` 获取，并以该提交的原始文件再次读取，
避免 `main` 在审查后移动。下载只用于云端工作区审查，没有向 GitHub 写入。

## 实施选择

保留 OGAS 的 HTML/CSS/原生 JavaScript 与现有 HTTP 接口，独立实现所需交互模式。
本次没有复制、逐行翻译或引入下列项目的实现代码，也没有加入 React、Jotai、Recoil、
Ratatui 或完整 AI SDK 作为运行依赖。上游文件用于比较状态不变量和测试场景。

采用的原则：会话身份与草稿分离；发送快照不能清除后续输入；可取消/乱序的读取需要
身份及版本检查；历史记录节点保留；滚动跟随由用户意图控制；待处理和错误应明确显示。
浏览器消息 ID 继续以现有服务端记录为准，不凭空宣称服务端实现了幂等发送。

## 固定源码与适用性

| 项目 / 提交 | 读取的源码与许可 | OGAS 采用的模式 | 不直接引入的原因 |
| --- | --- | --- | --- |
| assistant-ui / `5247ee7fd6abda20ea1ff8ec0663ce8becf5da29` | [thread-viewport-auto-scroll.ts](https://github.com/assistant-ui/assistant-ui/blob/5247ee7fd6abda20ea1ff8ec0663ce8becf5da29/packages/store/src/utils/thread-viewport-auto-scroll.ts)、[viewport-scroll.ts](https://github.com/assistant-ui/assistant-ui/blob/5247ee7fd6abda20ea1ff8ec0663ce8becf5da29/packages/store/src/utils/viewport-scroll.ts)、[MIT LICENSE](https://github.com/assistant-ui/assistant-ui/blob/5247ee7fd6abda20ea1ff8ec0663ce8becf5da29/LICENSE) | 跟随底部与“正在阅读历史”是不同状态；内容增长/尺寸变化不等于用户主动上滚；展开审计信息不应把用户拉走；显式回到底部后再跟随 | 两个底层文件本身可在框架外评估，但完整控制器有 inset、SSR、初始化/运行开始仲裁等 OGAS 暂不需要的分支。保留适合当前非流式页面的最小状态 |
| LibreChat / `e1dfc10449ff713faffacd60273fddcfe2c0a698` | [useAutoSave.ts](https://github.com/LibreChat-AI/LibreChat/blob/e1dfc10449ff713faffacd60273fddcfe2c0a698/client/src/hooks/Input/useAutoSave.ts)、[useComposerRestore.ts](https://github.com/LibreChat-AI/LibreChat/blob/e1dfc10449ff713faffacd60273fddcfe2c0a698/client/src/hooks/Input/useComposerRestore.ts)、[useAutoSave.spec.ts](https://github.com/LibreChat-AI/LibreChat/blob/e1dfc10449ff713faffacd60273fddcfe2c0a698/client/src/hooks/Input/useAutoSave.spec.ts)、[MIT LICENSE](https://github.com/LibreChat-AI/LibreChat/blob/e1dfc10449ff713faffacd60273fddcfe2c0a698/LICENSE) | 草稿存储跟随身份；切换前保存、切换后恢复；异步恢复须检查原会话和当前编辑状态，不能覆盖新草稿；发送中的文本与后续输入分开 | 上游还处理附件、粘贴、队列、问题回答模式、多标签所有权和状态库；不将其整套状态机制移植到 OGAS |
| Vercel AI SDK / `aae69cbb79040b33f91f237366e17646c1966a73` | [chat.ts](https://github.com/vercel/ai/blob/aae69cbb79040b33f91f237366e17646c1966a73/packages/ai/src/ui/chat.ts)、[process-ui-message-stream.ts](https://github.com/vercel/ai/blob/aae69cbb79040b33f91f237366e17646c1966a73/packages/ai/src/ui/process-ui-message-stream.ts)、[Apache-2.0 LICENSE](https://github.com/vercel/ai/blob/aae69cbb79040b33f91f237366e17646c1966a73/LICENSE) | 将 submitted、streaming、ready、error 分开；稳定消息/part ID；活动请求拥有自己的生命周期。OGAS 对照区分“提交中”“服务端处理中”“失败”，保留服务端消息去重 | OGAS 网页 API 当前提供持久消息轮询；不能通过打字动画把整条消息伪装成真实流，也不能靠 SDK 自动获得后端幂等性 |
| OpenAI Codex / `12cca49c81c8aa6a37a5cc4e39964ee3b70f9458` | [TUI streaming/controller.rs](https://github.com/openai/codex/blob/12cca49c81c8aa6a37a5cc4e39964ee3b70f9458/codex-rs/tui/src/streaming/controller.rs)、[LICENSE](https://github.com/openai/codex/blob/12cca49c81c8aa6a37a5cc4e39964ee3b70f9458/LICENSE)、[NOTICE](https://github.com/openai/codex/blob/12cca49c81c8aa6a37a5cc4e39964ee3b70f9458/NOTICE) | 已提交历史与活动尾部各自管理；结束、取消、失败需明确收束；只修改活动呈现，避免重建整个历史 | 这是 Rust CLI/TUI 的实现，不能据此声称 Codex 应用 GUI 开源；终端 markdown 队列/动画与 OGAS DOM 不同，不直接搬用 |

## 许可证与可追溯性

项目代码继续是 `GPL-3.0-only`，本文是 `CC-BY-SA-4.0`。
上述固定提交中，assistant-ui 的 MIT 版权行为 AgentbaseAI Inc. 2026，
LibreChat 的 MIT 版权行为 LibreChat 2026；Vercel 根许可标注 Apache-2.0 与 Vercel 2023。
Codex 的 Apache-2.0 许可和 NOTICE 还标注了 Ratatui 的 MIT 来源。

此次没有把上游代码作为本项目的一部分分发，因此没有虚构第三方代码归属，也没有修改
项目的根 LICENSE/NOTICE。云端证据目录 `ogas-evidence/upstream/` 保留读取文件、
对应 LICENSE、Codex NOTICE 和 `sources.json`（URL、完整提交、字节数、SHA-256）。
这份快照是研究证据，不参与项目构建。

若下一阶段选择实际复制或适配，须在变更中保留相应 MIT/Apache 许可与版权声明，
标明修改和来源；涉及 Codex 内容时核对并保留适用 NOTICE，逐文件审查依赖许可，
不能以仓库根许可代替所有第三方依赖审计。Apache-2.0 与 GPLv3 的组合方向亦可参照
[Apache 官方许可兼容说明](https://www.apache.org/licenses/GPL-compatibility.html)。
本次无须引入这些依赖来实现上述交互模式。

## 后续流式能力的边界

`/api/overlay/*` 属于独立 Bearer 授权面，具有专门的可见正文过滤规则。
不能把 overlay token 放入 HTML、浏览器全局变量、URL、存储或日志来复用其 SSE。
本次保留网页轮询，只修复节点和请求生命周期；轮询频率不是草稿丢失的根本原因。

若以后为网页增加流式接口，需要在网页原有授权面设计接口，事件至少关联战役、
Application、turn/message ID 和序号；切换/重连不得混入旧会话，终止事件必须区分
完成、取消和错误。工具审计与可见正文仍按已有产品边界呈现，不能把执行请求或
native-posted 误标为游戏内确认成功。这属于后续接口工作，不在本次 UI 修复中偷偷扩大范围。
