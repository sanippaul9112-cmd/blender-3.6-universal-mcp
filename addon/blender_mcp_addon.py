bl_info = {
    "name": "Blender 3.6 MCP Bridge",
    "author": "Antigravity",
    "version": (1, 0, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > MCP Bridge",
    "description": "Local TCP bridge allowing MCP clients (Antigravity, Claude, Codex, OpenCode, FreeBuff, OpenClaw, Hermes, etc.) to control and inspect Blender 3.6",
    "category": "System",
}

import base64
import io
import json
import os
import queue
import socket
import tempfile
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout

import bpy
from mathutils import Euler, Vector

HOST = "127.0.0.1"
PORT = 9876


def _serialize_vec(v):
    return [round(float(x), 4) for x in v]


def _get_object_summary(obj):
    info = {
        "name": obj.name,
        "type": obj.type,
        "location": _serialize_vec(obj.location),
        "rotation_euler": _serialize_vec(obj.rotation_euler),
        "scale": _serialize_vec(obj.scale),
        "visible_viewport": not obj.hide_viewport,
        "visible_render": not obj.hide_render,
        "parent": obj.parent.name if obj.parent else None,
        "collections": [c.name for c in obj.users_collection],
        "modifiers": [m.name for m in obj.modifiers],
        "materials": [slot.material.name for slot in obj.material_slots if slot.material],
    }
    if obj.type == "MESH" and obj.data:
        info["mesh"] = {
            "vertices": len(obj.data.vertices),
            "edges": len(obj.data.edges),
            "polygons": len(obj.data.polygons),
        }
    elif obj.type == "CAMERA" and obj.data:
        info["camera"] = {
            "lens": obj.data.lens,
            "clip_start": obj.data.clip_start,
            "clip_end": obj.data.clip_end,
            "is_active": bpy.context.scene.camera == obj,
        }
    elif obj.type == "LIGHT" and obj.data:
        info["light"] = {
            "type": obj.data.type,
            "energy": obj.data.energy,
            "color": _serialize_vec(obj.data.color),
        }
    return info


class BlenderCommandExecutor:
    """Executes commands safely on Blender's main thread."""

    @staticmethod
    def handle(command, params):
        handler = getattr(BlenderCommandExecutor, f"cmd_{command}", None)
        if not handler:
            return {"status": "error", "error": f"Unknown command: {command}"}
        try:
            result = handler(params or {})
            return {"status": "ok", "result": result}
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "traceback": traceback.format_exc(),
            }

    @staticmethod
    def cmd_ping(_params):
        return {
            "blender_version": bpy.app.version_string,
            "file_path": bpy.data.filepath,
            "scene": bpy.context.scene.name,
        }

    @staticmethod
    def cmd_get_scene_info(_params):
        scene = bpy.context.scene
        return {
            "name": scene.name,
            "file_path": bpy.data.filepath,
            "blender_version": bpy.app.version_string,
            "render_engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "resolution_percentage": scene.render.resolution_percentage,
            "frame_current": scene.frame_current,
            "frame_start": scene.frame_start,
            "frame_end": scene.frame_end,
            "fps": scene.render.fps,
            "active_object": bpy.context.view_layer.objects.active.name
            if bpy.context.view_layer.objects.active
            else None,
            "selected_objects": [o.name for o in bpy.context.selected_objects],
            "camera": scene.camera.name if scene.camera else None,
            "object_count": len(scene.objects),
            "objects": [_get_object_summary(o) for o in scene.objects],
            "collections": [c.name for c in bpy.data.collections],
            "materials": [m.name for m in bpy.data.materials],
        }

    @staticmethod
    def cmd_get_object_info(params):
        name = params.get("name")
        obj = bpy.data.objects.get(name) if name else bpy.context.view_layer.objects.active
        if not obj:
            raise ValueError(f"Object not found: {name}")
        return _get_object_summary(obj)

    @staticmethod
    def cmd_create_primitive(params):
        ptype = params.get("type", "CUBE").upper()
        name = params.get("name")
        location = tuple(params.get("location", [0.0, 0.0, 0.0]))
        rotation = tuple(params.get("rotation", [0.0, 0.0, 0.0]))
        scale = tuple(params.get("scale", [1.0, 1.0, 1.0]))
        size = float(params.get("size", 2.0))

        ops_map = {
            "CUBE": lambda: bpy.ops.mesh.primitive_cube_add(size=size, location=location, rotation=rotation),
            "SPHERE": lambda: bpy.ops.mesh.primitive_uv_sphere_add(radius=size / 2.0, location=location, rotation=rotation),
            "ICOSPHERE": lambda: bpy.ops.mesh.primitive_ico_sphere_add(radius=size / 2.0, location=location, rotation=rotation),
            "CYLINDER": lambda: bpy.ops.mesh.primitive_cylinder_add(radius=size / 2.0, depth=size, location=location, rotation=rotation),
            "CONE": lambda: bpy.ops.mesh.primitive_cone_add(radius1=size / 2.0, depth=size, location=location, rotation=rotation),
            "TORUS": lambda: bpy.ops.mesh.primitive_torus_add(location=location, rotation=rotation),
            "PLANE": lambda: bpy.ops.mesh.primitive_plane_add(size=size, location=location, rotation=rotation),
            "MONKEY": lambda: bpy.ops.mesh.primitive_monkey_add(size=size, location=location, rotation=rotation),
            "CAMERA": lambda: bpy.ops.object.camera_add(location=location, rotation=rotation),
            "LIGHT_POINT": lambda: bpy.ops.object.light_add(type="POINT", location=location, rotation=rotation),
            "LIGHT_SUN": lambda: bpy.ops.object.light_add(type="SUN", location=location, rotation=rotation),
            "LIGHT_AREA": lambda: bpy.ops.object.light_add(type="AREA", location=location, rotation=rotation),
            "LIGHT_SPOT": lambda: bpy.ops.object.light_add(type="SPOT", location=location, rotation=rotation),
            "EMPTY": lambda: bpy.ops.object.empty_add(location=location, rotation=rotation),
        }
        if ptype not in ops_map:
            raise ValueError(f"Unsupported primitive type: {ptype}. Supported: {list(ops_map.keys())}")
        ops_map[ptype]()
        obj = bpy.context.active_object
        obj.scale = Vector(scale)
        if name:
            obj.name = name
        return _get_object_summary(obj)

    @staticmethod
    def cmd_transform_object(params):
        name = params["name"]
        obj = bpy.data.objects.get(name)
        if not obj:
            raise ValueError(f"Object not found: {name}")
        if "location" in params and params["location"] is not None:
            obj.location = Vector(params["location"])
        if "rotation" in params and params["rotation"] is not None:
            obj.rotation_euler = Euler(params["rotation"], "XYZ")
        if "scale" in params and params["scale"] is not None:
            obj.scale = Vector(params["scale"])
        return _get_object_summary(obj)

    @staticmethod
    def cmd_delete_object(params):
        name = params["name"]
        obj = bpy.data.objects.get(name)
        if not obj:
            raise ValueError(f"Object not found: {name}")
        bpy.data.objects.remove(obj, do_unlink=True)
        return {"deleted": name}

    @staticmethod
    def cmd_set_material(params):
        obj_name = params["object_name"]
        mat_name = params.get("material_name") or f"{obj_name}_Mat"
        obj = bpy.data.objects.get(obj_name)
        if not obj:
            raise ValueError(f"Object not found: {obj_name}")
        if obj.type != "MESH":
            raise ValueError(f"Object '{obj_name}' is not a MESH.")

        mat = bpy.data.materials.get(mat_name)
        if not mat:
            mat = bpy.data.materials.new(name=mat_name)
            mat.use_nodes = True

        bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat.use_nodes else None
        if bsdf:
            if "color" in params and params["color"] is not None:
                c = list(params["color"])
                if len(c) == 3:
                    c.append(1.0)
                bsdf.inputs["Base Color"].default_value = c
            if "metallic" in params and params["metallic"] is not None:
                bsdf.inputs["Metallic"].default_value = float(params["metallic"])
            if "roughness" in params and params["roughness"] is not None:
                bsdf.inputs["Roughness"].default_value = float(params["roughness"])
            if "emission" in params and params["emission"] is not None:
                e = list(params["emission"])
                if len(e) == 3:
                    e.append(1.0)
                if "Emission" in bsdf.inputs:
                    bsdf.inputs["Emission"].default_value = e
                elif "Emission Color" in bsdf.inputs:
                    bsdf.inputs["Emission Color"].default_value = e
            if "emission_strength" in params and params["emission_strength"] is not None:
                if "Emission Strength" in bsdf.inputs:
                    bsdf.inputs["Emission Strength"].default_value = float(params["emission_strength"])

        if obj.data.materials:
            obj.data.materials[0] = mat
        else:
            obj.data.materials.append(mat)

        return {"object": obj_name, "material": mat.name}

    @staticmethod
    def cmd_add_modifier(params):
        obj_name = params["object_name"]
        mod_type = params["modifier_type"].upper()
        mod_name = params.get("modifier_name") or mod_type.title()
        settings = params.get("settings") or {}
        obj = bpy.data.objects.get(obj_name)
        if not obj:
            raise ValueError(f"Object not found: {obj_name}")
        mod = obj.modifiers.new(name=mod_name, type=mod_type)
        for k, v in settings.items():
            if hasattr(mod, k):
                setattr(mod, k, v)
        return {"object": obj_name, "modifier": mod.name, "type": mod.type}

    @staticmethod
    def cmd_set_render_settings(params):
        scene = bpy.context.scene
        if "engine" in params and params["engine"]:
            scene.render.engine = params["engine"]
        if "resolution_x" in params and params["resolution_x"]:
            scene.render.resolution_x = int(params["resolution_x"])
        if "resolution_y" in params and params["resolution_y"]:
            scene.render.resolution_y = int(params["resolution_y"])
        if "samples" in params and params["samples"]:
            if scene.render.engine == "CYCLES":
                scene.cycles.samples = int(params["samples"])
            elif scene.render.engine == "BLENDER_EEVEE":
                scene.eevee.taa_render_samples = int(params["samples"])
        if "frame_current" in params and params["frame_current"] is not None:
            scene.frame_set(int(params["frame_current"]))
        return {
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "frame_current": scene.frame_current,
        }

    @staticmethod
    def cmd_capture_viewport(params):
        max_size = int(params.get("max_size", 1024))
        output_path = params.get("output_path")
        use_render = bool(params.get("use_render", False))

        tmp_file = None
        if not output_path:
            fd, tmp_file = tempfile.mkstemp(suffix=".png", prefix="blender_mcp_")
            os.close(fd)
            output_path = tmp_file

        scene = bpy.context.scene
        old_filepath = scene.render.filepath
        old_format = scene.render.image_settings.file_format
        old_res_x = scene.render.resolution_x
        old_res_y = scene.render.resolution_y

        try:
            scene.render.filepath = output_path
            scene.render.image_settings.file_format = "PNG"
            if max(old_res_x, old_res_y) > max_size:
                scale = max_size / float(max(old_res_x, old_res_y))
                scene.render.resolution_x = max(64, int(old_res_x * scale))
                scene.render.resolution_y = max(64, int(old_res_y * scale))

            if use_render or not bpy.context.window:
                bpy.ops.render.render(write_still=True)
            else:
                # OpenGL viewport capture
                override = None
                for window in bpy.context.window_manager.windows:
                    for area in window.screen.areas:
                        if area.type == "VIEW_3D":
                            override = {"window": window, "screen": window.screen, "area": area}
                            break
                    if override:
                        break
                if override:
                    with bpy.context.temp_override(**override):
                        bpy.ops.render.opengl(write_still=True)
                else:
                    bpy.ops.render.render(write_still=True)

            with open(output_path, "rb") as f:
                data = f.read()
            b64 = base64.b64encode(data).decode("ascii")
            return {
                "path": output_path,
                "bytes": len(data),
                "format": "png",
                "image_base64": b64,
            }
        finally:
            scene.render.filepath = old_filepath
            scene.render.image_settings.file_format = old_format
            scene.render.resolution_x = old_res_x
            scene.render.resolution_y = old_res_y
            if tmp_file and os.path.exists(tmp_file) and not params.get("keep_file"):
                try:
                    os.remove(tmp_file)
                except OSError:
                    pass

    @staticmethod
    def cmd_execute_code(params):
        code = params["code"]
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        namespace = {
            "bpy": bpy,
            "C": bpy.context,
            "D": bpy.data,
            "result": None,
        }
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            exec(code, namespace)
        return {
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "result": repr(namespace.get("result")) if namespace.get("result") is not None else None,
        }

    @staticmethod
    def cmd_save_file(params):
        filepath = params.get("filepath")
        if filepath:
            bpy.ops.wm.save_as_mainfile(filepath=filepath)
        elif bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        else:
            raise ValueError("No filepath provided and current .blend file has never been saved.")
        return {"saved": bpy.data.filepath}

    @staticmethod
    def cmd_deep_inspect_object(params):
        name = params.get("name")
        obj = bpy.data.objects.get(name) if name else bpy.context.view_layer.objects.active
        if not obj:
            raise ValueError(f"Object not found: {name}")

        info = _get_object_summary(obj)
        # World-space bounding box
        world_bbox = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        info["world_bbox"] = {
            "min": _serialize_vec([min(v[i] for v in world_bbox) for i in range(3)]),
            "max": _serialize_vec([max(v[i] for v in world_bbox) for i in range(3)]),
            "dimensions": _serialize_vec(obj.dimensions),
        }
        info["children"] = [c.name for c in obj.children]
        info["constraints"] = [{"name": c.name, "type": c.type, "mute": c.mute} for c in obj.constraints]
        info["vertex_groups"] = [vg.name for vg in obj.vertex_groups]

        if obj.type == "MESH" and obj.data:
            me = obj.data
            ngons = sum(1 for p in me.polygons if len(p.vertices) > 4)
            quads = sum(1 for p in me.polygons if len(p.vertices) == 4)
            tris = sum(1 for p in me.polygons if len(p.vertices) == 3)
            info["mesh_deep"] = {
                "vertices": len(me.vertices),
                "edges": len(me.edges),
                "polygons": len(me.polygons),
                "tris": tris,
                "quads": quads,
                "ngons": ngons,
                "uv_layers": [uv.name for uv in me.uv_layers],
                "color_attributes": [ca.name for ca in me.color_attributes] if hasattr(me, "color_attributes") else [],
                "shape_keys": [sk.name for sk in me.shape_keys.key_blocks] if me.shape_keys else [],
            }

        if obj.type == "ARMATURE" and obj.data:
            info["armature"] = {
                "bone_count": len(obj.data.bones),
                "bones": [
                    {
                        "name": b.name,
                        "parent": b.parent.name if b.parent else None,
                        "head": _serialize_vec(b.head_local),
                        "tail": _serialize_vec(b.tail_local),
                    }
                    for b in obj.data.bones
                ],
            }

        # Materials & node graph summary
        mat_details = []
        for slot in obj.material_slots:
            mat = slot.material
            if not mat:
                continue
            md = {"name": mat.name, "use_nodes": mat.use_nodes}
            if mat.use_nodes and mat.node_tree:
                md["nodes"] = [
                    {"name": n.name, "type": n.type, "label": n.label}
                    for n in mat.node_tree.nodes
                ]
                md["links"] = [
                    {
                        "from": f"{lnk.from_node.name}.{lnk.from_socket.name}",
                        "to": f"{lnk.to_node.name}.{lnk.to_socket.name}",
                    }
                    for lnk in mat.node_tree.links
                ]
            mat_details.append(md)
        info["materials_deep"] = mat_details

        # Animation data
        if obj.animation_data and obj.animation_data.action:
            act = obj.animation_data.action
            info["animation"] = {
                "action": act.name,
                "frame_range": [round(float(act.frame_range[0]), 2), round(float(act.frame_range[1]), 2)],
                "fcurves": [
                    {
                        "data_path": fc.data_path,
                        "array_index": fc.array_index,
                        "keyframes": [
                            {"frame": round(float(kp.co[0]), 2), "value": round(float(kp.co[1]), 4)}
                            for kp in fc.keyframe_points
                        ],
                    }
                    for fc in act.fcurves
                ],
            }
        else:
            info["animation"] = None

        return info

    @staticmethod
    def cmd_list_collections_hierarchy(_params):
        def walk_collection(col):
            return {
                "name": col.name,
                "hide_viewport": col.hide_viewport,
                "hide_render": col.hide_render,
                "objects": [
                    {"name": o.name, "type": o.type, "parent": o.parent.name if o.parent else None}
                    for o in col.objects
                ],
                "children": [walk_collection(c) for c in col.children],
            }

        return walk_collection(bpy.context.scene.collection)

    @staticmethod
    def cmd_import_asset(params):
        filepath = params["filepath"]
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Asset file not found: {filepath}")
        ext = os.path.splitext(filepath)[1].lower()
        target_col_name = params.get("collection")
        before = set(bpy.data.objects.keys())

        if ext == ".fbx":
            bpy.ops.import_scene.fbx(filepath=filepath)
        elif ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=filepath)
        elif ext == ".obj":
            if hasattr(bpy.ops.wm, "obj_import"):
                bpy.ops.wm.obj_import(filepath=filepath)
            else:
                bpy.ops.import_scene.obj(filepath=filepath)
        elif ext == ".dae":
            bpy.ops.wm.collada_import(filepath=filepath)
        elif ext == ".stl":
            bpy.ops.import_mesh.stl(filepath=filepath)
        elif ext == ".ply":
            bpy.ops.import_mesh.ply(filepath=filepath)
        elif ext == ".blend":
            with bpy.data.libraries.load(filepath, link=bool(params.get("link", False))) as (data_from, data_to):
                data_to.objects = data_from.objects
            col = bpy.data.collections.get(target_col_name) if target_col_name else bpy.context.scene.collection
            if target_col_name and not col:
                col = bpy.data.collections.new(target_col_name)
                bpy.context.scene.collection.children.link(col)
            for obj in data_to.objects:
                if obj is not None:
                    col.objects.link(obj)
        else:
            raise ValueError(f"Unsupported asset format: {ext}")

        imported_names = sorted(set(bpy.data.objects.keys()) - before)
        if target_col_name and ext != ".blend":
            col = bpy.data.collections.get(target_col_name)
            if not col:
                col = bpy.data.collections.new(target_col_name)
                bpy.context.scene.collection.children.link(col)
            for obj_name in imported_names:
                obj = bpy.data.objects.get(obj_name)
                if obj:
                    for old_col in list(obj.users_collection):
                        old_col.objects.unlink(obj)
                    col.objects.link(obj)

        return {"filepath": filepath, "imported_objects": imported_names, "count": len(imported_names)}

    @staticmethod
    def cmd_set_camera_shot(params):
        cam_name = params.get("camera_name") or (bpy.context.scene.camera.name if bpy.context.scene.camera else None)
        cam_obj = bpy.data.objects.get(cam_name) if cam_name else None
        if not cam_obj:
            bpy.ops.object.camera_add()
            cam_obj = bpy.context.active_object
            if cam_name:
                cam_obj.name = cam_name
        if cam_obj.type != "CAMERA":
            raise ValueError(f"Object '{cam_obj.name}' is not a CAMERA.")

        if params.get("location") is not None:
            cam_obj.location = Vector(params["location"])
        if params.get("lens") is not None:
            cam_obj.data.lens = float(params["lens"])
        if params.get("clip_start") is not None:
            cam_obj.data.clip_start = float(params["clip_start"])
        if params.get("clip_end") is not None:
            cam_obj.data.clip_end = float(params["clip_end"])

        target_pos = None
        if params.get("target_object"):
            tgt = bpy.data.objects.get(params["target_object"])
            if not tgt:
                raise ValueError(f"Target object not found: {params['target_object']}")
            target_pos = tgt.matrix_world.translation
        elif params.get("target_location") is not None:
            target_pos = Vector(params["target_location"])

        if target_pos is not None:
            direction = target_pos - cam_obj.location
            cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

        if params.get("set_active", True):
            bpy.context.scene.camera = cam_obj

        return _get_object_summary(cam_obj)

    @staticmethod
    def cmd_set_keyframe(params):
        obj_name = params["object_name"]
        obj = bpy.data.objects.get(obj_name)
        if not obj:
            raise ValueError(f"Object not found: {obj_name}")
        frame = int(params["frame"])
        data_path = params.get("data_path", "location")

        if params.get("location") is not None:
            obj.location = Vector(params["location"])
        if params.get("rotation") is not None:
            obj.rotation_euler = Euler(params["rotation"], "XYZ")
        if params.get("scale") is not None:
            obj.scale = Vector(params["scale"])

        obj.keyframe_insert(data_path=data_path, frame=frame)
        return {"object": obj_name, "data_path": data_path, "frame": frame}

    @staticmethod
    def cmd_get_animation_info(params):
        scene = bpy.context.scene
        obj_name = params.get("object_name")
        if obj_name:
            obj = bpy.data.objects.get(obj_name)
            if not obj:
                raise ValueError(f"Object not found: {obj_name}")
            act = obj.animation_data.action if obj.animation_data else None
            return {
                "object": obj_name,
                "action": act.name if act else None,
                "frame_range": [float(act.frame_range[0]), float(act.frame_range[1])] if act else None,
                "fcurve_count": len(act.fcurves) if act else 0,
            }
        return {
            "frame_current": scene.frame_current,
            "frame_start": scene.frame_start,
            "frame_end": scene.frame_end,
            "fps": scene.render.fps,
            "actions": [
                {"name": a.name, "frame_range": [float(a.frame_range[0]), float(a.frame_range[1])], "fcurves": len(a.fcurves)}
                for a in bpy.data.actions
            ],
        }

    @staticmethod
    def cmd_set_parent(params):
        child_name = params["child_name"]
        parent_name = params.get("parent_name")
        child = bpy.data.objects.get(child_name)
        if not child:
            raise ValueError(f"Child object not found: {child_name}")
        if not parent_name:
            mw = child.matrix_world.copy()
            child.parent = None
            child.matrix_world = mw
            return {"child": child_name, "parent": None}
        parent = bpy.data.objects.get(parent_name)
        if not parent:
            raise ValueError(f"Parent object not found: {parent_name}")
        mw = child.matrix_world.copy()
        child.parent = parent
        child.matrix_parent_inverse = parent.matrix_world.inverted()
        child.matrix_world = mw
        return {"child": child_name, "parent": parent_name}

    @staticmethod
    def cmd_export_game_asset(params):
        filepath = params["filepath"]
        use_selection = bool(params.get("selected_only", False))
        ext = os.path.splitext(filepath)[1].lower()
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        if ext in (".glb", ".gltf"):
            bpy.ops.export_scene.gltf(
                filepath=filepath,
                use_selection=use_selection,
                export_format="GLB" if ext == ".glb" else "GLTF_SEPARATE",
            )
        elif ext == ".fbx":
            bpy.ops.export_scene.fbx(filepath=filepath, use_selection=use_selection)
        elif ext == ".obj":
            if hasattr(bpy.ops.wm, "obj_export"):
                bpy.ops.wm.obj_export(filepath=filepath, export_selected_objects=use_selection)
            else:
                bpy.ops.export_scene.obj(filepath=filepath, use_selection=use_selection)
        elif ext == ".stl":
            bpy.ops.export_mesh.stl(filepath=filepath, use_selection=use_selection)
        else:
            raise ValueError(f"Unsupported export format: {ext}")
        return {"exported": filepath, "selected_only": use_selection}

    @staticmethod
    def cmd_get_world_and_lighting(_params):
        world = bpy.context.scene.world
        world_info = {"name": world.name, "use_nodes": world.use_nodes} if world else None
        if world and world.use_nodes and world.node_tree:
            world_info["nodes"] = [
                {"name": n.name, "type": n.type, "label": n.label}
                for n in world.node_tree.nodes
            ]
        lights = [_get_object_summary(o) for o in bpy.context.scene.objects if o.type == "LIGHT"]
        return {"world": world_info, "lights": lights}

    @staticmethod
    def cmd_get_connected_clients(_params):
        return {"clients": _SERVER.get_clients_snapshot()}


class BlenderMCPServer:
    def __init__(self, host=HOST, port=PORT):
        self.host = host
        self.port = port
        self.running = False
        self.server_socket = None
        self.thread = None
        self.command_queue = queue.Queue()
        self.connected_clients = {}
        self._clients_lock = threading.Lock()

    def record_client(self, client_name):
        name = (client_name or "Unknown MCP Client").strip()
        with self._clients_lock:
            entry = self.connected_clients.get(name, {"count": 0, "last_seen": 0.0})
            entry["count"] += 1
            entry["last_seen"] = time.time()
            self.connected_clients[name] = entry

    def get_clients_snapshot(self):
        now = time.time()
        with self._clients_lock:
            return [
                {
                    "name": name,
                    "commands": data["count"],
                    "seconds_ago": round(max(0.0, now - data["last_seen"]), 1),
                    "active": (now - data["last_seen"]) < 300.0,
                }
                for name, data in sorted(
                    self.connected_clients.items(), key=lambda item: item[1]["last_seen"], reverse=True
                )
            ]

    def start(self):
        if self.running:
            return
        self.running = True
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind((self.host, self.port))
        self.server_socket.listen(5)
        self.server_socket.settimeout(1.0)

        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

        if not bpy.app.timers.is_registered(self._process_queue):
            bpy.app.timers.register(self._process_queue, persistent=True)
        print(f"[BlenderMCP] Server listening on {self.host}:{self.port}")

    def stop(self):
        self.running = False
        if self.server_socket:
            try:
                self.server_socket.close()
            except OSError:
                pass
            self.server_socket = None
        if bpy.app.timers.is_registered(self._process_queue):
            bpy.app.timers.unregister(self._process_queue)
        print("[BlenderMCP] Server stopped")

    def _accept_loop(self):
        while self.running:
            try:
                conn, _addr = self.server_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn):
        with conn:
            buffer = b""
            while self.running:
                try:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            request = json.loads(line.decode("utf-8-sig"))
                        except json.JSONDecodeError as e:
                            resp = {"status": "error", "error": f"Invalid JSON: {e}"}
                            conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                            continue

                        done_event = threading.Event()
                        holder = {}
                        self.command_queue.put((request, done_event, holder))
                        if not done_event.wait(timeout=120.0):
                            resp = {"status": "error", "error": "Command timed out in Blender main thread."}
                        else:
                            resp = holder.get("response", {"status": "error", "error": "No response"})
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                except OSError:
                    break

    def _process_queue(self):
        if not self.running:
            return None
        while not self.command_queue.empty():
            request, done_event, holder = self.command_queue.get()
            command = request.get("command")
            params = request.get("params") or {}
            self.record_client(request.get("client"))
            holder["response"] = BlenderCommandExecutor.handle(command, params)
            done_event.set()
        return 0.05


_SERVER = BlenderMCPServer()


class BLENDERMCP_OT_StartServer(bpy.types.Operator):
    bl_idname = "blendermcp.start_server"
    bl_label = "Start MCP Bridge"
    bl_description = "Start the local TCP bridge for MCP clients"

    def execute(self, context):
        try:
            _SERVER.start()
            self.report({"INFO"}, f"MCP Bridge started on {HOST}:{PORT}")
        except Exception as e:
            self.report({"ERROR"}, f"Failed to start MCP Bridge: {e}")
        return {"FINISHED"}


class BLENDERMCP_OT_StopServer(bpy.types.Operator):
    bl_idname = "blendermcp.stop_server"
    bl_label = "Stop MCP Bridge"
    bl_description = "Stop the local TCP bridge"

    def execute(self, context):
        _SERVER.stop()
        self.report({"INFO"}, "MCP Bridge stopped")
        return {"FINISHED"}


class BLENDERMCP_PT_Panel(bpy.types.Panel):
    bl_label = "Blender 3.6 MCP Bridge"
    bl_idname = "BLENDERMCP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MCP Bridge"

    def draw(self, context):
        layout = self.layout
        if _SERVER.running:
            layout.label(text=f"Status: Running ({HOST}:{PORT})", icon="PLAY")
            layout.operator("blendermcp.stop_server", icon="PAUSE")
            box = layout.box()
            clients = _SERVER.get_clients_snapshot()
            box.label(text=f"Connected Clients ({len(clients)})", icon="WORLD")
            if not clients:
                box.label(text="Waiting for client...")
            else:
                for c in clients[:6]:
                    icon = "LINKED" if c["active"] else "UNLINKED"
                    box.label(text=f"{c['name']} ({c['commands']} cmds)", icon=icon)
        else:
            layout.label(text="Status: Stopped", icon="PAUSE")
            layout.operator("blendermcp.start_server", icon="PLAY")


CLASSES = (
    BLENDERMCP_OT_StartServer,
    BLENDERMCP_OT_StopServer,
    BLENDERMCP_PT_Panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    # Auto-start server when enabled unless running in restricted context
    try:
        _SERVER.start()
    except Exception as e:
        print(f"[BlenderMCP] Could not auto-start: {e}")


def unregister():
    _SERVER.stop()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
