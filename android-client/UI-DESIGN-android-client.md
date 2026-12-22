# UI 设计文档：flomo-MCP 测试平台 Android 客户端

| 项 | 内容 |
|---|---|
| 版本 | v1.0（初稿） |
| 状态 | draft — 待评审 |
| 日期 | 2026-12-22 |
| 依据 | [Android PRD](./PRD-android-client.md)（需求与验收） · [iOS 原型](../ui-prototype/ios/index.html)（视觉基准，只借层级与语义不借控件） · [Web 原型](../ui-prototype/index.html) |
| 定位 | Android 端的视觉与交互规格；与 PRD 冲突时**以 PRD 的功能与验收为准**，视觉冲突以本文为准 |

---

## 1. 设计原则

1. **Material 3 优先，不做 iOS 平移**。iOS 原型的行内布局、信息层级、状态语义可以照搬；控件必须换成 Android 用户认得的：底部 `NavigationBar`、顶部 `TopAppBar`、筛选用 `FilterChip`、确认用 `ModalBottomSheet`、提示用 `Surface` 横幅而不是 iOS 的圆角卡片。
2. **状态语义比配色重要**。通过/失败/异常/执行中四种状态在深浅色、色盲、TalkBack 下都要能被区分——所以每种状态既要有色，也要有文字标签。
3. **一屏一个结论**。列表看"有哪些"，进度看"跑到哪"，结果看"过没过、为什么"。任何一个页面都不堆第二件事。
4. **系统能力不自己造**。深色、字体缩放、边到边、返回手势、无障碍朗读全部交给系统，只提供正确的语义与布局约束。

---

## 2. 设计令牌

### 2.1 颜色

品牌主色沿用 iOS/Web 的墨青，保证三端看起来是同一个产品。Material 3 的 `ColorScheme` 按下表映射，**不在组件里写死 hex**。

| 令牌 | 浅色 | 深色 | 用途 |
|---|---|---|---|
| `primary` | `#1D4E63` | `#8CC3D8` | 主色、链接、编号、次要图标 |
| `onPrimary` | `#FFFFFF` | `#0B2A36` | 主色上的文字 |
| `primaryContainer` | `#D3E7EF` | `#14455A` | 选中态底色、筛选胶囊选中 |
| `onPrimaryContainer` | `#0B2A36` | `#D3E7EF` | 选中态文字 |
| `secondary` / `surfaceVariant` | `#22657F` | `#A6D0E0` | 次要图形 |
| `background` | `#F2F3F5` | `#101416` | 页面底色 |
| `surface` | `#FFFFFF` | `#1A1F22` | 卡片、列表行 |
| `outlineVariant` | `#DDE1E5` | `#2E363B` | 分隔线 |
| `error` | `#C0392B` | `#FF8172` | 未通过、环境异常 |
| `success`（自定义） | `#1B7A4B` | `#4DD08C` | 通过 |
| `warning`（自定义） | `#A86400` | `#FFC14D` | 停用、余额偏低、执行中排队 |
| `info`（自定义） | `#0A6ED1` | `#6FB8FF` | 执行中、工具名 |

Material 3 没有 success/warning 语义位，用**扩展色**（`SuccessColor` / `WarningColor` / `InfoColor` 三个 `@Immutable` 数据类 + CompositionLocal）承载，不做成新的 ColorScheme 副本。

**填充色与文字色分离**：`#1D4E63` 在深色下会调亮（`#8CC3D8`），直接拿来当按钮底色会变成"浅蓝底白字"、对比度反而更差。所以主按钮填充固定用 `primaryFill = #1D4E63`（两套外观一致），P0 失败格填充用 `errorFill = #C0392B / #B03A2E`。这与 iOS 端 `inkFill`/`failFill` 的处理是同一个结论。

### 2.2 字体

全部用 Material 3 type scale + `sp`，**不写死 dp 字号**（否则系统字体放大时不会跟随）。

| 用途 | 样式 | 说明 |
|---|---|---|
| 页面标题 | `headlineSmall`（24sp） | TopAppBar 大标题 |
| 区块标题 | `titleSmall`（14sp, Medium） | 「基本信息」「逐条结果」 |
| 列表主行 | `bodyLarge`（16sp, Medium） | 用例名称 |
| 正文 | `bodyMedium`（14sp） | 输入指令、回答、建议 |
| 辅助信息 | `bodySmall`（12sp） | 类别、日期、耗时 |
| 标签/徽标 | `labelSmall`（11sp, Medium） | P0、工具名、状态徽标 |
| 编号与日志 | `bodySmall` + `FontFamily.Monospace` | `DE-01`、原始日志、工具名 |
| 进度大数字 | `displaySmall`（36sp, Medium）+ Monospace | 「3 / 12」 |

最大字号档（系统 200%）下：行内标签改用 `FlowRow` 自动换行；日期列允许换行不截断；不使用固定 `height`。

### 2.3 间距与圆角

| 令牌 | 值 | 对应 iOS |
|---|---|---|
| `spaceXs` | 4dp | — |
| `spaceS` | 8dp | `Spacing.tight`（6pt，取 4 的倍数上调） |
| `spaceM` | 12dp | `Spacing.base` |
| `spaceL` | 16dp | `Spacing.loose`（20pt，取 M3 标准页边距 16dp） |
| `spaceXl` | 24dp | 区块之间 |
| `radiusCard` | 12dp | `Radius.card` |
| `radiusChip` | 8dp | 小圆角标签 |
| `radiusSheet` | 28dp（顶部两角） | ModalBottomSheet 默认 |

### 2.4 尺寸

| 项 | 值 | 说明 |
|---|---|---|
| 列表行高 | **72dp** | 与 iOS 一致，骨架屏同高，加载完成不抖动 |
| 最小触摸目标 | **48×48dp** | M3 硬性要求（iOS 是 44pt） |
| 底部导航高 | 80dp | `NavigationBar` 默认 |
| 主按钮高 | 48dp | `Button` 默认 |
| 骨架行圆角 | 6dp | 与文本行高匹配 |

### 2.5 图标（Material Symbols，替代 SF Symbols）

| 语义 | iOS 用法 | Android 图标 |
|---|---|---|
| 刷新 | `arrow.clockwise` | `Icons.Outlined.Refresh` |
| 选择/多选 | 文字「选择」 | 文字「选择」+ 进入后 `Icons.Filled.CheckCircle` 勾选圈 |
| 返回 | 系统手势 | 系统返回 + `Icons.AutoMirrored.Filled.ArrowBack` |
| 提示（警告） | `exclamationmark.triangle.fill` | `Icons.Filled.Warning` |
| 提示（错误） | `xmark.octagon.fill` | `Icons.Filled.Error` |
| 折叠/展开 | `DisclosureGroup` | `Icons.Filled.ExpandMore` / `ExpandLess` |
| 分享 | `square.and.arrow.up` | `Icons.Filled.Share` |
| 复制 | 长按菜单 | 长按 `SelectionContainer` 系统菜单 |

---

## 3. 组件规格

### 3.1 用例行 `CaseRow`

| 项 | 规格 |
|---|---|
| 结构 | 左：状态点（7dp 圆，启用=success / 停用=`outline` 40%）· 中：两行文本 · 右：无（不显示箭头，见 §7） |
| 行 1 | 编号（`bodySmall` Monospace，`primary`）+ 名称（`bodyLarge`，`maxLines=1`）+ 停用徽标 |
| 行 2 | 类别 · 级别 · 期望工具 · 日期（均 `bodySmall`） |
| 级别样式 | `P0`：`primaryFill` 底 + 白字，圆角 8dp；其他：`surfaceVariant` 底 + 次要色字 |
| 工具样式 | `info` 色文字 + 8dp 圆角浅底；多个工具用 ` + ` 连接；无工具写「不调用工具」 |
| 高度 | 72dp（`minHeight`），垂直内边距 11dp |
| 点击 | 整行可点 → 进详情；选择态下点击改为勾选 |
| 选择态 | 左侧换成 `CheckCircle`（未选=空心，已选=实心 `primary`）；停用行显示「已停用 · 不可选」且点击无效 |
| 语义 | `Modifier.semantics(mergeDescendants = true) { contentDescription = ... }`，朗读成一句 |

### 3.2 筛选胶囊 `FilterChip`

- 未选：`surface` 底 + `outlineVariant` 边 + 次要色文字
- 已选：`primaryContainer` 底 + `onPrimaryContainer` 文字 + 右侧 `Icons.Filled.Close` 清除
- 纯计数胶囊「共 N 条」不可点、无箭头
- 三个胶囊放在**横向滚动容器**里：字体放大后一行放不下，滚动保证每个都完整可读（iOS 原型同样处理）

### 3.3 指标带 `MetricBand`

| 项 | 规格 |
|---|---|
| 结构 | 一行四格 + 格间 1dp 分隔，整体一个圆角 12dp 的 `Surface` |
| 每格 | 上：标签（`labelSmall`，次要色）；下：值（`headlineSmall` Monospace，`maxLines=1`，`autoSize` 到 70%） |
| 异常格 | `P0 失败 > 0` 时该格 `errorFill` 底 + 白字 |
| 降级态 | 环境异常时通过率与 P0 失败显示「—」，**不显示 0%**；总耗时与模式保留真实值 |
| 下方结论 | 异常格时补一句「P0 未通过，本次判为不通过」（`warning` 色，`bodySmall`） |
| 语义 | 每格合成一个节点，朗读「通过率 92%」；异常格追加 value「需要关注」 |

### 3.4 提示横幅 `HintBanner`

- 结构：圆角 12dp `Surface`，左侧 16dp 图标 + 右侧标题（`bodyMedium` Medium）+ 说明（`bodySmall`，次要色）
- 两种语气：`warning`（停用、余额偏低，可继续）与 `error`（结果不可用，如整批环境异常）
- 不用 Material 的 `Snackbar`：横幅要常驻在内容上方，Snackbar 会自己消失
- 整块合并朗读，不把图标名念出来

### 3.5 状态徽标 `StatusBadge`

| 状态 | 文案 | 配色 |
|---|---|---|
| `passed` | 通过 | `success` 文字 + 10% 同色底 |
| `failed` | 未通过 | `error` 文字 + 10% 底 |
| `error` | 异常 | `warning` 文字 + 10% 底（批次级用 `error`） |
| `running` | 执行中 | `info` 文字 + 10% 底 |
| `queued` / 待执行 | 排队中 | 次要色 + `surfaceVariant` 底 |
| 停用 | 已停用 | 次要色 + 浅底，不抢注意力 |

徽标是**文字 + 色**双通道，不允许只靠颜色表达状态。

### 3.6 空态与失败态 `EmptyState`

- 居中：标题（`titleMedium`）+ 说明（`bodySmall`，最多两行）+ 主按钮
- 高度：占据剩余空间（`min 320dp`），不是塞在列表顶部
- 空态必须回显**当前生效条件**：「没有匹配的用例。当前 关键词「AI」+ 级别 P1 没有结果。可以换个条件，或清除后重试。」

### 3.7 底部动作栏 `BottomActionBar`

- 固定在 `Scaffold` 的 `bottomBar`（不要用 `Box` 叠在列表上，否则会被 IME 与导航栏遮挡）
- 主按钮 `FilledButton`，`primaryFill` 填充；执行中显示 16dp 的 `CircularProgressIndicator` 并禁用
- 0 选中时按钮禁用且文案为「请先选择用例」
- 停用态：按钮禁用，下方一行「已停用的用例不参与执行」（`labelSmall`）

### 3.8 确认与筛选面板

| 场景 | 组件 | 说明 |
|---|---|---|
| 真实模式确认 | `ModalBottomSheet` + 拖动指示条 | 标题「使用真实模型执行？」+ 余额行 + 三个动作（开始执行 · N 条 / 改用离线 / 取消） |
| 类别/级别筛选 | `ModalBottomSheet` | 选项列表 + 当前项打勾 + 底部「应用」 |
| 创建失败提示 | `AlertDialog` | 文案三段式；409 时多一个「查看当前执行」 |

---

## 4. 页面规格

### P1 用例列表

```text
┌ TopAppBar：用例                [刷新] [?] ┐
├ 搜索框（常驻，占位「搜索名称或指令」）      ┤
├ [类别 ⌄] [级别 ⌄] [共 12 条]  ← 横向滚动  ┤
├ 行 · 行 · 行 …（72dp，骨架屏同高）        ┤
└ 页脚：「共 N 条」                          ┘
```

- 五态：骨架屏（6 行）/ 有数据 / 空 / 搜索无结果 / 加载失败
- 选择态：TopAppBar 标题变「已选 N 条」，左侧「取消」右侧「全选」，底部出现动作栏
- 刷新：下拉（`PullToRefreshBox`）+ 顶部刷新按钮；同关键词重载**保留旧列表**（静默刷新），换关键词才出骨架
- 页脚不写「下拉可刷新」：滚到列表底部时向下拖只会往回滚，提示放在手势失效的位置等于误导

### P2 用例详情（只读）

- 顶部：`TopAppBar` 标题为编号（Monospace），无编辑入口
- 停用态：内容最上方 `HintBanner(warning)`
- 四个区块：基本信息（4 行键值）/ 输入指令 / 期望结果 / 期望工具（按调用顺序，`→` 连接）
- 长文本用 `SelectionContainer` 包裹，可长按复制
- 底部固定「执行这条用例」；停用时禁用 + 原因

### P3 执行记录列表

- 行：`#编号`（Monospace）+ 状态徽标 + 通过率（未终态显示「执行中」）+ 模式 + 开始时间（排队中显示「排队中」）
- 存在未结束记录时每 2 秒静默刷新；全部终态立即停
- 空态：「还没有执行记录」+「去用例页」按钮

### P4 执行进度 / 结果

```text
┌ TopAppBar：执行 #46           [状态徽标] ┐
├ 进度：「3 / 12」+ LinearProgressIndicator ┤
├ 当前用例名（执行中才显示）                ┤
├ [环境异常横幅]（仅异常时）                ┤
├ 统计：通过 / 未通过 / 通过率 / 模式 / 耗时 ┤
├ 指标带（只有终态才出现）                  ┤
├ 逐条结果（状态点 + 编号 + 名称 + 耗时 + 原因）┤
└ 无主动作按钮（只有返回）                   ┘
```

- 未终态**不渲染指标带**（通过率此时没有意义）
- 终态才拉一次结果；结果拉取失败单独给「重试加载结果」，不把整页打成失败
- 环境异常：顶部 `HintBanner(error)` + 通过率/P0 失败显示「—」
- 逐条行可点进 P5；`onboarding` 提示不伪造数据

### P5 用例结果详情

- 头：状态徽标 + 级别 + 名称 + 编号 + 耗时 + 步数
- 工具轨迹对比：期望段在上、实际段在下，标注「缺失 / 多余 / 参数不同 / 多余·只读」
- 最终回答：为空时明确写「没有产出最终回答」
- 可能原因与下一步：`suggestion` 直接展示
- 原始日志：默认折叠，展开后横向可滚、纵向限高 260dp
- 右上角分享（`Icons.Filled.Share`）

### P6 设置

- 服务地址输入框（`KeyboardType.Uri`，`imeAction = Done`）
- 「测试连接」按钮 + 三态结果（检测中 / 已连接 · N 条用例 / 失败 + 三类原因）
- 模型账户余额（`ok` / `insufficient` / `nokey` / `unknown` 四态，刷新按钮）
- 关于：版本号、默认地址说明、「模拟器用 10.0.2.2，真机用局域网 IP」

---

## 5. 交互与动效

| 场景 | 规格 |
|---|---|
| 骨架屏 | 透明度在 0.4↔1.0 间呼吸，周期 1.2s；系统「移除动画」（`Settings.Global.ANIMATOR_DURATION_SCALE == 0`）时完全静态 |
| 状态切换 | 200ms `Crossfade`；不使用共享元素动画（列表→详情的关联性已由编号建立） |
| 刷新 | `PullToRefreshBox` 自带指示器；静默刷新不显示骨架，只转顶部按钮 |
| 进度条 | `LinearProgressIndicator`，执行中 `info` 色，终态切 `primary` |
| 面板 | `ModalBottomSheet` 默认弹簧动画，不自定义时长 |
| 点击反馈 | 整行用 `Modifier.clickable` 的默认涟漪；不要自绘高亮 |

**不做**：页面转场自定义动画、列表进入时的逐行动画（每天要用很多次，动画会变成等待）。

---

## 6. 无障碍与适配

### 6.1 TalkBack

| 位置 | 朗读内容 |
|---|---|
| 用例行 | 「DE-01 搜索命中，核心功能，P0，写入笔记，12-22」+ value「已停用，不可执行」（停用时） |
| 指标格 | 「通过率 92%」；异常格 value「需要关注」 |
| 进度 | 「已完成 3 条，共 12 条」（不能读成「3 斜杠 12」） |
| 逐条结果 | 「DE-05 搜索命中，未通过，2.6 秒，缺少 1 个工具」 |
| 横幅 | 「该用例已停用，执行会被跳过。如需执行，请到 Web 端启用后再试。」 |
| 图标按钮 | 必须有 `contentDescription`（刷新、分享、清除筛选） |

- 所有可点元素 ≥ 48×48dp；行内小图标用 `Modifier.minimumInteractiveComponentSize()`
- 多字段行用 `mergeDescendants = true` 合并，避免逐字段滑过
- 不允许出现只有颜色、没有文字的状态表达

### 6.2 深色与字体

- 深色：`isSystemInDarkTheme()` 驱动，所有颜色走 theme 令牌；**关闭** Material You 动态取色（`dynamicColor = false`），否则品牌色会被壁纸改掉
- 字体缩放：支持到系统最大档；行内标签 `FlowRow`；不使用固定 `height`；`autoSize` 只用于数字格
- 边到边：`enableEdgeToEdge()`，`Scaffold` 消费 `WindowInsets`；底部动作栏要 `imePadding()`
- 返回：进度页返回不重复提交；详情页返回不清空列表状态

---

## 7. 与 iOS 原型的差异清单

| iOS 原型做法 | Android 做法 | 原因 |
|---|---|---|
| `TabView` 底部标签 | `NavigationBar` + Material 图标 | 平台惯例；图标语义相同 |
| 导航栏右侧「↻」刷新按钮 | `TopAppBar` actions 里的 `IconButton` | 一致，但位置遵循 M3 |
| `DisclosureGroup` 折叠日志 | `ExpandMore/ExpandLess` + `AnimatedVisibility` | M3 无同名组件 |
| `sheet` + `presentationDetents` | `ModalBottomSheet` + `skipPartiallyExpanded` | 平台惯例 |
| `alert` 弹窗 | `AlertDialog` | 平台惯例 |
| 行尾 chevron（iOS 列表默认） | **不显示**箭头，整行可点 | 原型 P1 行内无箭头；箭头会挤掉日期列 |
| 下拉刷新 | `PullToRefreshBox` | M3 标准组件 |
| 顶部安全区 | `WindowInsets.statusBars` | 边到边模式必须显式消费 |
| 系统字体缩放 | `sp` + 系统最大档 | 同语义，实现不同 |
| 无障碍合并 | `semantics(mergeDescendants = true)` | 对应 iOS 的 `.combine` |

---

## 8. 视觉验收清单（截图核对）

| # | 检查项 | 判定 |
|---|---|---|
| V1 | 浅色：P1 列表 12 条，行高 72dp，行内无截断 | 截图 |
| V2 | 深色：背景分层可辨，编号浅青可读，P0 徽标白字清晰 | 截图 |
| V3 | 字体最大档：筛选胶囊、编号、日期无截断、无重叠 | 截图 |
| V4 | P2 详情：四区块齐全，输入指令完整不截断 | 截图 |
| V5 | P2 停用态：顶部警告横幅 + 按钮禁用 + 下方原因 | 截图 |
| V6 | P4 执行中：进度条、当前用例名、无指标带 | 截图 |
| V7 | P4 终态：指标带四格 + 逐条结果 | 截图 |
| V8 | P4 环境异常：红色横幅 + 通过率/P0 失败显示「—」 | 截图（用 fixture 构造） |
| V9 | P5：五类差异各有一处样例 | 截图 |
| V10 | TalkBack：三条主路径能听到完整句子，不念图标名 | 录屏 |

---

## 9. 待定项

| # | 问题 | 建议 |
|---|---|---|
| U1 | 是否画一套 Android 高保真原型 | 先用本文规格 + M0 骨架对照 iOS 原型实现，M2 后按实际渲染再决定是否补原型 |
| U2 | App 图标与启动图 | MVP 用系统默认，M4 补一套单色墨青图标 |
| U3 | 是否引入 Material You 动态取色 | 不引入（品牌色优先，三端一致） |
| U4 | 平板与折叠屏 | 不做（与 PRD 不做项一致），只用 `maxWidth` 限制内容宽度 |

---

## 10. 版本记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-22 | 初稿：设计令牌（色/字/距/图标）、8 类组件规格、6 个页面规格、动效、无障碍、iOS→Android 差异清单、10 项视觉验收 |
