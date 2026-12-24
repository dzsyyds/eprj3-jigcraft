# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

电子硬件工程师、创客开发者与小批量产测工程师。他们在使用 **嘉立创EDA**（EasyEDA）专业版完成 PCB 布局布线后，需要在同一桌面工作流内完成机械与接口前置审计、DFT 弹簧探针针床规划、多联拼板产测准备、主题异形外壳与翻模模具生成、原生 `.epcb2` 3D 外壳编译以及 AI 概念 3D 网格工程化分壳。

## Product Purpose

**JigCraft 智治** 将 ECAD（PCB 电气与封装数据）直接编译为可制造的 MCAD 产物（DFT 针床治具、多联拼板产测包、参数化外壳/模具、混合 B-Rep STEP 与原生 `.epcb2` 3D 外壳），并把 3D 干涉门禁与拔模角倒扣检查前移到打样之前。

## Positioning

不依赖手工二次建模或猜尺寸：直接读取嘉立创EDA实时 PCB 快照，在一次闭环里输出 0-DRC 镜像底板数据、2D 镜像核验 SVG、水密可打印外壳 STL、SolidWorks/STEP 装配体、拔模热力图与产测脚本，并在机械审计发现冲突时联动 EDA 画布交叉高亮缩放定位。

## Operating Context

- 运行环境：嘉立创EDA专业版 V4 桌面端内置 IFrame 协同面板（`eda-extension/iframe/panel.html`，默认窗口 `980×720`，兼容 `≤640px` 窄侧栏）以及独立浏览器预览调试。
- 通信模式：通过本地环回 HTTP 桥接 `127.0.0.1:18765`（兼容 `Transfer-Encoding: chunked`）调用 Python 引擎（`src/jigcraft/bridge_server.py`）。
- 视觉基调：已确认跟随嘉立创EDA浅色工程台面作为默认主题，并提供低眩光深色工程切换。

## Capabilities and Constraints

- 6 大工作区全部接入面板：
  1. **机械审计**：板框、包络重叠、接口朝向、定位孔检查，严重度筛选与画布交叉高亮定位。
  2. **单板针床 (DFT) + 0-DRC 测试底板**：P100/P75/P50 探针规划、2D 镜像核验 SVG 预览、3D 交互式夹具预览、一键在嘉立创EDA非破坏性新建 1:1 镜像测试底板 PCB (`JigCarrier_*`) 并跑 DRC、SolidWorks 包 / `pinout.json` / `test_runner.py` / `report.html`。
  3. **拼板产测 (Panel DFT)**：可配行列数、间距与工艺边宽，生成拼板镜像 SVG、全局探针总数与分槽产测包。
  4. **外壳与翻模 + 原生 `.epcb2`**：支持 **自由定制真 CAD 积木 (`custom`)**（一句话中英文解析填表、5 种基体形状含斜面桌面台、4 种挂载附件、4 种装饰积木、自定义屏幕开窗、顶盖凹刻文字）及 robot/handheld/puck 主题、紧固结构（pin/m2_insert/m3_screw/snap_fit）、散热栅格、LED 导光窗、两片式模具（solid/hollow、silicone/rigid）、自动优化分型 Z、拔模角热力图，以及嘉立创原生 `.epcb2` 3D 外壳（T&B / DRAWER）生成与真机校验。
  5. **AI 3D 塑壳 + `build123d` 代码自愈**：支持本地 `.glb/.gltf/.stl/.obj/.3mf` 网格与参考概念图**拖拽/点击上传**、Z 轴旋转与缩放倍率、replay / Hunyuan HTTP·Tripo·Meshy 接入、自动修补水密、导出混合 B-Rep STEP 与拔模分析；并内置 **`build123d` 受限沙箱与自愈闭环**（AST 白名单 + 子进程硬超时、`outer_solid` 外廓嫁接、3D 干涉红区高亮、多轮 Unified Diff 与体积/干涉 Δ 对比）。
  6. **ECAD ↔ MCAD DXF 双向同步**：拖拽上传改版 `.dxf`，输出板宽/板高变化、安装孔增删移、焊盘净距违规列表（点击直接在嘉立创EDA画布交叉高亮定位）、可选重生成 3D 夹具与交互预览，并可一键写入新建克隆 PCB 并跑 DRC。
- 交互约束：离线打包 Three.js (`viewer3d.bundle.js`, zero external CDN) 提供真交互式 3D 视口（鼠标旋转/缩放/平移、爆炸图滑块、Z/X 实时剖切面、零件显隐与线框、浅/深色主题同步），并保留原生 `<dialog closedby="any">` 高清灯箱放大（支持全屏 3D 交互）与 WebGL 不可用时的 4 视图 PNG 自动回退。
- 禁止事项：严禁用系统彩色 Emoji 充当功能图标；严禁伪造未执行的校验结果或上传未完结数据。

## Evidence on Hand

- 后端引擎：`src/jigcraft/bridge_server.py`、`src/jigcraft/cli.py`、`src/jigcraft/mcp_server.py`
- 实机测试与回归报告：`docs/TEST_VERIFICATION_REPORT.md`
- 真实 AI 样本：`examples/tc06_ai_prompt_enclosure/raw_ai_shell.glb`

## Product Principles

1. **工程事实优先**：顶栏实时展示当前板卡尺寸、器件/焊盘/过孔/网络遥测与桥接连通态。
2. **一屏聚焦单任务**：按 5 大工程工作流拆分侧栏导航，仅展示当前任务必要参数，把空间留给预览画布与审计列表。
3. **可放大核验**：任何 SVG/PNG 工程图都能一键进入高清灯箱细节审查。
4. **交付透明闭环**：所有生成产物（STEP/STL/SVG/EPCB2/HTML/PY）列明路径与大小，支持一键复制路径。
