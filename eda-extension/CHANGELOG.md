# 更新日志 (Changelog)

本文件记录 `JigCraft 智治 · 嘉立创EDA专业版伴侣扩展` (`eprj3-jigcraft-companion`) 的主要版本演进。

## [0.9.5] - 2026-12-30

### 新增与升级
- **3D 交互视口双模式 PBR 分色 GLB 升级**：`viewer3d.ts` 新增 `GLTFLoader` 与 `STLLoader` 双格式支持，自动将嘉立创EDA导出的真实 3D OBJ+MTL/ZIP 模型按坐标系（Y-up/Z-up）与单位（`mil/m/cm/mm`）自动对齐转为分色 PBR `.glb`，告别单色纯绿 PCB 预览。
- **半透明「安全包络」图层与前端 3D 缓存**：新增默认隐藏的「安全包络」芯片开关（可按需叠加以核对器件净空），工作台顶部新增默认开启并持久化的「真实 3D 器件」开关与 `get3DFile` 前端缓存。
- **离线/无 3D 模型与多板叠层语义分色回退**：无真实 3D 模型时自动生成多色 PBR PCB 与器件包络 GLB（绿/蓝/黑/紫/酒红阻焊分层、金色安装孔环与 IC/接插件/电容/LED 语义分色），多板叠层每层独立输出分色 `.glb`。

## [0.9.4] - 2026-12-30

### 文档与发布
- **版本文案与横幅图同步**：同步更新 `README.md`、内嵌横幅图 `images/banner.jpg`、`about()` 说明与本更新日志至 **`v0.9.4`**，补齐 `v0.9.1`~`v0.9.4` 变更记录（扩展市场 `extension.json` 继续保持无 `banner` 配置以确保白底详情头部清晰无冲突）。

## [0.9.3] - 2026-12-29

### 修复
- **扩展市场合规**：移除 `extension.json` 中的 `banner` 字段（解决市场头部背景色调与扩展名文字冲突），重新通过审核并上架。

## [0.9.2] - 2026-12-29

### 新增
- **真实器件层高自动提取（模块 A）**：支持读取立创 `otherProperty` 机械属性、`LIB_Device.getByLcscIds` 批量补全、3D 模型标题、参数化封装尺寸（`-Hxx` / `LxWxH` / `DxH` / 直弯插排针）以及嘉立创EDA V4 `get3DFile` 返回的 ZIP 自动解压与板面 Z 基准正反净高解析；增加整板合并网格防误匹配守卫。
- **本地器件层高记忆库闭环（模块 B）**：新增 `~/.jigcraft/height_catalog.json` 原子化记忆库与 `/api/height-catalog` 接口，审计页新增来源统计标签、位号定位、`背面伸出(mm)` 输入与跨工程自动复用。
- **多板叠层精度升级（模块 C）**：加入通孔器件背面焊脚伸出网格防撞检测、公差堆叠瓶颈公式、板间互联定高（如 2.54 排针+排母 11mm）及「采纳铜柱」一键对齐互联推荐高度。

## [0.9.1] - 2026-12-29

### 优化
- **精简三合一工作台导航**：将多板叠层并入「外壳设计」子视图，优化单板演示加载、目录一键打开与异步任务体验。

## [0.9.0] - 2026-12-28

### 新增
- **多板叠层装配 MVP（Multi-Board Stackup）**：支持同轴平行叠层（Sandwich）、错位阶梯子板（Mezzanine）与上下盖分装（Clamshell）。
- **自动安装孔配对与板间防撞检测**：内置 `AssemblyIR` 与 2D 刚体安装孔自动匹配算法（支持旋转与 `flip_180` 翻转），自动检查下板顶面器件、上板底面器件与板体净空，输出 `min_safe_standoff_mm` 与推荐标准铜柱规格。
- **多板水密外壳、分层爆炸图与铜柱 BOM**：基于 `manifold3d` 生成联合避让内腔、阶梯底柱/上盖压柱、按各板真实 Z 高度开侧窗/顶窗，输出 `multiboard_exploded_view.png`、`multiboard_preview.png` 及含双通六角铜柱分组清单的 `mechanical_bom.md/.csv`。
- **工作台「多板叠层」标签页**：支持加入当前 PCB、扫描当前工程全部 PCB、导入多份快照 JSON、一键加载演示双板、板间防撞体检、一键采纳推荐铜柱、异步生成多板外壳及离线 Three.js 分层交互预览。

## [0.8.0] - 2026-12-28

### 新增
- **版本握手与 426 门禁**：`/ui/meta` 与 `/health` 暴露 `api_version` 与 `min_extension_version`；扩展端请求携带 `X-JigCraft-Ext-Version`，不兼容旧版返回结构化 `HTTP 426` 并展示升级引导横幅。
- **异步任务引擎 (`JobManager`)**：新增 `/api/jobs`（`max_workers=2`）、SSE 实时流（`/api/jobs/{id}/events` + 轮询兜底）、真实子进程取消（`/api/jobs/{id}/cancel`）与持久化历史记录（`jobs_index.json`）；面板新增进度条、取消按钮与历史任务抽屉（含缩略图与「从此轮微调」）。
- **缺失 3D 高度审计与交互覆写表**：审计结果输出 `uncertain_components`，面板支持按器件编辑高度与避让策略（`avoid` / `top_cutout` / `side_slot` / `no_snap`）并按工程持久化。
- **复杂板形与 `manifold3d` 极速引擎**：支持带内镂空 `cutouts_mm` 与弦高 ≤0.1mm 圆弧细分、双面器件与语义避让；`ai-shell` 默认走 `manifold3d` 水密布尔（`export_step` 按需开启）。
- **产线级外壳结构特征（全部默认关闭）**：支持散热格栅（百叶/蜂窝）、LED 导光柱遮光筒、顶盖文字/SVG 凹刻、可拆滑轨电池仓盖、ISO 3601 O-Ring 密封槽（默认 1.5mm / 20% 压紧率），并自动产出 `exploded_view.png` 与 `mechanical_bom.md/.csv`。
- **`ai-codegen` 参数化积木库与视觉反思**：新增 6 个稳健 `primitives` 积木函数与 6 套免 API Key 预设模板，并支持按需勾选 OpenAI 兼容多模态视觉反思。
- **测试底板增强与一键制造包**：支持 `0.8mm` 电源粗线、`GND` 底层铺铜、差分对邻脚标注、4 种引出模板（2.54 排母 / XH2.54 / Type-C / BNC 香蕉柱）与一键调用 `lceda-pro` CLI 导出 `carrier_fab_pack.zip`（Gerber + 钻孔 + BOM + 贴片坐标）。

## [0.7.1] - 2026-12-28

### 安全加固
- **`build123d` 沙箱加固 (SA-01)**：使用只读白名单代理 `_SafeModuleProxy` 替代原始 `build123d`/`math` 模块，拦截子模块、I/O 函数与私有槽位访问；隔离沙箱环境变量与临时/Home 目录。
- **桥接与出站 HTTP 防护 (SA-02 / SA-06)**：新增 `net_guard.py` 统一校验协议与 IP（屏蔽元数据/私网/环回）、跨源重定向剥离认证头并限制响应大小；桥接服务启用 `Host`/`Origin` 校验、移除通配 CORS、强制 JSON `Content-Type`、限制请求体上限、约束 `output_dir` 并禁用服务端任意 `mesh_path`。
- **扩展端收紧 (SA-03)**：热加载改为显式 `?dev_hot=1` 开启，移除远程 `/ui/viewer3d.js` + `new Function` 执行，改用本地 `./viewer3d.bundle.js`；开发 WebSocket 服务绑定 `127.0.0.1`。
- **产物转义与防误删 (SA-04 / SA-05 / SA-06)**：转义 SolidWorks VBA、测试脚本 docstring、HTML 内联 JSON 与 CSV 公式字符；`eda_cli` 限定可执行文件名白名单并从 MCP 工具参数移除；建板/同步前增加 `REFUSE_DELETE_DUT_PCB` 保护；`.epro`/`.epro2` ZIP 解压增加条目数与大小上限。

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
