# `eprj3-jigcraft` 官方验收追踪表

> 本文档记录 `G1–G6` 量化验收目标与 `TC-01 ~ TC-05`（5 个完整用例：3 正常 + 2 异常）的实测验证结果。所有数据均来自真实本地命令执行输出。

## 一、目标完成度总览（G1–G6）

| 编号 | 目标模块 | 权重 | 量化验收指标 | 当前状态 | 实测证据 |
|---|---|---|---|---|---|
| **G1** | `.eprj3` / CLI 几何与网表抽取引擎 | 15% | 解析真实 PCB 并输出 `dut_ir.json`（板框、安装孔、焊盘/过孔、网表、高度） | ✅ 通过 | `lceda-pro 4.1.128` 实测抽取 `555-breathing-led`（`45.77×32.00 mm`，29 器件，99 焊盘，24 网络，0 安装孔） |
| **G2** | 确定性 DFT 探针规划与异常处理 | 20% | 满足 P100/P75/P50 间距约束；冲突切换/降级或明确错误码与建议坐标 | ✅ 通过 | `TC-01` 4/4 底面露铜网络 100% 命中（最小距 `2.0016 mm >= 1.90 mm`）；`TC-04` 精准拦截 `NO_EXPOSED_BOTTOM_PAD` 与 `PITCH_CONFLICT` |
| **G3** | 1:1 针床测试底板 PCB 自动生成 | 25% | 镜像误差 `< 0.01 mm`，布通率 `100%`，`PCB_Drc` = `0` | ✅ 通过 | `TC-01` 自动生成 `JigCarrier_555-breathing-led`（UUID `bbb3d3788fdf152e`）：布通率 `4/4 (100%)`、`PCB_Drc` 违规 **`0`**、最大镜像误差 `0.0000 mm` |
| **G4** | 参数化 3D 夹具与外壳 B-Rep 生成 | 20% | STEP/STL 水密，3D 布尔干涉体积 `0.00 mm³` | ✅ 通过 | `build123d` 导出 `STEP/STL/3MF`（含安全下压凸台、磁铁沉孔、M3 沉头与防呆缺口）+ SolidWorks 包；`TC-01`/`TC-02` 干涉 `0.000 mm³`；原生 `.epcb2` 3D 外壳（`SHELL`/`CREASE`/`SHELL_ENTITY`）通过 `lceda-pro format validate` 0 错误；`TC-05` 精准拦截 `J1`/`J2` 干涉 `39.183 mm³` |
| **G5** | ECAD↔MCAD 反向同步与产测验收包 | 10% | DXF 改版同步 + 净距校验 + HTML 报告 + SolidWorks 宏 + 产测脚本 | ✅ 通过 | `dxf_sync.py` 在 `TC-03` 精准检出板框缩减与 `TP10` 净距违规并重生成 3D；`report.html`（内联 SVG + 3D PNG）、`pinout.json`、`test_runner.py`（`dry-run` / `serial` / `pyvisa` + 故障注入）均实测通过 |
| **G6** | CLI + MCP 封装与多案例端到端复现 | 10% | 5 个完整用例可复现 + MCP Server + `.eext` 伴侣插件 | ✅ 通过 | `eda-extension/` 打包 `eprj3-jigcraft-companion_v0.1.0.eext`（`eslint` 0 错）+ `jigcraft` CLI（10 个子命令含 `gen-shell`/`run-all`/`sync-dxf`/`report`/`mcp`）+ `MCPServer` 7 工具注册且 stdio JSON-RPC 实测通过；`TC-01~TC-05` 全通，`pytest` **63/63 通过**（0 告警）；11 块真实 GitHub OSHW 5 层压测全通 |

## 二、5 个测试案例实测状态

| 用例 ID | 类别 | 名称 | 状态 | 关键实测指标 |
|---|---|---|---|---|
| **TC-01** | 正常 | `555-breathing-led` | ✅ 全通 | M1+M2：`45.77×32.00 mm`、4/4 命中（`2.0016 mm`）；M3：配套底板 PCB `100%` 布通 + **`0 DRC`**；M4：`tray` (`13739.3 mm³`) / `lid` (`17453.1 mm³`) 水密、布尔干涉 **`0.000 mm³`**；M5：`report.html` 双视图渲染核验通过、`test_runner.py --dry-run` `4/4 PASS` |
| **TC-02** | 正常 | `esp32-sensor-node` | ✅ 全通 | `50×40 mm` 4×M2.2 安装孔板：`mounting_holes` 定位、`10/10` 探针命中、外壳模式 `tray` (`16947.7 mm³`) / `lid` (`25028.4 mm³`) 水密、3D 干涉 **`0.000 mm³`**、`test_runner.py --dry-run` `12/12 PASS` |
| **TC-03** | 正常/逆向 | `ecad-mcad-roundtrip` | ✅ 全通 | DXF 反向同步检出 `ΔW=-4.00 mm`、安装孔位移及 `TP10.1 (SCL)` 板边净距违规 `-0.40 mm (< 0.30 mm)`，重生成 3D 托盘 (`15932.0 mm³`) 干涉 **`0.000 mm³`** |
| **TC-04** | 异常 | `dense-conflict-board` | ✅ 全通 | `P75` 严格模式精准拦截 `TOP_ONLY_NET` (`NO_EXPOSED_BOTTOM_PAD` + 板框内建议坐标) 与 `SIG_B`/`SIG_D` (`PITCH_CONFLICT`: `1.10mm`/`1.50mm`)；开启 `--allow-downgrade` 后 `SIG_C/D` 自动降级 `P50` 通过 |
| **TC-05** | 异常 | `missing-3d-and-height-clash` | ✅ 全通 | `U1` 触发 `ESTIMATED_HEIGHT` 告警；强制 `--enclosure-inner-height 3.0` 后 `manifold3d` 精确检出 `J1` (`16.39 mm³`) 与 `J2` (`22.79 mm³`, 需抬高 `>= +3.50 mm`) 干涉，抬高后复测归零 (`0.000 mm³`) |
