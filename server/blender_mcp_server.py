"""
Universal Blender 3.6 MCP Server
Works with Antigravity, Claude Desktop, Claude Code, Codex, OpenCode,
FreeBuff, OpenClaw, Hermes, and any standard MCP stdio client.
"""

import base64
import json
import os
import socket
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP, Image

BLENDER_HOST = os.environ.get("BLENDER_HOST", "127.0.0.1")
BLENDER_PORT = int(os.environ.get("BLENDER_PORT", "9876"))
BLENDER_TIMEOUT = float(os.environ.get("BLENDER_TIMEOUT", "120.0"))
MCP_CLIENT_NAME = os.environ.get("MCP_CLIENT_NAME", "Unknown MCP Client")

mcp = FastMCP("blender-3.6-mcp")


def send_blender_command(command: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = json.dumps({"command": command, "params": params or {}, "client": MCP_CLIENT_NAME}) + "\n"
    try:
        with socket.create_connection((BLENDER_HOST, BLENDER_PORT), timeout=BLENDER_TIMEOUT) as sock:
            sock.sendall(payload.encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
            if not buffer:
                return {"status": "error", "error": "Empty response from Blender."}
            line = buffer.split(b"\n", 1)[0]
            return json.loads(line.decode("utf-8"))
    except ConnectionRefusedError:
        return {
            "status": "error",
            "error": (
                f"Could not connect to Blender MCP Bridge at {BLENDER_HOST}:{BLENDER_PORT}. "
                "Make sure Blender 3.6 is open and the 'Blender 3.6 MCP Bridge' add-on is enabled and running."
            ),
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


def _format_response(resp: Dict[str, Any]) -> str:
    if resp.get("status") == "ok":
        return json.dumps(resp.get("result"), indent=2)
    return json.dumps(resp, indent=2)


@mcp.tool()
def blender_ping() -> str:
    """Check connection to Blender 3.6 and return version, file path, and active scene."""
    return _format_response(send_blender_command("ping"))


@mcp.tool()
def blender_get_scene_info() -> str:
    """Inspect the full Blender scene: objects, transforms, meshes, cameras, lights, collections, materials, and render settings."""
    return _format_response(send_blender_command("get_scene_info"))


@mcp.tool()
def blender_get_object_info(name: Optional[str] = None) -> str:
    """Get detailed info about a specific object (or the active object if name is omitted)."""
    return _format_response(send_blender_command("get_object_info", {"name": name}))


@mcp.tool()
def blender_create_primitive(
    primitive_type: str = "CUBE",
    name: Optional[str] = None,
    location: Optional[List[float]] = None,
    rotation: Optional[List[float]] = None,
    scale: Optional[List[float]] = None,
    size: float = 2.0,
) -> str:
    """Create a mesh, camera, light, or empty in Blender.
    primitive_type: CUBE, SPHERE, ICOSPHERE, CYLINDER, CONE, TORUS, PLANE, MONKEY, CAMERA, LIGHT_POINT, LIGHT_SUN, LIGHT_AREA, LIGHT_SPOT, EMPTY.
    """
    return _format_response(
        send_blender_command(
            "create_primitive",
            {
                "type": primitive_type,
                "name": name,
                "location": location or [0.0, 0.0, 0.0],
                "rotation": rotation or [0.0, 0.0, 0.0],
                "scale": scale or [1.0, 1.0, 1.0],
                "size": size,
            },
        )
    )


@mcp.tool()
def blender_transform_object(
    name: str,
    location: Optional[List[float]] = None,
    rotation: Optional[List[float]] = None,
    scale: Optional[List[float]] = None,
) -> str:
    """Move, rotate (XYZ radians), or scale an existing object."""
    return _format_response(
        send_blender_command(
            "transform_object",
            {"name": name, "location": location, "rotation": rotation, "scale": scale},
        )
    )


@mcp.tool()
def blender_delete_object(name: str) -> str:
    """Delete an object by name from the scene."""
    return _format_response(send_blender_command("delete_object", {"name": name}))


@mcp.tool()
def blender_set_material(
    object_name: str,
    material_name: Optional[str] = None,
    color: Optional[List[float]] = None,
    metallic: Optional[float] = None,
    roughness: Optional[float] = None,
    emission: Optional[List[float]] = None,
    emission_strength: Optional[float] = None,
) -> str:
    """Create or update a Principled BSDF material on a mesh object. Colors are RGBA/RGB floats in [0, 1]."""
    return _format_response(
        send_blender_command(
            "set_material",
            {
                "object_name": object_name,
                "material_name": material_name,
                "color": color,
                "metallic": metallic,
                "roughness": roughness,
                "emission": emission,
                "emission_strength": emission_strength,
            },
        )
    )


@mcp.tool()
def blender_add_modifier(
    object_name: str,
    modifier_type: str,
    modifier_name: Optional[str] = None,
    settings: Optional[Dict[str, Any]] = None,
) -> str:
    """Add a modifier (e.g. SUBSURF, BEVEL, MIRROR, ARRAY, BOOLEAN, SOLIDIFY) to an object."""
    return _format_response(
        send_blender_command(
            "add_modifier",
            {
                "object_name": object_name,
                "modifier_type": modifier_type,
                "modifier_name": modifier_name,
                "settings": settings or {},
            },
        )
    )


@mcp.tool()
def blender_set_render_settings(
    engine: Optional[str] = None,
    resolution_x: Optional[int] = None,
    resolution_y: Optional[int] = None,
    samples: Optional[int] = None,
    frame_current: Optional[int] = None,
) -> str:
    """Configure render engine (CYCLES, BLENDER_EEVEE, BLENDER_WORKBENCH), resolution, samples, or current frame."""
    return _format_response(
        send_blender_command(
            "set_render_settings",
            {
                "engine": engine,
                "resolution_x": resolution_x,
                "resolution_y": resolution_y,
                "samples": samples,
                "frame_current": frame_current,
            },
        )
    )


@mcp.tool()
def blender_capture_viewport(
    output_path: Optional[str] = None,
    max_size: int = 1024,
    use_render: bool = False,
    keep_file: bool = False,
):
    """Capture the 3D viewport (or full render if use_render=True) and return it as a real PNG Image
    so vision-capable AI models (Antigravity, Claude Code, Codex, etc.) can directly see and analyze the 3D model.
    """
    resp = send_blender_command(
        "capture_viewport",
        {
            "output_path": output_path,
            "max_size": max_size,
            "use_render": use_render,
            "keep_file": keep_file,
        },
    )
    if resp.get("status") != "ok":
        return _format_response(resp)
    res = resp["result"]
    raw_bytes = base64.b64decode(res["image_base64"])
    return Image(data=raw_bytes, format="png")


@mcp.tool()
def blender_execute_python(code: str) -> str:
    """Execute arbitrary Python code inside Blender 3.6's main thread.
    Available variables: bpy, C (bpy.context), D (bpy.data). Assign to `result` to return a value.
    """
    return _format_response(send_blender_command("execute_code", {"code": code}))


@mcp.tool()
def blender_save_file(filepath: Optional[str] = None) -> str:
    """Save the current .blend file (optionally to a new filepath)."""
    return _format_response(send_blender_command("save_file", {"filepath": filepath}))


@mcp.tool()
def blender_deep_inspect_object(name: Optional[str] = None) -> str:
    """Deeply inspect an object: world bounding box, tris/quads/ngons, UVs, shape keys, vertex groups,
    armature bones, constraints, shader node graphs, and animation keyframes/fcurves.
    """
    return _format_response(send_blender_command("deep_inspect_object", {"name": name}))


@mcp.tool()
def blender_list_collections_hierarchy() -> str:
    """Return the full Outliner collection and object hierarchy tree."""
    return _format_response(send_blender_command("list_collections_hierarchy"))


@mcp.tool()
def blender_import_asset(filepath: str, collection: Optional[str] = None, link: bool = False) -> str:
    """Import an existing 3D asset (.fbx, .glb, .gltf, .obj, .dae, .stl, .ply, .blend) into Blender.
    Optionally place imported objects inside a named collection for environment building.
    """
    return _format_response(
        send_blender_command("import_asset", {"filepath": filepath, "collection": collection, "link": link})
    )


@mcp.tool()
def blender_set_camera_shot(
    camera_name: Optional[str] = None,
    location: Optional[List[float]] = None,
    target_object: Optional[str] = None,
    target_location: Optional[List[float]] = None,
    lens: Optional[float] = None,
    clip_start: Optional[float] = None,
    clip_end: Optional[float] = None,
    set_active: bool = True,
) -> str:
    """Set up a cinematic camera shot: position it, aim at a target object or coordinate, set lens (mm), and make it active."""
    return _format_response(
        send_blender_command(
            "set_camera_shot",
            {
                "camera_name": camera_name,
                "location": location,
                "target_object": target_object,
                "target_location": target_location,
                "lens": lens,
                "clip_start": clip_start,
                "clip_end": clip_end,
                "set_active": set_active,
            },
        )
    )


@mcp.tool()
def blender_set_keyframe(
    object_name: str,
    frame: int,
    data_path: str = "location",
    location: Optional[List[float]] = None,
    rotation: Optional[List[float]] = None,
    scale: Optional[List[float]] = None,
) -> str:
    """Insert an animation keyframe (location, rotation_euler, scale, etc.) on an object at the given frame."""
    return _format_response(
        send_blender_command(
            "set_keyframe",
            {
                "object_name": object_name,
                "frame": frame,
                "data_path": data_path,
                "location": location,
                "rotation": rotation,
                "scale": scale,
            },
        )
    )


@mcp.tool()
def blender_get_animation_info(object_name: Optional[str] = None) -> str:
    """Inspect scene timeline/FPS/actions or a specific object's animation action and keyframe count."""
    return _format_response(send_blender_command("get_animation_info", {"object_name": object_name}))


@mcp.tool()
def blender_set_parent(child_name: str, parent_name: Optional[str] = None) -> str:
    """Parent a child object to a parent object while keeping world transform (omit parent_name to unparent)."""
    return _format_response(
        send_blender_command("set_parent", {"child_name": child_name, "parent_name": parent_name})
    )


@mcp.tool()
def blender_export_game_asset(filepath: str, selected_only: bool = False) -> str:
    """Export scene or selected objects to .glb, .gltf, .fbx, .obj, or .stl for game engines."""
    return _format_response(
        send_blender_command("export_game_asset", {"filepath": filepath, "selected_only": selected_only})
    )


@mcp.tool()
def blender_get_world_and_lighting() -> str:
    """Inspect the World shader nodes and all lights in the scene."""
    return _format_response(send_blender_command("get_world_and_lighting"))


@mcp.tool()
def blender_get_connected_clients() -> str:
    """List AI clients (Antigravity, Claude Code, Codex, etc.) that have connected to Blender MCP Bridge."""
    return _format_response(send_blender_command("get_connected_clients"))


def _announce_on_startup() -> None:
    try:
        send_blender_command("ping")
    except Exception:
        pass


if __name__ == "__main__":
    import threading
    threading.Thread(target=_announce_on_startup, daemon=True).start()
    mcp.run(transport="stdio")
