# 更新日志 (Changelog)

本文件记录 `JigCraft 智治 · 嘉立创EDA专业版伴侣扩展` (`eprj3-jigcraft-companion`) 的主要版本演进。

## [0.7.0] - 2026-12-27

### 新增
- **AI 异形外壳受限沙箱**：接入 `build123d` AST 白名单受限代码沙箱，支持多轮干涉自愈与 Diff 对比。
- **外廓嫁接与两片式翻模**：支持外部 3D 网格/造型与 PCB 轮廓精确嫁接，并生成 Core & Cavity 两片式翻模。
- **3D 干涉红区高亮**：在离线 Three.js 3D 视口中叠加显示外壳与器件/焊盘的红区干涉体。
- **扩展广场上架合规改造**：新增原创 `1:1` 图标、`64:27` 横幅与 4 板实机演示图，分类调整为 `["PCB", "Project"]`，补齐 `README.md` 与 `CHANGELOG.md`。

### 修复
- **嘉立创EDA V4.1.128 实机底板建板修复**：修正 `RECT` 焊盘外形为 4 元组 `['RECT', 67, 67, 0]`；自动布线切换为 `eda.pcb_Document.autoRouting()` 并在布线与 DRC 前后执行 `save()`；无孔焊盘 `hole` 参数改为 `null`。4 块真实工程实测全部 `100%` 布通且 DRC `0` 违规。
- **桥接参数校验 400 JSON**：`bridge_server.py` 捕获 Pydantic `ValidationError` 等校验异常并返回结构化 `HTTP 400 JSON`，杜绝 `RemoteDisconnected`。
- **界面与字体优化**：修复窄面板标签页排版、底板选择器、`ResizeObserver` 自适应与中文渲染字体。

## [0.6.0] - 2026-12-26

### 新增
- **离线 Three.js 3D 视口**：内置 `viewer3d.bundle.js`，断网环境下即可旋转/缩放预览装配体。
- **0-DRC 镜像测试底板规划**：支持从当前 PCB 一键生成 `JigCarrier_*` 针床测试底板。
- **DXF 双向同步标签页**：支持导入 DXF 进行板框偏移与器件净距冲突检测。

## [0.5.0] - 2026-12-25

### 新增
- **双引擎自由定制外壳**：新增自定义 CAD 配方解析器与拖拽上传 3D 网格功能。
- **本地 `/ui` 热更新壳层**：减少调试期重复导入 `.eext` 的操作成本。
- **MCP 同步**：同步更新 10-Tool MCP Server 与相关文档，修复相邻按键与斜坡 `BuildPart` 隔离问题。

## [0.4.0] - 2026-12-24

### 新增
- **五大模块协同工作台**：升级面板 UI 为 5 大功能模块，新增浅色 / 深色主题切换与图片灯箱预览。
- **V4 通信稳定性增强**：支持解码嘉立创EDA V4 的 `Transfer-Encoding: chunked` POST 请求，并补充独立焊盘采集与 `.zip` 3D 模型导出提示。

## [0.3.0] - 2026-12-22

### 新增
- **内嵌 `SYS_IFrame` 协同面板**：新增 `openWorkbench` 菜单，支持机械审计结果列表与 `doCrossProbeSelect` / `zoomToSelectedPrimitives` 交叉高亮定位。
- **单板与拼板 DFT 能力**：新增紧固件方案、拔模热力图、混合 STEP 导出与拼板 DFT 针床规划。

## [0.1.0] - 2026-12-20

### 新增
- 首个可导入嘉立创EDA专业版的伴侣扩展 `.eext` 原型，支持一键导出标准 PCB 快照 JSON、导出 3D OBJ 器件模型及生成 CLI 命令。
