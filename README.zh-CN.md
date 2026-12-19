<!-- SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# OGAS

**[English](README.md) | 简体中文**

为 **Stellaris（群星）**提供持续帝国治理能力的专业 AI Agent 平台。

OGAS 让 AI 在整场战役里持续治理一个帝国：读取局面、制定并保持计划、在你授权的范围内
实际下达指令，并用新的存档证明每一条指令确实生效。它不是在聊天窗口里给操作建议的助手。

**当前版本 [v0.6.1.00](docs/releases/v0.6.1.00.md)**。支持 Windows 上的 Stellaris 4.6.2（Steam 构建 27144646）。

> [!WARNING]
> OGAS 是非官方项目，与 Paradox Interactive 没有隶属或背书关系。它通过在游戏进程里加载自己的
> 运行库来下达指令，不模拟鼠标键盘。使用前请备份存档。

## 能做什么

| 领域 | 能力 | 边界 |
| --- | --- | --- |
| 桌面端 | 启动游戏、读取指定存档、暂停与调速、推进到指定日期、退回主菜单；银河地图、帝国设计、开局设置 | 默认自动探测 Steam 里的安装，可以在设置里改成指定的安装 |
| 部门治理 | 经济与科研、舰队行动、外交与其它事务各自有独立的对话、计划和模型配置；事件弹窗可交给部门选择 | 部门只在自己被授权的范围内行动，互相之间没有越权 |
| 指令执行 | 玩家帝国可用 [160 个动作](docs/releases/v0.6.0.md)，覆盖建设、科研、舰队、陆军、领袖、物种、外交、联邦、星海共同体、谍报、巨构等 | 把帝国交给 OGAS 后，可用动作默认全部开启，可按部门或逐项关闭；不可逆的事件选项单独授权、默认关闭；先报价再执行，回执以之后的新存档为准 |
| 接管 AI 帝国 | 认领局内的 AI 帝国交给 OGAS 治理，认领期间游戏自带的 AI 不再替它做决定；可以暂停、恢复、交还 | 在单人局里可用 |
| 多人游戏 | 默认锁定一切写入；满足受控条件的多人局里按单人权限开放 | 公开房间、陌生人房间始终锁定，进过之后要重启 OGAS 才恢复 |
| 模型 | 不绑定任何供应商：OpenAI 兼容接口（Chat Completions / Responses）和 Anthropic Messages 接口都可以接 | 模型的身份不决定授权和预算 |
| 接入你自己的 Agent（BYOA） | 不限定任何 Agent 产品：能发 HTTP 请求或支持 MCP 的 Agent 都可以凭一枚外部令牌接入本机接口，读取帝国身份、观察、工具目录、当前报价、决策窗口和回执。它可以作为某个部门的代理交回计划，也可以作为整个帝国的治理者；开了提交权限的令牌可以提交动作 | 令牌只对当前战役里选定的帝国有效；外部提交的每个动作仍要你逐项授权 |
| 可选模块 | 星际会议：由 OGAS 治理的帝国之间的外交会议 | 模块单独启用 |

## 怎么工作

```mermaid
flowchart LR
    S[存档与只读查询] --> O[局面快照与候选]
    O --> A[部门 Agent 与持久计划]
    A --> B[Execution Broker：授权、报价、候选校验]
    B --> N[原生运行库：按精确游戏版本适配]
    N --> G[游戏自己的指令管线]
    G --> V[新存档：读取声明的效果]
    V --> A
```

部门 Agent 提出治理意图，Execution Broker 检查授权、候选操作是否有效、快照是否过期。
只有游戏可执行文件与适配版本精确匹配时，OGAS 才会执行指令，否则只读取局面。

**在游戏主线程下达指令。** 运行库在 `CGameIdler::Idle` 入口设置 Hook，
在游戏更新前处理待执行请求。它构造原生 `Command` 对象，填入执行国、目标等参数，
再调用游戏的 `IsValid`。只有校验通过的指令才会经 `PostCommandToSession` 提交给
当前对局。OGAS 随后读取新存档，核对指令声明的效果是否出现。

**接管与交还 AI 帝国。** 接管时，运行库先确认原生 AI 调度空闲、目标帝国的
待发命令队列为空。此后，运行库在 `CCountryAI::Update` 入口核对当前世界、
帝国和 AI 实例。三者与接管记录匹配时，运行库跳过原生决策，直接返回 `true`，
与游戏停用该 AI 时的行为一致。其他帝国照常更新。
运行库还会在入队前拦截受管帝国原生 AI 生成的命令。
交还时，运行库移除接管记录，该国从下一次更新起恢复原生决策，后续命令照常入队。

## 验证到了哪一步

| 级别 | 现状 |
| --- | --- |
| 无界面回归 | 在真实游戏里逐项执行并读取新存档：238 个动作类型里 217 个通过，其余 21 个尚未通过 |
| 实机游玩验收 | 双国对局已从新存档核实特使派驻，并按收件记录核对外交回函。界面路径与受控多人仍待独立验收。 |
| 尚未包含 | 银河金融系统仍在实验中，不在这一版里；Stellaris 的其它版本和 Linux 需要各自的适配 |

每个动作的报价只核对报价里列出的资源，效果只核对它声明的那一项。

## 安装与上手

[下载 OGAS v0.6.1.00 Windows x64 安装包](https://github.com/V2t-Nostalgia/OGAS/releases/tag/v0.6.1.00)。

从源码运行需要 Python 3.11+ 和你自己合法拥有的 Stellaris：

```bash
git clone https://github.com/V2t-Nostalgia/OGAS.git
cd OGAS
python -m venv .venv
# 激活 .venv 后：
python -m pip install -e ".[harness]"
python scripts/validation/run_tests.py --quiet
```

桌面端见 [Bridge 桌面端](apps/desktop/README.md)，开发环境见[开发指南](docs/DEVELOPMENT.zh-CN.md)。
只有源码而没有运行库时，OGAS 可以观察和规划，不能在游戏里执行指令。

## 这个仓库里有什么

这里是治理核心、平台后端、桌面端、协议、配套 Mod 和测试的源码。**原生运行库不以源码
公开**，只以编译好的文件随安装包分发；各游戏版本的适配数据和适配工具同样不在这里。

## 延伸阅读与参与

- [架构](docs/ARCHITECTURE.md)、[Execution Broker](docs/EXECUTION_BROKER.md)、[Harness](docs/integration/HARNESS.md)
- 接入你自己的 Agent：经本机 HTTP 接口或 MCP 适配器。[以 Hermes 为例的接入步骤](docs/integration/BYOA_HERMES_MCP.md)，其它 Agent 做法相同
- [文件索引](docs/code-map/FILE_INDEX.md)、[贡献指南](CONTRIBUTING.zh-CN.md)、[安全策略](SECURITY.md)
- 更早的研究记录见 [v0.6.0-alpha.1 说明](docs/releases/v0.6.0-alpha.1.md)

欢迎独立审计、可复现的缺陷报告，也欢迎与现有结论相反的发现。

## 许可与来历

代码采用 **GPL-3.0-only**，原创文档采用 **CC-BY-SA-4.0**，第三方 MIT 组件保留各自的声明。
见 [NOTICE](NOTICE)、[LICENSES](LICENSES)、[DCO](DCO) 与[来历](ORIGIN.md)。OGAS 是非官方
项目，与 Paradox Interactive 及文中提到的其它厂商无关，也未获其认可。
