# `eprj3-jigcraft` 官方验收追踪表

> 本文档记录 `G1–G6` 量化验收目标与 `TC-01 ~ TC-05`（5 个完整用例：3 正常 + 2 异常）的实测验证结果。所有数据均来自真实本地命令执行输出。

## 一、目标完成度总览（G1–G6）

| 编号 | 目标模块 | 权重 | 量化验收指标 | 当前状态 | 实测证据 |
|---|---|---|---|---|---|
| **G1** | `.eprj3` / CLI 几何与网表抽取引擎 | 15% | 解析真实 PCB 并输出 `dut_ir.json`（板框、安装孔、焊盘/过孔、网表、高度） | ✅ 通过 | `lceda-pro 4.1.128` 实测抽取 `555-breathing-led`（`45.77×32.00 mm`，29 器件，99 焊盘，24 网络，0 安装孔） |
| **G2** | 确定性 DFT 探针规划与异常处理 | 20% | 满足 P100/P75/P50 间距约束；冲突切换/降级或明确错误码与建议坐标 | ✅ 通过 | `TC-01` 4/4 底面露铜网络 100% 命中（最小距 `2.0016 mm >= 1.90 mm`）；`TC-04` 精准拦截 `NO_EXPOSED_BOTTOM_PAD` 与 `PITCH_CONFLICT` |
| **G3** | 1:1 针床测试底板 PCB 自动生成 | 25% | 镜像误差 `< 0.01 mm`，布通率 `100%`，`PCB_Drc` = `0` | ⏳ 计划中 | Slice 2 |
| **G4** | 参数化 3D 夹具与外壳 B-Rep 生成 | 20% | STEP/STL 水密，3D 布尔干涉体积 `0.00 mm³` | ⏳ 计划中 | Slice 2 |
| **G5** | ECAD↔MCAD 反向同步与产测验收包 | 10% | DXF 改版同步 + DRC + HTML 报告 + SolidWorks 宏 | ⏳ 计划中 | Slice 3 |
| **G6** | CLI + MCP 封装与多案例端到端复现 | 10% | 5 个完整用例可复现 + MCP Server | 🚧 进行中 | 已提供 `jigcraft` CLI 与 `TC-01`/`TC-04`（`pytest` 10/10 通过） |

## 二、5 个测试案例实测状态

| 用例 ID | 类别 | 名称 | 状态 | 关键实测指标 |
|---|---|---|---|---|
| **TC-01** | 正常 | `555-breathing-led` | ✅ M1+M2 通过 | 实测 `45.7708×32.004 mm`、29 器件、0 安装孔（自动启用 `corner_l_recess`）；底面露铜 4 网络 `GND/VBUS/VBAT/BAT_N` 4/4 命中，最小针距 `2.0016 mm`，镜像误差 `< 0.0001 mm`；对顶层未露铜信号 `VCC_SW`/`NE555_OUT` 可明确报出 `NO_EXPOSED_BOTTOM_PAD` 并给出建议测试点 |
| **TC-02** | 正常 | `esp32-sensor-node` | ⏳ 计划中 | Slice 2 |
| **TC-03** | 正常 | `ecad-mcad-roundtrip` | ⏳ 计划中 | Slice 3 |
| **TC-04** | 异常 | `dense-conflict-board` | ✅ 通过 | `P75` 严格模式精准拦截 `TOP_ONLY_NET` (`NO_EXPOSED_BOTTOM_PAD` + 板框内建议坐标) 与 `SIG_B`/`SIG_D` (`PITCH_CONFLICT`: `1.10mm`/`1.50mm`)；开启 `--allow-downgrade` 后 `SIG_C/D` 自动降级 `P50` 通过 |
| **TC-05** | 异常 | `missing-3d-and-height-clash` | ⏳ 计划中 | Slice 2 |
