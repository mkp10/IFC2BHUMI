"""
IFC2BHUMI — Blender Extension v2.1.3
Blender 4.2+ Extension system  |  Compatible with Bonsai 0.84+
Cross-platform: Windows · macOS ARM/Intel · Linux

Packaging: metadata lives in blender_manifest.toml (Extension system).
The legacy bl_info dict has been removed — all metadata is in the manifest.

v2.1.3 Changes (Extension migration):
  - bl_info removed; version read from blender_manifest.toml at register()
  - _addon_dir() centralises __file__-based path resolution
  - _addon_version() reads from manifest via tomllib (stdlib Python 3.11+)
  - Write-path guard: operators refuse to output into the read-only addon dir
  - panel header version label reads from manifest dynamically
  - Check Dependencies report includes manifest file and addon dir path
  - col.enabled fixed: use a child column so the operator button is the only
    thing disabled, not the surrounding labels
"""

import os
import platform
import shutil
import subprocess
import sys

import bpy

from .schema   import PSET_NAME, SCHEMA_PROPERTIES
from .georef   import UTM_ZONES, ZONE_BY_KEY, utm_to_wgs84, validate_wgs84, utm_zone_enum_items
from .pipeline import (
    PLATFORM,
    PROGRESS,
    STEP_LABELS,
    find_node_tool,
    find_ifc_convert,
    missing_node_tools,
    npm_install_tools,
    launch_pipeline_cross_platform,
    start_node_thread,
)


# ---------------------------------------------------------------------------
# Extension-safe helpers
# ---------------------------------------------------------------------------

def _addon_dir() -> str:
    """
    Return the directory that contains this __init__.py.

    In the Blender 4.2+ Extension system the extension folder is installed
    into a read-only system path.  Use this to locate bundled support files.
    Never write into this directory at runtime.
    """
    return os.path.dirname(os.path.abspath(__file__))


def _addon_version() -> str:
    """
    Read the version string from blender_manifest.toml.
    Falls back to the hard-coded string if the manifest is missing or
    tomllib is unavailable (Blender < 4.2 / Python < 3.11).
    """
    try:
        import tomllib  # stdlib in Python 3.11+, bundled in Blender 4.2+
        manifest_path = os.path.join(_addon_dir(), "blender_manifest.toml")
        with open(manifest_path, "rb") as fh:
            return tomllib.load(fh).get("version", "2.1.3")
    except Exception:
        return "2.1.3"


# ---------------------------------------------------------------------------
# Python / Bonsai helpers
# ---------------------------------------------------------------------------

def _find_python_for_injector() -> str:
    blender_python = sys.executable
    candidates     = [blender_python]
    bpy_dir        = os.path.dirname(blender_python)

    for name in ("python3.11", "python3", "python"):
        p = os.path.join(bpy_dir, name)
        if os.path.exists(p) and p not in candidates:
            candidates.insert(0, p)
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found and found not in candidates:
            candidates.append(found)
    if PLATFORM == "windows":
        win_py = os.path.join(bpy_dir, "python.exe")
        if os.path.exists(win_py) and win_py not in candidates:
            candidates.insert(0, win_py)

    for py in candidates:
        if not (os.path.exists(py) or shutil.which(py)):
            continue
        try:
            r = subprocess.run(
                [py, "-c", "import ifcopenshell, numpy; print('ok')"],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode == 0 and "ok" in r.stdout:
                return py
        except Exception:
            pass
    return blender_python


def _bonsai_tool():
    for name in ("bonsai.tool", "blenderbim.tool"):
        try:
            import importlib
            return importlib.import_module(name)
        except ImportError:
            pass
    raise ImportError("Bonsai add-on not found.")


def _ifc_store():
    for path in ("bonsai.bim.ifc", "blenderbim.bim.ifc"):
        try:
            import importlib
            return importlib.import_module(path).IfcStore
        except (ImportError, AttributeError):
            pass
    return None


def get_ifc_file():
    try:
        return _bonsai_tool().Ifc.get()
    except Exception:
        pass
    try:
        store = _ifc_store()
        if store:
            return store.get_file()
    except Exception:
        pass
    try:
        import ifcopenshell
        bim = getattr(bpy.context.scene, "BIMProperties", None)
        if bim:
            p = getattr(bim, "ifc_file", "")
            if p and os.path.exists(p):
                return ifcopenshell.open(p)
    except Exception:
        pass
    return None


def get_ifc_filepath() -> str:
    try:
        bim = getattr(bpy.context.scene, "BIMProperties", None)
        if bim:
            p = getattr(bim, "ifc_file", "")
            if p:
                return p
    except Exception:
        pass
    try:
        store = _ifc_store()
        if store and getattr(store, "path", None):
            return store.path
    except Exception:
        pass
    return ""


def export_glb_via_bonsai(glb_path: str) -> tuple[bool, str | None]:
    """
    Export all scene geometry to a GLB file using Bonsai's bundled glTF exporter.
    glb_path must be inside a user-writable directory (not the addon folder).
    """
    try:
        bpy.ops.object.select_all(action='SELECT')
        result = bpy.ops.export_scene.gltf(
            filepath=glb_path, export_format='GLB',
            use_selection=False, export_apply=True,
            export_extras=True, export_yup=True,
            export_normals=True, export_materials='EXPORT',
        )
        if 'FINISHED' in result and os.path.exists(glb_path):
            return True, None
        return False, f"glTF export returned: {result}"
    except Exception as exc:
        return False, str(exc)


def _resolve_wgs84(scene) -> tuple[float, float, list[str]]:
    crs_key = scene.ifc2bhumi_crs
    if crs_key == "WGS84":
        return scene.ifc2bhumi_longitude, scene.ifc2bhumi_latitude, []
    zone = ZONE_BY_KEY.get(crs_key)
    if zone is None:
        return 0.0, 0.0, [f"Unknown CRS: {crs_key}"]
    try:
        lon, lat = utm_to_wgs84(
            scene.ifc2bhumi_easting,
            scene.ifc2bhumi_northing,
            zone.zone_number,
            zone.northern,
        )
    except Exception as exc:
        return 0.0, 0.0, [f"UTM conversion error: {exc}"]
    return lon, lat, validate_wgs84(lon, lat)


def _on_pipeline_done(ok: bool, msg: str) -> None:
    # PROGRESS is already updated by pipeline._finish().
    # Nothing extra needed — the panel redraw timer reads PROGRESS directly.
    pass


# ===========================================================================
#  OPERATORS
# ===========================================================================

class IFC2BHUMI_OT_InjectMetadata(bpy.types.Operator):
    """Inject Pset_HMSRS_Unit into an existing GLTF file and validate."""
    bl_idname      = "ifc2bhumi.inject_metadata"
    bl_label       = "Inject Metadata"
    bl_description = (
        f"Inject {PSET_NAME} ({len(SCHEMA_PROPERTIES)} properties) "
        "into an existing GLTF file, then validate every value against the IFC source."
    )

    input_gltf:  bpy.props.StringProperty(name="Input GLTF",  subtype='FILE_PATH')
    output_gltf: bpy.props.StringProperty(name="Output GLTF", subtype='FILE_PATH')

    def invoke(self, context, event):
        last = context.scene.ifc2bhumi_last_output_dir
        if last:
            self.input_gltf  = os.path.join(last, "output_raw.gltf")
            self.output_gltf = os.path.join(last, "output_injected.gltf")
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        layout = self.layout
        layout.label(
            text=f"Inject {PSET_NAME} ({len(SCHEMA_PROPERTIES)} props) + full validation",
            icon='SCRIPT',
        )
        layout.separator()
        layout.prop(self, "input_gltf")
        layout.prop(self, "output_gltf")
        layout.separator()
        layout.label(
            text="Validation report prints to System Console after injection.",
            icon='INFO',
        )

    def execute(self, context):
        if not self.input_gltf or not os.path.exists(self.input_gltf):
            self.report({'ERROR'}, f"Input GLTF not found: {self.input_gltf}")
            return {'CANCELLED'}
        if not self.output_gltf:
            self.report({'ERROR'}, "Output GLTF path is required.")
            return {'CANCELLED'}

        # Guard: never write into the read-only addon install directory
        if os.path.abspath(self.output_gltf).startswith(_addon_dir()):
            self.report(
                {'ERROR'},
                "Output must be outside the extension directory. "
                "Choose a writable folder such as your Documents.",
            )
            return {'CANCELLED'}

        ifc = get_ifc_file()
        if ifc is None:
            self.report({'ERROR'}, "No IFC loaded in Bonsai.")
            return {'CANCELLED'}

        from .core import extract_ifc_metadata, build_step_id_map, inject_metadata
        ifc_data_map    = extract_ifc_metadata(ifc)
        step_id_to_guid = build_step_id_map(ifc)
        ok, err         = inject_metadata(
            self.input_gltf, self.output_gltf, ifc_data_map, step_id_to_guid
        )

        if ok:
            self.report({'INFO'}, "Done — see System Console for validation report.")
            return {'FINISHED'}
        self.report({'ERROR'}, f"Injection failed: {err}")
        return {'CANCELLED'}


class IFC2BHUMI_OT_RunPipeline(bpy.types.Operator):
    """Run the full IFC → 3D Tiles pipeline."""
    bl_idname      = "ifc2bhumi.run_pipeline"
    bl_label       = "Run 3D Tiles Pipeline"
    bl_description = (
        "Convert loaded IFC to 3D Tiles. "
        f"Schema: {PSET_NAME}. "
        "Full validation prints to System Console after Step 3."
    )

    directory:   bpy.props.StringProperty(subtype='DIR_PATH')
    filter_glob: bpy.props.StringProperty(default="", options={'HIDDEN'})

    def invoke(self, context, event):
        self.directory = context.scene.ifc2bhumi_last_output_dir or os.path.expanduser("~/")
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        scene    = context.scene
        ifc      = get_ifc_file()
        ifc_path = get_ifc_filepath()

        if not ifc:
            self.report({'ERROR'}, "No IFC loaded. Open a project in Bonsai first.")
            return {'CANCELLED'}

        missing = missing_node_tools()
        if missing:
            self.report(
                {'ERROR'},
                "Missing Node tools: " + ", ".join(missing) + ". Click 'Install npm Tools'.",
            )
            return {'CANCELLED'}

        lon, lat, warnings = _resolve_wgs84(scene)
        for w in warnings:
            self.report({'WARNING'}, w)
        if any("out of range" in w for w in warnings):
            self.report({'ERROR'}, "Coordinate out of valid range.")
            return {'CANCELLED'}

        output_dir = self.directory
        if not output_dir:
            self.report({'ERROR'}, "No output directory selected.")
            return {'CANCELLED'}

        # Guard: never write into the (read-only) extension install directory
        if os.path.abspath(output_dir).startswith(_addon_dir()):
            self.report(
                {'ERROR'},
                "Output directory must be outside the extension folder. "
                "Choose a writable location such as your Documents.",
            )
            return {'CANCELLED'}

        os.makedirs(output_dir, exist_ok=True)

        base_name  = os.path.splitext(os.path.basename(ifc_path))[0] if ifc_path else "ifc2bhumi"
        coords     = f"{lon},{lat},{scene.ifc2bhumi_height}"
        python_exe = _find_python_for_injector()
        addon_dir  = _addon_dir()

        scene.ifc2bhumi_last_output_dir = output_dir

        PROGRESS.update({
            "running": True, "step": 1, "total_steps": 5,
            "step_label": STEP_LABELS[1], "fraction": 0.0,
            "ok": None, "message": "",
        })

        mode, result = launch_pipeline_cross_platform(
            ifc_path   = ifc_path or "",
            output_dir = output_dir,
            base_name  = base_name,
            coords     = coords,
            python_exe = python_exe,
            addon_dir  = addon_dir,
            get_ifc_fn = get_ifc_file,
            on_done_fn = _on_pipeline_done,
        )

        if mode == "LAUNCHED":
            PROGRESS["running"] = False
            self.report({'INFO'}, result)
            return {'FINISHED'}
        if mode == "ERROR":
            PROGRESS["running"] = False
            self.report({'ERROR'}, result)
            return {'CANCELLED'}

        # USE_INLINE: Step 1 on main thread
        glb_temp = result
        print("[IFC2BHUMI] Step 1/5 — IFC → GLB (Bonsai exporter)...")
        ok, err = export_glb_via_bonsai(glb_temp)
        if not ok:
            PROGRESS.update({"running": False, "ok": False, "step_label": "Failed ✗"})
            self.report({'ERROR'}, f"GLB export failed: {err}")
            return {'CANCELLED'}

        start_node_thread(
            glb_temp   = glb_temp,
            output_dir = output_dir,
            base_name  = base_name,
            coords     = coords,
            addon_dir  = addon_dir,
            python_exe = python_exe,
            ifc_path   = ifc_path or "",
            get_ifc_fn = get_ifc_file,
            on_done_fn = _on_pipeline_done,
        )

        def _redraw_timer() -> float | None:
            try:
                for window in bpy.context.window_manager.windows:
                    for area in window.screen.areas:
                        if area.type == 'VIEW_3D':
                            area.tag_redraw()
            except Exception:
                pass
            return 1.0 if PROGRESS["running"] else None

        bpy.app.timers.register(_redraw_timer, first_interval=1.0)
        self.report({'INFO'}, "Step 1 done. Steps 2–5 running — see System Console.")
        return {'FINISHED'}


class IFC2BHUMI_OT_InstallNpmTools(bpy.types.Operator):
    bl_idname      = "ifc2bhumi.install_npm_tools"
    bl_label       = "Install npm Tools"
    bl_description = "npm install -g gltf-pipeline gltf-import-export 3d-tiles-tools"

    def execute(self, context):
        self.report({'INFO'}, "Installing — watch System Console...")
        import threading

        def _thread():
            ok, msg = npm_install_tools()
            print(f"\n[IFC2BHUMI] npm install:\n{msg}\n")

            def _report():
                self.report(
                    {'INFO'} if ok else {'WARNING'},
                    "npm tools installed!" if ok else "Some installs failed — see System Console.",
                )
                return None

            bpy.app.timers.register(_report, first_interval=0.1)

        threading.Thread(target=_thread, daemon=True).start()
        return {'FINISHED'}


class IFC2BHUMI_OT_CheckDeps(bpy.types.Operator):
    bl_idname      = "ifc2bhumi.check_deps"
    bl_label       = "Check Dependencies"
    bl_description = "Print full dependency status to System Console"

    def execute(self, context):
        addon_dir = _addon_dir()
        version   = _addon_version()
        sep       = "=" * 60
        lines     = [
            sep,
            f" IFC2BHUMI v{version}  Dependency Check",
            f" Platform  : {PLATFORM} / {platform.machine()}",
            f" Python    : {sys.version.split()[0]}",
            f" Schema    : {PSET_NAME} ({len(SCHEMA_PROPERTIES)} properties)",
            f" Addon dir : {addon_dir}",
            sep,
        ]

        bonsai_ok = False
        for mod in ("bonsai.tool", "blenderbim.tool"):
            try:
                import importlib
                importlib.import_module(mod)
                lines.append(f"[OK] Bonsai module       : {mod}")
                bonsai_ok = True
                break
            except ImportError:
                pass
        if not bonsai_ok:
            lines.append("[!!] Bonsai module       : NOT FOUND")

        ifc = get_ifc_file()
        fp  = get_ifc_filepath()
        lines.append(
            f"[{'OK' if ifc else '!!'}] IFC loaded          : "
            f"{'Yes — ' + os.path.basename(fp) if (ifc and fp) else ('Yes' if ifc else 'No')}"
        )

        for mod_name in ("ifcopenshell", "numpy"):
            try:
                import importlib
                m = importlib.import_module(mod_name)
                lines.append(f"[OK] {mod_name:<22}: {m.__version__}")
            except ImportError:
                lines.append(f"[!!] {mod_name:<22}: NOT available")

        has_gltf = hasattr(bpy.ops, "export_scene") and hasattr(bpy.ops.export_scene, "gltf")
        lines.append(
            f"[{'OK' if has_gltf else '!!'}] Bonsai GLB export    : "
            f"{'available' if has_gltf else 'NOT available'}"
        )

        for t in ("node", "npm", "npx", "gltf-pipeline", "gltf-import-export"):
            found = find_node_tool(t) or shutil.which(t)
            lines.append(
                f"[{'OK' if found else '!!'}] {t:<24}: "
                f"{found or 'NOT FOUND — click Install npm Tools'}"
            )

        cv = find_ifc_convert(addon_dir)
        if PLATFORM == "windows":
            lines.append(f"[{'OK' if cv else '!!'}] IfcConvert           : {cv or 'NOT FOUND (required on Windows)'}")
        else:
            lines.append(f"[{'OK' if cv else '--'}] IfcConvert           : {cv or 'not present (optional)'}")

        for fname in (
            "blender_manifest.toml",
            "schema.py", "core.py", "georef.py",
            "pipeline.py", "validator.py", "injector_blender.py",
        ):
            exists = os.path.exists(os.path.join(addon_dir, fname))
            lines.append(f"[{'OK' if exists else '!!'}] {fname:<26}: {'present' if exists else 'MISSING'}")

        lines.append(sep)
        print("\n" + "\n".join(lines) + "\n")
        self.report({'INFO'}, "Done — see System Console (Window → Toggle System Console)")
        context.scene.ifc2bhumi_dep_report = "\n".join(lines)
        return {'FINISHED'}


# ===========================================================================
#  PANEL
# ===========================================================================

class IFC2BHUMI_PT_Panel(bpy.types.Panel):
    bl_label       = "IFC2BHUMI"
    bl_idname      = "IFC2BHUMI_PT_Panel"
    bl_space_type  = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category    = "IFC2BHUMI"

    def draw(self, context):
        layout = self.layout
        scene  = context.scene

        # ── Header ──────────────────────────────────────────────────────────
        box = layout.box()
        row = box.row()
        row.label(text=f"IFC2BHUMI v{_addon_version()}", icon='RENDER_STILL')
        row.label(text=f"[{PLATFORM.upper()}]")

        # ── IFC Status ──────────────────────────────────────────────────────
        box = layout.box()
        box.label(text="IFC Project", icon='FILE')
        ifc      = get_ifc_file()
        ifc_path = get_ifc_filepath()

        if ifc is not None:
            box.label(text="IFC Loaded", icon='CHECKMARK')
            try:
                box.label(text=f"Schema: {ifc.schema}")
            except Exception:
                pass
            if ifc_path:
                name = os.path.basename(ifc_path)
                box.label(text=f"File: {('...' + name[-32:]) if len(name) > 35 else name}")
        else:
            box.label(text="No IFC detected", icon='ERROR')
            if ifc_path:
                box.operator("bim.load_project_elements", text="Reload Project", icon='FILE_REFRESH')
            else:
                box.operator("bim.load_project", text="Open IFC (Bonsai)", icon='FILEBROWSER')

        layout.separator()

        # ── Step 1: PSet Note ───────────────────────────────────────────────
        box = layout.box()
        box.label(text="Step 1 — Pset_HMSRS_Unit", icon='PROPERTIES')
        col = box.column(align=True)
        col.label(text=f"Schema: {PSET_NAME}", icon='SCRIPT')
        col.label(text=f"{len(SCHEMA_PROPERTIES)} properties  (ATR/BPN regulation)")
        col.separator()
        col.label(text="Assign Pset via Bonsai's Properties panel", icon='INFO')

        layout.separator()

        # ── Step 2: Geolocation ─────────────────────────────────────────────
        box = layout.box()
        box.label(text="Step 2 — Geolocation", icon='WORLD')
        col = box.column(align=True)
        r = col.row(); r.label(text="CRS:"); r.prop(scene, "ifc2bhumi_crs", text="")
        col.separator()

        crs_key = scene.ifc2bhumi_crs
        if crs_key == "WGS84":
            r = col.row(); r.label(text="Longitude:"); r.prop(scene, "ifc2bhumi_longitude", text="")
            r = col.row(); r.label(text="Latitude:");  r.prop(scene, "ifc2bhumi_latitude",  text="")
        else:
            r = col.row(); r.label(text="Easting (m):"); r.prop(scene, "ifc2bhumi_easting",  text="")
            r = col.row(); r.label(text="Northing (m):"); r.prop(scene, "ifc2bhumi_northing", text="")
            zone = ZONE_BY_KEY.get(crs_key)
            if zone:
                try:
                    lon_p, lat_p = utm_to_wgs84(
                        scene.ifc2bhumi_easting,
                        scene.ifc2bhumi_northing,
                        zone.zone_number,
                        zone.northern,
                    )
                    col.separator()
                    col.label(text=f"  → Lon: {lon_p:.6f}°", icon='CHECKMARK')
                    col.label(text=f"  → Lat: {lat_p:.6f}°", icon='CHECKMARK')
                    for w in validate_wgs84(lon_p, lat_p):
                        col.label(text=w, icon='ERROR')
                except Exception as exc:
                    col.label(text=f"  → Error: {exc}", icon='ERROR')

        col.separator()
        r = col.row(); r.label(text="Height (m):"); r.prop(scene, "ifc2bhumi_height", text="")

        layout.separator()

        # ── Step 3: Pipeline + Progress Bar ─────────────────────────────────
        box = layout.box()
        box.label(text="Step 3 — Export 3D Tiles", icon='SEQUENCE')

        col = box.column(align=True)
        col.label(text=f"Schema : {PSET_NAME}", icon='SCRIPT')
        col.label(text="Output : tileset.json + .glb", icon='INFO')
        col.separator()

        is_running = PROGRESS["running"]
        ok_val     = PROGRESS["ok"]
        fraction   = PROGRESS["fraction"]
        step_label = PROGRESS["step_label"]

        if is_running or ok_val is not None:
            try:
                col.progress(
                    factor=max(0.0, min(1.0, fraction)),
                    type='BAR',
                    text=step_label,
                )
            except Exception:
                # layout.progress() available since Blender 3.4; graceful fallback
                col.label(
                    text=step_label,
                    icon='TIME' if is_running else 'CHECKMARK',
                )

            if is_running:
                col.label(text="See System Console for details...", icon='TIME')
            elif ok_val is True:
                col.label(text="Pipeline complete ✓", icon='CHECKMARK')
                col.label(
                    text="Validation report printed to System Console",
                    icon='INFO',
                )
            elif ok_val is False:
                col.label(text="Pipeline failed ✗ — see log file", icon='ERROR')

            col.separator()

        # Use a separate sub-column so only the button is greyed out,
        # not the progress/status labels drawn above.
        run_row = col.row()
        run_row.enabled = not is_running
        run_row.operator(
            "ifc2bhumi.run_pipeline",
            icon='PLAY',
            text="Run Pipeline" if not is_running else "Running...",
        )

        layout.separator()

        # ── Metadata Tools ──────────────────────────────────────────────────
        box = layout.box()
        box.label(text="Metadata Tools", icon='SCRIPT')
        box.operator(
            "ifc2bhumi.inject_metadata",
            icon='MODIFIER',
            text="Inject + Validate Existing GLTF",
        )

        layout.separator()

        # ── Tools ───────────────────────────────────────────────────────────
        box = layout.box()
        box.label(text="Tools", icon='TOOL_SETTINGS')
        col2 = box.column(align=True)
        col2.operator("ifc2bhumi.install_npm_tools", icon='IMPORT',   text="Install npm Tools")
        col2.operator("ifc2bhumi.check_deps",        icon='VIEWZOOM', text="Check Dependencies")

        last = scene.ifc2bhumi_last_output_dir
        if last:
            layout.separator()
            box = layout.box()
            box.label(text="Last Output:", icon='INFO')
            box.label(text=("..." + last[-38:]) if len(last) > 41 else last)


# ===========================================================================
#  PROPERTIES
# ===========================================================================

def _crs_items(self, context):
    return utm_zone_enum_items()


def register_properties() -> None:
    bpy.types.Scene.ifc2bhumi_crs = bpy.props.EnumProperty(
        name="CRS",
        items=_crs_items,
        default=0,
        description="Coordinate Reference System for geolocation input",
    )
    bpy.types.Scene.ifc2bhumi_longitude = bpy.props.FloatProperty(
        name="Longitude", default=110.418, precision=6, min=-180.0, max=180.0,
    )
    bpy.types.Scene.ifc2bhumi_latitude = bpy.props.FloatProperty(
        name="Latitude", default=-6.993, precision=6, min=-90.0, max=90.0,
    )
    bpy.types.Scene.ifc2bhumi_easting = bpy.props.FloatProperty(
        name="Easting", default=440_000.0, precision=2,
    )
    bpy.types.Scene.ifc2bhumi_northing = bpy.props.FloatProperty(
        name="Northing", default=9_320_000.0, precision=2,
    )
    bpy.types.Scene.ifc2bhumi_height = bpy.props.FloatProperty(
        name="Height (m)", default=10.0, precision=2,
    )
    bpy.types.Scene.ifc2bhumi_last_output_dir = bpy.props.StringProperty(
        name="Last Output Dir", default="",
    )
    bpy.types.Scene.ifc2bhumi_dep_report = bpy.props.StringProperty(
        name="Dependency Report", default="",
    )


def unregister_properties() -> None:
    for attr in (
        "ifc2bhumi_crs",
        "ifc2bhumi_longitude", "ifc2bhumi_latitude",
        "ifc2bhumi_easting",   "ifc2bhumi_northing",
        "ifc2bhumi_height",
        "ifc2bhumi_last_output_dir",
        "ifc2bhumi_dep_report",
    ):
        try:
            delattr(bpy.types.Scene, attr)
        except Exception:
            pass


# ===========================================================================
#  REGISTER / UNREGISTER
# ===========================================================================

_CLASSES = [
    IFC2BHUMI_OT_InjectMetadata,
    IFC2BHUMI_OT_RunPipeline,
    IFC2BHUMI_OT_InstallNpmTools,
    IFC2BHUMI_OT_CheckDeps,
    IFC2BHUMI_PT_Panel,
]


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    register_properties()
    version = _addon_version()
    print(f"[IFC2BHUMI v{version}] Registered — {PLATFORM} / {platform.machine()}")
    print(f"[IFC2BHUMI v{version}] Schema: {PSET_NAME} ({len(SCHEMA_PROPERTIES)} properties)")


def unregister() -> None:
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    unregister_properties()
    print("[IFC2BHUMI] Unregistered.")


if __name__ == "__main__":
    register()
