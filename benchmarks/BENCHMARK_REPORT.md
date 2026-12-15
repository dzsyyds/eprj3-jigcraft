# `eprj3-jigcraft` 开源硬件真实工程 5 层基准测试报告

> 测试语料：从 GitHub 公开仓库拉取的 6 个真实嘉立创EDA专业版（`.epro` / `.epro2`）开源硬件工程，覆盖 STM32、ESP32、ESP32-S3、ESP32-C3、RP2040 与电源管理板（板幅跨度 `30×30 mm` 至 `211.58×142.50 mm`）。

## 一、5 层测试方法论

1. **Layer 1 — 全流程端到端执行**：`extract_from_eprj3` -> `plan_probes` -> `render_overlay_svg` -> `build123d` (`STEP/STL/3MF`) -> `manifold3d` 布尔干涉检查 -> SolidWorks 协同包 -> 自包含 `report.html` + `test_runner.py --dry-run`。
2. **Layer 2 — 5 项数学不变量自动断言**：
   - `mirror_invariant`：镜像轴对称误差 `< 0.001 mm`；
   - `pitch_invariant`：实测最小探针间距满足 `P100/P75/P50` 物理最小间距约束；
   - `cad_invariant`：`tray` 与 `lid` 全部水密 (`is_watertight=True`) 且布尔干涉 `0.000 mm³`；
   - `dxf_identity_invariant`：无改动的 1:1 DXF 反向导入必须零几何变化；
   - `dxf_shrink_invariant`：板框右边缘内缩 `3.0 mm` 后必须准确检出 `ΔW ≈ -3.0 mm`。
3. **Layer 3 — 对抗式几何 Fuzz 回归**：圆形板框、L 型非凸板框、极端坐标偏移（`1500, -800`）、全顶层单面贴片板、`16×16 mm` 微型板与 `210×140 mm` 大板。
4. **Layer 4 — 真实 Bug 根因修复**：对实测中暴露的每一个第三方格式/几何 Bug 在源码级修复并固化回归测试。
5. **Layer 5 — 真实在线 `lceda-pro` 抽检与视觉自检**：在运行中的嘉立创EDA专业版中为真实 GitHub 工程生成配套针床底板 PCB 并核验 100% 布通与 0 DRC，并逐张查看 3D 多视图渲染图。

---

## 二、6 个真实 GitHub 开源硬件实测成绩单（6/6 全通过）

| 开源项目 | 仓库来源 | 格式 | 尺寸 (mm) | 焊盘/网络/安装孔 | 探针命中 | 水密 / 3D 干涉 | 5 项不变量 | 耗时 |
|---|---|---|---|---|---|---|---|---|
| **DAPLink CBT6** | `rymcu/DAPLinkCBT6` | `.epro` (`.epcb`) | `40.00 × 40.00` | 174 / 51 / 4 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `4.92s` |
| **GuudBox RP2040** | `AkariiinMKII/GuudBox` | `.epro` (`.epcb`) | `211.58 × 142.50` | 108 / 21 / 5 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `8.45s` |
| **BeaconOps ESP32-C3** | `ByCoCandy/BeaconOps` | `.epro` (`.epcb`) | `36.28 × 19.39` | 107 / 30 / 0 | `2/2` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.26s` |
| **Robo2024 LineFollower** | `PeterLinuxOSS/robo2024-linefollower` | `.epro` (`.epru`) | `58.00 × 95.00` | 79 / 28 / 0 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `4.01s` |
| **ESP32-S3 E-Paper** | `sunrise690/esp32s3-epaper-deskcard` | `.epro2` (`.epru`) | `99.44 × 67.94` | 24 / 19 / 0 | `12/12` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `4.13s` |
| **IP5310 PowerBank** | `Prateek-elec/ip5310-power-bank-module` | `.epro2` (`.epru`) | `30.00 × 30.00` | 123 / 18 / 0 | `1/1` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `2.76s` |

### 在线 `lceda-pro` 真实生成抽检（`DAPLink CBT6`）
- 执行：`jigcraft gen-pcb benchmarks/out/daplink_cbt6/dut_ir.json benchmarks/out/daplink_cbt6/probe_plan.json --carrier-name JigCarrier_Bench_DAPLink`
- 实测结果：生成配套底板 PCB `JigCarrier_Bench_DAPLink`（UUID `8c05f59980e83141`），**16/16 网络 100% 自动布通**，**`PCB_Drc` 违规数 `0`**，**最大镜像误差 `0.0008 mm`**。

---

## 三、通过开源板压测发现并修复的真实 Bug

1. **新增 `.epro` / `.epro2` / `.epru` 原生解析**：识别现代嘉立创EDA专业版 `|` / `||` 分隔的 `.epru` JSON 流与 `.epcb` + `.efoo` 压缩包，并自动展开器件封装引脚焊盘及 `PAD_NET` 网络映射。
2. **多 `DOCTYPE` 污染隔离**：修复 `.epcb` 内嵌缓存 `FOOTPRINT` 子文档导致的局部焊盘/边框混入 PCB 全局坐标问题（`BeaconOps`）。
3. **`.epcb` `VIA` 记录 `ruleName` 偏移**：修复 `.epcb` `VIA` 记录比 `.epcb2` 多一个 `ruleName` 字符串字段引发的 `ValueError`。
4. **人工绘制板框微小缝隙缝合与 `CARC` 凸圆角方向**：针对 `DAPLink` 人工绘制板框 `0.023 mm` 端点间隙，新增 `0.25 mm` 容差贪心串联缝合，并修正 `CARC` 圆弧凸向。
5. **旋转圆角矩形板框**：支持 `["R", x, y, w, h, rot, r]` 非零旋转角（`BeaconOps` `180°`）。
6. **大尺寸板卡 3D 预览自适应缩放**：修复 `211.58 × 142.50 mm` 大键盘板（`GuudBox`）在固定等轴测缩放系数下溢出第 1 象限的视觉问题。
