# OGAS 插件

插件让你给帝国的部长们加东西：新的工具、一段说明、每轮能看到的状态、被叫醒的理由。
一个插件就是一个目录加一个 `main.py`。

## 最小的插件

```
plugins/
  weather/
    main.py
```

```python
from iag.plugin import Plugin, ogas

@ogas.register
class Weather(Plugin):
    @ogas.tool("forecast", "明天的天气。")
    def forecast(self, arguments, caller):
        return {"sky": "clear"}
```

放进去，重启 OGAS，四位部长就都多了一个 `forecast` 工具。

插件目录有两处，都会被扫描：

| 位置 | 用途 |
|---|---|
| 安装目录下的 `plugins/` | 随 OGAS 一起分发的插件 |
| 数据目录下的 `plugins/` | 你自己装的插件 |

## 四个扩展点

都是 `Plugin` 子类上的方法，用 `ogas` 的装饰器标出来。

| 装饰器 | 方法签名 | 作用 |
|---|---|---|
| `@ogas.tool(name, description, parameters)` | `(self, arguments, caller) -> 结果` | 部长能调用的工具。返回值就是部长读到的结果；抛出的异常，部长读到的是异常的文字 |
| `@ogas.prompt` | `(self, caller) -> str` | 追加到这位部长系统提示里的一段话 |
| `@ogas.state` | `(self, caller) -> str` | 追加到部长每一轮开头看到的「现在」里的一句话 |
| `self.emit(...)` | 见下 | 告诉某位部长「出了一件事」 |

`parameters` 是 JSON Schema；不写就是不带参数。`prompt` 和 `state` 返回空字符串表示这一次不加。

### caller：是谁在用

三个方法都会收到 `caller`：

```python
caller.country_id   # 帝国
caller.role         # supreme_leader | economy | diplomacy | military
caller.empire       # 帝国名
caller.game_date    # 游戏当前日期；没连游戏时是存档日期
caller.campaign     # 这一局游戏的标识；自己存的数据按它分开，新开一局就是空的
```

想只给某个部门加东西，按 `caller.role` 判断就行：

```python
@ogas.prompt
def prompt(self, caller):
    return "……" if caller.role == "military" else ""
```

### emit：叫醒部长

```python
self.emit(country_id, role, "colony_ship_idle", "三艘殖民船闲置在太阳系",
          urgency=0.5, emergency=False)
```

每位部长有一个事件桶和一个唤醒分数：

- 事件进桶时，分数加上它的 `urgency`。
- 桶里有事件时分数随时间上涨，同时按比例衰减。
- 分数到达阈值（默认 1.0），部长被叫醒，桶里的事件作为一条唤醒输入一起交给它。
- `emergency=True` 的事件不看分数，立刻叫醒。
- 部长正忙时事件留在桶里，等它空下来。

所以一件小事不会打扰部长，几件小事攒在一起会，急事马上会。定期审阅也是这套机制里的一个事件。

## 给别人用的插件

插件是给社区写、给玩家装的。发布时在类上写明自己是谁：

```python
@ogas.register
class Weather(Plugin):
    version = "1.2.0"
    author = "你的名字"
    description = "一句话说明它给部长加了什么。"
```

玩家安装：把插件目录放进数据目录下的 `plugins/`，重启 OGAS。这四项会显示在插件列表里。

`api` 是插件接口的版本号，现在是 1，不用自己写。以后接口有不兼容的改动时这个数会加一，为旧接口写的插件会被拒绝加载并说明原因，而不是带着错误运行。

## 插件自己的东西

```python
self.name       # 默认是目录名
self.enabled    # 默认是否启用；玩家的设置优先
self.data_dir   # 属于这个插件的目录，存自己的文件
def on_load(self): ...   # 上面三项就绪后调用一次
```

一个 `main.py` 里可以注册多个插件类。

## 启用与停用

`GET /api/platform/plugins` 列出已加载的插件、各自的工具和加载失败的原因。

设置项 `plugins` 按名字开关：

```json
{"plugins": {"llm_bulletin_board": false}}
```

停用后它的工具、说明和状态立刻从部长那里消失。一个插件加载失败不影响其它插件，原因写在上面那个接口的 `errors` 里。

## 插件能做什么、不能做什么

- 插件和 OGAS 后端在同一个进程里运行，用的是你自己的权限。只装你信得过的插件。
- 插件不直接碰游戏。要改变游戏里的东西，让部长去做：给它一个工具读你的数据，或者 `emit` 一个事件告诉它该做什么，由它调用自己的动作。授权、多人保护因此对插件照常生效。
- 工具的返回值会进入部长的对话历史。返回它用得上的内容，别返回几万字。

## 完整的例子：公告板

`plugins/llm_bulletin_board/main.py` 随 OGAS 分发，不到 70 行，四个扩展点都用到了：

- **两个工具**：`post_notice`（给某个部门或所有人留言）和 `read_board`（读留给自己的）。
- **一段说明**：告诉部长有这块公告板、什么时候用。
- **一句状态**：「公告板：有 N 条未读」，没有未读时不出现。
- **事件**：留言会叫醒收件的部门；标了紧急的立刻叫醒。

实际效果（真实模型，2266 年的存档）：玩家对经济部说「给军事部留个紧急通知，让他们核实虚空虫在哪」。经济部调用 `post_notice`；军事部随即被这条事件叫醒，自己查了舰队状态和舰队命令，把评估用 `post_notice` 回给经济部，并写了一份报告。玩家没有在两个部门之间传话。

## 代码在哪

| 文件 | 内容 |
|---|---|
| `src/iag/plugin/contract.py` | `ogas`：`register`、`tool`、`prompt`、`state` |
| `src/iag/plugin/plugin.py` | `Plugin` 基类与 `Caller` |
| `src/iag/plugin/event.py` | 事件桶、唤醒分数、`EventRouter` |
| `src/iag/plugin/host.py` | 发现、加载、把插件提供的东西交给部长 |
| `src/iag/platform/agents.py` | 平台这一侧：每个帝国一个 `EventRouter`，唤醒就是往部长的会话里追加一条输入 |
