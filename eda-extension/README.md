![JigCraft 智治 横幅](./images/banner.jpg)

# JigCraft 智治 · 嘉立创EDA专业版机电协同与产测治具工作台

> **#嘉立创EDA AI生态热身赛 · 工具生态赛道** · 版本 `v0.7.0` · 协议 `Apache-2.0`

**JigCraft 智治** 将「PCB 机械审计 → DFT 针床规划 → 1:1 镜像测试底板（0 DRC）→ 离线 Three.js 3D 装配与干涉红区 → AI 异形外壳 / 两片式翻模 → DXF 双向同步」完整闭环集成进 **嘉立创EDA（专业版）**。插件运行在本地扩展沙箱内，配合本机 Python 桥接服务 `jigcraft serve` 驱动 `build123d` / `trimesh` 工业级几何引擎。

---

## 核心能力（五大协同工作台模块）

1. **机械审计与画布定位**：实时提取当前 PCB 板框（Layer 11）、器件封装、独立焊盘、插件焊盘与过孔，执行净距 / 限高 / 定位孔审计；点击问题条目即可在嘉立创EDA画布中交叉高亮并自动缩放定位。
2. **单板 / 2×2 拼板 DFT 针床与 0-DRC 测试底板**：自动规划测试点与定位方式（`mounting_holes` / `corner_l_recess`），一键在当前工程新建 `JigCarrier_*` 镜像测试底板，完成 `RECT` 焊盘绘制、自动布线与严格模式 DRC 校验。
3. **离线 Three.js 3D 视口与干涉红区高亮**：内置离线 `Three.js` 3D 装配预览（无需外网 CDN），支持外壳/PCB 透视、爆炸查看、红区干涉体高亮及多轮自愈 Diff 对比。
4. **参数化 / AI 异形外壳与两片式翻模**：支持 `robot`、`puck`、自定义斜坡/视窗/刻字配方（`custom`）、拖拽上传外部 3D 网格嫁接，以及 `build123d` 受限沙箱代码生成与多轮干涉自愈，并可导出两片式翻模（Core & Cavity）与原生 `.epcb2`。
5. **DXF 双向同步与 2D 兜底审查**：导入结构工程师 DXF 轮廓与板内器件做坐标偏移和净距冲突检测，生成带中文标注的 4 视图报告与 0 冲突确认。

---

## 4 块真实工程实机验证（嘉立创EDA V4.1.128）

| 测试工程 | 尺寸 / 规模 | 机械审计 | DFT 针床 | 外壳 / 翻模 | 实机 `JigCarrier_*` 底板 |
| --- | --- | --- | --- | --- | --- |
| **555 呼吸灯** (`555-breathing-led-v2`) | `52.0 × 36.0 mm` · 29 器件 · 103 焊盘 | PASS（高亮 `C1, C2`） | 单板 `4/4` · 2×2 拼板 `16` 针 | `custom` 八角挂耳刻字 `555`（0 干涉） | **`4/4` 布通 · `2.74s` · DRC `0` 违规** |
| **DAPLink V2.0** | `40.0 × 40.0 mm` · 51 器件 · 228 焊盘 | PASS（检出 5 项 err） | 单板 `16/16` | `robot` 造型 + 外廓嫁接翻模（0 干涉） | **`16/16` 布通 · `19.98s` · DRC `0` 违规** |
| **ESP32-S3 墨水屏桌卡** | `99.44 × 67.94 mm` · 24 焊盘 · 94 过孔 | PASS（高亮 `H3`） | 单板 `12/12` · 2×2 拼板 `48` 针 | 斜坡 `EINK` 视窗开槽（0 干涉） | **`12/12` 布通 · `14.77s` · DRC `0` 违规** |
| **Type-C 充电板** (`typec charher`) | `30.0 × 30.0 mm` · 38 器件 · 123 焊盘 | PASS（检出 3 项 err） | 单板 `1/1` | `puck` 圆盘壳 + 外廓嫁接（0 干涉） | **`1/1` 布通 · `1.76s` · DRC `0` 违规** |

### 实机效果截图

| 1:1 镜像测试底板（DAPLink V2.0 · 16/16 布通 · 0 DRC） | 机器人造型外壳 4 视图（0.0000 mm³ 干涉） |
| --- | --- |
| ![DAPLink 0-DRC 测试底板](./images/demo_carrier_pcb.jpg) | ![DAPLink 机器人造型外壳 4 视图](./images/demo_3d_shell.jpg) |

| AI 沙箱外廓嫁接外壳 4 视图（ESP32-S3） | DXF 双向同步 2D 兜底审查 4 视图（555 呼吸灯） |
| --- | --- |
| ![ESP32-S3 AI 沙箱外廓嫁接外壳](./images/demo_codegen_shell.jpg) | ![555 DXF 双向同步审查 4 视图](./images/demo_dxf_sync.jpg) |

---

## 三步快速上手

### 1. 安装或导入扩展
- **扩展广场安装**：在嘉立创EDA（专业版）点击 **高级 → 扩展管理器 → 扩展广场**，搜索 `JigCraft 智治` 安装。
- **离线 `.eext` 导入**：在 **高级 → 扩展管理器 → 导入** 中选择 `eprj3-jigcraft-companion_v0.7.0.eext`。

### 2. 开启「允许外部交互」权限
打开 **高级 → 扩展管理器 → 已安装**，找到 **JigCraft 智治 · 机电协同与自由定制**，务必勾选：
- **允许外部交互**（用于连接本机 `127.0.0.1:18765` 桥接服务）
- **显示在顶部菜单**

### 3. 启动本地 Python 桥接服务
从项目仓库安装依赖后，在终端启动本地服务：

```powershell
git clone https://github.com/dzsyyds/eprj3-jigcraft.git
cd eprj3-jigcraft
python -m venv .venv
.\.venv\Scripts\pip install -e .
.\.venv\Scripts\jigcraft.exe serve --host 127.0.0.1 --port 18765
```

保持该终端运行，回到嘉立创EDA任意 PCB 文档顶部菜单 **JigCraft 智治 → 打开智治协同面板 (预览与定位)** 即可使用完整功能。

---

## 顶部菜单功能一览

| 作用域 | 菜单项 | 功能说明 |
| --- | --- | --- |
| 主页 | 查看 CLI / 原生外壳命令 | 生成当前工程对应的 `extract`、`run-all` 与 `gen-shell` 命令 |
| 主页 | 关于 JigCraft 智治... | 查看版本、能力栈与仓库信息 |
| PCB | 打开智治协同面板 (预览与定位) | 打开 `v0.7.0` 完整协同工作台（审计/DFT/3D 视口/底板/DXF/AI 外壳） |
| PCB | 导出 PCB 治具快照 (JSON) | 提取板框、器件、焊盘与过孔，导出 `<project>_jigcraft_snapshot.json` |
| PCB | 导出 3D 器件高度模型 (OBJ) | 导出器件 3D 模型（`.obj` 或 V4 `.zip`），供 `--obj-3d` 提取真实器件高度 |
| PCB | 一键机械审计 (本地桥接) | 通过本地桥接直接执行机械审计 |
| PCB | 一键生成异形外壳 (本地桥接) | 通过本地桥接快速生成参数化异形外壳 |
| PCB | 查看 CLI / 原生外壳命令 | 一键查看 CLI / `.epcb2` 原生外壳编译命令 |
| PCB | 关于 JigCraft 智治... | 查看扩展信息 |

---

## 隐私与安全说明

- **默认仅本机回环通信**：扩展默认仅与 `http://127.0.0.1:18765` 的本地 `jigcraft serve` 通信，不向任何第三方服务器上传工程数据。
- **不收集个人隐私**：不包含手机号、账号密钥或埋点统计脚本。
- **受限 AI 代码沙箱**：AI 外壳代码生成运行于 AST 白名单与受限执行环境中，仅在用户主动配置模型 API Key / 本地端点时发起模型调用。

---

## 本地构建 `.eext`

要求 Node.js `>= 20.17.0`：

```powershell
cd eda-extension
npm ci
npm run lint
npm run build
```

构建产物位于 `eda-extension/build/dist/eprj3-jigcraft-companion_v0.7.0.eext`。
