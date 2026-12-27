# AWBotHub 插件开发规范

AWBotHub 插件是可以独立安装、启用、停用和重载的功能单元。系统提供 Telegram、HTTP、Cookie、浏览器、AI、异步存储、Session、Telegram Delivery、通知、Webhook 和调度能力。

AWBotHub 使用 Telethon，仅支持按 V2 规范开发的插件。

本文是插件作者的统一完整入口：开发流程、Python SDK、Vue 界面工具箱、命令响应规范、独立页面、仪表盘和发布检查均在这里维护。原界面工具箱与命令优化专题只保留章节导航；Wiki 提供入门示例，不再另立一套规范。外部调用系统的 REST 接口见 [开放 API](API.md)，它与插件内的 `ctx` / `host` SDK 不同。

示例按当前稳定版 v2.0.5.3 核对，插件 API 版本为 `2`；不要把插件 API 版本、插件自身版本和最低平台版本混为一谈。使用 Vue 工具箱至少需要 v2.0.4.2，使用 Telegram `priority` 参数至少需要 v2.0.4.4。用到新增能力时，在元数据中声明相应的 `min_platform_version`，不要通过导入系统内部文件兼容旧版本。

## 目录

- [快速开始](#快速开始) · [插件形态](#插件形态) · [元数据](#元数据)
- [命名分身](#命名分身多实例) · [独立功能页](#独立功能页) · [依赖声明与安装](#python-依赖声明与安装)
- [Telethon 事件](#telethon-事件) · [人形命令响应优化](#人形命令响应优化)
- [配置表单](#配置表单) · [界面工具箱](#界面工具箱) · [系统助手](#系统助手调用动作与配置)
- [企业微信](#企业微信统一消息回调) · [调度与后台任务](#调度与后台任务) · [受控执行](#受控执行)
- [调度频率与空轮询](#调度频率与空轮询) · [定时任务命名](#定时任务命名) · [业务操作统计](#业务操作统计)
- [系统服务](#系统服务) · [仪表盘卡片](#仪表盘卡片) · [内部 API](#配置页内部-api) · [Webhook](#webhook)
- [资源保护](#资源保护) · [插件市场发布](#发布到插件市场) · [发布前检查](#发布前检查)

## 快速开始

1. 新建 UTF-8 文本文件 `hello_world.py`，复制下方完整示例。文件名必须与 `__plugin__["id"]` 一致。
2. 在系统配置一个可用的 Telegram Bot；本例的 `scope` 为 `bot`。
3. 在「插件管理 → 上传插件」选择这个文件，或放入安装目录挂载的 `plugins/`。
4. 启用插件，向对应 Bot 发送 `/hello`，应收到回复。
5. 开发自己的功能时，修改名称、ID 和 `setup(ctx)` 中的事件或任务；保存文件后点击“重载”生效。

这是可直接上传的单文件示例。企业微信、独立运行或用户账号插件应选择相应的作用域，后文分别说明。

```python
__plugin__ = {
    "id": "hello_world",
    "name": "Hello World",
    "version": "1.0.0",
    "scope": "bot",
    "description": "回复 /hello",
}

async def setup(ctx):
    @ctx.on_message(pattern=r"^/hello$")
    async def hello(event):
        await event.reply("Hello World")

async def teardown(ctx):
    ctx.log.info("插件已停止")
```

## 插件形态

- 单文件：`plugins/<id>.py`
- 目录包：`plugins/<id>/__init__.py`

目录包适合拆分模块和携带资源。`id` 必须与文件名或目录名一致；以下划线开头的文件和目录不会被识别为插件。

## 元数据

`__plugin__` 必须是入口文件顶层的字面量字典，系统通过 AST 静态读取。

```python
__plugin__ = {
    "id": "my_feature",
    "name": "我的功能",
    "version": "1.0.0",
    "author": "作者",
    "description": "一句话说明功能",
    "tags": ["自动化", "消息处理", "数据统计"],
    "render_mode": "schema",
    "scope": "standalone",
    "bot": "",
    "instance_mode": "shared",
    "plugin_api_version": 2,
    "cookie_domains": ["example.org", "*.example.org"],
    "requires_plugins": [],
    "requires_capabilities": [],
    "provides_capabilities": [],
    "requirements": ["httpx>=0.28,<1"],
    "config_schema": {},
    "resources": {
        "timeout_seconds": 120,
        "max_concurrency": 8,
        "max_background_tasks": 32,
        "max_pending_tasks": 64,
        "failure_threshold": 5,
        "recovery_seconds": 60,
    },
}
```

| 字段 | 必需 | 说明 |
| --- | --- | --- |
| `id` | 是 | 唯一 ID，与入口名称一致 |
| `name` | 是 | 用户看到的名称 |
| `version` | 是 | 推荐语义化版本 |
| `scope` | 是 | `standalone`、`bot`、`user`、`both`、`wecom` |
| `description` | 否 | 面向用户的功能说明 |
| `author` | 否 | 插件卡片中 GitHub 图标旁显示的作者名 |
| `repository` | 否 | 源码所在的 GitHub 仓库，填写 `owner/repo` 或仓库根地址，用于核对更新来源。从商店安装或更新的插件会自动记录来源。 |
| `tags` | 否 | 功能标签字符串列表；建议 1–4 个，每项不超过 24 个字符 |
| `bot` | 否 | 指定 Bot ID；留空使用默认 Bot |
| `requirements` | 否 | 启用前安装的 Python 依赖 |
| `config_schema` | 否 | 自动配置表单 |
| `render_mode` | 否 | `schema`（默认）或 `vue`；Vue 模式通过模块联邦加载插件配置组件 |
| `resources` | 否 | 超时、并发、任务数和熔断限制 |
| `instance_mode` | 否 | `shared`（默认）或 `account`；账号模式为每个所选在线用户创建独立实例 |
| `cookie_domains` | 否 | Cookie 只读权限范围，支持精确域名及 `*.example.org` |
| `requires_plugins` | 否 | 必需的前置插件 ID；系统不会自动下载或启用 |
| `requires_capabilities` | 否 | 必需的系统扩展能力名称 |
| `provides_capabilities` | 否 | 本插件声明提供的系统扩展能力名称 |
| `plugin_api_version` | 否 | 插件 API 版本，当前正式版本为 `2` |
| `min_platform_version` | 否 | 支持的最低系统版本 |
| `max_platform_version` | 否 | 支持的最高系统版本 |

作用域：`standalone` 不监听 Telegram；`bot` 监听 Bot；`user` 监听用户账号；`both` 同时挂载两者。
`wecom` 是企业微信专用插件，不需要 Telegram API_ID/API_HASH、Bot 或用户账号，
使用共享实例，通过 `ctx.on_wecom_message()` 接收系统统一回调。成员任务按 UserID 在插件内隔离。
专用插件不要填写 Telegram `bot` 字段，也不要使用 `instance_mode="account"`。
现有其他作用域的插件仍可订阅企业微信消息，不必更改作用域。

### Vue / 模块联邦配置界面（可选）

V2 默认使用 `config_schema` 自动生成配置界面。需要自定义 Vue 配置界面的目录插件可将 `render_mode` 设为 `vue`，并在 `frontend/dist` 发布模块联邦产物：

- 入口文件：`remoteEntry.js`（可位于 `dist/` 或 `dist/assets/`）
- 必须暴露：`./Config`
- `Config` 接收 `pluginId` 与 `host` props；通过 `host.getConfig`、`host.saveConfig` 读写配置，通过 `host.callApi` 调用插件 API
- `host.getConfig()` 对敏感字段只返回 `********`；需要在管理员配置页显示某个已声明的敏感字段时，使用 `await host.revealSecret(field)` 按字段读取真实值
- `host.ui.CronInput` 是系统统一 Cron 编辑器；`host.ui.cron.isValid(value)` 与 `host.ui.cron.describe(value)` 可用于自定义校验和说明
- `host.ui` 还提供表单、分页表格、状态提示与弹窗；`host.confirm()` 和 `host.dialog` 提供当前插件界面所属的确认及对话框服务。用法见本文[界面工具箱](#界面工具箱)
- 宿主会按插件 ID 动态注册远程模块，并在每次打开配置时刷新入口缓存

自定义界面是正式插件扩展点；不需要自定义界面时继续使用 `config_schema`。

敏感字段支持递归声明：`list.fields`、`object.properties` 和 `array.items` 内的 `password`
或 `secret: True` 字段也会脱敏。顶层 `secret: True` 列表整体返回 `********`，读取后保留数组类型。
顶层字段仍可用 `host.revealSecret('token')`；嵌套字段使用 JSON Pointer，
例如 `host.revealSecret('/accounts/0/password')`。字段名中的 `~`、`/` 分别写为 `~0`、`~1`。
保存时同一路径的 `********` 会保留已保存值。列表删除或重排会改变下标，须先按原路径读取
待保留行的敏感值，再提交调整后的数组；原生配置表单会自动完成这一步。

### 命名分身（多实例）

在「我的插件」的操作菜单选择「创建分身」，填写名称即可创建。默认不复制配置、
不启用；勾选「复制当前配置」时，会复制该实例的配置、账号范围和通知渠道设置，
不复制运行数据。分身可以独立配置、启停、重命名和删除。

主插件与分身共用一套插件代码和版本更新。各分身的配置、数据目录、KV、定时任务、
API、功能页和仪表盘卡片使用独立命名空间。更新原插件时，系统重启原本运行中的
实例，不会顺便启用已停用的主插件或分身。卸载原插件前需先删除分身；删除分身保留
它的运行数据，不删除插件代码或其他实例。

插件开发时遵守以下约定：

- `ctx.plugin_id` 是当前运行实例的 ID，分身有自己的 ID；`ctx.source_plugin_id`
  是原插件 ID。静态 `__plugin__["id"]` 仍填写原插件 ID。
- 使用 `ctx.config`、`ctx.data_dir`、`ctx.storage` 及 `ctx` 提供的路由、调度、
  卡片和页面接口，不要写死原插件的数据路径或 API 地址。
- Vue 页面通过 `host.pluginId` 和 `host.callApi(...)` 访问当前实例。
- 分身也支持 `instance_mode: "account"`，每个分身下的账号上下文继续独立。
- 分身不是进程沙箱。硬编码的外部文件路径、第三方库全局状态及外部账号行为，
  仍需插件作者自行避免冲突。

### 独立功能页

插件可以在导航中提供独立功能页，不必将全部功能放在配置弹窗里。页面仍然使用插件
随包发布的 `frontend/dist` 模块联邦组件，不接受外部网址、服务器文件路径或任意 HTML。
独立功能页不要求 `render_mode="vue"`；配置界面可以继续使用 `config_schema`。

每个插件实例只注册一个独立入口。侧栏和「插件功能」目录显示插件或分身名称，
点击后整个内容区域由插件作者的组件绘制。平台不额外添加标题、功能标签、配置
按钮或说明；插件自行安排页面布局、导航、列表和操作。命名分身拥有自己的入口。
侧栏的「插件功能」分组位于「运行概览」和「插件管理」之间，插件入口作为二级菜单；
可收起或展开分组，收起不会停止插件或关闭已经打开的页面。

独立页的侧栏快捷入口默认隐藏，注册页面不会替用户开启。用户可在「插件功能」目录
为每个插件或分身手动开启或关闭「侧栏显示」。隐藏只移除侧栏快捷
入口，不停用插件，不影响任务运行，也不限制从目录或原链接打开独立页面；主插件
和分身分别设置。显示偏好随当前管理员的界面设置保存，换浏览器或手机访问也会
保留。「插件功能」目录入口始终可用，可随时恢复侧栏显示。

```python
async def setup(ctx):
    ctx.pages.register(
        "overview",
        title="任务总览",
        component="./Overview",
        icon="layout-dashboard",
        description="查看任务记录和处理结果",
        order=0,
    )

    @ctx.on_api("status")
    async def status(request):
        return {"recent": await ctx.storage.get("recent", [])}
```

前端构建时将对应组件作为模块暴露，例如：

```javascript
federation({
  name: 'my_plugin',
  filename: 'remoteEntry.js',
  exposes: { './Overview': './src/Overview.vue' },
  shared: ['vue'],
})
```

组件接收 `pluginId` 与 `host` props，沿用配置组件的 `host.getConfig()`、
`host.saveConfig(values)`、`host.callApi(path, options)`、`host.revealSecret(field)`、
`host.toast`、`host.ui`、`host.confirm()` 和 `host.dialog` 能力。配置页与独立页共用本文[界面工具箱](#界面工具箱)，敏感字段的掩码与按字段读取规则不变。
插件 API 使用当前页面所属实例的命名空间，不要自行拼接原始插件 ID 请求其他实例。

插件可通过 `host.route.path` 和 `host.route.query` 读取当前入口内的路由，它们是只读
响应式数据。入口根路径为 `/`；例如打开历史记录可调用：

```javascript
await host.navigate('/records?view=recent')
// 替换当前历史项；省略选项时新增历史项。
await host.navigate('/records?view=all', { replace: true })
await host.navigate('/')
```

平台将这些本地路径限制在当前插件实例的入口下，不接受外部网址、`..` 越界路径
或 hash。浏览器前进和后退会更新 `host.route`；入口内导航不重新挂载插件组件。
业务子页的界面和切换方式由插件决定，无需为每个子页重复注册入口。

`ctx.pages.register(page_id, *, title, component, icon="layout-dashboard",`
`description="", order=0)`：

- `page_id`：字母开头，后续只允许字母、数字、下划线或连字符，最多 64 字符。
- `component`：模块联邦暴露名称，例如 `./Overview` 或 `./pages/Records`；不是网页地址。
- `icon`：平台小图标名称；不接受 emoji、SVG 代码或图片网址。
- `order`：`-1000..1000` 的整数，越小越靠前；同序页面按插件名称和页面 ID 排序。
- 每个插件实例只允许一个独立入口，系统最多 512 个；重复注册同一 ID 会更新声明。
  更换入口 ID 时更新插件后重载，不在同次初始化中注册第二个入口；业务子页通过组件
  内部路由组织。
- 只有启用成功、授权允许且上下文仍有效的插件页面才会展示；停用、重载、卸载会清理页面。
- 账号模式只由主上下文声明页面，避免重复；命名分身拥有独立命名空间，可以分别展示页面。
- 注册页面不会自动启动插件、安装依赖或运行前端构建；需随插件发布完整产物。

管理员可使用 `GET /api/plugin-pages` 取得 `{pages: [...]}`，或使用
`GET /api/plugin-pages/{plugin_id}/{page_id}` 取得 `{page: {...}}`。元数据包括
`plugin_id`（运行实例 ID）、`source_plugin_id`、`page_id`、`title`、`component`、
`description`、`icon`、`order` 与 `frontend_revision`。所有接口均需管理员登录。

独立页和仪表盘卡片是两个独立能力，可以同时使用。`ctx.dashboard.register(...)`
继续用于仪表盘的只读数据卡片。插件卡片默认不显示，用户需在「设置仪表板」勾选保存；
注册卡片、创建分身或新增卡片都不会自动加入用户首页。接口、数据格式和用户拖拽布局不变；不要为了添加功能页
而移除已有卡片。仪表盘完整示例见下文“仪表盘卡片”。

## Python 依赖声明与安装

第三方 Python 包统一写在入口文件的 `__plugin__["requirements"]` 字符串列表中；无依赖时省略或填写 `[]`。仅放置 `requirements.txt`、`pyproject.toml` 或在市场清单中填写依赖，不会让系统自动安装。

```python
__plugin__ = {
    "id": "dependency_demo",
    "name": "依赖示例",
    "version": "1.0.0",
    "scope": "standalone",
    "requirements": ["httpx>=0.28,<1"],
}

import httpx  # 启用流程先处理依赖，再导入入口模块

async def setup(ctx):
    ctx.log.info("依赖示例已就绪")
```

### 声明规则

- 最多声明 50 项，使用发行包名称及版本约束，例如 `httpx>=0.28,<1`；不是任意 shell 命令。
- 不接受 URL/Git/本地路径依赖、pip 参数或带环境条件的声明，例如 `some-package; python_version < '3.13'`。
- 标准库（如 `json`、`asyncio`、`pathlib`）不用声明；发行包名和导入名不一定相同，例如 `beautifulsoup4` 对应 `bs4`。
- 当前检查器只检查发行包版本，不完整检查 extras 的附加依赖；不要仅靠 `package[extra]` 保证附加能力可用，应显式声明所需发行包并验证导入。
- 声明插件实际直接使用的第三方包，不要依赖开发机偶然已安装的包。不要把 V1 的 `schedulers` 等内部模块当作可安装依赖；调度使用 `ctx.schedule_interval` / `ctx.schedule_cron`。

### 安装时机与日志

1. 上传或市场安装先保存并校验插件；安装成功不代表已经启用或依赖已经安装。
2. 启用时检查当前 Python 环境能找到的发行包版本；缺包或不满足约束时，通过当前解释器的 `python -m pip install --target` 安装到 `data/plugin_deps`。
3. 已满足约束时跳过安装；多个插件需要安装时串行处理，并在获得安装锁后重新检查。因此首次启用可能等待其他插件安装。
4. 安装使用系统的代理和系统设置中的 pip 镜像源。单次 pip 执行最长 300 秒（不含等待安装锁的时间）。
5. 运行日志记录插件标题、所需依赖、开始安装、安装成功或失败原因。pip 失败显示末尾最多 2000 字符的输出；不是逐行实时输出。依赖失败时不会继续导入插件或执行 `setup`。

开关即时响应不代表后台初始化已完成；应以启用结果为准。插件不要在 `setup` 中自行运行 pip、修改系统环境或反复安装依赖。

### 共享环境与兼容性限制

`data/plugin_deps` 是持久化的共享目录，并加入系统进程的 Python 搜索路径；不是每个插件独立的虚拟环境，也不是安全沙箱。系统目前没有跨插件版本冲突求解、依赖升级事务或自动回滚保障。

开发者应选择与系统及其他插件兼容的版本范围。不要通过强制降级系统核心库解决单个插件的问题。当前安装命令不带 `--upgrade`，已有目标目录遇到版本变更时不能假定文件会正确替换；已导入模块也不会因为磁盘上的包变化而自动重新加载。遇到冲突应由管理员在备份和维护窗口内处理共享环境，必要时重启系统，不要让插件删除共享依赖目录。

`requirements` 只处理 Python 包，不安装操作系统库、编译器、浏览器可执行文件或 Node/npm 依赖。需要这些资源时，应在插件说明中列明 Windows/Linux、Python 版本及部署要求，并在缺失时给出清晰错误；优先使用系统提供的浏览器、HTTP、AI 等服务。自定义 Vue 界面由开发者构建后发布 `frontend/dist`，系统启用时不运行 npm 构建。

### 失败排查与发布检查

- “依赖声明不合法”：检查是否混入 URL、环境条件、文件路径或 pip 参数。
- “No matching distribution”或构建失败：检查包版本、当前 Python 版本、系统架构以及是否需要系统库/编译工具。
- 下载失败或超时：检查系统设置的 pip 镜像源、代理及对应服务可达性；GitHub Token 不用于 pip 包下载。
- 安装后仍提示缺模块：核对发行包名与导入名、extras、共享目录冲突，以及是否必须由管理员重启以加载变更。
- 发布前在干净环境验证首次启用、再次启用跳过安装、安装失败提示，以及多个插件共享依赖时的兼容性；日志和错误文本不得包含账号密码、Token 或私有源凭据。

`requirements` 是 Python 依赖，不是前置插件 ID 列表。前置插件使用 `requires_plugins: ["插件ID"]`；能力依赖使用 `requires_capabilities`，提供能力使用 `provides_capabilities` 并在 setup 中调用 `ctx.provide_capability(name, provider, priority=100)`。通过 `await ctx.call_capability(name, ...)` 调用，优先级高的提供者失败后尝试备用提供者。系统不自动启用缺失的前置插件，`dependencies` 不是受支持的别名。

插件默认应彼此独立；`requires_plugins` 仅用于少数边界清晰、确有必要的扩展场景。Capabilities 是系统扩展点，不是通用的 plugin-to-plugin RPC；普通插件不得借此取得其他插件实例、共享内部状态或形成链式依赖网络。

`instance_mode: "account"` 为每个所选在线用户账号创建独立上下文；默认 `"shared"` 保持全局实例。账号模式使用 `ctx.account_name`、`ctx.instance_id` 和 `ctx.user`。每个账号实例拥有独立的 storage、Session namespace、scheduler jobs、Delivery lifecycle 和 `data_dir`。不要把账号实例的 SQLite 隐式改成共享存储；确实需要共享数据时，应等待系统提供明确的 shared storage 能力。所有后台任务应通过 `ctx.create_task` 创建，额外资源通过 `ctx.add_cleanup(callback)` 登记清理。

读取系统 Cookie 必须声明 `cookie_domains`，如 `["example.org", "*.example.org"]`。`ctx.cookies.get/header/playwright` 支持 `path`；`get/header` 还支持 `names`。`ctx.cookies.available` 表示服务与快照可用，`await ctx.cookies.request_sync(domain)` 在已有有效 Cookie 时返回 True，否则提醒同步并返回 False。不得直接修改系统 Cookie 存储。

## Telethon 事件

回调只接收一个 Telethon Event：

```python
async def setup(ctx):
    @ctx.on_message(pattern=r"^/echo(?:\s+(.+))?$")
    async def echo(event):
        text = event.pattern_match.group(1) or "echo"
        await event.reply(text)

    @ctx.on_edited_message(pattern=r"^/status$")
    async def edited(event):
        await event.reply("消息已编辑")

    @ctx.on_callback(pattern=b"confirm")
    async def callback(event):
        await event.answer("已确认")
```

注册器：

- `ctx.on_message(pattern=None, chats=None, incoming=True, outgoing=False, interactive=False, priority=0)`
- `ctx.on_edited_message(pattern=None, chats=None, interactive=False, priority=0)`
- `ctx.on_callback(pattern=None, interactive=False, priority=0)`

对按钮、小游戏和其他延迟敏感的短回调，可以显式传入 `interactive=True`：

```python
@ctx.on_callback(pattern=b"play", interactive=True)
async def play(event):
    await event.answer()
```

Interactive Fast Path 保留关闭检查、运行任务追踪、插件归属、异常隔离、取消传播和停用清理；
它不进入普通 Governor，因此不占用插件级并发信号量，也不执行通用超时、执行日志和熔断。
长任务、需要资源治理或完整执行事件记录的处理器继续使用默认路径。交互状态应放在
`ctx.sessions` 中并由插件按真实 session key 加锁，不要在每次交互中读写 SQLite Storage。

对于 `.ai` 等需要先反馈再执行长任务的命令，可为精确匹配的短入口同时指定
`interactive=True, priority=100`。`priority` 必须是整数，数值越大越先执行；默认 `0`
保持原注册顺序，同优先级仍按注册顺序执行。它只调整当前账号客户端的 handler 顺序，
不把同一条 update 的处理器并行化，`StopPropagation` 仍会阻止后续 handler。
注册及移除使用快照：已开始的分发继续使用原列表，新顺序从下一次分发生效；
停用上下文仍由关闭检查阻止插件业务继续进入。
优先级不会绕过 Telethon conversation、事件解析、筛选或授权检查；不要给全消息监听器
统一提级，也不要为了响应速度直接删除授权、限流和业务权限判断。

长任务应在首个状态编辑成功后，通过 `ctx.create_task(ctx.execute(...))` 进入受控后台执行，
让短入口及时返回；后台模型、下载和浏览器工作继续保留并发、超时、取消与停用清理。
具体改法和可交给 AI 的修改要求见下文[人形命令响应优化](#人形命令响应优化)。
非系统管理的自定义 Telegram 客户端不保证支持非零 `priority`，不支持时明确拒绝注册，
不会悄悄降级成无优先级。

系统交互性能分析默认关闭。排查真实延迟时可在启动系统前设置：

```text
AWBOTHUB_INTERACTIVE_PROFILE=1
AWBOTHUB_INTERACTIVE_PROFILE_SLOW_MS=100
```

启用后，普通及 interactive wrapper 都会测量本地授权检查、准入等待和 callback 总时长；
系统管理客户端还会测量开始分发至 wrapper 的耗时。通过 `ctx.sessions` 获取的 Session
lock 会记录等待及持锁时间，`ctx.delivery.send/edit` 会记录 Delivery await，系统管理客户端的
原生 `_call` 计时则覆盖直接 `event.answer/reply/edit` 及 client 方法的实际请求等待。
原生请求等待包括实体解析、Telegram 重试及 FloodWait，并非纯网络往返时间。
两层计时分别保留，汇总优先使用原生层，不把同一次请求的内外层时间重复相加。

`first_rpc_*` 指首次任意请求（可能只是读取原消息）；`first_feedback_*` 只识别受控列表中的
发送、编辑及按钮应答 API 尝试，不把读取和下载误当成已经给用户反馈；失败与取消会
标记 `first_feedback_failed`。即使请求成功返回，也不能证明用户客户端已经渲染。缺测
字段保留 `None`。
旧 `dispatch_ms` 字段继续表示 wrapper 至 callback（包含准入）的时间，不是网络延迟。
超过阈值时系统只输出脱敏摘要，不记录消息内容、账号名、凭证或原始 session key。
最近 200 条内存记录可由 `ctx.interactive_profile.recent()` 在本地诊断中读取，单条 span 数量
也有上限；不额外生成诊断文件，慢事件摘要仍由系统日志按原有设置处理。
默认关闭时不读取请求内容、不做请求计时或慢事件日志，也不改动全局 Telethon 类。

真实网络调用应在本地单独测量，记录耗时分布和 FloodWait 次数；测试脚本、账号数据和
结果不提交。可比较当前代理、直连和其他节点，测试时不要更改已保存的系统设置，输出
中的代理凭据和账号标识必须脱敏。

### 人形命令响应优化

适用于 `.ai`、`.生图`、`.zf` 等人形命令；使用 `priority` 的插件最低平台版本为 v2.0.4.4。普通插件不修改时继续使用默认顺序，不会自动提级。

#### 修改原则

1. 在 `ctx.on_message` 的 `pattern` 中精确匹配命令，明确 `outgoing=True, incoming=False`。
   同时保留插件原有开关、命令前缀、账号和会话限制，避免匹配普通聊天。
2. 命令短入口使用 `interactive=True, priority=100`，保留必要的本地权限及参数检查。
3. 长命令编辑状态前保存原始命令文字及所需引用标识。先编辑“处理中…”；不要先请求模型、
   读取 SQLite、获取回复或下载图片。带附件命令可另发状态消息，不删除或破坏原图。
   `.zf` 等短操作优先直接发出第一条结果，不为统一样式额外增加一次状态 RPC。
   状态可按阶段更新，但不要为了动画频繁编辑导致限流。
4. 首次编辑后，将原有长业务放到 `ctx.execute("command:ai", callback)`；用
   `ctx.create_task(..., name="ai-command")` 管理该 coroutine，然后让事件入口返回。
   `command:ai` 是示例操作名，按实际插件使用固定名称，不放聊天内容或账号标识。
5. 不要直接使用裸 `asyncio.create_task`，不要只给整个耗时 handler 加上 `interactive=True`
   就结束改造。后台任务仍须保留并发限制、超时、授权重检、取消传播和插件停用清理。
6. 处理后台任务名额不足、授权失效、下载或模型失败等情况，更新当前消息为简短失败状态；
   `asyncio.CancelledError` 必须重新抛出，不得当作普通错误吞掉。失败提示不泄露 Token。
7. Session 锁只保护短内存读写，不能在锁内请求 Telegram、AI、HTTP、Browser 或 SQLite。
8. 不随意增加 `StopPropagation`。只有该命令本来就要求独占处理时才阻止后续处理器，
   不得截断普通消息及其他插件的命令。

注册示例（命令表达式需按插件现有语法调整）：

```python
@ctx.on_message(
    pattern=r"(?i)^\.(?:ai|生图)(?=\s|$)",
    outgoing=True,
    incoming=False,
    interactive=True,
    priority=100,
)
async def command_entry(event):
    ...  # 短入口：本地检查 → 保存输入 → 首次反馈 → 提交受控长任务
```

平台授权检查仍在插件回调之前执行，后台执行也会再次检查；不要删除或绕过这些检查。

#### 命令响应验收

- 普通文字命令、回复文字、回复图片、空参数和禁用命令分别测试。
- 用假的慢下载和慢模型验证：第一次状态编辑先完成，随后才进入长任务。
- 同一账号不同聊天的命令互不占用会话锁；同一消息不会因监听器重复注册而执行两次。
- 模型任务达到并发上限时，短入口仍能及时反馈，长任务按资源策略排队或友好拒绝。
- 停用、重载插件会清理 handler 并取消后台任务，不产生卸载后继续编辑消息的孤儿任务。
- 没有授权时不能启动业务。不要用改返回值、跳过 gate 或移除原生检查换响应速度。
- 先使用离线 mock 测试，不要用真实账号批量发命令测试，以免触发 Telegram 限流。

要定位真实部署的剩余延迟，可以临时启用平台的 `AWBOTHUB_INTERACTIVE_PROFILE=1`。
区分分发、授权/准入、回调前置工作、首次反馈 RPC 和模型耗时；不要把测试结果误说成
真实网络必然秒回。性能分析默认关闭，完成诊断后关闭即可。

#### 可直接交给插件修改 AI 的要求

```text
请优化当前 AWBotHub 插件的人形命令首次响应，不改业务行为、不删除授权和资源限制。
新版平台支持 ctx.on_message/on_edited_message/on_callback 的 priority 整数参数：
越大越先，同级保留顺序，默认0；interactive=True 是短交互入口，不适合承载整个长任务。

请检查本插件所有 .ai/.生图/.zf 等实际存在的命令：
1. 在注册处用精确pattern筛选，并保留现有前缀、大小写规则、开关、账号和会话权限。
2. 短入口使用interactive=True、priority=100；先保存原始输入并完成必要的本地检查。
   AI等长命令尽快编辑“处理中…”或另发状态，随后再取回复、下载图片、读SQLite或请求模型；
   不删除或破坏带图命令的原图。.zf等短操作直接发出第一条结果，不加多余状态RPC。
3. 首次反馈后，将原有耗时业务提交给ctx.create_task(ctx.execute(固定操作名, async回调))，
   入口及时返回。不要使用裸asyncio.create_task，不把用户内容写进任务名或日志。
4. 保留长任务的并发、超时、限流、授权检查和停用取消；补上任务名额满、授权拒绝、
   模型/网络失败的简短状态反馈，CancelledError继续传播。锁内不做网络或数据库操作。
5. 不随意加StopPropagation，不影响其他命令和普通消息。避免重复注册和重复执行。
   .zf优先用已有本地引用，保留复读间隔、话题和顺序；发送回执不明确时不自动补发。
6. 加离线测试：慢下载/慢模型时状态先编辑、饱和时正确排队或拒绝、无授权拒绝、
   停用重载无孤儿任务、回复图片和普通文本结果保持一致。不要发送真实Telegram命令。

输出实际改动与测试结果，不要只给建议；不支持priority的旧平台需先升级，不能静默吞错。
```

### Interactive / 实时插件性能规范

普通 handler 适合低频命令、后台业务和需要完整 Governance 的自动化；文字游戏、抢答、
按钮互动和高频多人输入才应显式使用 `interactive=True`。Fast Path 只降低 AWBotHub 收到
update 后的本地 dispatch 开销，不能消除 Telegram RPC、FloodWait 或插件自身慢操作。

Session lock 只保护短小的内存状态变化：

```python
session = await ctx.sessions.get(str(event.chat_id))

async with session.lock:
    apply_action(session.data)
    text = render(session.data)

await event.edit(text)
```

不要在锁内执行 `event.edit()`、`ctx.storage.get/set()`、`ctx.http.get()`、`ctx.ai.chat()`
或其他网络、SQLite、AI、Browser await。实测纯内存临界区为微秒级；模拟持锁约 20ms 的
慢 await 时，50 个并发任务的 lock wait median 可达到约 500ms。具体数值随机器和负载
变化，但排队关系不变。

当前回合、HP、手牌、题目、抢答状态和本局选择放入 `ctx.sessions`；积分、排行榜、长期玩家
资料、配置、历史和最终结算写入 `ctx.storage`。不要让每条互动命令都往返 SQLite。

真实 Telegram RPC 通常远高于本地 dispatch。一个玩家动作应尽量在内存完成状态变化后只做
一次最终 Telegram 更新，避免无必要的 `send → edit → edit` 串行调用。按钮交互在完成必要的
短本地权限、时效和玩家身份验证后，应尽早 `await event.answer()`；不要在 answer 前执行
HTTP、SQLite、AI 或 Browser 操作。

`ctx.bot` 是可用 Bot 或 `None`，`ctx.users` 是在线用户客户端列表。不要跨越停用、重载或重连缓存客户端。

### 发送文件（Telegram）

Telegram 已支持 Telethon 原生文件发送，不需要另外配置 Bot Token 或调用系统内部接口。
在 `ctx.on_message()` 回调中，可将插件生成的文件作为回复发送：

```python
from io import BytesIO

async def reply_export(event, excel_bytes: bytes):
    with BytesIO(excel_bytes) as file:
        file.name = "账本.xlsx"
        await event.reply("导出完成", file=file, force_document=True)
```

`excel_bytes` 是插件已生成的 Excel 内容，不是文件路径。`file.name` 决定接收端显示的文件名；
`force_document=True` 按文件发送。发送完成前不要关闭文件对象。
需要指定会话时，使用当前可用客户端的 `await client.send_file(chat_id, file, force_document=True)`；
客户端可取自 `ctx.bot`、`ctx.user` 或当前 `event.client`，使用前检查是否可用。
`event.reply()` 回复原会话，群消息会发回群里；私人账单等内容应限制在已授权用户的私聊中处理。
文件大小、发送权限和限流遵循 Telegram 与 Telethon 的限制，不套用下面企微接口的 20 MiB 限制。

## 配置表单

原生 schema 表单拒绝未声明字段。自定义 Vue 配置页允许额外业务字段，系统会保留其值，并继续校验已声明字段；密码等敏感字段仍应在 schema 中声明 `secret: True`，以便读写时脱敏。

```python
"config_schema": {
    "enabled": {
        "type": "boolean", "default": True, "label": "启用功能",
        "section": "常规", "cols": 6, "order": 1,
    },
    "keyword": {
        "type": "string", "default": "hello", "label": "关键词",
        "help": "收到包含此词的消息时触发", "required": True,
        "section": "常规", "cols": 6, "order": 2,
    },
    "token": {"type": "password", "default": "", "label": "访问令牌"},
    "mode": {
        "type": "select", "default": "reply", "label": "处理方式",
        "options": [{"value": "reply", "label": "回复"}, {"value": "forward", "label": "转发"}],
    },
    "target": {
        "type": "chat", "default": 0, "label": "目标会话",
        "chat_types": ["group", "channel"], "multi": False,
    },
    "test": {"type": "action", "label": "测试连接", "action": "test"},
}
```

界面类型：`string`、`password`、`number`、`boolean`、`select`、`multiselect`、`slider`、`text`、`list`、`chat`、`info`、`action`。

Cron 字段沿用字符串类型，通过标准 `format` 显式声明。系统会显示统一的可视化编辑器，并在前端和服务端共同校验 5 位或 6 位表达式；不要再依赖字段名包含 `cron` 或 `schedule` 的自动猜测：

```python
"schedule": {
    "type": "string",
    "format": "cron",
    "default": "6 3 * * *",
    "label": "执行周期",
    "help": "按 Asia/Shanghai 时区执行",
}
```

推荐使用 `type: "string", format: "cron"`，让服务端同时校验字符串类型和 Cron 格式。系统也支持 `type: "cron"`。

自定义 Vue 配置页通过 `host` prop 使用系统组件，无需额外调用 HTTP 接口。组件支持 Vue `v-model` 和 `value` / `update`：

```vue
<script setup>
import { computed, reactive } from 'vue'

const props = defineProps({ host: { type: Object, required: true } })
const form = reactive({ schedule: '6 3 * * *' })
const CronInput = computed(() => props.host.ui.CronInput)

async function save() {
  if (!props.host.ui.cron.isValid(form.schedule)) {
    props.host.toast.error('执行周期格式不正确')
    return
  }
  await props.host.saveConfig(form)
}
</script>

<template>
  <label>执行周期</label>
  <component :is="CronInput" v-model="form.schedule" />
  <button type="button" @click="save">保存</button>
</template>
```

Vue 插件仍应在 `config_schema` 中为该字段声明 `type: "string", format: "cron"`。这样 `host.saveConfig()` 会经过系统服务端校验，不能仅依赖插件页面自己的前端判断。

常用属性包括 `default`、`label/title`、`help`、`required`、`options`、`min/max/step`、`section`、`order`、`cols`、`show_if`。`list` 使用 `fields`；`chat` 使用 `multi/chat_types/session`；`action` 使用 `action/danger`。

```python
keyword = ctx.config.get("keyword", "hello")
ctx.update_config({"last_run": "2026-08-31 12:00:00"})
```

动作按钮：

```python
async def setup(ctx):
    async def test(payload):
        return {"ok": True, "message": "连接正常"}
    ctx.action("test", test)
```

企业微信自建应用开启接收消息后，管理员可用 `/运行 插件ID 动作名` 调用同一动作，
无需再写企业微信回调。动作参数来自指令末尾的 JSON 对象，例如
`/运行 my_feature test {"account": "demo"}`，不带参数时为 `{}`。
只有已启用且关联到该通知渠道的插件可调用；仍经过系统的动作并发、超时和熔断控制。
执行结果私信发起成员；返回字符串或 `{"ok": true, "message": "连接正常"}` 可附带简短说明，
不要返回密码、Cookie 等敏感值。Telegram 消息处理函数不会通过此接口调用。
耗时动作应使用 `async def`，不要在动作中使用 `time.sleep()` 或同步网络请求阻塞事件循环。

### 系统助手调用动作与配置

通过 `ctx.action("test", callback)` 或装饰器注册的系统动作，可以由系统助手查询和调用，不要求声明 `agent_exposed=True`；写操作由管理员逐次确认。助手只调用已注册的系统动作，不会执行任意插件 API、Webhook、私有方法或所有 Vue 页面按钮。

建议为动作补充用途和参数规范，帮助助手准确理解参数；这些声明也用于校验原有按钮、管理接口和消息渠道的调用：

```python
@ctx.action(
    "check_status",
    description="查询指定站点的最近签到结果，不执行签到。",
    parameters={
        "type": "object",
        "properties": {"site": {"type": "string", "enum": ["site_a", "site_b"]}},
        "required": ["site"],
        "additionalProperties": False,
    },
    read_only=True,
    agent_exposed=True,
)
async def check_status(payload):
    return {"site": payload["site"], "status": "已签到"}
```

- `description`：600 字以内的动作用途；显式声明 `agent_exposed=True` 时必须填写，其他注册方式可选。用途不明时助手应询问，不能猜测业务含义。
- `parameters`：根节点必须是 `object`。支持 `properties`、`required`、`items`、`enum`、数字上下限和字符串/数组长度；不支持 `$ref`、正则、组合 schema 或未声明参数。定义深度、字段数、参数大小均有限制。不传参数规范时保留原网页按钮的传参兼容性；助手侧只允许空对象回退，不会猜测其他参数。
- `read_only`：仅查询、没有外部副作用才设为 `True`。默认 `False`；签到、发消息、打印、修改数据等都属于写入动作。不能为了省略确认把这些动作标为只读。
- `agent_exposed`：可选，默认 `False`；系统助手发现已注册动作不依赖此项。它不授予写权限，也不代替本次确认。这不是公开网络接口。

只向助手提供必要业务参数，不要求它传入密码、Cookie、Token、Session 或系统密钥，不在参数默认值、说明和返回值中放这些内容。含敏感参数的动作不会通过助手调用。
已声明参数的动作从按钮、管理接口、企业微信或助手调用时都会经过同一参数校验。动作仍由系统执行治理负责超时、排队和插件停用清理；助手排队时撤销授权或重载插件，旧调用会失效，不能借确认调用新注册的动作。
这不是任意方法调用接口，助手不能访问插件实例、私有 storage 或未注册的 Python 函数，也不能在主系统内安装插件或执行 Shell 命令。
系统助手可通过专用工具查询并修改 `config_schema` 中的非敏感配置，无需新增插件接口。修改使用目录返回的 JSON Pointer 字段路径，先显示旧值与新值并确认，再复用原有校验及配置生效流程。密码、密钥、Cookie、Session 和整体标为敏感的容器不向助手开放；其他对象或列表可以只修改已公开叶子，例如 `/accounts/0/cron`，保留同一行的密码等字段，不整体替换含敏感子项的列表。自定义 Vue 页面可以保存的额外业务字段，不会因此自动成为助手可修改的配置。
插件应准确声明配置类型、必填项、Cron 等格式以及敏感字段，不能依赖字段是否出现在页面上保护秘密。助手不会读取私有存储、猜测隐藏字段，或用整份配置覆盖未修改项。
当插件使用已保存凭据时，助手还会排除可能转发凭据的地址、代理、请求头、命令和执行路径等字段；此类设置仍可由管理员在原配置页处理。不要将敏感值藏在无敏感标记的普通字段中，也不要通过动作返回这些内容。
助手可以在管理员确认后启用、停用或重载已安装插件，复用系统原有生命周期锁与清理流程；这与插件自行开放的业务动作是两类操作，不需要插件额外适配。业务参数不能借此传入 Python 方法或命令。
已配对管理员主动进入 `/助手` 模式后，相应 Bot 私聊或企微消息由系统助手处理；未配对、未进入助手模式及普通群消息仍沿用原有分发。插件无需接入助手的图片识别或转写内部接口。

## 界面工具箱

适用于 v2.0.4.2 及以上版本。Vue 配置组件和插件独立功能页都通过 `props.host` 使用这些能力，不需要导入系统内部文件。

### 宿主调用约定

- `await host.getConfig()` 返回配置值对象本身，不是 `{values: ...}` 包装。读取失败不能把默认空值误当作真实配置再自动保存。
- `await host.saveConfig(values)` 提交对象；不要假定其返回值就是新的完整配置。成功提示后按实际需要重新读取，失败时保留草稿供重试。
- `await host.callApi(path, {method: 'POST', body: {...}})` 调用当前插件实例的内部接口。查询参数写在 `path` 中，`body` 传对象，不先 `JSON.stringify`。目前 options 只转发 `method` 和 `body`，不支持自定义 `headers`、`signal` 或 `query`。
- 宿主会拒绝已销毁界面或旧登录会话的迟到响应；这不表示服务端业务已取消，不能据此自动补发安装、删除、发消息等写操作。
- 获取数据由插件显式发起，组件不会自动轮询或持久化业务草稿。合理合并读取、处理旧响应顺序；不要在每次渲染时请求 API。

工具箱沿用当前主题和手机适配。插件仍可自行设计布局与交互，不必把页面做成系统配置表单。

### 可用能力

| 入口 | 用途 |
| --- | --- |
| `host.ui.ConfigForm` | 根据配置 schema 渲染表单，支持 `v-model` 与 `validate()` |
| `host.ui.FieldInput` | 单独渲染一个配置字段 |
| `host.ui.CronInput` | 统一 Cron 编辑器 |
| `host.ui.cron.isValid(value)` / `describe(value)` | 校验 Cron 表达式或生成说明 |
| `host.ui.DataTable` | 分页表格，手机显示为键值列表 |
| `host.ui.EmptyState` / `LoadingState` / `ErrorState` | 空白、加载和可重试错误状态 |
| `host.ui.Dialog` | 由组件状态控制的自定义弹窗 |
| `await host.confirm(options)` | 返回是否确认的 `boolean` |
| `await host.dialog.open(options)` | 打开对话框，返回 `{ accepted, value }` |
| `await host.dialog.alert(options)` | 只有一个确认按钮的提示对话框 |
| `host.dialog.closeAll()` | 关闭当前插件界面创建的服务式对话框 |
| `host.toast.success(message)` / `error(message)` | 显示操作结果提示 |

`host` 属于本次打开的插件界面与登录会话，不要把它存到全局或供另一个插件复用。界面销毁或登录状态改变后，服务式对话框会关闭，旧界面也不能继续弹出通知。插件自己创建的计时器、请求和订阅仍应在组件卸载时取消。

### 配置表单与字段

`ConfigForm` 接收 `schema` 和 `v-model`。通过组件 ref 调用 `validate()`，通过后再用 `host.saveConfig()` 保存；前端校验不替代服务端校验。

```vue
<script setup>
import { onMounted, ref } from 'vue'

const props = defineProps({ host: { type: Object, required: true } })
const ConfigForm = props.host.ui.ConfigForm
const form = ref({ schedule: '0 9 * * *', enabled: false })
const formRef = ref(null)
const busy = ref(false)
const ready = ref(false)
const schema = {
  enabled: { type: 'boolean', label: '启用业务处理' },
  schedule: { type: 'string', format: 'cron', label: '执行时间', required: true },
}

onMounted(async () => {
  try {
    form.value = await props.host.getConfig()
    ready.value = true
  } catch (error) {
    props.host.toast.error(error.message || '读取配置失败')
  }
})

async function save() {
  if (busy.value || !ready.value || !formRef.value?.validate()) return
  busy.value = true
  try {
    await props.host.saveConfig(form.value)
    props.host.toast.success('配置已保存')
  } catch (error) {
    props.host.toast.error(error.message || '保存失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ConfigForm v-if="ready" ref="formRef" v-model="form" :schema="schema" />
  <button type="button" :disabled="busy || !ready" @click="save">保存</button>
</template>
```

只需要单个字段时使用 `FieldInput`，传入 `spec`、`value`、`name`，监听 `update`。例如：

```vue
<component
  :is="host.ui.FieldInput"
  name="schedule"
  :spec="{ type: 'string', format: 'cron', label: '执行时间' }"
  :value="form.schedule"
  @update="form.schedule = $event"
/>
```

`ConfigForm` 和 `FieldInput` 自动使用当前插件或分身的实例 ID；不要试图改成原插件 ID。敏感值继续按 schema 声明，`getConfig()` 返回的掩码不是明文密钥，不能拿去调用第三方服务；保留未编辑字段时沿用宿主的掩码保留规则，主动查看时按需使用 `host.revealSecret(field)`，不要在初始化时批量读取密钥。

### 分页表格

默认是客户端分页：传入完整 `rows`，用 `v-model:page` 管理当前页。

```vue
<script setup>
import { ref } from 'vue'

const props = defineProps({ host: { type: Object, required: true } })
const DataTable = props.host.ui.DataTable
const page = ref(1)
const columns = [
  { key: 'name', label: '任务' },
  { key: 'count', label: '成功次数', numeric: true },
]
const rows = [
  { id: 'demo-1', name: '示例任务一', count: 3 },
  { id: 'demo-2', name: '示例任务二', count: 5 },
]
</script>

<template>
  <DataTable
    v-model:page="page"
    :columns="columns"
    :rows="rows"
    :page-size="20"
    row-key="id"
    caption="任务记录"
    empty-title="尚无任务记录"
  />
</template>
```

主要参数与扩展：

- `columns`：每列包含 `key`、`label`，可设 `numeric`；`format(value, row)` 返回展示文字。
- `rowKey`：稳定且唯一的行键字段名，也可传入 `(row) => key`。
- `loading`、`error`：展示加载或错误状态；监听 `retry` 自行重新请求。
- `cell-字段名` 插槽：接收 `{ row, value, index }`，用于状态标签或操作按钮。`index` 是当前页内的位置，不是稳定行 ID。
- `empty` 插槽：放置无数据时的操作，例如“新建记录”。
- `page-change`：参数 `{ page, pageSize }`。组件不会自行调用 API。

服务端分页需同时设置 `server-side` 和真实 `total`，`rows` 只传当前页数据；监听 `page-change` 后自行请求该页。不要只传当前页却使用默认客户端分页，否则会错误地只计算这一页。异步请求还应处理取消与新旧响应顺序，避免快速翻页时旧数据覆盖新页。

表格默认转义文字，不把返回值当成 HTML。需要特殊展示时使用 Vue 插槽，不要直接渲染不可信 HTML。

### 空白、加载与错误状态

```vue
<component :is="host.ui.LoadingState" v-if="loading" label="正在读取记录" />
<component
  :is="host.ui.ErrorState"
  v-else-if="error"
  title="暂时无法读取记录"
  :message="error"
  :busy="loading"
  @retry="reload"
/>
<component
  :is="host.ui.EmptyState"
  v-else-if="!rows.length"
  title="尚无记录"
  description="完成第一次操作后，记录会显示在这里。"
>
  <button type="button" @click="createRecord">新建记录</button>
</component>
```

`ErrorState` 可用 `retry-label` 修改按钮文字、`:retryable="false"` 隐藏重试按钮。错误文字应说明下一步，不要包含 Token、Cookie、手机号或原始敏感响应。

### 确认框与服务式对话框

```js
const accepted = await host.confirm({
  title: '清空记录',
  message: '此操作会删除当前插件保存的记录，是否继续？',
  confirmText: '清空',
  cancelText: '取消',
  danger: true,
})
if (!accepted) return
await host.callApi('records/clear', { method: 'POST' })
```

选项包括 `title`、`message`、`confirmText`、`cancelText`、`danger` 和 `width`。只读提示可使用 `await host.dialog.alert({ title, message })`。

自定义内容通过 `component` 与 `props` 传入：

```js
const result = await host.dialog.open({
  title: '选择记录',
  component: RecordPicker,
  props: { initialId: 'demo-1' },
  width: 720,
})
if (result.accepted && result.value !== undefined) {
  selectedId.value = result.value
}
```

`RecordPicker` 接收 `close(value)` 与 `cancel()` props：选择完成后调用 `close(id)`，取消时调用 `cancel()`。底部普通“确定”按钮只表示确认，不会自动提取组件内部数据；需要返回值时必须由自定义组件调用 `close(value)`，并在调用方检查 `value`。

### 由组件控制的弹窗

需要处理状态、复杂页脚或保存中禁止误关时，使用 `host.ui.Dialog`：

```vue
<component
  :is="host.ui.Dialog"
  v-model="open"
  title="编辑记录"
  description="保存前请确认内容。"
  :busy="saving"
  :width="640"
>
  <RecordEditor v-model="draft" />
  <template #footer>
    <button type="button" :disabled="saving" @click="open = false">取消</button>
    <button type="button" :disabled="saving" @click="saveRecord">保存</button>
  </template>
</component>
```

组件统一处理焦点、`Esc`、遮罩与手机适配。`busy` 时不会因 `Esc`、遮罩或关闭按钮而误关，但作者仍可主动修改 `v-model` 关闭；页脚的业务按钮需要自行绑定禁用状态。`:dismissible="false"` 可关闭常规退出入口，此时必须提供可理解的完成或取消路径。

工具箱不会替插件自动保存或判断草稿是否可丢弃；需要时由作者在离开前调用 `host.confirm()`。不要嵌套多层确认，也不要用循环弹窗阻止用户离开。

## 企业微信统一消息回调

插件可使用系统已配置的企业微信自建应用回调，接收文字、图片、文件和菜单按钮事件，
不需要另配回调地址、Token、EncodingAESKey 或应用 Secret。
管理员需开启该通知渠道的消息回调、设置允许操作的成员，并在插件通知设置中关联此渠道。
只有已启用、已关联且主动注册消息处理器的插件会收到消息；不会调用 Telegram handler。

### 注册与过滤

只使用企业微信的插件可声明如下元数据，仍使用同一安装、启用、停用和重载流程：

```python
__plugin__ = {
    "id": "wecom_printer",
    "name": "企业微信打印",
    "version": "1.0.0",
    "scope": "wecom",
    "instance_mode": "shared",
}
```

通知渠道在系统中关联，不在 `bot` 字段填写渠道 ID。未绑定渠道时插件可以启用，但不会收到消息。

在 `setup(ctx)` 中注册一个处理器。下面的 `enqueue_file` 和 `print_job` 是打印插件自己的业务函数，
接入时替换为实际实现；`print` 也需换成该应用打印按钮的 EventKey。

```python
async def setup(ctx):
    @ctx.on_wecom_message(
        message_types=("image", "file", "event"),
        events=("click", "template_card_event"),
    )
    async def receive(message):
        if message.message_type in {"image", "file"}:
            media = await message.download_media(max_bytes=10 * 1024 * 1024)
            # 按发送者隔离待打印任务，并校验文件格式、大小与文件名。
            await enqueue_file(message.user_id, media.content, media.filename)
            await message.reply("文件已接收，请选择打印。")
        elif message.event_key == "print":
            await print_job(message.user_id, message.fields)
```

支持 `@ctx.on_wecom_message()`、`ctx.on_wecom_message(receive, ...)` 两种写法。
默认 `message_types=("text", "image", "file", "event")`；还可选择
`voice`、`video`、`shortvideo`、`location`、`link`。
`events` 只过滤 event 消息，不影响同时订阅的图片、文件等类型；省略时接收所有支持的应用事件。
类型和事件过滤不区分大小写，消息字段保留原值。每插件只有一个处理器，重复注册替换旧处理器。
账号多实例插件仅主实例注册并接收，不会为每个 Telegram 账号重复执行。

内置 `/帮助`、`/help`、`帮助`、`/状态`、`/status`、`/插件`、`/plugins`、`/动作`、`/运行`、`/run`
指令优先由系统处理，其他文字交给订阅 text 的插件；没有接收插件时仍返回指令帮助。
未识别的消息类型，以及缺少 AgentID 的系统事件只确认接收，不交给插件。

### 消息、回复与附件

回调参数是 `WeComMessage`，不需要导入系统内部模块。常用属性：

| 属性 | 含义 |
| --- | --- |
| `channel_id`、`user_id` | 通知渠道 ID、发送成员 UserID |
| `corp_id`、`agent_id` | 已核对的企业 ID、应用 ID |
| `message_id`、`create_time` | 消息 ID、发送时间戳（整数秒） |
| `message_type`、`text` | 消息类型、文字内容 |
| `media_id`、`pic_url` | 附件 ID、原始图片地址 |
| `file_name`、`file_size` | 回调中的文件名、大小（缺少大小时为 `None`） |
| `event`、`event_key` | 事件名称、按钮键 |
| `fields` | 完整结构化明文，保留嵌套按钮参数 |

`fields` 中 XML 标量是字符串，嵌套节点是字典。
`SelectedItems.SelectedItem`、`OptionIds.OptionId` 等官方重复节点始终是列表，只有一个元素也不例外。
每个插件收到独立副本，不能通过修改字段改变其他插件的消息或系统鉴权结果。

`await message.reply(text)` 只回复发送成员，不广播，也不转发到其他通知渠道。
处理器返回非空字符串时，系统也会私聊发送者；不要同时回复并返回同一段文字。
系统不为每张图片、每个文件额外发送默认“完成”消息。回复中不要包含密码、Cookie 等敏感值。

生成的 Excel、CSV、PDF 等文件可直接回传给发送成员：

```python
result = await message.reply_file(
    excel_bytes,
    "账本.xlsx",
    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
# 成功时 result 为 {"ok": True}，不包含凭据或临时素材 ID。
```

正式签名为
`await message.reply_file(content: bytes | bytearray, filename: str, *, content_type: str = "application/octet-stream")`。
`content` 只接受内存中的文件内容，大小为 6 字节至 20 MiB；不接受路径、URL 或文件对象。
`filename` 必须是单个文件名，UTF-8 编码不超过 200 字节，不能包含目录、控制字符或 Windows 文件名禁用字符，
也不能使用 `.`、`..`、首尾空白或末尾句点。
`content_type` 是不带参数、长度不超过 127 字节的 MIME 类型，例如 `text/csv`，不接受 `text/csv; charset=utf-8`。
文件名和 MIME 类型由插件提供，系统不会替插件检查 Excel、PDF 等文件的实际格式。

接口复用当前自建应用的凭据，先上传临时素材，再发送文件；只发给本消息的原发送成员，
不支持指定其他收件人、群机器人 Webhook 或回退到其他通知渠道。插件不需要保存 Secret、access token 或调用上传接口。
上传及发送过程中会复查渠道、成员、插件绑定和运行状态；解绑、停用或重载会使旧消息对象失效。
参数无效、上传失败或权限失效时会抛出异常；最终发送已发起但回执无法确认时抛出 `DeliveryUncertain`，
不能据此认定没有送达。系统不会自动重发这类文件，插件也不应盲目重试，以免重复投递。
调用失败或被取消时不会继续尝试其他渠道；耗时导出和业务记录仍由插件负责。

下面仅演示生成 Excel 字节，再回传文件；不是完整记账插件。
插件需在 `requirements` 声明 `openpyxl>=3.1,<4`，不要在消息回调里同步生成大型表格：

```python
import asyncio
from io import BytesIO
from openpyxl import Workbook

def build_excel_bytes():
    workbook = Workbook(write_only=True)
    try:
        sheet = workbook.create_sheet("明细")
        sheet.append(["项目", "金额（元）"])
        sheet.append(["示例", 12.50])
        with BytesIO() as output:
            workbook.save(output)
            return output.getvalue()
    finally:
        workbook.close()

async def send_export(message):
    content = await asyncio.to_thread(build_excel_bytes)
    await message.reply_file(content, "账本.xlsx")
```

在 `ctx.on_wecom_message(message_types=("text",))` 的处理器中核对成员和导出命令后调用
`send_export(message)`。不要注册系统保留的 `/运行` 等命令作为业务命令。
业务字段若来自用户输入，应在写入 Excel 前按文本处理以防公式注入；导出范围和用户数据隔离由插件校验。

`await message.download_media(max_bytes=...)` 返回带 `content`（bytes）、`filename`、`content_type` 的媒体对象。
只按本消息的 MediaId 获取附件，默认和最大上限为 20 MiB；可设置更小限制。
不会自动下载图片、文件，也不会访问 PicUrl、事件参数或接口控制响应中的任意下载 URL。
若媒体接口只返回视频 URL 而非附件内容，此方法会报错，不跟随该 URL。
应用 Secret 和 access token 不提供给插件。下载期间会复查绑定和成员权限，并限制响应大小。
文件名已去除路径和控制字符，但插件仍需校验文件类型，不能直接执行文件或信任扩展名。
下载失败、超限等异常由插件按业务处理；耗时网络和打印任务需使用异步调用，不要阻塞事件循环。

### 重试与停用

系统先检查签名、解密内容、企业/应用身份和成员权限，再进入有界异步队列，HTTP 回调及时确认接收。
系统启动、插件尚在恢复时，有效的用户回调返回可重试的 `503`，不提前确认并丢弃消息；地址验证不受影响。
同一通知渠道的 MsgId 在 24 小时内去重；无 MsgId 的事件用完整明文生成稳定 ID，改变重试 nonce 不会重复执行。
同一用户在同一秒发出的完全相同无 ID 事件可能合并，打印插件仍应按 TaskId 或自己的任务状态防重复打印。
去重记录不保存正文或附件；内存队列不是持久任务队列，系统重启后不保证重放未完成任务。
需要可靠打印时，插件应在确认业务接收后将待打印任务写入自己的 storage。

处理器经过系统并发、超时、熔断和生命周期管理，插件间异常隔离。
解绑、停用或重载后，不再投递排队中的旧消息；旧消息对象也不能继续回复、发送文件或下载。
后台任务使用 `ctx.create_task()`，不要自行创建无法随插件停用取消的任务。

系统负责统一回调的验签、解密和消息分发；插件处理收到的消息、附件和按钮事件，并维护自己的业务状态。
`ctx.action()`、Webhook、Telegram 事件和通知发送可与企业微信消息处理器分别使用。
`reply_file()` 要求系统版本不低于 `v2.0.2.6`。
使用此方法的插件应在元数据声明 `"min_platform_version": "2.0.2.6"`；
回退到旧系统时需同时回退相应插件，不能将文件内容改用文字通知发送。

## 调度与后台任务

```python
async def setup(ctx):
    async def refresh():
        ctx.log.info("刷新完成")

    ctx.schedule_interval("公告抓取", refresh, seconds=300)
    # 每日定点业务改用 cron，不要为同一业务再加一份重复调度：
    # ctx.schedule_cron("每日签到", checkin, hour=8, minute=0)
    ctx.create_task(worker(), name="worker")
```

注意：`schedule_cron` 的时间字段使用 APScheduler 的字段名（如
`hour=8, minute=0`），不要传入 V1 的 `schedulers` 模块或自行导入调度器。
推荐使用 `async def` 回调。系统也支持普通同步函数，并将其放入工作线程运行，避免阻塞 Telethon 事件循环。同步函数返回 awaitable 时系统仍会等待其完成。没有有效时间字段的系统会拒绝注册并写入错误日志。

停用时系统会移除事件、调度、Webhook 和动作，并取消通过 `ctx.create_task()` 创建的后台任务。不要直接创建系统无法追踪的永久任务。

### 调度频率与空轮询

**按业务需要注册，不要把“每 1 分钟”或“每几秒检查一次”当成通用模板。** 平台没有要求插件统一使用这种频率；即使回调立即返回，也仍有调度、授权及资源治理开销。

`ctx.schedule_interval(..., seconds=...)` 的间隔由插件显式传入，并非平台自动给新任务设置一分钟或几秒。优先使用已有的 Telegram 事件、Webhook 或上游推送；确实没有事件来源时才轮询。本文的 `seconds=300` 也只是示例，不是所有插件都应采用的默认值。

1. **注册周期应反映实际业务。** 每天固定时间运行的任务使用 `schedule_cron`；每 15/30 分钟抓取的任务按对应间隔使用 `schedule_interval`。不要先注册一分钟任务，再在回调中长期等待实际周期；服务端限频和用户配置共同决定外部请求的最短间隔。
2. **秒级轮询必须有实时需求。** 说明用途、默认间隔和可接受延迟，设置合理的配置范围。普通公告、版本检查、榜单同步和每日签到不应照搬秒级轮询；平台没有一个适合所有业务的统一最短间隔。
3. **区分抓取与提醒。** 低频抓取和临近活动提醒需要不同精度时，使用少量职责清晰的任务，或由 `ctx.create_task` 管理的按到期时间等待的后台任务；后台业务每轮仍通过 `ctx.execute` 执行，等待放在其外。不要为每个来源或每条消息无限增加任务，也不要把高频循环藏到后台来美化任务列表。
4. **关闭功能就不注册空任务。** 可选自动功能未开启时不注册对应任务；缺少必要配置时明确说明，不要持续空跑并反复报错。配置变更后通过平台支持的重载/重新启用流程更新注册，避免新旧任务并存或旧周期继续生效。
5. **必须保留心跳时，先本地判断是否到期。** 未到期时避免反复读取 SQLite、请求 Telegram/HTTP/AI 或启动浏览器；这不能省略平台的授权和资源检查。失败重试应有次数或时间上限，并遵守退避及上游限频，不能依赖秒级重试直到成功。
6. **任务名称和结果须真实。** 名称稳定、在插件实例内唯一，并说明职责，例如“公告抓取”“活动提醒”；不要把时间戳、用户标识或凭据放进名称。任务卡片显示的是注册频率，不是外部请求频率；确有差异时应说明。正常未到期、无变化不是业务失败，但实际抓取、处理或投递失败仍须报告，不能为使卡片变绿而无条件返回成功。
7. **检查不等于操作，也不等于需要通知。** 无变化、未到期、已执行和去重命中不调用 `record_activity()`；实际业务完成后再按[业务操作统计](#业务操作统计)上报。不要每轮输出 INFO 日志或发送“无变化”通知；确需发送状态提醒时限频，并显式设置 `count_activity=False`，避免把提醒当成独立业务。

固定间隔调度与“业务执行完再 sleep”不是同一种时序。回调耗时持续超过间隔时，平台可能合并延期触发并补跑，应检查慢请求、退避和周期设计，而不是另起一个循环或放开并发去追赶。实际签到、发送、下注等副作用仍需按账号和业务键防重复，不能只依赖调度器防重入。

发布前使用离线 mock 和可控时钟验证：配置周期确实用于注册；关闭功能不注册任务；必须保留的心跳未到期时不触发外部请求；重试遵守退避与限频；空轮询不计操作、不反复通知；重载不重复注册，停用会清理调度和后台任务。高频任务还应在插件说明中写明业务必要性、默认间隔、可调范围、单次典型耗时与请求限频。调整频率不得破坏提醒精度、发送顺序、授权检查、取消传播和防重复规则。

### 定时任务命名

**仪表盘和定时任务列表中的标题应是用户能理解的业务名称，不是文件名、模块名或默认回调函数名。** 例如“十点半自动操作”“AI 福利快讯”“掉落守卫检查”，而不是 `tenhalf.py`、`refresh`、`tick`、`poll`、`_once` 或“默认任务”。代码内部的函数名可以保留，注册任务时另行提供清楚的名称。

当前接口通过 `ctx.schedule_interval(name, callback, ...)`、`ctx.schedule_cron(name, callback, ...)` 的第一个参数指定名称；它也参与任务 ID，必须在插件实例内保持稳定且唯一。不要省略业务名称并依赖函数名回退，也不要添加接口未提供的 `display_name` 或 `title` 参数。

```python
# 函数名用于代码组织，注册名用于说明用户实际会看到的任务。
ctx.schedule_interval("公告抓取", refresh, seconds=300)
ctx.schedule_cron("每日签到", checkin, hour=8, minute=0)
# 两行代表两项不同业务，不为同一业务同时注册 interval 和 cron。
```

同一插件有多项任务时分别命名，例如“公告抓取”“活动提醒”，不要全部叫“刷新”或只用插件文件名。名称不拼接当前时间、随机数、手机号、邮箱、Token 等动态或敏感内容。修改已有任务名称会改变其 ID，应通过平台的重载或停用后重新启用更新注册，确认旧任务已清理，不能仅追加一份新名称任务。

发布前实际查看仪表盘与顶部定时任务列表，确认标题和插件归属清楚、长名称可辨认，同插件的不同任务容易区分。平台对少量系统任务的显示映射不是插件命名机制，不能依赖平台猜测、翻译内部文件名。

### 业务操作统计

系统按实际操作统计仪表盘的操作次数和成功次数。定时回调、空轮询、配置读取、状态查询以及仅返回 `True` 或 `{"ok": True}` 都不会自动增加次数。调度任务的执行结果继续在定时任务卡片中显示。插件无需为调整计数而更换调度方式。

发送、编辑、转发 Telegram 消息或发送文件会自动记录一次操作。系统通知通过 `ctx.notify()` 自动记录，嵌套的 Telegram 投递及多个通知渠道不重复计数。一次外部业务操作的附带通知通过下述规则与该操作合并。

`ctx.record_activity(success: bool = True) -> None` 是同步方法，不要 `await`。插件直接调用第三方网站完成签到、下注、订阅等业务后，使用该方法上报一次结果。仅传布尔值，成功使用默认值，实际尝试失败使用 `success=False`。平台会增加一次操作，成功时同时增加一次成功。没有尝试、已签到、去重命中以及等待下轮都不要调用。每个账号的独立操作分别上报，不要同时再为整批汇总上报一次。

```python
async def setup(ctx):
    async def poll():
        state = await read_remote_state()  # 插件自己的只读查询
        if not state.needs_action:
            return
        try:
            result = await perform_remote_action(state)  # 插件自己的业务实现
        except ExpectedBusinessError:  # 替换为插件实际可处理的业务异常
            ctx.record_activity(success=False)
            await ctx.notify("操作失败", level="warning")
            return {"ok": False}
        ctx.record_activity(success=result.success)
        await ctx.notify("操作完成")

    ctx.schedule_interval("业务状态检查", poll, seconds=300)  # 示例；按实际业务设置，不是统一轮询频率
```

上例空轮询计 0，实际操作及其通知合计 1。同一次受控执行中，只要已经上报业务操作或实际发送 Telegram 消息，默认通知视为附带通知，不再增加次数。只有通知的执行仍按通知次数统计。返回 `{"skipped": True}` 或 `{"ignored": True}` 时，默认的跳过提醒不计数，已经发生并上报的实际操作仍保留。

嵌套回调的跳过只排除自身的默认提醒，不会清除外层其他通知。普通回调、能力提供方和交互快路径使用相同规则。Telegram 实际投递在尝试结束时统一记录操作与成功次数，跨整点不会拆到不同小时；默认通知的合并统计在回调结束时结算。不要对已经自动计数的 Telegram 投递再次调用 `record_activity()`。

`ctx.notify(..., count_activity=None)` 的默认行为遵循上述规则。对“已签到”“尚无变化”等仅说明状态的通知，传 `count_activity=False`。确实属于独立业务的额外通知可传 `count_activity=True`，单独计一次。`ctx.notify_table()` 也接受这个参数。平台不会根据通知正文推测业务含义，插件应明确标记这些情况。

`ctx.create_task()` 创建的后台任务独立归属，只有实际操作才计数。长期循环需要每轮通过 `await ctx.execute("poll", callback)` 执行业务，等待间隔放在 `execute` 外，保证每轮有独立的授权检查、治理和通知合并范围。不要把一次业务拆到多个后台任务后依赖它们自动去重。普通异常需要插件处理，`CancelledError` 必须继续传播。停用后调用 `record_activity()` 会被拒绝。

这个新增接口属于 Plugin API version `2`，最低平台版本为 `2.0.5.3`。尚未适配的第三方插件仍可运行，但平台无法从其 HTTP 请求或日志判断业务操作，统计可能仅包含消息和通知。迁移时在实际操作结果处添加上报，保留现有调度。旧平台兼容代码可使用 `hasattr(ctx, "record_activity")` 判断能力，发布插件时应声明实际所需的最低平台版本。

已有统计文件和 REST 响应字段继续兼容。历史记录保留原统计口径，并随时间窗口自然移出，不清空用户数据。

### 任务进度

`ctx.report_progress(percent=None, step=None) -> bool` 是同步方法，不要 `await`。在当前正在执行的系统调度任务中调用，可向“任务进度”上报百分比和阶段：

```python
async def setup(ctx):
    async def refresh():
        ctx.report_progress(percent=0, step="读取统计")
        stats = await ctx.storage.get("stats", {})
        ctx.report_progress(percent=60, step="保存快照")
        await ctx.storage.set("last_snapshot", stats)
        ctx.report_progress(percent=100, step="完成")

    ctx.schedule_interval("统计快照刷新", refresh, seconds=300)
```

`percent` 使用有限数值，推荐 0–100，超出范围会截到边界；`step` 是简短的非敏感文字。省略一个参数只更新另一个。正常定时触发与系统“立即运行”同一任务均可上报；任务结束不保证自动补为 100，应由业务在成功完成时明确上报。

没有当前处于 running 的调度上下文时返回 `False`，不会新建任务；普通 Telegram、API、动作或随意创建的后台任务不会因此自动拥有进度条。在有效上下文中更新返回 `True`，不代表业务已经完成。不要向 step 写入密码、Token 或完整响应。

### 受控执行

```python
result = await ctx.execute(
    "refresh_remote",     # 固定操作名，不包含账号、消息正文或随机 ID
    refresh_remote,       # 无参数可调用对象；推荐 async def
    timeout=30,
    fallback=None,
    event_data={"source": "manual"},
)
```

正式签名为 `await ctx.execute(operation, callback, *, timeout=None, fallback=None, event_data=None)`：

| 参数 | 契约 |
| --- | --- |
| `operation` | 稳定、低基数的操作名；系统按插件实例与操作名区分熔断状态。不要使用系统内部的 `schedule:`、`job:`、`action:` 前缀。 |
| `callback` | 无参函数或 lambda，返回业务结果；返回 awaitable 时会等待。传 `refresh_remote`，不要传已创建的 `refresh_remote()`。自定义同步阻塞工作不会自动转线程，需改异步或明确使用工作线程。 |
| `timeout` | `None` 使用 `resources.timeout_seconds`，不是无限等待。正数期限包含 Governor 并发排队、取得名额后的授权复查和业务回调；不覆盖进入 Governor 前的授权准备或 fallback，也不会放宽 API / Webhook 等外层期限。当前显式非正值可关闭本层期限，但不推荐用于常规业务。 |
| `fallback` | 可选无参降级函数；只处理熔断拒绝、业务异常或业务已开始后的超时。不是自动重试，不处理取消、授权拒绝、队列满或尚未进入业务的排队超时。它自身不受本层 timeout 保护，应短小、只读并自设 I/O 超时。 |
| `event_data` | 可选少量非敏感诊断字典，不是 callback 参数，也不是可靠的持久业务存储。 |

并发名额按插件运行实例管理，账号上下文共用该实例的资源预算。队列满或插件停用/重载会拒绝准入；排队超时时业务尚未开始，不应当作已经执行失败后盲目重试。业务异常和业务超时计入该操作的连续失败；达到阈值后暂时熔断，成功会清除连续失败。取消、授权拒绝及资源繁忙不当作普通业务失败。

`asyncio.CancelledError` 始终继续传播，不能用 fallback“恢复”一个已经停用的任务。普通 handler、API、动作和调度回调本来已经受治理，不要在它们内部为整段同一业务再次嵌套 `execute`：这会再次占用并发名额，`max_concurrency=1` 时甚至只能等到超时。精确短 interactive 入口把新长任务交给 `ctx.create_task(ctx.execute(...))` 是不同场景，参见[人形命令响应优化](#人形命令响应优化)。

### 资源预算与后台清理

`__plugin__["resources"]` 的默认值与范围：

| 字段 | 默认 | 范围 |
| --- | --- | --- |
| `timeout_seconds` | 120 秒 | 1–1800 |
| `max_concurrency` | 8 | 1–100 |
| `max_pending_tasks` | 64 | 1–1000 |
| `max_background_tasks` | 32 | 1–500 |
| `failure_threshold` | 5 | 1–100 |
| `recovery_seconds` | 60 秒 | 1–3600 |

`max_pending_tasks` 是等待执行名额的队列上限，不是运行并发数；`max_background_tasks` 是 `ctx.create_task` 的后台任务上限。后台任务需自行处理可预期的网络和业务失败，但取消仍须传播。额外打开的客户端、临时资源等通过 `ctx.add_cleanup(callback)` 登记，插件不要去清理系统共享依赖、其他插件数据或不属于自己的浏览器进程。

## 系统服务

### HTTP

```python
response = await ctx.http.get("https://example.com/api", timeout=15)
response.raise_for_status()
data = response.json()
```

`ctx.http` 继承系统代理。下载使用 `ctx.http.download(url, destination)`。

### 本地 OCR

插件需要本地验证码识别时，在 `requirements` 声明 `ddddocr>=1.5`，再使用系统托管的
OCR 服务：

```python
text = await ctx.ocr.classification(image_bytes)
results = await ctx.ocr.classification_many([original, processed])
```

`ddddocr.DdddOcr()` 自动接入同一服务。OCR 模型只在独立工作
进程中加载，多个插件串行共用，空闲后自动退出；不要自行长期保存 ONNX Runtime 模型。

`classification` 支持 `png_fix`、`probability` 和颜色过滤参数；兼容对象也支持
`set_ranges`、`slide_comparison` 和自定义模型路径。不同对象的字符范围互不影响。
只做滑块匹配时使用 `ddddocr.DdddOcr(ocr=False, det=False)`，不加载文字模型。
异步识别的超时包含排队时间；取消任务后不再提交尚未开始的识别。

### KV 与文件

```python
count = await ctx.storage.get("count", 0)
await ctx.storage.set("count", count + 1)
await ctx.storage.delete("old_key")
all_values = await ctx.storage.items()
cache_file = ctx.data_dir / "cache.json"
```

`ctx.storage` 是 V2 正式的异步持久存储接口。`ctx.kv` 是指向同一对象的命名兼容别名，同样必须 `await`；不要使用同步形式调用。单个 KV 值最大 10 MB，数据库最大 256 MB。账号实例默认使用独立数据库。

#### 需要 SQL 计算时

`ctx.storage` 只提供上面的键值接口，没有 `ctx.sql` 或公开的任意 SQL 执行接口。
需要按日期汇总、分类统计等关系查询时，插件可在自己的 `ctx.data_dir` 下创建 SQLite 数据库，
在 `requirements` 声明 `aiosqlite>=0.20,<1`，通过 `aiosqlite` 异步访问。
不要连接系统数据库、读取其他插件数据库，或依赖 `ctx.storage` 的内部表结构。

例如，插件已自行创建 `entries(owner_id TEXT, amount_cents INTEGER)` 表后，可查询某个用户的合计：

```python
import aiosqlite

async def total_cents(ctx, owner_id: str) -> int:
    async with aiosqlite.connect(str(ctx.data_dir / "ledger.db")) as database:
        async with database.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM entries WHERE owner_id = ?",
            (owner_id,),
        ) as cursor:
            return int((await cursor.fetchone())[0])
```

表创建、迁移、事务提交及访问权限由插件负责；参数用占位符传入，不拼接用户输入。
金额建议以整数分保存，汇总后再格式化为元，避免浮点计算误差。
企微成员用 `message.user_id`、Telegram 用户用 `event.sender_id` 区分；若同时支持多个渠道或应用，
还应把渠道类型和渠道/账号 ID 纳入业务用户键，不能将不同来源的同名用户合并。

### Session Runtime

Session 用于牌局、回合状态、临时交互和其他运行期内存状态；长期统计、配置和历史数据仍应写入 `ctx.storage`。

```python
session = await ctx.sessions.get(
    str(event.chat_id),
    ttl=1800,
    initial={"round": 1, "players": []},
)

async with session.lock:
    session.data["round"] += 1
    session.touch()

await ctx.sessions.reset(str(event.chat_id))
```

- `get()` 与 `open()` 获取或创建当前插件实例命名空间中的 Session。
- 同一 key 返回同一个有效 Session；不同插件、不同账号实例和不同 key 彼此隔离。
- 修改 `session.data` 时使用 `async with session.lock`，避免同一会话的并发更新互相覆盖。
- `ttl` 到期后由系统清理；访问或调用 `session.touch()` 会刷新活动时间。
- Session 只保存在内存中，插件停用或系统重启后不会保留。

### Telegram Delivery（可选）

简单消息仍可直接使用 Telethon 的 `event.reply()`、`client.send_message()` 和 `message.edit()`。高频发送、连续编辑或需要顺序治理时使用 `ctx.delivery`：

```python
await ctx.delivery.send(ctx.user, event.chat_id, "处理中")
await ctx.delivery.edit(message, "进度 80%", coalesce=True)
```

Delivery 按“账号 + chat”保持发送顺序，不同 chat 可以并发；重复编辑会跳过，短时间连续编辑可以合并为最终内容，FloodWait 只进行有限重试。插件停用或重载时，属于该实例的等待操作会被取消。不要在插件中增加全局 Telegram 发送锁。

### Cookie、浏览器与 AI

```python
cookies = await ctx.cookies.get("example.com")
cookie_header = await ctx.cookies.header("example.com", path="/account")
browser_cookies = await ctx.cookies.playwright("example.com", path="/")
html = await ctx.browser.page_source("https://example.com")
reply = await ctx.ai.chat("你好", system="回答要简洁")
description = await ctx.ai.vision("screenshot.png", "识别图片中的文字")
generated = await ctx.ai.generate_image("一张蓝绿色的极简海报")
```

`ctx.browser` 使用系统镜像内置的 CloakBrowser，复用代理设置，支持多个会话同时运行。插件不应自行安装或
更新系统浏览器，也不应读取、保存或传入 CloakBrowser Key。

直接调用 CloakBrowser `launch*` 接口时，插件仍须声明 `cloakbrowser` 依赖，版本范围必须包含
镜像内置的 `0.8.1`；需要 GeoIP 时声明 `cloakbrowser[geoip]`。系统复用兼容的内置组件与依赖，
不会另装一套浏览器。组件和内核随系统镜像更新，不通过 SDK 单独在线升级。

Linux AMD64、Linux ARM64 和 Windows x64 原生运行包均包含 Stable `159.0.8154.58.4`、
Preview `159.0.8154.58.6`。`release_channel` 只能选择当前平台已包含的
通道，`browser_version` 也只能指定已包含的版本；不兼容的请求会报错，不会下载替代版本。
不要传入 `license_key` 或设置自定义浏览器路径。各架构的版本见
[Cookie 与浏览器](guide/Cookies-and-Browser.md)。GeoIP 数据库及插件自己的其他
资源仍可能需要按实际功能准备。

直接调用 SDK 时，除持久化目录外建议使用关键字参数。`0.8.1` 移除了上下文启动接口的 `viewport`
位置参数，旧的位置参数可能错位。启动时不要指定非空 `viewport` 或 `no_viewport=False`；
需要自定义窗口大小时使用 `args=["--window-size=1440,900"]`。使用 `ctx.browser` 的插件无需传这些参数。

浏览器支持多个会话同时运行，插件任务自身的并发、超时和队列限制仍然有效。插件必须在 `finally` 中关闭 Browser 或持久化 Context，异步接口需要
`await browser.close()` 或 `await context.close()`；只关闭 Page 不会释放浏览器资源，会继续占用
系统内存。未传 `proxy` 参数时自动继承系统代理；插件显式传入的 `proxy` 优先，直接调用
CloakBrowser SDK 时传入 `proxy=None`（或 `False`）可选择直连。使用 `ctx.browser` 时，
`proxy=None` 表示继承系统设置，直连请明确传入 `proxy=False`。

Cookie 接口是插件作用域内的只读能力，不提供 `ctx.cookies.set()`。`get(domain, path="/", names=None)` 返回 Cookie 对象列表，而非键值字典；`header(domain, path="/", names=None)` 返回请求头字符串。按域名、hostOnly、路径边界和有效期筛选，长路径优先；同名请求头使用优先匹配值。`playwright(domain, path="/")` 保留浏览器 Cookie 属性。CookieCloud 同步保留路径及过期等属性。旧 V2 键值缓存只能按根路径读取，需重新同步才能恢复原始路径信息。

`ctx.ai.is_available("text" | "vision" | "image")` 可判断能力是否可用；
`ctx.ai.available_models(...)` 只返回管理员授权给当前插件的模型别名和能力。插件不得自行保存服务地址或密钥。

### 通知

```python
await ctx.notify("任务执行完成", category="定时任务", level="info")

# 结构化数据自动转换，不需要插件拼 HTML。
await ctx.notify([{"账号": "账号 A", "结果": "成功"}], level="success")
await ctx.notify_table(["账号", "结果"], [["账号 A", "成功"]],
                       caption="签到结果", align=["left", "center"], level="success")

# 与 V1 一致的账号级接口；使用当前用户或 Bot 自身身份。
if ctx.user:
    supported = await ctx.user.supports_native_rich()
    await ctx.user.send_rich("me", "<table><tr><td>成功</td></tr></table>", format="html")
# ctx.bot.send_rich(chat_id, content, format="html" 或 "markdown") 同样可用。
```

`notify_table(headers, rows, ...)` 支持 `caption`、`bordered`、`striped`、`align`、`valign`，
并通过 `notify` 的渠道路由投递。表格单元格自动转义，HTML 通知经过安全过滤。
普通 `ctx.notify(text)` 按 V1 规则识别连续键值、账号明细和紧凑任务统计；
无法识别的文本保留原意，不强制猜成表格。直接提交 dict/list 时按 V1 结构化规则转换。
已有 HTML 使用 `format="rich"`。普通 `client.send_message()` 不改变语义、不自动转换。
Bot 与 Premium 用户走原生富文本，普通用户的 HTML 表格降级为逐项可读文本。
账号 `send_rich` 支持 `is_rtl`、`skip_entity_detection`，发送选项使用 Telethon 参数；
另兼容 V1 的 `disable_notification` 和 `reply_to_message_id`。

不要在日志或通知中包含密码、Token、Cookie 或 Session。

## 仪表盘卡片

插件可以把只读统计显示在首页，不需要制作 Vue 页面或修改插件清单。
管理员在右下角的「设置仪表板」选择显示内容，在「调整卡片」中拖动和改变大小。
插件卡片默认隐藏，注册成功只表示可供选择；用户明确勾选并保存后才显示。不要在插件中
擅自修改系统界面偏好以打开卡片或独立页侧栏入口。
未注册仪表盘卡片的插件不会显示业务卡片。

### 最小可用示例

将下面的注册放进插件已有的 `async def setup(ctx)`。示例只读取插件自己的已保存统计，
**不要在卡片回调中执行签到、下载、通知、数据库写入或调用插件按钮**。
任务完成时另外保存统计，首页刷新仅负责读取：

```python
async def setup(ctx):
    @ctx.dashboard.register(
        "overview",
        title="任务统计",
        description="最近一次任务的统计",
        default_size={"w": 4, "h": 8},
        min_size={"w": 3, "h": 5},
        refresh_interval=60,
    )
    async def dashboard_overview():
        # get 为异步接口；缺少统计时显示空状态，不在这里启动任务。
        stats = await ctx.storage.get("dashboard_stats", {})
        return {
            "metrics": [
                {"label": "已完成", "value": int(stats.get("completed", 0)),
                 "unit": "项", "tone": "success"},
                {"label": "待处理", "value": int(stats.get("pending", 0)), "unit": "项"},
            ],
            "rows": [
                {"label": "最近结果", "value": str(stats.get("result", "尚未运行"))},
            ],
            "progress": [],
            "message": "",  # 可省略；这里只放适合管理员查看的简短说明。
        }
```

也支持先定义回调，再调用：

```python
ctx.dashboard.register("overview", dashboard_overview, title="任务统计")
```

### 注册参数

`ctx.dashboard.register(widget_id, callback=None, *, title, description="",`
`default_size=None, min_size=None, refresh_interval=60)`：

| 参数 | 说明 |
| --- | --- |
| `widget_id` | 插件内稳定且唯一的卡片 ID，以字母开头，只包含字母、数字、`_`、`-`，不超过 64 字符。不能用 `constructor`、`prototype` 等对象保留名称，不要随重启变化。 |
| `callback` | 无参数的 `async def` 函数；省略时作为装饰器。不能传同步函数，以免阻塞系统。 |
| `title` / `description` | 标题不超过 120 字符；说明可为空，不超过 300 字符。 |
| `default_size` | `{"w": 4, "h": 8}`，宽度采用 12 列网格，高度采用网格行数，不是像素。 |
| `min_size` | 默认 `{"w": 3, "h": 5}`；`w` 为 1–12、`h` 为 2–40 的整数，默认尺寸不能小于最小尺寸。 |
| `refresh_interval` | 15–3600 秒的整数，默认 60；系统按此间隔缓存采集结果，不因多个页面打开而重复调用。 |

同一 ID 再次注册会替换旧卡片；每个插件最多注册 12 张卡片，系统最多接受 256 张插件卡片。
账号独立实例模式下，仅主实例生效；回调读取的是主实例自己的 `ctx.storage`，
不会自动读取或合并其他账号实例的数据。需要汇总时，应由插件通过其已授权的业务数据设计实现，
不能读取其他实例、其他插件的数据库。

### 回调返回的数据

只接受普通字典，未使用的列表可以省略。所有文字按纯文本展示，不支持 HTML、脚本、
组件、任意链接或事件处理器；卡片配置入口由系统固定指向对应插件配置页。

| 字段 | 数据格式与限制 |
| --- | --- |
| `metrics` | 最多 12 项：`{"label": "完成", "value": 12, "unit": "项", "tone": "success"}`。 |
| `rows` | 最多 100 项：`{"label": "最近执行", "value": "完成", "detail": "可选补充", "tone": "normal"}`。 |
| `progress` | 最多 20 项：`{"label": "处理进度", "value": 30, "total": 100, "unit": "项"}`。 |
| `message` | 可选纯文本，最多 600 字符；适合空状态或简短业务说明。 |
| `updated_at` | 系统返回本次采集完成的 UTC ISO 时间，插件无需填写；传入值不用于显示。 |

`label` 最多 80 字符，`value` 为有限数字或最多 240 字符的字符串（不接受布尔值、对象、列表），
`unit` 最多 24 字符，`detail` 最多 300 字符。`tone` 仅允许
`normal`、`muted`、`accent`、`success`、`warning`、`danger`，不传时使用默认颜色。
进度的 `value` 必须是非负有限数字；`total` 缺省 100，必须大于 0，且 `value <= total`。
单次响应不超过 64 KiB，格式错误会让当前卡片显示暂不可用，不影响其他卡片。

不要返回密码、Token、Cookie、Session、完整配置、异常正文或个人资料。
系统不会根据字段名猜测哪些业务值属于敏感数据，也不会自动读取插件配置；
开发者必须在回调中明确选取可展示的统计字段，不能直接 `return ctx.config` 或整份数据库记录。

### 读取与生命周期

管理员前端读取卡片的接口为：

```text
GET /api/dashboard/widgets
→ {"widgets": [{"id": "plugin:hello_world:overview", "plugin_id": "hello_world",
    "widget_id": "overview", "plugin_name": "示例插件", "title": "任务统计",
    "description": "", "default_size": {"w": 4, "h": 8},
    "min_size": {"w": 3, "h": 5}, "refresh_interval": 60}]}

GET /api/dashboard/widgets/hello_world/overview
→ {"data": {"metrics": [], "rows": [], "progress": [], "updated_at": "..."}}
```

这两个接口只接受管理员鉴权；开放 API Key 和公开 Webhook 都不能读取卡片。
插件必须已启用并完成初始化；停用、重载和初始化失败会清理注册、缓存及在途采集，
旧实例结果不能交给新实例。找不到卡片返回 404，临时繁忙、超时或格式错误返回 503，
不会回传原始插件异常。同一卡片并发读取合并为一次采集，失败后短暂冷却，避免刷新造成重试风暴。

采集共用原有插件 Governor 和后台任务归属，另有全局 4 个只读采集名额及 5 秒期限；
用户关闭页面不会取消其他页面共用的采集。回调必须使用真正异步 I/O、合理设置内部超时，
并让 `asyncio.CancelledError` 继续传播，不能自己创建脱离系统追踪的任务。
卡片大小、排序、显隐由系统统一保存，电脑和手机共用一套布局，手机自动适配；插件不应自行保存或覆盖它们。

此接口属于 Plugin API 2。插件需要支持未提供此接口的系统时，可用
`if hasattr(ctx, "dashboard"):` 包裹注册；回退系统前应核对插件所需接口，
必要时同时回退插件版本，保留业务数据。

## 配置页内部 API

配置页使用 `host.callApi('/status')` 或 `host.callApi('/run', {method: 'POST', body: {}})`，
访问管理员鉴权的 `/api/plugins/<id>/api/<path>`。插件在 `setup` 中注册：

```python
async def setup(ctx):
    @ctx.on_api("status", methods=["GET"])
    async def status(request):
        return {"ok": True, "recent": await ctx.storage.get("recent", [])}

    @ctx.on_api("records", methods=["GET"])
    async def read_records(request):
        return {"records": await ctx.storage.get("records", [])}

    @ctx.on_api("records", methods=["DELETE"])
    async def clear_records(request):
        await ctx.storage.delete("records")
        return {"ok": True}
```

签名为 `ctx.on_api(path, callback=None, *, methods=None)`，支持装饰器或
`ctx.on_api("status", status, methods="GET")`。对外可用方法为 GET、POST、PUT、PATCH、DELETE；
方法名不区分大小写，推荐显式区分只读查询与写操作。

`methods=None` 保留同路径通配回调，不是“仅 GET”。分发优先级为：对应方法的内部 API →
同路径通配内部 API → 同名 Webhook。新增显式方法时，仍保留的旧通配或 Webhook
可能继续接收其他方法；若要限制只读/写入入口，不能同时留下相同路径的通配实现。
GET 回调也必须由作者保证没有业务副作用，不能仅凭方法名视为安全。

回调接收与下文 Webhook 相同的请求对象，通过 `request.method`、`request.query`、
`request.json` 读取请求；校验输入、业务权限及重复提交。返回普通字典、列表或基础值时由系统序列化为 JSON。
请求体上限 20 MiB；不要把大附件、Token 或原始异常放入响应。

插件必须启用并完成初始化后才能调用，停用时接口自动移除；账号模式只由主上下文注册，
命名分身通过当前 `host` 自动定位自己的接口。不要硬编码原插件 ID。
内部 API 无需注册公开 Webhook，也不使用 Webhook 密钥；仅注册 `on_api` 的接口不会通过公开 Webhook 路径暴露。
配置页内部接口应使用 `on_api` 注册，用户界面调用约定见[宿主调用约定](#宿主调用约定)。

## Webhook

```python
async def setup(ctx):
    async def receive(request):
        signature = request.headers.get("x-signature", "")
        if not verify(signature, request.body):
            return {"ok": False, "error": "invalid signature"}
        return {"ok": True, "payload": request.json}

    ctx.on_webhook("receive", receive)
```

公开地址为 `/api/plugin/<插件ID>/receive`。请求对象提供 `method`、`path`、`query`、`headers`、`body`、`text` 和 `json`。插件必须自行验证调用方。

Webhook 路径必须与注册值完全一致（这里的 `receive` 不能改成 `/receive`，也不能省略）：

```text
注册：ctx.on_webhook("receive", receive)
调用：POST /api/plugin/hello_world/receive
```

调用未注册的路径会返回“Webhook 不存在”。插件停用或重载后旧路由会被清理，
调用方应在插件重新启用后再请求。签名校验失败时应返回错误结果，不要抛出包含密钥的异常。

## 资源保护

系统按 `resources` 限制回调时间、并发和后台任务数，连续失败达到阈值后熔断。插件仍应为外部请求设置超时并捕获可预期异常。

`asyncio.CancelledError` 表示插件停用、重载或系统关闭，必须继续抛出，不得作为业务异常吞掉。Telethon 的 `StopPropagation` 是正常的 handler 控制流程，不属于插件失败；需要终止后续 handler 时可抛出 `ctx.StopPropagation`。

## 发布到插件市场

兼容仓库根目录必须有 `manifest_v2.json`：

```json
{
  "plugins": {
    "hello_world": {
      "name": "Hello World", "version": "1.0.0", "author": "作者",
      "description": "示例插件", "scope": "standalone", "path": "hello_world.py"
    }
  }
}
```

条目也可直接放在顶层。清单中的 ID、版本和作用域必须与 `__plugin__` 一致。安装后默认不启用。

- 只读取 `manifest_v2.json`；`manifest.json` 属于不受当前插件接口支持的旧清单，不能只改文件名就认定插件已适配。
- 仓库可使用 `plugins/` 或 `plugins_v2/` 等目录；清单的 `path` 必须是对应单文件或目录入口的仓库根相对路径，不能填网页浏览链接、本机绝对路径或越界路径。
- 目录插件需一同发布运行资源及已经构建好的 `frontend/dist`。不要把开发缓存、虚拟环境、凭据、账号 Session 和运行数据打进插件包。
- 保持插件 ID 稳定，更新时同步入口元数据与市场清单；来源匹配不能仅凭显示名称。

## 发布前检查

发布前验证 Windows/Linux、停用与重载清理、`standalone` 无账号运行，以及依赖失败不影响其他插件。

1. ID 与文件/目录名一致，版本与清单同步。
2. 使用 Telethon Event 单参数回调，不导入 Pyrogram/Kurigram。
3. 启用、停用、重载后没有遗留处理器或任务。
4. 外部请求有超时，网络失败不会拖垮系统。
5. 密钥不进入源码、日志、通知或公开响应。
6. Windows、Linux 路径使用 `pathlib`，不要写死盘符或 `/home`。
7. 只写 `ctx.data_dir` 和异步 `ctx.storage`（`ctx.kv` 是同一接口的兼容别名）。
8. 临时交互状态使用 `ctx.sessions`，高频 Telegram 输出按需使用 `ctx.delivery`。
9. 不吞掉 `CancelledError`，不创建系统无法追踪的永久后台任务。
10. 按[调度频率与空轮询](#调度频率与空轮询)核对注册周期、关闭功能、重试退避与任务去重，不把秒级/每分钟心跳当通用模板。
11. 按[定时任务命名](#定时任务命名)填写稳定、可读的业务名称；确认卡片不显示文件名或默认函数名，改名重载后不残留旧任务。

开发或交给 AI 修改插件时，以本文的接口、生命周期、权限和发布检查为准；不要把专题导航页当作另一份规范。维护平台自身的系统级约束另见 [SPEC.md](SPEC.md)，外部 REST 调用另见 [API.md](API.md)。
