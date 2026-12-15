# eprj3-jigcraft（智治）

> **#嘉立创EDA AI生态热身赛** · 工具生态赛道（CLI / Python SDK / MCP Server）

面向 **嘉立创EDA专业版（`lceda-pro`）** 的确定性 DFT 针床测试治具与板壳机电协同编译引擎：读取任意 `.eprj3` 工程，自动求解 Pogo-Pin 针床探针布局，一键生成 1:1 可打板测试底板 PCB（0 DRC）、可发三维猴打印与导入 SolidWorks 的 B-Rep 3D 夹具/外壳（STEP / STL / 3MF）、产测脚本与 3D 干涉验收报告，并支持结构改版 DXF 反向同步回 PCB。

---

## 核心架构与数据流

```text
  [lceda-pro CLI / .eprj3]
             │  (extract)
             ▼
        dut_ir.json  ──(规范化 mm 几何 + 焊盘/过孔 + 网表 + 器件高度)
             │  (plan)
             ▼
      probe_plan.json + overlay_verify.svg  ──(DFT 探针求解 + 间距碰撞/无露铜诊断)
             │
             ├──► [gen-pcb]  1:1 镜像针床底板 PCB (自动布线 + 0 DRC + format validate)
             ├──► [gen-3d]   build123d 水密夹具/外壳 (STEP / STL / SolidWorks VBA 宏 + 0 干涉)
             └──► [sync-dxf] 结构改版 DXF ──► 反向更新 PCB 板框/安装孔 + 重跑 DRC
```

## 快速上手

### 1. 环境准备

- Python `>= 3.10`
- 嘉立创EDA专业版桌面客户端 `>= 4.1.70`（实测 `lceda-pro 4.1.128`）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 常用命令

```powershell
# 环境与 CLI 连通性体检
jigcraft doctor

# 从当前打开的嘉立创EDA工程或 .eprj3 抽取标准化中间模型
jigcraft extract --project-uuid <UUID> -o dut_ir.json
jigcraft extract --eprj3 path/to/project.eprj3 -o dut_ir.json

# 求解 DFT Pogo-Pin 探针布局并生成 2D 镜像核验 SVG
jigcraft plan dut_ir.json -o probe_plan.json --svg overlay_verify.svg --probe-type P75
```

---

## 核心目标与验收矩阵（G1–G6）

| 编号 | 核心目标模块 | 权重 | 量化验收指标 |
|---|---|---|---|
| **G1** | `.eprj3` / CLI 几何与网表抽取引擎 | 15% | 解析矩形/圆角/异形板，准确输出 `dut_ir.json` |
| **G2** | 确定性 DFT 探针规划与异常处理 | 20% | 满足 P100/P75/P50 间距约束；冲突自动切换备选/降级或输出结构化错误码与建议坐标 |
| **G3** | 1:1 针床测试底板 PCB 自动生成 | 25% | 镜像误差 `< 0.01 mm`、布通率 `100%`、`PCB_Drc` 违规数 `0` |
| **G4** | 参数化 3D 夹具与外壳 B-Rep 生成 | 20% | `build123d` 输出标准 STEP / 水密 STL，3D 布尔干涉体积 `0.00 mm³` |
| **G5** | ECAD↔MCAD 反向同步与产测验收包 | 10% | DXF 反向更新 PCB + 重跑 DRC + HTML 验收报告 + SolidWorks 宏 |
| **G6** | CLI + MCP 封装与多案例端到端复现 | 10% | 5 个完整用例（3 正常 + 2 异常）可按文档零报错复现 |

## 测试案例矩阵（5 个完整用例）

| 样例 ID | 类型 | 场景说明 |
|---|---|---|
| **TC-01** | 正常 | `555-breathing-led`（45.8×32mm 圆角无安装孔锂电板，四角 L 型沉台 + P75 探针） |
| **TC-02** | 正常 | `esp32-sensor-node`（4×M2 安装孔 + Type-C + 烧录口双面板，含板壳协同外壳） |
| **TC-03** | 正常 | `ecad-mcad-roundtrip`（修改后 `.dxf` 板框/孔位反向同步回 PCB 并重跑 DRC） |
| **TC-04** | 异常 | `dense-conflict-board`（1.1mm 间距冲突 + 顶层无露铜网络诊断与建议测试点） |
| **TC-05** | 异常 | `missing-3d-and-height-clash`（缺 3D 模型回退高度表 + 低内腔干涉拦截与修正建议） |

详见 [ACCEPTANCE.md](./ACCEPTANCE.md)。
