# `eprj3-jigcraft` 官方验收追踪表

> 本文档记录 `G1–G6` 量化验收目标与 `TC-01 ~ TC-05`（5 个完整用例：3 正常 + 2 异常）的实测验证结果。所有数据均来自真实本地命令执行输出。

## 一、目标完成度总览（G1–G6）

| 编号 | 目标模块 | 权重 | 量化验收指标 | 当前状态 | 实测证据 |
|---|---|---|---|---|---|
| **G1** | `.eprj3` / CLI 几何与网表抽取引擎 | 15% | 解析真实 PCB 并输出 `dut_ir.json`（板框、安装孔、焊盘/过孔、网表、高度） | ✅ 通过 | `lceda-pro 4.1.128` 实测抽取 `555-breathing-led`（`45.77×32.00 mm`，29 器件，99 焊盘，24 网络，0 安装孔） |
| **G2** | 确定性 DFT 探针规划与异常处理 | 20% | 满足 P100/P75/P50 间距约束；冲突切换/降级或明确错误码与建议坐标 | ✅ 通过 | `TC-01` 4/4 底面露铜网络 100% 命中（最小距 `2.0016 mm >= 1.90 mm`）；`TC-04` 精准拦截 `NO_EXPOSED_BOTTOM_PAD` 与 `PITCH_CONFLICT` |
| **G3** | 1:1 针床测试底板 PCB 自动生成 | 25% | 镜像误差 `< 0.01 mm`，布通率 `100%`，`PCB_Drc` = `0` | ✅ 通过 | `TC-01` 自动生成 `JigCarrier_555-breathing-led`（UUID `bbb3d3788fdf152e`）：布通率 `4/4 (100%)`、`PCB_Drc` 违规 **`0`**、最大镜像误差 `0.0000 mm` |
| **G4** | 参数化 3D 夹具与外壳 B-Rep 生成 | 20% | STEP/STL 水密，3D 布尔干涉体积 `0.00 mm³` | ✅ 通过 | `build123d` 导出 `STEP/STL/3MF` + SolidWorks 包（`tray` / `lid` 全部 `watertight=True`）；`TC-01` 干涉 `0.000 mm³`；`TC-05` 精准拦截 `J1`/`J2` 干涉 `39.183 mm³` |
| **G5** | ECAD↔MCAD 反向同步与产测验收包 | 10% | DXF 改版同步 + DRC + HTML 报告 + SolidWorks 宏 | 🚧 进行中 | 已完成 SolidWorks AP214 STEP + 1:1 DXF + VBA 宏导出；待 Slice 3 补齐 DXF 反向同步、HTML 报告与产测脚本 |
| **G6** | CLI + MCP 封装与多案例端到端复现 | 10% | 5 个完整用例可复现 + MCP Server | 🚧 进行中 | 已提供 `jigcraft` CLI（`doctor`/`extract`/`plan`/`gen-pcb`/`gen-3d`）与 `TC-01`/`TC-04`/`TC-05`（`pytest` 12/12 通过） |

## 二、5 个测试案例实测状态

| 用例 ID | 类别 | 名称 | 状态 | 关键实测指标 |
|---|---|---|---|---|
| **TC-01** | 正常 | `555-breathing-led` | ✅ M1–M4 全通 | M1+M2：`45.77×32.00 mm`、4/4 命中（`2.0016 mm`）；M3：配套底板 PCB `100%` 布通 + **`0 DRC`**；M4：`tray` (`13739.3 mm³`) / `lid` (`17453.1 mm³`) 水密、布尔干涉 **`0.000 mm³`** |
| **TC-02** | 正常 | `esp32-sensor-node` | ⏳ 计划中 | Slice 3 |
| **TC-03** | 正常 | `ecad-mcad-roundtrip` | ⏳ 计划中 | Slice 3 |
| **TC-04** | 异常 | `dense-conflict-board` | ✅ 通过 | `P75` 严格模式精准拦截 `TOP_ONLY_NET` (`NO_EXPOSED_BOTTOM_PAD` + 板框内建议坐标) 与 `SIG_B`/`SIG_D` (`PITCH_CONFLICT`: `1.10mm`/`1.50mm`)；开启 `--allow-downgrade` 后 `SIG_C/D` 自动降级 `P50` 通过 |
| **TC-05** | 异常 | `missing-3d-and-height-clash` | ✅ 通过 | `U1` 触发 `ESTIMATED_HEIGHT` 告警；强制 `--enclosure-inner-height 3.0` 后 `manifold3d` 精确检出 `J1` (`16.39 mm³`) 与 `J2` (`22.79 mm³`, 需抬高 `>= +3.50 mm`) 干涉，抬高后复测归零 (`0.000 mm³`) |
