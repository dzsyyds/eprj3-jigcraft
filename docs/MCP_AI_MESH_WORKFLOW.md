# AI 自然语言 → 外部 3D 网格 → 工程化外壳工作流指南

AI 生成的 3D 网格（`.glb`/`.obj`）天然只是实心观赏模型：**无壁厚、Y 轴朝上、常含非水密孔洞、没有 PCB 托架与 Type-C/LED 开口**。`eprj3-jigcraft` 通过 `jigcraft ai-shell` 与 MCP 工具 `generate_ai_shell_tool` 补齐最后一公里确定性工程编译。

---

## 一、零成本方案：Google Colab 免费 T4（15 GB VRAM）

Colab 免费 T4 无需购买商业 API Key，运行开源 `Tencent-Hunyuan/Hunyuan3D-2`（**Shape-Only 仅几何模式**，跳过 29 GB 贴图阶段，实占 ~6–10 GB）或 `TripoSR`（~6–8 GB）即可导出 `.glb` 白模，再在同一 Notebook 内编译为可打印外壳与翻模模具。

- **实测基准（Google Colab Tesla T4 15.64 GB VRAM）**：使用 `tencent/Hunyuan3D-2mini`（`hunyuan3d-dit-v2-mini`, Shape-Only, `transformers==4.46.3`）生成桌面小机器人白模耗时 **`97.62s`**，峰值显存 **`4442.4 MB`**；原始输出 `282,530` 顶点 / `565,056` 面水密网格，经轻量化至 `4,002` 顶点 / `8,000` 面水密 `.glb`（`144,796` 字节，SHA-256 `918502c9ab7a5e69c486c1fe378492fe9726bc4c67f4f8bb3e26c4a9e8590619`）。

- 直接打开配套 Notebook：[notebooks/ai_prompt_to_enclosure_colab.ipynb](../notebooks/ai_prompt_to_enclosure_colab.ipynb)
- 本地导入 Colab 导出的 `.glb` 一键编译：

```powershell
.\.venv\Scripts\jigcraft.exe ai-shell examples\tc02_esp32_sensor_node\dut_ir.json `
  --provider file `
  --mesh .\raw_ai_shell.glb `
  --mesh-up-axis y `
  --auto-repair-mesh `
  --mold --mold-type silicone `
  -o .\ai_enclosure_out
```

---

## 二、双 MCP 生态串联（Claude Desktop / Cursor / Antigravity）

如果你已有 **Meshy** 或 **Tripo3D** API Key，可将官方 3D MCP 与 `eprj3-jigcraft` MCP 并排配置，让 Agent 用自然语言先生成 `.glb`，再自动调用 `generate_ai_shell_tool`：

```json
{
  "mcpServers": {
    "meshy-mcp": {
      "command": "npx",
      "args": ["-y", "@meshy/mcp-server"],
      "env": {
        "MESHY_API_KEY": "<YOUR_MESHY_API_KEY>"
      }
    },
    "eprj3-jigcraft": {
      "command": "C:\\Users\\dzs\\Desktop\\12345\\eprj3-jigcraft\\.venv\\Scripts\\python.exe",
      "args": ["-m", "jigcraft.mcp_server"]
    }
  }
}
```

也可以直接由 `jigcraft ai-shell` 调用在线/自托管端点：
- 自托管 Hunyuan3D HTTP 服务：`jigcraft ai-shell dut_ir.json --provider hunyuan_http --endpoint-url http://127.0.0.1:8080/generate --prompt "..."`（或设置 `JIGCRAFT_HUNYUAN_URL`）
- Tripo3D OpenAPI：`set TRIPO_API_KEY=...` 后 `--provider tripo`
- Meshy OpenAPI：`set MESHY_API_KEY=...` 后 `--provider meshy`
- 离线复现固化案例（零 Key / CI 默认）：`--provider replay`
