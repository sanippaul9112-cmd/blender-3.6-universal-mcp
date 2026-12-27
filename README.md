# Blender 3.6 Universal MCP Bridge

Connect **Blender 3.6** to any MCP-compatible AI client — **Antigravity, Claude Desktop, Claude Code, Codex, OpenCode, FreeBuff, OpenClaw, Hermes**, and more — via a single standard MCP `stdio` server.

## Quick Connect Prompt for Any AI

Copy and paste this single line into any AI chat or coding agent on any device:

```text
Connect to my local Blender 3.6 MCP Bridge on 127.0.0.1:9876 (repo: addon/blender_mcp_addon.py and server/blender_mcp_server.py); first send a JSON {"command":"ping","params":{},"client":"<YOUR_CLIENT_NAME>"} over TCP (newline-delimited) to verify the add-on is active, and if unreachable tell me to install/enable addon/blender_mcp_addon.py in Blender 3.6 (Edit > Preferences > Add-ons > MCP Bridge), otherwise use the MCP server or direct TCP JSON commands for full scene inspection, viewport vision capture, modeling, animation, camera shots, and bpy execution.
```

## Architecture

```text
[AI Client: Antigravity / Claude / Codex / OpenCode / FreeBuff / OpenClaw / Hermes]
        │  MCP (stdio)
        ▼
[server/blender_mcp_server.py]  (FastMCP)
        │  Local TCP JSON (127.0.0.1:9876)
        ▼
[addon/blender_mcp_addon.py]    (Runs inside Blender 3.6 main thread via bpy.app.timers)
```

## 1. Install the Blender 3.6 Add-on

1. Open **Blender 3.6**.
2. Go to **Edit → Preferences → Add-ons → Install...**.
3. Select [`addon/blender_mcp_addon.py`](addon/blender_mcp_addon.py).
4. Enable **System: Blender 3.6 MCP Bridge**.
5. Open the 3D Viewport sidebar (`N`) → **MCP Bridge** tab to confirm it says `Status: Running (127.0.0.1:9876)`.

## 2. Install Python Dependency for the MCP Server

```powershell
pip install -r requirements.txt
```

## 3. Connect Your AI Clients

Use [`configs/mcp_config.json`](configs/mcp_config.json) as your template. Most MCP clients use the exact same `mcpServers` JSON format:

- **Antigravity**: Add the `blender-3.6` entry from `configs/mcp_config.json` to your MCP config.
- **Claude Desktop**: `%APPDATA%\Claude\claude_desktop_config.json`
- **Claude Code**: `.mcp.json` in your project root, or run (replace `<PATH_TO_REPO>` with your extracted/cloned folder path):
  ```powershell
  claude mcp add blender-3.6 -- python "<PATH_TO_REPO>/server/blender_mcp_server.py"
  ```
- **Codex / OpenCode / FreeBuff / OpenClaw / Hermes**: Register a `stdio` MCP server with:
  - **Command**: `python`
  - **Args**: `["<PATH_TO_REPO>/server/blender_mcp_server.py"]`
  - **Env** (optional): `BLENDER_HOST=127.0.0.1`, `BLENDER_PORT=9876`

## Available MCP Tools

| Tool | Description |
| :--- | :--- |
| `blender_ping` | Verify connection, Blender version, file path, and active scene |
| `blender_get_scene_info` | Inspect objects, transforms, meshes, cameras, lights, collections, materials, render settings |
| `blender_get_object_info` | Detailed info on a specific or active object |
| `blender_create_primitive` | Create meshes, cameras, lights, or empties |
| `blender_transform_object` | Move, rotate, or scale objects |
| `blender_delete_object` | Remove objects from the scene |
| `blender_set_material` | Create/update Principled BSDF materials |
| `blender_add_modifier` | Add modifiers (`SUBSURF`, `BEVEL`, `MIRROR`, `ARRAY`, `BOOLEAN`, etc.) |
| `blender_set_render_settings` | Configure Cycles/Eevee/Workbench, resolution, samples, frame |
| `blender_capture_viewport` | Capture a PNG screenshot of the 3D viewport or render |
| `blender_execute_python` | Run full `bpy` Python scripts on Blender's main thread |
| `blender_save_file` | Save the current `.blend` file |
