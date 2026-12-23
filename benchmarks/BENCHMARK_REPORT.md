# `eprj3-jigcraft` 开源硬件真实工程 5 层基准测试报告

> 测试语料：从 GitHub 公开仓库拉取的 **11 个**真实嘉立创EDA专业版（`.epro` / `.epro2`）开源硬件工程，覆盖 STM32、ESP32、ESP32-S3、ESP32-C3、RP2040、生物阻抗传感与电源管理板（板幅跨度 `25.40×65.54 mm` / `30×30 mm` 至 `211.58×142.50 mm`，最高单板 `945` 焊盘）。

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

## 二、11 个真实 GitHub 开源硬件实测成绩单（11/11 全通过）

| 开源项目 | 仓库来源 | 格式 | 尺寸 (mm) | 焊盘/过孔/网络 | 探针命中 | 水密 / 3D 干涉 | 5 项不变量 | 耗时 |
|---|---|---|---|---|---|---|---|---|
| **DAPLink CBT6** | `rymcu/DAPLinkCBT6` | `.epro` (`.epcb`) | `40.00 × 40.00` | 174 / 92 / 51 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `2.00s` |
| **GuudBox RP2040** | `AkariiinMKII/GuudBox` | `.epro` (`.epcb`) | `211.58 × 142.50` | 108 / 2 / 21 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `3.73s` |
| **BeaconOps ESP32-C3** | `ByCoCandy/BeaconOps` | `.epro` (`.epcb`) | `36.28 × 19.39` | 107 / 202 / 30 | `2/2` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.35s` |
| **Robo2024 LineFollower** | `PeterLinuxOSS/robo2024-linefollower` | `.epro` (`.epru`) | `58.00 × 95.00` | 79 / 5 / 28 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.81s` |
| **ESP32-S3 E-Paper** | `sunrise690/esp32s3-epaper-deskcard` | `.epro2` (`.epru`) | `99.44 × 67.94` | 24 / 94 / 19 | `12/12` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.62s` |
| **IP5310 PowerBank** | `Prateek-elec/ip5310-power-bank-module` | `.epro2` (`.epru`) | `30.00 × 30.00` | 123 / 88 / 18 | `1/1` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.15s` |
| **Bio-Impedance Sensing** | `MX-Liu/Bio-impedance-sensing-board` | `.epro` (`.epcb`) | `46.99 × 35.31` | 265 / 144 / 62 | `7/8` (88%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.42s` |
| **EasyEDA Viewer ESP32S31** | `easyeda/easyeda-viewer` | `.epro2` (`.epru`) | `114.30 × 95.25` | 945 / 613 / 207 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `10.42s` |
| **Daaga 1.3V (`epro2kicad`)** | `enkhbold470/epro2kicad` | `.epro` (`.epcb`) | `122.20 × 113.46` | 181 / 411 / 62 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `6.60s` |
| **ESP32-S3-WROOM Breakout** | `MollyWat3r/ESP32-S3-WROOM-1-Breakout-Board-for-EasyEDA-Pro` | `.epro` (`.epcb`) | `25.40 × 65.54` | 133 / 52 / 42 | `16/16` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `1.45s` |
| **PCB Gifts Bookmark** | `nit5607/pcb-gifts` | `.epro2` (`.epru`) | `54.00 × 98.82` | 7 / 0 / 0 | `0/0` (100%) | 水密 / `0.000 mm³` | 全通过 (`0.0 mm`) | `2.05s` |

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
7. **含独立槽孔与外框微缝的异形轮廓缝合**：`epro2kicad` 存在独立闭合小槽孔与带微缝的 `122.20×113.46 mm` 弧形外框，修复 `_stitch_outline_segments_mm` 提前返回小闭合环的缺陷，改为最长线段优先 + 双端贪心缝合并取最大面积环。
8. **MCP stdio JSON-RPC 通道防污染**：通过真实 `stdio_client` 子进程测试发现 `build123d` / `ezdxf` 调试输出会写入 `stdout` 干扰 JSON-RPC 协议流，已在 `mcp_server.py` 中将其重定向至 `stderr`。

---

## 四、嘉立创EDA专业版实机原生 3D 保护壳与前置机械审计多案例实测（4 板实机验证）

在运行中的 **嘉立创EDA专业版 V4.1.128**（`.eprj3` 双向同步工作区）上，对自建干净工程与 3 个独立第三方 GitHub 开源硬件工程执行完整闭环实测：`extract --session-id` -> `audit-dut` -> `gen-shell --source-epcb2`（紧贴外壳模式 `shell_offset_mm = 0.4 + 2.0 = 2.4 mm`，保留原板全部器件/走线/3D 模型）-> `lceda-pro format validate` -> 2D/3D 实机渲染截图核验。

| 实测工程 | 来源 | 尺寸 (mm) | 器件 / 焊盘 / 安装孔 | `audit-dut` 前置机械审计 | 原生 3D 外壳 (`T&B`) | `format validate` 壳体错误 |
|---|---|---|---|---|---|---|
| **555-breathing-led-v2** | 自建干净 `.eprj3` | `52.00 × 36.00` | 29 / 111 / 4 (`M2.5`) | `passed=True` (`0` errors, `0` warnings) | 基准线 `2` / 挖槽 `2` (`J1` Type-C + `SW1` 侧拨开关) | `0` (`bak=4 == new=4`) |
| **DAPLink V2.0** | `rymcu/DAPLinkCBT6` | `40.00 × 40.00` | 51 / 228 / 4 | `passed=False` (`5` 实测器件包络重叠, `0` warnings) | 基准线 `2` / 挖槽 `4` (`USB1` + `K1`/`BOOT0`/`NRST`) | `0` (`bak=25 == new=25`) |
| **IP5310 PowerBank (`typec charher`)** | `Prateek-elec/ip5310-power-bank-module` | `30.00 × 30.00` | 38 / 123 / 0 | `passed=False` (`3` 实测器件包络重叠, `1` 缺安装孔警告) | 基准线 `1` / 挖槽 `1` (`Type-C` 侧开孔，3D 视图清晰对位) | `0` (`bak=66 == new=66`) |
| **ESP32-S3 E-Paper Desk Card** | `sunrise690/esp32s3-epaper-deskcard` | `99.44 × 67.95` | 1 / 24 / 0 | `passed=True` (`0` errors, `1` 缺安装孔警告) | 基准线 `0` / 挖槽 `0` (整板紧贴 `T&B` 包覆) | `0` (`bak=291 == new=291`) |

---

## 五、异形外壳与两片式翻模模具 L1–L6 独立验证报告（`gen-form`）

针对参数化主题壳体（`robot` / `handheld` / `puck`）、任意外部 3D 网格抽壳（Minkowski 等距内偏置 + PCB 托架 + 自适应壁内定位销）与两片式翻模模具（`silicone` / `rigid`），建立不复用构建期避让实体的 6 层独立验证体系：

1. **L1 拓扑**：上下壳体与上下模全部水密且单连通。
2. **L2 装配与接口独立核验**：真实 PCB/器件干涉 `0.000 mm³`、`0.1 mm` 最小间隙、接口朝向一致性门禁（默认阻断板级朝向矛盾）、插口截面与 LED 正上方射线零遮挡、`+Z` 拆装抽离全程零卡死、反法向壁厚采样（`>= 0.8 mm`）。
3. **L3 模具工程核验**：型腔贴合度、上下模拔模倒扣面积占比（硬模阻断 / 软模告警）、浇口与排气孔竖直连通性。
4. **L4 变异测试（`pytest` 固化 6 项）**：故意注入实体碰撞、封堵 USB/LED 开口、制造装配卡扣倒钩、对含倒扣外形启用硬模、削薄顶壳壁厚至 `0.3 mm`，独立核验均精准报红拦截。
5. **L5 全量语料矩阵（13 板 × 3 风格 + 3 模具/网格 = 42 组全通）**：
   - 11 块基准板（`tc02_esp32_sensor_node` 与 10 块 GitHub 开源硬件）在严格模式下 **33/33** 全部 `0` 错误 `0` 警告通过；
   - `tc01_555_breathing_led` 精准检出板级 `port.J1.orientation` 与 `port.SW1.orientation` 矛盾，`easyeda_viewer` 精准检出 `port.USB2.orientation` 矛盾；开启 `--allow-misaligned-ports` 后剩余几何/装配/壁厚核验全部通过（含 `tc01` / `tc02` 刚性模具与外部网格硅胶模具）。
6. **L6 第三方内核与真实切片器验证**：
   - **OpenCascade（`OCP`）STEP / 3MF 核验**：42 组全量产物共计 **123/123** 个 `.step` 文件通过 `BRepCheck_Analyzer`、实体数精确匹配（单壳 `1` / 装配体 `2`）且 STEP/STL 体积相对误差 `< 0.1%`，**82/82** 个 `.3mf` 全部水密。
   - **PrusaSlicer `2.9.8` 真实 CLI 切片（`scripts/verify_slicer.py`）**：对覆盖 `robot` / `handheld` / `puck` / 外部 `mesh` / `rigid` 模具 / `silicone` 模具的 **20 个**典型 `.stl` 执行 `--export-gcode`（`0.2 mm` 层高、`0.4 mm` 喷嘴），**20/20** 全部成功生成 G-code（`381 KB – 2925 KB`，23–211 层）且 **0 例触发自动修复（`repaired=False`）**；实机 G-code Viewer 刀路实拍图见 [prusaslicer_gcode_robot.png](../demo/prusaslicer_gcode_robot.png)、[prusaslicer_gcode_mesh.png](../demo/prusaslicer_gcode_mesh.png) 与 [prusaslicer_gcode_mold.png](../demo/prusaslicer_gcode_mold.png)。

---

## 六、生态扩库与工程升级实测（OSHWHub 16 板 / DFAM / 空心 Core & Cavity 模具 / `.glb` / `.eext` v0.2.0）

1. **OSHWHub 关联开源板扩库（11 块 → 16 块全通）**：新增拉取 `ByCoCandy/buddy`（`33.38×29.57 mm`, 47 焊盘）、`SakuraHop/explorer-eod-rescue-robot`（`100.00×100.00 mm`, 216 焊盘）、`yagami-light7/2025_TI_electronic_source_A`（`92.84×64.90 mm`, 262 焊盘）、`My-user04/Origin`（`60.00×55.00 mm`, 434 焊盘）、`martin-ger/esp32_ethernet_router`（`54.50×25.50 mm`, 32 焊盘）。**16/16** 全部通过 5 层治具基准测试，且新增 5 板 × 3 风格 **15/15** 在严格模式下零错误零警告通过异形壳核验（OCP **51/51** STEP/3MF 全通）。
2. **U1 DFAM 自动打印摆盘（`jigcraft.cad.dfam`）**：自动导出 `*_printable.stl`；实测 `tc02` `robot` 上壳自动旋转 `90°` 降低 **62.7%** 悬垂面积（`2184.68 → 815.57 mm²`），`tc01` `robot` 上壳降低 **60.3%**（`1653.91 → 657.41 mm²`），空心上模 `mold_top` 自动倒扣 `180°` 降低 **41.2%** 悬垂面积（`3680.23 → 2165.29 mm²`）并将热床接触面积提升 **27.3%**（`5559.20 → 7076.83 mm²`）。以上优化前后共 **10 个**模型经 `PrusaSlicer 2.9.8` 实测切片 **10/10** 通过（`repaired=False`）。
3. **U2 空心两片式模具（Core & Cavity）**：`--mold-mode hollow --mold-target top` 直接构造凹模 + 凸模，独立核验 `mold.hollow_cast_fidelity` 与分区倒扣/建议拔模斜度（`>= 2.0°`）全部通过。
4. **U3 `.eext` v0.2.0 本地桥接 + U4 `.glb` / 自动修复**：`jigcraft serve`（仅绑定 `127.0.0.1:18765`）+ `eda.sys_ClientUrl.request` 通过环回集成测试与 `npm run lint && npm run build`；支持 `.glb`/`.gltf` Y-up 归一化及非水密网格 `--auto-repair-mesh`（默认严格报红），全量 `pytest` **86/86** 通过，GitHub Actions 新增 `slicer-check` 云端无头切片门禁。
