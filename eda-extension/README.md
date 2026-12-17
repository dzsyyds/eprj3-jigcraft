# JigCraft 智治 · 嘉立创EDA专业版伴侣扩展 (`.eext`)

> **#嘉立创EDA AI生态热身赛 · 工具生态赛道**

本目录为 `eprj3-jigcraft` 的嘉立创 EDA 专业版官方 SDK（`pro-api-sdk`）伴侣扩展，提供 **PCB 视图顶部菜单 `JigCraft 智治`**：

- **导出 PCB 治具快照 (JSON)**：提取当前 PCB 板框（Layer 11）、器件封装、焊盘与过孔，输出标准 `<project>_jigcraft_snapshot.json`，可直接喂给 `jigcraft extract <snapshot>.json`。
- **导出 3D 器件高度模型 (OBJ)**：调用 `eda.pcb_ManufactureData.get3DFile(..., 'obj', ['Component Model'], 'Parts', true)` 导出器件 3D 模型，供 `--obj-3d` 精确提取真实器件高度。
- **查看 CLI / 原生外壳命令**：一键生成对应当前工程的 `extract`、`run-all` 与 `gen-shell --validate`（原生 `.epcb2` 3D 外壳）命令。

## 本地构建 `.eext`

要求 Node.js `>= 20.17.0`：

```powershell
cd eda-extension
npm ci
npm run lint
npm run build
```

构建产物位于 `eda-extension/build/dist/eprj3-jigcraft-companion_v0.1.0.eext`。

## 导入嘉立创 EDA 专业版

1. 打开嘉立创 EDA 专业版桌面客户端；
2. 顶部菜单栏 -> **高级** -> **扩展管理器...** -> **导入**；
3. 选择 `eprj3-jigcraft-companion_v0.1.0.eext` 即可在主页与 PCB 编辑器顶部看到 **JigCraft 智治** 菜单。
