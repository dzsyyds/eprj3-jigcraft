# Design System — JigCraft 智治 v0.5.0 协同工作台

## Surface Mode & Visual Thesis
- **Mode**: `Operate`（嵌入嘉立创EDA专业版 V4 桌面的工程协同与产测工作台）。
- **Theme**: 浅色工程风默认（贴合嘉立创EDA专业版桌面工作台层次），提供一键低眩光深色切换（`data-theme="light" | "dark"`）。
- **Topology**: 顶栏板卡遥测条（`46px`） + 左侧窄导航 Rail（5 大工程模块，`162px`，`≤640px` 自动切顶部横向可滚 Tab 条） + 主容器查询双栏区（参数卡 `274px` + CAD 预览画布） + 底部紧凑交付物清单条。

## Color Tokens

| Token | Light (`default`) | Dark (`data-theme="dark"`) | Usage |
|---|---|---|---|
| `--bg-app` | `#f3f5f8` | `#14181f` | 工作区主背景 |
| `--bg-surface` | `#ffffff` | `#1b212b` | 顶栏、底栏、卡片与灯箱表层 |
| `--bg-rail` | `#edf1f6` | `#11151c` | 左侧模块导航栏 |
| `--bg-subtle` | `#f7f9fc` | `#202733` | 控件背景、KPI 块、审计条目 |
| `--bg-canvas` | `#f0f3f7` | `#12171e` | 工程图预览画布底色 |
| `--border` | `#d4dce6` | `#2c3646` | 发丝边框与分隔线 |
| `--text` | `#182230` | `#e5ecf4` | 主文本与数值 |
| `--text-secondary` | `#4e5d72` | `#aab6c7` | 描述文字与字段标签 |
| `--accent` | `#1d6ce0` | `#4c94ff` | 主交互蓝、激活 Tab 与按钮 |
| `--ok` | `#15803d` | `#4ade80` | PASS / 在线状态 |
| `--warn` | `#b45309` | `#fbbf24` | 警告 / 自动修补状态 |
| `--err` | `#c81e1e` | `#f87171` | FAIL / 错误 / 离线状态 |

## Typography & Iconography
- UI 字体：`-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif`（正文 `12.5px`，面板主标题 `17px / 600`，分组标题 `12.5px / 600`，字段标签 `11.5px`）。
- 数值与工程数据：`font-variant-numeric: tabular-nums`；仅坐标、尺寸、文件路径、版本号使用等宽字体（`.mono`）。
- 图标系统：统一 `1.75px` 描边线性 SVG，严禁彩色 Emoji 充当功能图标。

## Key Components & Accessibility
- **Tabs**: 左侧导航采用语义化 `role="tablist"` / `role="tab"` / `aria-selected` + roving tabindex 键盘导航，面板使用 `role="tabpanel"` 与 `hidden`。
- **Responsive Layout**: 主工作区声明 `container-type: inline-size`；`≥650px` 双栏并排，`≤640px` 切换单栏与横向可滚 Tab 条，全层级带 `min-width: 0` 防止水平溢出。
- **Lightbox Modal**: 点击 4 视图预览、拔模热力图、2D/拼板镜像 SVG 触发原生 `<dialog id="lightboxDialog" closedby="any">`，支持「适配窗口 / 原始大小 (100%)」切换、`Esc` 与点外部轻退（含不支持 `closedby` 时的 `pointerdown/pointerup` 回退）。
- **Custom Recipe & Upload Controls (v0.5.0)**: 「外壳与翻模」内嵌一句话解析条（`.recipe-bar`）与按需展开的自由积木表单（`.custom-section`）；「AI 3D 塑壳」提供统一虚线拖拽上传框（`.dropzone`）支持本地 3D 模型与概念图直传。
- **Verification**: `impeccable detect --json eda-extension/iframe/panel.html` 返回 `[]`（0 告警）；5 视口无头 Edge 实测截图已审阅归档。
