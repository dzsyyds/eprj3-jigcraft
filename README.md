# eprj3-jigcraft（智治）

[![CI](https://github.com/dzsyyds/eprj3-jigcraft/actions/workflows/ci.yml/badge.svg)](https://github.com/dzsyyds/eprj3-jigcraft/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dzsyyds/eprj3-jigcraft/blob/master/notebooks/ai_prompt_to_enclosure_colab.ipynb)

> **#嘉立创EDA AI生态热身赛** · 工具生态赛道（EDA `.eext` v0.7.0 伴侣插件 / 离线 Three.js 3D 视口 + 干涉红区高亮 / `build123d` 受限沙箱与自愈闭环 / CLI / Python SDK / 13-Tool MCP Server）

面向 **嘉立创EDA专业版（`lceda-pro`）** 的确定性 DFT 针床测试治具与板壳机电协同编译引擎：读取任意 `.eprj3` 工程或在线会话，自动求解 Pogo-Pin 针床探针布局，一键生成 1:1 可打板测试底板 PCB（0 DRC）、可发三维猴打印与导入 SolidWorks 的 B-Rep 3D 夹具/外壳（STEP / STL / 3MF + VBA 宏 + 1:1 DXF）、独立交互式 HTML 验收报告与产测脚本模板，并支持结构改版 DXF 反向同步回 PCB。

---

## 核心架构与数据流

```text
  [lceda-pro CLI / .eprj3]
             │  (extract)
             ▼
        dut_ir.json  ──(规范化 mm 几何 + 焊盘/过孔 + 网表 + 器件高度)
             │  (plan)
             ▼
      probe_plan.json + overlay.svg  ──(DFT 探针求解 + 间距碰撞/无露铜诊断)
             │
             ├──► [gen-pcb]   1:1 镜像针床底板 PCB (自动布线 + 0 DRC)
             ├──► [gen-3d]    build123d 水密夹具/外壳 (STEP/STL/3MF + SolidWorks 包 + 0 干涉)
             ├──► [gen-form]  参数化主题壳体 (robot/handheld/puck/custom) / 外部网格抽壳 + 两片式翻模模具
             ├──► [gen-shell] 嘉立创EDA原生 .epcb2 3D 外壳 (SHELL/CREASE/SHELL_ENTITY + format validate)
             ├──► [sync-dxf]  结构改版 DXF ──► 净距校验 + 反向更新 PCB 板框/安装孔 + 重生成 3D
             └──► [report]    自包含单文件 report.html + pinout.json + 产线 test_runner.py
```

---

## 快速上手

### 1. 环境准备

- Python `>= 3.10`
- 嘉立创EDA专业版桌面客户端 `>= 4.1.70`（实测 `lceda-pro 4.1.128.eafc08c8`）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 常用 CLI 命令

```powershell
# 环境与 CLI 连通性体检
jigcraft doctor

# 一键端到端流水线（提取/加载 IR -> DFT 规划 -> SVG -> 3D/SW -> HTML 报告 & 产测脚本）
jigcraft run-all examples/tc02_esp32_sensor_node/dut_ir.json -o out_tc02 --enclosure-mode

# 分步执行（支持在线 lceda-pro 实时同步与生成真实底板 PCB）
jigcraft extract --project-uuid <UUID> -o dut_ir.json
jigcraft plan dut_ir.json -o probe_plan.json --svg overlay.svg --probe-type P75
jigcraft gen-pcb dut_ir.json probe_plan.json -o carrier_report.json
jigcraft gen-3d dut_ir.json probe_plan.json -o cad_out --enclosure-mode
jigcraft gen-form dut_ir.json -o form_out --style robot --fastener m2_insert --vent-grille --auto-parting-z --mold --mold-target top --mold-mode hollow
jigcraft gen-form dut_ir.json -o form_custom_out --style custom --fastener m2_insert
jigcraft draft-check examples/tc06_ai_prompt_enclosure/raw_ai_shell.glb -o draft_out
jigcraft ai-shell dut_ir.json --provider replay --mesh examples/tc06_ai_prompt_enclosure/raw_ai_shell.glb --mesh-up-axis y --auto-repair-mesh --fastener snap_fit --hybrid-step --mold -o ai_shell_out
jigcraft ai-codegen dut_ir.json --prompt "八角工业盒，带顶部视窗" --graft-outer --simulate-clash -o codegen_out
jigcraft panel-dft dut_ir.json --cols 2 --rows 2 -o panel_out
jigcraft serve --port 18765
jigcraft gen-shell dut_ir.json --probe-plan probe_plan.json -o native_shell.epcb2 --validate
jigcraft report dut_ir.json probe_plan.json -o report_out --carrier-report carrier_report.json --cad-dir cad_out --overlay-svg overlay.svg

# ECAD <-> MCAD DXF 反向同步
jigcraft sync-dxf dut_ir.json modified_layout.dxf -o sync_out
```

### 3. 嘉立创 EDA 专业版伴侣插件（`eda-extension/`）

提供原生可导入扩展包 `eda-extension/build/dist/eprj3-jigcraft-companion_v0.7.0.eext`（在 EDA 客户端内通过 `高级 -> 扩展管理器... -> 导入` 加载，并勾选「允许外部交互」），在 PCB 顶部菜单新增 **JigCraft 智治**：
- **打开智治协同面板 (6 大工程工作台 + 离线 Three.js 3D 视口 + `build123d` 代码自愈)**：通过 `eda.sys_IFrame.openIFrame` 打开内置工作台（默认浅色工程主题并支持深色切换、兼容 `≤640px` 窄侧栏），完整覆盖机械审计与画布交叉高亮定位、单板针床 (DFT) + 一键新建 1:1 镜像 0-DRC 测试底板 PCB、多联拼板产测 (Panel DFT)、自由定制真 CAD 积木 (`custom`)/预设主题外壳与翻模模具 + 原生 `.epcb2` 3D 外壳、AI 3D 塑壳（拖拽上传 `.glb/.gltf/.stl/.obj/.3mf` 与概念图、Z 轴旋转/缩放，并内置 **受限 `build123d` 代码自愈工作台**：AST 白名单 + 独立子进程硬超时、`outer_solid` 外廓嫁接、3D 干涉红区高亮 `clash_overlay.stl`、多轮 Unified Diff 与 Δ 指标对比），以及 **ECAD ↔ MCAD DXF 双向同步**；内置离线打包 Three.js (`viewer3d.bundle.js`) 支持 **旋转/缩放/平移、爆炸图滑块、Z/X 实时剖切面、零件显隐与线框、全屏 3D 灯箱**，以及 `/ui` 本地热加载壳；
- **一键机械审计 / 一键生成异形外壳 (本地桥接)**：通过 `eda.sys_ClientUrl.request` 直连本地 `jigcraft serve`（仅监听 `127.0.0.1:18765`），自动调用 `doCrossProbeSelect` 高亮风险器件并弹窗回显结论；
- **导出 PCB 治具快照 (JSON)**：导出 `<project>_jigcraft_snapshot.json`，可直接通过 `jigcraft extract --eprj3 <snapshot>.json -o dut_ir.json` 消费；
- **导出 3D 器件高度模型 (OBJ)**：导出 `<project>_components.obj`，搭配 `--obj-3d` 提取真实器件高度；
- **产线测试脚本多后端**：`report` 生成的 `test_runner.py` 支持 `--backend dry-run`（含 `--inject-fault short|voltage`）、`--backend serial --port COMx` 与 `--backend pyvisa --visa-resource USB0::...`。

### 4. MCP Server 配置（Claude Desktop / Cursor / Antigravity）

```json
{
  "mcpServers": {
    "eprj3-jigcraft": {
      "command": "C:/Users/dzs/Desktop/12345/eprj3-jigcraft/.venv/Scripts/python.exe",
      "args": ["-m", "jigcraft.mcp_server"]
    }
  }
}
```

暴露 13 个标准化工具：`extract_dut`、`plan_probes_tool`、`generate_carrier_pcb_tool`、`generate_3d_jig_tool`、`generate_native_shell_tool`、`generate_form_shell_tool`、`generate_ai_shell_tool`、`generate_panel_dft_tool`、`parse_recipe_tool`、`sync_dxf_tool`、`build_report_tool`、`run_build123d_sandbox_tool`、`generate_ai_codegen_shell_tool`（双 MCP / Colab T4 工作流详见 [docs/MCP_AI_MESH_WORKFLOW.md](./docs/MCP_AI_MESH_WORKFLOW.md)）。

---

## 核心目标与验收矩阵（G1–G6）

| 编号 | 核心目标模块 | 权重 | 量化验收指标 | 状态 |
|---|---|---|---|---|
| **G1** | `.eprj3` / CLI 几何与网表抽取引擎 | 15% | 解析矩形/圆角/异形板，准确输出 `dut_ir.json` | 已通过 |
| **G2** | 确定性 DFT 探针规划与异常处理 | 20% | 满足 P100/P75/P50 间距约束；冲突自动切换备选/降级或输出结构化错误码与建议坐标 | 已通过 |
| **G3** | 1:1 针床测试底板 PCB 自动生成 | 25% | 镜像误差 `< 0.01 mm`、布通率 `100%`、`PCB_Drc` 违规数 `0` | 已通过 |
| **G4** | 参数化 3D 夹具与外壳 B-Rep 生成 | 20% | `build123d` 输出标准 STEP / 水密 STL / 3MF，3D 布尔干涉体积 `0.00 mm³` | 已通过 |
| **G5** | ECAD↔MCAD 反向同步与产测验收包 | 10% | DXF 反向更新 + 净距校验 + HTML 验收报告 + SolidWorks 包 + 产测脚本 | 已通过 |
| **G6** | CLI + MCP 封装与多案例端到端复现 | 10% | 6 个完整用例（4 正常 + 2 异常）全通过 + `pytest` **111/111** 通过（`v0.5.0` 双引擎自由定制/拖拽上传/热加载、相邻按键镜像双悬臂与 `mode=Mode.PRIVATE` 布尔隔离修复、11 工具 MCP）+ **16 块** GitHub/OSHWHub 开源硬件压测 + TC-06 Colab T4 `Hunyuan3D-2mini` 实测全通 | 已通过 |

## 效果演示与交互工作台

![eprj3-jigcraft 演示预览](./demo/demo_preview.gif)

- **交互式 3D/2D 演示工作台**：直接用浏览器打开 [demo/showcase.html](./demo/showcase.html)（内置 WebGL 1.0 爆炸视图、2D 镜像 SVG、4 视图渲染图、全部 `TC-01~TC-05` 与 11 块 GitHub 开源硬件数据，零外部 CDN 依赖）。
- **1080p 演示视频**：[demo/eprj3_jigcraft_demo.mp4](./demo/eprj3_jigcraft_demo.mp4)（48s · `1920×1080 @ 30fps`，涵盖全流程 3D 旋转拆解、异常拦截闭环与 11 块开源板压测）。
- **一键复现全部测试与演示**：
  ```powershell
  .\.venv\Scripts\python.exe scripts/run_full_demo.py
  ```

![演示视频分镜总览](./demo/demo_storyboard.png)
![11块开源硬件压测图谱](./demo/oshw_gallery.png)

### 异形外壳 / 翻模模具与 PrusaSlicer 2.9.8 实测截图

| 场景 | 4 视图工程预览（Z-buffer + 独立核验） | PrusaSlicer 2.9.8 真实切片刀路图 |
|---|---|---|
| **参数化机器人壳 (`robot`)** | ![机器人壳预览](./demo/form_robot_preview.png) | ![PrusaSlicer 机器人壳切片](./demo/prusaslicer_gcode_robot.png) |
| **外部网格抽壳 + 两片式模具** | ![外部网格与模具预览](./demo/form_mesh_mold_preview.png) | ![PrusaSlicer 外部网格切片](./demo/prusaslicer_gcode_mesh.png) |
| **刚性两片式模具（含浇口/排气孔）** | — | ![PrusaSlicer 两片式模具切片](./demo/prusaslicer_gcode_mold.png) |
| **TC-06 Colab T4 `Hunyuan3D-2mini` AI 壳 + 硅胶模具** | ![TC-06 AI 外壳预览](./demo/ai_prompt_enclosure_preview.png) | ![PrusaSlicer AI 外壳切片](./demo/prusaslicer_gcode_ai_shell.png) |
| **P0-1 / P1-1：M2 热熔螺母 + 散热栅格 & 拔模角热力图** | ![M2 热熔螺母与散热栅格外壳](./demo/form_robot_m2_preview.png) | ![TC-06 拔模角与倒扣热力图](./demo/draft_heatmap_ai_shell.png) |

## 测试案例矩阵（6 个完整用例）

| 样例 ID | 类型 | 场景说明 | 实测结果 |
|---|---|---|---|
| **TC-01** | 正常 | `555-breathing-led`（45.77×32.00mm 圆角无安装孔锂电板） | 4/4 探针命中、`JigCarrier_555-breathing-led` 100% 布通 + **0 DRC**、3D 干涉 **0.000 mm³**、干跑 `4/4 PASS` |
| **TC-02** | 正常 | `esp32-sensor-node`（50×40mm 4×M2.2 安装孔 + Type-C + 烧录口双面板） | `mounting_holes` 定位、10/10 探针命中、外壳模式 3D 干涉 **0.000 mm³**、干跑 `12/12 PASS` |
| **TC-03** | 正常/逆向 | `ecad-mcad-roundtrip`（DXF 右边缘内缩 4.0mm + 安装孔偏移 +1.5mm） | 精准检出 `ΔW=-4.00mm`、孔变更与 `TP10 (SCL)` 板边净距违规 `-0.40 mm`，并重生成 3D (`0.000 mm³`) |
| **TC-04** | 异常 | `dense-conflict-board`（1.1mm 间距冲突 + 顶层无露铜网络） | 精准拦截 `NO_EXPOSED_BOTTOM_PAD` 与 `PITCH_CONFLICT`，`--allow-downgrade` 自动降级 `P50` |
| **TC-05** | 异常 | `missing-3d-and-height-clash`（缺 3D 模型回退高度表 + 低内腔干涉） | 检出 `J1` (`16.39 mm³`) 与 `J2` (`22.79 mm³`) 干涉并给出抬高 `>= +3.50 mm` 建议，修正后归零 |
| **TC-06** | 正常/AI | `ai-prompt-enclosure`（Colab Tesla T4 `Hunyuan3D-2mini` Shape-Only `97.62s` / `4442.4 MB` VRAM / `8,000` 面水密 `.glb`） | SHA-256 `918502c9…` 校验一致、`jigcraft ai-shell` 装板干涉 **`0.0000 mm³`**、PrusaSlicer 2.9.8 **`4/4 PASS` 零修复** |

详见 [ACCEPTANCE.md](./ACCEPTANCE.md)。
