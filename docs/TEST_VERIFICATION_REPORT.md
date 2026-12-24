# eprj3-jigcraft 套餐 1（P0 + P1）全量实测验证报告（Plan C / L1–L8）

- **测试日期**：2026-12-24
- **测试基线提交**：`2a81277`（并在实测中修复 2 项真实缺陷后提交）
- **运行环境**：
  - OS：Windows 11（PowerShell 5.1）
  - Python：`3.13.3`（`.\.venv\Scripts\python.exe`）
  - 切片器：PrusaSlicer `2.9.8`（`prusa-slicer-console.exe`）
  - 真实视口截图：Microsoft Edge Headless（`msedge.exe --headless=new`）
  - **外部 CAD 说明**：本机未安装 `FreeCADCmd`，因此 **L4** 的 AP214 STEP 互操作回读使用内置 OpenCASCADE（`OCP.STEPControl.STEPControl_Reader` + `BRepCheck_Analyzer` + `BRepBndLib.Add_s`）完成几何与拓扑严格核验。

---

## 总览表（L1–L7）

| 层级 | 验证目标 | 关键结果 | 状态 |
| :--- | :--- | :--- | :--- |
| **L1** | 整包 `pytest` 洁净回归 + `.eext` v0.3.0 构建 | **`102 passed, 0 failed`**（`490.33s`）；`npm run lint` 0 error、`npm run build` 成功；补加 `puck` 回归测试后 targeted pytest 全绿 | PASS |
| **L2** | P0-1 紧固件（M2/M3/卡扣）与语义特征（视窗/悬臂按键/散热栅格）矩阵 | 6 组组合全部 **`interference = 0.0000 mm³`**；实测捕获 `daplink_puck_snap` 圆形 `puck` 外接方角脱节 Bug 并已根治（`bodies=1`, `warnings=[]`） | PASS (修复后) |
| **L3** | P1-1 拔模分析、倒扣热力图与自动分型面 `Z` | 真实 Colab T4 `Hunyuan3D-2mini` AI 机器人壳倒扣面积从 **`14.74%` 降至 `1.98%`（-86.6%）** | PASS |
| **L4** | P1-2 Hybrid Mesh-to-STEP AP214 回读校验 | `tc02_robot_m2`（`1.29 MB`）与 `tc06_ai_step`（`69.26 MB`）均为 `brep_valid=True`，三轴包围盒误差 **`0.0000 mm`** | PASS |
| **L5** | P1-3 多联拼板 DFT（`2x2` / `3x2`）+ 故障注入 + 10 工具 MCP | `2x2`（16 针）/ `3x2`（24 针）最小针距 **`2.0016 mm`**（≥ P75 `1.90 mm`）；故障注入精准命中目标槽位且 0 误报；10 个 MCP 工具全部可用 | PASS |
| **L6** | PrusaSlicer 2.9.8 真机切片 + 16 块 OSHWHub 开源板压测 | 首批 **16/16** + 修复复验 **2/2** 全部 **`PASS`、`repaired=False`**（零自动修复）；16 块开源板 **15/16 PASS**，全量 `interference=0.0 mm³`（1 块因相邻 3.9 mm 双按键 U 槽重叠触发拓扑警报，已记录） | PASS |
| **L7** | P0-2 `.eext` v0.3.0 本地桥接 API + 真实视口截图审计 | `/health`、`/api/audit`、`/api/gen-form` 全部 HTTP 200；发现 `480px` 窄侧栏控件截断，已补响应式 CSS 并重打包截图复核通过 | PASS (修复后) |

---

## 实测捕获并修复的 2 项真实缺陷

1. **P0-2 前端窄侧栏响应式截断（`eda-extension/iframe/panel.html`）**
   - **现象**：Edge 无头 `480×820` 窄视口下，4 列下拉框发生截断，预览图与拔模热力图并排过窄。
   - **修复**：新增 `@media (max-width: 640px)` 规则（`.controls` 改为 2 列、`.grid` 改为单列、`.hdr` 允许换行），重跑 `npm run lint && npm run build` 产出 `eprj3-jigcraft-companion_v0.3.0.eext` 并复拍 `480×980` 截图确认完整无截断、零系统彩色 Emoji。
2. **P0-1 圆形 `puck` 壳体四角紧固件悬空脱节（`src/jigcraft/cad/form_shell.py`）**
   - **现象**：`daplink_puck_snap`（40×40mm 板）生成圆形 `puck` 壳体时，`corner_holes` 仍取外接矩形四角（距圆心 `33.66 mm > 壳体半径 29.2 mm`），导致 4 个 `snap_fit` 卡扣成为漂浮实体（`bottom_shell` 连通实体数 `5`）。
   - **修复**：当 `style == "puck"` 且 `aspect <= 1.25` 时，按板对角线保证 `rad >= pcb_diag_r + max(wall + 4.8, 7.0)`，并将 `corner_holes` 改为 `45°/135°/225°/315°` 径向分布在 `rad - 3.4` 圆环内；长椭圆 `puck` 圆角上限收敛至 `min(12.0, min(body_w, body_h) * 0.30)`。
   - **复验**：新增回归测试 `test_circular_puck_snap_fit_single_connected_body`；`daplink_puck_snap_fixed` 实测 `ok=True`、`interference=0.0`、`bottom_bodies=1`、`top_bodies=1`、`warnings=[]`，PrusaSlicer 2.9.8 切片 `2/2 PASS`（`repaired=False`）。

---

## 分层实测数据

### L1：整包回归与插件构建
```powershell
.\.venv\Scripts\pytest.exe tests -v --tb=short
# => 102 passed in 490.33s (0:08:10)

cd eda-extension
npm run lint
npm run build
# => Packaging complete: eda-extension/build/dist/eprj3-jigcraft-companion_v0.3.0.eext
```

### L2：紧固件与语义特征矩阵（含修复后复验）

| 用例 | 风格 | 紧固方式 | 干涉 (`mm³`) | 水密 / 连通体 | 耗时 (`s`) | 结果 |
| :--- | :--- | :--- | ---: | :--- | ---: | :--- |
| `tc02_robot_m2`（含合成 OLED + 悬臂按键 + 散热栅格 + 空心模 + STEP） | `robot` | `m2_insert` | `0.0000` | True / 1 | `14.33` | PASS（17/17） |
| `tc02_handheld_m3`（含散热栅格） | `handheld` | `m3_screw` | `0.0000` | True / 1 | `10.34` | PASS |
| `daplink_puck_snap_fixed`（40×40mm 真实板） | `puck` | `snap_fit` | `0.0000` | True / 1（修复前 5） | ~12 | PASS |
| `epaper_robot_m2`（99.4×67.9mm 真实板） | `robot` | `m2_insert` | `0.0000` | True / 1 | `9.59` | PASS |
| `ip5310_puck_m3`（30×30mm 真实板） | `puck` | `m3_screw` | `0.0000` | True / 1 | `4.27` | PASS |
| `tc06_ai_step`（真实 Colab T4 `Hunyuan3D-2mini` GLB + 硅胶模 + STEP） | `custom_mesh` | `snap_fit` | `0.0000` | True / 1 | `130.34` | PASS |

### L3：拔模角分析与自动分型面 `Z`

| 目标模型 | 默认中位 Z (`mm`) | 默认倒扣面积 | 自动寻优 Z (`mm`) | 寻优后倒扣面积 | 变化 |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `robot_outer`（参数化机器人壳） | `5.45` | `0.81%` | `-1.02` | `0.57%` | `-0.24 pct` |
| `tc06_ai_outer`（真实 AI 网格壳） | `3.75` | `14.74%` | `-10.94` | `1.98%` | **`-12.76 pct`（-86.6%）** |
| `synthetic_high_undercut`（合成球柱体） | `18.00` | `2.30%` | `18.00` | `2.30%` | `0.00 pct` |

### L4：AP214 STEP / Hybrid Mesh-to-STEP 回读校验

| 用例 | 文件 | 大小 (`Bytes`) | Solids / Shells / Faces | `brep_valid` | STEP 外廓 (`mm`) | STL 外廓 (`mm`) | 最大误差 (`mm`) |
| :--- | :--- | ---: | :--- | :--- | :--- | :--- | ---: |
| `tc02_robot_m2` | `assembly.step` | `1,288,927` | `2 / 2 / 330` | `True` | `74.4 × 68.7 × 18.5` | `74.4 × 68.7 × 18.5` | **`0.0000`** |
| `tc06_ai_step` | `assembly_hybrid.step` | `69,264,581` | `3 / 3 / 26,551` | `True` | `80.865 × 71.1064 × 73.4399` | `80.865 × 71.1064 × 73.4399` | **`0.0000`** |

### L5：拼板 DFT（`2x2` & `3x2`）+ 故障注入 + 10 工具 MCP

| 拼板规格 | 尺寸 (`mm`) | 定位孔 (`mm`) | 总针数 / 单槽 | 最小针距 (`mm`) | 正常测试退出码 | 故障注入验证 |
| :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `2x2`（含 3D 治具） | `94.54 × 77.01` | `4 × Ø3.2` | `16 / 4` | `2.0016` | `0`（4/4 PASS） | `--inject-fault-slot 1` / `2` 均精准退出 `1` 且仅目标槽 FAIL |
| `3x2` | `143.31 × 77.01` | `4 × Ø3.2` | `24 / 4` | `2.0016` | `0`（6/6 PASS） | `--inject-fault-slot 3` 精准退出 `1` 且仅槽位 3 FAIL |

- **MCP 工具注册与调用**：共 **10** 个工具全部注册（`extract_dut`、`plan_probes_tool`、`generate_carrier_pcb_tool`、`generate_3d_jig_tool`、`sync_dxf_tool`、`build_report_tool`、`generate_native_shell_tool`、`generate_form_shell_tool`、`generate_ai_shell_tool`、`generate_panel_dft_tool`），实测 `generate_panel_dft_tool` 调用成功。

### L6a：PrusaSlicer 2.9.8 切片校验（`TOTAL 18 FAIL 0`，全部 `repaired=False`）

| STL 文件 | 层数 | 预估打印时长 | 耗材 (`mm`) | `auto_repaired` |
| :--- | ---: | :--- | ---: | :--- |
| `daplink_puck_snap/bottom_shell_printable.stl`（修复前） | `38` | `39m 34s` | `2371.98` | `False` |
| `daplink_puck_snap/top_shell_printable.stl`（修复前） | `291` | `48m 48s` | `2909.72` | `False` |
| `daplink_puck_snap_fixed/bottom_shell_printable.stl`（修复后） | `38` | `55m 15s` | — | `False` |
| `daplink_puck_snap_fixed/top_shell_printable.stl`（修复后） | `352` | `1h 8m 40s` | — | `False` |
| `epaper_robot_m2/bottom_shell_printable.stl` | `31` | `2h 15m 48s` | `8408.95` | `False` |
| `epaper_robot_m2/top_shell_printable.stl` | `455` | `2h 32m 58s` | `9519.43` | `False` |
| `ip5310_puck_m3/bottom_shell_printable.stl` | `23` | `26m 50s` | `1684.94` | `False` |
| `ip5310_puck_m3/top_shell_printable.stl` | `241` | `39m 30s` | `2145.64` | `False` |
| `tc02_handheld_m3/bottom_shell_printable.stl` | `26` | `1h 11m 53s` | `4457.84` | `False` |
| `tc02_handheld_m3/top_shell_printable.stl` | `441` | `2h 24m 47s` | `8404.14` | `False` |
| `tc02_robot_m2/bottom_shell_printable.stl` | `26` | `55m 52s` | `3436.99` | `False` |
| `tc02_robot_m2/top_shell_printable.stl` | `315` | `1h 33m 45s` | `5347.66` | `False` |
| `tc02_robot_m2/mold/mold_bottom_printable.stl` | `67` | `2h 12m 46s` | `9915.42` | `False` |
| `tc02_robot_m2/mold/mold_top_printable.stl` | `118` | `3h 27m 5s` | `16043.29` | `False` |
| `tc06_ai_step/bottom_shell_printable.stl` | `188` | `2h 57m 13s` | `9750.98` | `False` |
| `tc06_ai_step/top_shell_printable.stl` | `193` | `1h 59m 19s` | `7087.96` | `False` |
| `tc06_ai_step/mold/mold_bottom_printable.stl` | `164` | `3h 50m 40s` | `19249.86` | `False` |
| `tc06_ai_step/mold/mold_top_printable.stl` | `296` | `6h 36m 48s` | `35032.93` | `False` |

### L6b：16 块 OSHWHub 开源板批量回归（`15/16 PASS`，全量 `interference = 0.0 mm³`）

| # | Slug | 尺寸 (`mm`) | 焊盘数 | 干涉 (`mm³`) | 水密 | 拔模评级 / 倒扣 | 耗时 (`s`) | 状态 |
| ---: | :--- | :--- | ---: | ---: | :--- | :--- | ---: | :--- |
| 1 | `daplink_cbt6` | `40.0×40.0` | 174 | `0.0` | True | `pass / 0.0%` | `9.87` | PASS |
| 2 | `guudbox_rp2040` | `211.6×142.5` | 108 | `0.0` | True | `pass / 0.0%` | `5.82` | PASS |
| 3 | `beaconops_esp32c3` | `36.3×19.4` | 107 | `0.0` | True | `pass / 0.0%` | `8.85` | PASS |
| 4 | `robo2024_linefollower` | `58.0×95.0` | 79 | `0.0` | True | `pass / 0.0%` | `2.94` | PASS |
| 5 | `esp32s3_epaper` | `99.4×67.9` | 24 | `0.0` | True | `pass / 0.0%` | `13.12` | PASS |
| 6 | `ip5310_powerbank` | `30.0×30.0` | 123 | `0.0` | True | `pass / 0.0%` | `8.97` | PASS |
| 7 | `epro2kicad` | `122.2×113.5` | 181 | `0.0` | True | `pass / 0.0%` | `23.85` | PASS |
| 8 | `bio_impedance_sensing_boar` | `47.0×35.3` | 265 | `0.0` | True | `pass / 0.0%` | `15.26` | WARN（见下） |
| 9 | `easyeda_viewer` | `114.3×95.2` | 945 | `0.0` | True | `pass / 0.0%` | `95.27` | PASS |
| 10 | `pcb_gifts` | `54.0×98.8` | 7 | `0.0` | True | `pass / 0.0%` | `4.97` | PASS |
| 11 | `esp32_s3_wroom_1_breakout_` | `25.4×65.5` | 133 | `0.0` | True | `pass / 0.0%` | `6.59` | PASS |
| 12 | `buddy` | `33.4×29.6` | 47 | `0.0` | True | `pass / 0.0%` | `2.77` | PASS |
| 13 | `explorer_eod_rescue_robot` | `100.0×100.0` | 216 | `0.0` | True | `pass / 0.0%` | `4.17` | PASS |
| 14 | `2025_ti_electronic_source_` | `92.8×64.9` | 262 | `0.0` | True | `pass / 0.0%` | `6.58` | PASS |
| 15 | `origin` | `60.0×55.0` | 434 | `0.0` | True | `pass / 0.0%` | `12.92` | PASS |
| 16 | `esp32_ethernet_router` | `54.5×25.5` | 32 | `0.0` | True | `pass / 0.0%` | `5.75` | PASS |

> **已知边界项（已修复）**：`bio_impedance_sensing_boar` 的 `RESET`（`Y=18.669`）与 `BOOT`（`Y=14.732`）中心距仅 `3.937 mm`，两处独立 U 型悬臂按键槽（`bh=4.2 mm`）重叠切断了中间细条（`top_shell.topology: bodies=2`）。已在收尾包中通过背向镜像双悬臂 + 紧簇合并保护修复，新增回归测试与 PrusaSlicer 复验通过。

### L7：`.eext` v0.3.0 本地桥接服务与 UI 视口审计
- `GET /health` -> HTTP `200`，`{"ok": true, "service": "eprj3-jigcraft", "version": "0.3.0"}`
- `POST /api/audit` -> HTTP `200`，`ok=true`, `error_count=0`, `warning_count=1`
- `POST /api/gen-form` -> HTTP `200`，`ok=true`, `interference_mm3=0.0`, `preview_png_b64` (`103,008` chars), `draft_heatmap_b64` (`53,612` chars), `assembly.step` 已落盘
- **视口审计**：`960×760` 桌面视口清晰整齐；`480×980` 窄侧栏修复后 4 个下拉框零截断、预览图与热力图单列清晰可读，全程无系统彩色 Emoji。

---

## v0.5.0 Plan B（T1–T6）全量深度验收报告（2026-12-24）

- **测试对象**：`v0.5.0` 双引擎自由定制外壳（自然语言配方解析 + 5 基体/挂载/装饰/开窗/凹刻字真 CAD + 本地 3D 模型 Base64 拖拽上传与 Z 轴旋转）+ `/ui` 本地热加载壳 + GitHub CI 兼容修复
- **运行环境**：Windows 11、Python `3.13.3`、Node.js（`eda-extension` ESLint + esbuild）、PrusaSlicer `2.9.8`、Microsoft Edge Headless、嘉立创EDA(专业版) `V4.1.128`

| 层级 | 测试范围 | 实测关键指标 | 状态 |
| :--- | :--- | :--- | :--- |
| **T1** | 全量 `pytest` + `.eext` 构建 + `impeccable detect` | **`109 passed, 0 failed`**（`463.10s`）；`npm run lint && npm run build` 0 错（产出 `eprj3-jigcraft-companion_v0.5.0.eext`）；`impeccable detect` 返回 **`[]`（0 告警）** | PASS |
| **T2** | 12 组中英文解析边界 + 6 组定制积木矩阵（M1–M6）+ OCP STEP 回读 | 12/12 解析边界全 PASS（捕获并修复超长 40 字刻字正则 `{1,20}`→`{1,80}` 截断 Bug）；6/6 积木矩阵 `interference=0.0 mm³`、上下壳 `watertight=True` 且 **`bodies=(1,1)`**、`BRepCheck_Analyzer` 全 **`brep_valid=True`**、包围盒误差 `<= 0.0042 mm`（M6 28° 斜面实心模具水密） | PASS |
| **T3** | 3D 模型 Base64 上传（0°/90°/180°/270°）+ 负向安全 | `0° / 90°(+模具) / 270°` 全部 `HTTP 200`、`interf=0.0 mm³`；负向边界 `.exe` → `HTTP 400`、损坏 Base64 → `HTTP 400`、31MB → `HTTP 413`；捕获并加固 `dfam.py` 空网格友好报错（`scale=1.8` 过小切空底壳时给出清晰中文指引） | PASS |
| **T4** | PrusaSlicer `2.9.8` 真机切片 + 3 块真实开源板跨板泛化 | **`18/18 PASS`、`0 FAIL`、100% `repaired=False`**（含 M1–M6 全部定制外壳与 M6/rot_90 两片式模具）；3 块板 × 2 定制配方 **`6/6 PASS`**、全部 `interf=0.0 mm³`、`watertight=True` | PASS |
| **T5** | `/ui` 热加载（含 `window.eda` 保留）+ 1.5s 离线回退 + 深色/窄屏 | `hot_reload_ok=True`（旧文案替换清除且状态栏提示「已从本地桥接热加载最新界面」）；`offline_fallback_ok=True`（关闭端口下正常显示「桥接未连接」，无白屏）；`980×720` 深色与 `480×820` 窄屏截图审阅通过 | PASS |
| **T6** | 嘉立创EDA V4.1.128 实机 11 接口联调 + CI 修复 | **11/11 接口 `HTTP 200` + `ok: true`**（含 `/ui`、`/ui/meta`、`/api/parse-recipe`、`/api/gen-form(custom)` 干涉 `0`、`/api/gen-shell` 真机 `format validate` `error:0, warning:0`、`/api/ai-shell(upload+90°)` `provider=file` 干涉 `0`）；`.github/workflows/ci.yml` 中 `eda-extension` 任务 `node-version` 由 `"24"` 调整为 LTS `"22"` | PASS |

### 本轮实测捕获并修复的 4 项真实问题
1. **`src/jigcraft/cad/custom_recipe.py`**：超长（>20 字符）带引号刻字原正则 `{1,20}` 不匹配导致返回空串；改为 `{1,80}` 后由 `_sanitize_engrave_text` 统一截断至 `20` 字符。
2. **`src/jigcraft/cad/dfam.py`**：外部网格自定义 `scale` 过小导致底壳被分型面切空（0 面片）时抛晦涩 `NoneType is not subscriptable`；已增加空网格检测与清晰中文引导报错。
3. **`src/jigcraft/cad/form_shell.py`**：大倾角（如 `28°`）`sloped_console` 顶盖 LED 导光通孔高度余量由 `+6.0 mm` 提至 `+25.0 mm`，消除斜顶高位导光窗被遮挡。
4. **`.github/workflows/ci.yml`**：将 `eda-extension` CI `node-version` 从 `"24"` 改为 LTS `"22"`。

---

## v0.6.0 路线 2（离线 Three.js 3D 视口 + 0-DRC 测试底板 + DXF 双向同步）实测验收（2026-12-24）

- **测试对象**：`eda-extension` v0.6.0（内置离线 `viewer3d.bundle.js`）、`bridge_server.py` v0.6.0（15 个接口：`+ /ui/viewer3d.js`, `/api/viewer-mesh`, `/api/plan-carrier-pcb`, `/api/sync-dxf`）、`carrier_pcb.py` 与 `dxf_sync.py` SSOT 抽离。
- **验证项**：
  1. `eda-extension` ESLint `0 error`、esbuild 打包 `viewer3d.bundle.js`（`585 KB`）与 `eprj3-jigcraft-companion_v0.6.0.eext`（`218 KB`，内含 `iframe/viewer3d.bundle.js`）通过。
  2. 无头 Edge SwiftShader WebGL 真实视口截图 4 张（浅色 3D 爆炸 14mm + Z 剖切 78%、深色 3D 爆炸 10mm、DXF 同步 TC-03 改版结果、480px 窄侧栏）全部视觉审阅通过；实测捕获并修复参考网格在爆炸时与底壳穿模、`[hidden]` 未覆盖 `.result-banner` 与清除按钮、`点击定位` 换行 3 处细节后复拍确认。
  3. 后端桥接与插件契约回归测试（含路径穿越 404、空探针 400、DXF `.exe` 400 / 坏 Base64 400 / 11MB 413 负向边界）全通过。


---

## v0.7.0 路线 3：受限 `build123d` 沙箱、外廓嫁接、3D 干涉红区与多轮自愈 Diff

- **核心与进阶能力**：
  - 双层隔离沙箱：[sandbox_worker.py](file:///c:/Users/dzs/Desktop/12345/eprj3-jigcraft/src/jigcraft/cad/sandbox_worker.py) + [code_sandbox.py](file:///c:/Users/dzs/Desktop/12345/eprj3-jigcraft/src/jigcraft/cad/code_sandbox.py)（AST 静态白名单、禁止双下划线属性与危险导入、独立子进程硬超时、环境变量脱敏、`OCP.BRepCheck_Analyzer` 合法性校验）。
  - 外廓嫁接模式：`custom_outer_solid` 接入 `generate_form_enclosure`，仅生成 `outer_solid` 即可复用分型、内腔掏空、LED/接口开窗、悬臂按键、紧固件与两片式翻模。
  - 3D 干涉红区高亮：`manifold3d` 布尔交集导出 `clash_overlay.stl`，离线 Three.js (`viewer3d.ts`) 使用半透明发光红材质（`depthTest: false`, `renderOrder = 20`）穿透壳体直观定位。
  - 多轮自愈 Diff 对比：计算相邻轮次 Unified Diff、干涉 Δ 与体积 Δ，在面板内按轮次切换检查并支持交叉定位冲突器件。
- **实测结果**：
  - `eda-extension`：`npm run lint`（0 error）& `npm run build` -> `eprj3-jigcraft-companion_v0.7.0.eext`。
  - 桥接服务：`http://127.0.0.1:18765/health` 返回 `version: "0.7.0"`，共 **16 个端点**；MCP Server 暴露 **13 个工具**。
  - 自动化回归（`test_route3_code_sandbox.py`、`test_route2_3d_carrier_dxf.py`、`test_bridge_server.py`、`test_wave_b_eext_step_panel.py`、`test_custom_recipe_and_upload.py`）：**19 passed**（覆盖 AST/超时拦截、干涉红区 STL、外廓嫁接自愈、13 工具 MCP、`POST /api/ai-codegen`）。
  - CLI 冒烟：`jigcraft ai-codegen examples/tc02_esp32_sensor_node/dut_ir.json --prompt "八角工业盒，带顶部视窗" --simulate-clash` -> `ok=True attempts=2 source=rules_heal brep=True watertight=True interf=0.0000mm3`。
  - 无头 Edge SwiftShader WebGL 实拍：`v07_1_codegen_clash_red_3d.png`、`v07_2_codegen_healed_diff.png`、`v07_3_codegen_graft_dark.png`、`v07_4_codegen_narrow_480.png` 均已通过视觉审阅（修复底栏版本号与 KPI Δ 双行排版）。

---

## v0.7.0 Plan B（L1–L5）全栈深度实测验收报告（2026-12-24）

- **测试对象**：`v0.7.0` 全栈功能（路线 1 清理修复 + 路线 2 离线 Three.js 3D 视口 / 0-DRC 载板 / DXF 双向同步 + 路线 3 `build123d` 受限沙箱、外廓嫁接、3D 干涉红区高亮与多轮自愈 Diff）
- **运行环境**：Windows 11（PowerShell 5.1）、Python `3.13.3`、Node.js（`eda-extension` ESLint + esbuild）、PrusaSlicer `2.9.8`（`prusa-slicer-console.exe`）、Microsoft Edge Headless（SwiftShader WebGL）、本地桥接 `127.0.0.1:18765`
- **外部 CAD 说明**：本机未安装 `FreeCADCmd`，因此 **L3** 的 AP214 STEP 互操作回读使用内置 OpenCASCADE（`OCP.STEPControl.STEPControl_Reader` + `BRepCheck_Analyzer` + `BRepGProp.VolumeProperties_s` + `BRepBndLib.Add_s`）完成几何与拓扑严格核验。

| 层级 | 测试范围 | 实测关键指标 | 状态 |
| :--- | :--- | :--- | :--- |
| **L1** | 全量 25 套 `pytest` 回归 + `.eext` v0.7.0 构建与包校验 | **`118 passed, 0 failed`**（`930.22s`）；修复 2 项 `code_sandbox.py` 细节并新增 1 项单测后 `test_route3_code_sandbox.py` **`6/6 passed`**（合计 `119`）；`npm run lint` 0 error、`npm run build` 产出 `eprj3-jigcraft-companion_v0.7.0.eext`（含 `extension.json` v0.7.0、`iframe/panel.html` `156,689 B`、`iframe/viewer3d.bundle.js` `585,415 B`） | PASS |
| **L2** | `build123d` 沙箱红队安全 + 几何边界 + 4 板 × 2 模式自愈矩阵 | **L2a 安全攻防 `10/10 PASS`**（`__import__`/`__subclasses__`/`getattr`/`open`/`subprocess`/`pathlib`/`ctypes`/`os.environ` 全部 `ast_security` 拦截，环境变量脱敏剔除密钥且保留运行必需键，`while True` 在 **`2.03s`** 硬超时终止）；**L2b 边界 `4/4 PASS`**（`empty_result_none`、`syntax_error`、`nested_buildpart_no_private`、`user_manual_heal_v2` `ok=True/brep=True/wt=True/interf=0.0`）；**L2c 多板矩阵 `8/8 PASS`**（`tc01`/`tc02`/`tc03`/`tc04` × `direct_shell` & `outer_graft`，全部 2 轮自愈、`brep_valid=True`、`watertight=True`、`interference=0.00 mm³`） | PASS |
| **L3** | OCP AP214 STEP 回读 + `clash_overlay.stl` + PrusaSlicer `2.9.8` 切片 | **STEP 回读 `28/28 PASS`**（`brep_valid=True`，单件体积相对误差 `0.0`，BBox 误差 `<= 0.004 mm`）；**干涉红区 `clash_overlay.stl` `7/7 PASS`**；**PrusaSlicer `2.9.8` 切片 `18/18 PASS`、`0 FAIL`、100% `auto_repaired=False`**（`direct_shell` 8 件 + `outer_graft` 与两片式模具 10 件） | PASS |
| **L4** | 本地桥接 16 接口 + 热加载 + 6 大功能页与真实视口截图审阅 | `/health`（`v0.7.0`, `16 endpoints`）、`/ui/meta` 热加载、Tab 1 机械审计（`ok=True`）、Tab 2 探针与 0-DRC 载板（实测 CDP 弹窗/横幅 `已新建 JigCarrier_Route3Demo | 2 针 · DRC=0 违规通过`）、Tab 3 外壳 `viewer-mesh`（`top_stl_bytes=464,884`）、Tab 4 自定义配方解析（`body_shape=octagon`）、Tab 5 自愈闭环（`19.45 mm³ → 0.00 mm³`、`diff_lines=7`）+ 手改代码重跑（`source=manual`, `attempts=1`, `0.00 mm³`）、Tab 6 DXF 同步（`ok=True`）全部通过；4 张真实视口截图已人工审阅 | PASS |
| **L5** | 真实 MCP `stdio` 13 工具协议 + CLI 契约验证 | MCP `stdio` **`13/13` 工具注册与 schema PASS**，实调 `generate_ai_codegen_shell_tool` 返回 `ok=True, attempts=2, source=rules_heal`；CLI **`3/3 PASS`**（`ai-codegen --graft-outer --simulate-clash`、`plan`、`sync-dxf`） | PASS |

### 本轮实测捕获并修复的 2 项真实缺陷（`src/jigcraft/cad/code_sandbox.py`）
1. **重复自愈注释叠加**：`repair_code_deterministically` 原正则 `TOP_CLEAR_MM\s*=\s*[0-9.]+`（及 `EXTRA_MARGIN_MM`）未吞并同行尾注，连续修复会在行尾叠加多个 `# auto-healed (+clearance)`；已改为 `(?:[ \t]*#.*)?` 幂等替换。
2. **手动代码超时无效重试**：`run_self_healing_codegen` 在 `initial_code` 模式下原仅对 `ast_security` 短路终止，遇到 `timeout` 仍会烧满 `max_attempts`；已扩展为 `res.stage_failed in ("ast_security", "timeout")` 立即返回。
- **回归单测**：新增 `test_repair_comment_dedup_and_manual_timeout_short_circuit`（`tests/test_route3_code_sandbox.py`），`6/6 PASS`。

### 已审阅截图与轻微视觉观察项
- 截图清单：`planb_v07_tab2_carrier.png`、`planb_v07_tab5_rerun.png`、`planb_v07_tab6_dxf.png`、`planb_v07_narrow_480.png`（零系统彩色 Emoji，3D WebGL 渲染清晰）。
- 轻微观察项（不阻断功能）：
  1. Tab 2 载板「板框模式」下拉框默认宽度下 `"异形外扩 (polygo"` 略微截断 1 字符；
  2. Tab 5 `planb_v07_tab5_rerun.png` 左下角捕获到无害的浏览器 `ResizeObserver loop completed with undelivered notifications.`；
  3. Tab 6 2D PIL 回退四视图右下角摘要含少量中文缺字豆腐块（不影响 DXF 几何校验）；
  4. `480×820` 窄侧栏顶部横排标签可滚动，`AI 3D 塑壳` 右侧边缘略有裁剪。
