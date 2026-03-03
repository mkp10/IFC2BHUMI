"""
pipeline.py — IFC2BHUMI v2.1.0
Pipeline orchestration: GLB → GLTF → inject+validate → GLB → tileset.json

Progress is tracked in the module-level PROGRESS dict so the Blender
panel can display a live progress bar and step label without needing
bpy.app.timers to read operator state.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import threading
from datetime import datetime
from typing import Callable


# ---------------------------------------------------------------------------
# Progress state — written by pipeline thread, read by Blender panel timer
# ---------------------------------------------------------------------------
PROGRESS: dict = {
    "running":      False,
    "step":         0,        # current step (0 = idle)
    "total_steps":  5,        # total steps in pipeline
    "step_label":   "",       # human-readable step description
    "fraction":     0.0,      # 0.0–1.0 for layout.progress()
    "ok":           None,     # True / False / None
    "message":      "",       # final status message
}

STEP_LABELS = {
    0: "Idle",
    1: "Step 1/5 — IFC → GLB (Bonsai export)",
    2: "Step 2/5 — GLB → GLTF (gltf-pipeline + Draco)",
    3: "Step 3/5 — Injecting Pset_HMSRS_Unit + Validating",
    4: "Step 4/5 — GLTF → final GLB",
    5: "Step 5/5 — Generating tileset.json",
}


def _set_step(step: int, extra: str = "") -> None:
    label = STEP_LABELS.get(step, f"Step {step}")
    if extra:
        label = f"{label} — {extra}"
    PROGRESS["step"]        = step
    PROGRESS["step_label"]  = label
    PROGRESS["fraction"]    = (step - 1) / PROGRESS["total_steps"] if step > 0 else 0.0
    print(f"[IFC2BHUMI] {label}")


def _finish(ok: bool, message: str) -> None:
    PROGRESS["running"]    = False
    PROGRESS["ok"]         = ok
    PROGRESS["message"]    = message
    PROGRESS["fraction"]   = 1.0 if ok else PROGRESS["fraction"]
    PROGRESS["step_label"] = "Complete ✓" if ok else "Failed ✗"
    tag = "DONE" if ok else "FAILED"
    print(f"[IFC2BHUMI] Pipeline {tag}: {message}")


# ---------------------------------------------------------------------------
# Node tool discovery
# ---------------------------------------------------------------------------
_EXTRA_PATHS = [
    "/opt/homebrew/bin",
    "/usr/local/bin",
    os.path.expanduser("~/node_modules/.bin"),
    os.path.expanduser("~/.npm-global/bin"),
]


def find_node_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for base in _EXTRA_PATHS:
        full = os.path.join(base, name)
        if os.path.exists(full):
            return full
    return None


def find_ifc_convert(addon_dir: str) -> str | None:
    for name in ("IfcConvert", "ifcconvert"):
        local = os.path.join(addon_dir, name)
        if os.path.exists(local):
            return local
        found = shutil.which(name)
        if found:
            return found
    return None


def missing_node_tools() -> list[str]:
    required = {
        "gltf-pipeline":      "gltf-pipeline",
        "gltf-import-export": "gltf-import-export",
        "npx":                "npx",
    }
    return [label for tool, label in required.items() if not find_node_tool(tool)]


def npm_install_tools() -> tuple[bool, str]:
    npm = find_node_tool("npm")
    if not npm:
        return False, "npm not found. Install Node.js from https://nodejs.org"
    packages = ["gltf-pipeline", "gltf-import-export", "3d-tiles-tools"]
    lines, all_ok = [], True
    for pkg in packages:
        try:
            r = subprocess.run(
                [npm, "install", "-g", pkg],
                capture_output=True, text=True, timeout=180,
            )
            if r.returncode == 0:
                lines.append(f"[OK] {pkg}")
            else:
                lines.append(f"[!!] {pkg}: {r.stderr.strip()[:200]}")
                all_ok = False
        except subprocess.TimeoutExpired:
            lines.append(f"[!!] {pkg}: timed out")
            all_ok = False
    return all_ok, "\n".join(lines)


# ---------------------------------------------------------------------------
# Log file
# ---------------------------------------------------------------------------
def _make_logger(log_path: str) -> Callable[[str], None]:
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)

    def log(msg: str) -> None:
        stamped = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        print(f"[IFC2BHUMI] {msg}")
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(stamped + "\n")
        except Exception:
            pass

    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write(f"IFC2BHUMI v2.1.3 Pipeline Log — {datetime.now().isoformat()}\n")
        fh.write("=" * 60 + "\n")
    return log


# ---------------------------------------------------------------------------
# Node pipeline — steps 2–5 (runs in background thread)
# ---------------------------------------------------------------------------
def run_node_pipeline(
    glb_temp:   str,
    output_dir: str,
    base_name:  str,
    coords:     str,
    addon_dir:  str,
    python_exe: str,
    ifc_path:   str,
    get_ifc_fn: Callable,
) -> tuple[bool, str]:

    log_path = os.path.join(output_dir, "ifc2bhumi_pipeline.log")
    log      = _make_logger(log_path)

    gltf_raw      = os.path.join(output_dir, base_name + "_raw.gltf")
    gltf_injected = os.path.join(output_dir, base_name + "_injected.gltf")
    glb_final     = os.path.join(output_dir, base_name + ".glb")
    tileset_out   = os.path.join(output_dir, "tileset.json")

    gltf_pipeline = find_node_tool("gltf-pipeline")
    gltf_ie       = find_node_tool("gltf-import-export")
    npx           = find_node_tool("npx") or shutil.which("npx")

    missing = missing_node_tools()
    if missing:
        msg = "Missing tools (click Install npm Tools):\n• " + "\n• ".join(missing)
        _finish(False, msg)
        return False, msg

    env = os.environ.copy()
    for extra in _EXTRA_PATHS:
        if extra not in env.get("PATH", ""):
            env["PATH"] = extra + os.pathsep + env.get("PATH", "")

    def run_cmd(cmd: list, label: str, timeout: int = 180) -> tuple[bool, str]:
        log(f"  → {label}")
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
            if r.returncode != 0:
                err = r.stderr.strip()[:600]
                log(f"    FAILED: {err}")
                return False, err
            log("    OK")
            return True, ""
        except subprocess.TimeoutExpired:
            msg = f"{label} timed out after {timeout}s"
            log(f"    TIMEOUT: {msg}")
            return False, msg

    # ── Step 2: GLB → GLTF ─────────────────────────────────────────────
    _set_step(2)
    ok, err = run_cmd(
        [gltf_pipeline, "-i", glb_temp, "-o", gltf_raw,
         "--draco.compressMeshes", "--draco.compressionLevel", "7"],
        "gltf-pipeline",
    )
    if not ok:
        msg = f"gltf-pipeline failed: {err}\nSee log: {log_path}"
        _finish(False, msg)
        return False, msg

    # ── Step 3: Inject + Validate ───────────────────────────────────────
    _set_step(3)
    inject_ok = False

    ifc = get_ifc_fn()
    if ifc is not None:
        try:
            from .core import extract_ifc_metadata, build_step_id_map, inject_metadata
            ifc_data_map    = extract_ifc_metadata(ifc)
            step_id_to_guid = build_step_id_map(ifc)
            ok2, err2 = inject_metadata(gltf_raw, gltf_injected, ifc_data_map, step_id_to_guid)
            if ok2:
                inject_ok = True
                log("  → Injection + validation  OK")
            else:
                log(f"  → Injection failed: {err2}")
        except Exception as exc:
            log(f"  → Injection exception: {exc}")

    if not inject_ok:
        injector = os.path.join(addon_dir, "injector_blender.py")
        if os.path.exists(injector) and ifc_path:
            log("  → Falling back to injector_blender.py (CLI)")
            ok3, err3 = run_cmd(
                [python_exe, injector, ifc_path, gltf_raw, gltf_injected],
                "injector_blender.py fallback",
            )
            if ok3:
                inject_ok = True
            else:
                msg = f"Metadata injection failed (both paths).\nSee log: {log_path}"
                _finish(False, msg)
                return False, msg
        else:
            log("  → injector_blender.py not found — skipping metadata")
            gltf_injected = gltf_raw

    # ── Step 4: GLTF → final GLB ────────────────────────────────────────
    _set_step(4)
    ok4, err4 = run_cmd([gltf_ie, gltf_injected, "-o", glb_final], "gltf-import-export")
    if not ok4:
        msg = f"gltf-import-export failed: {err4}\nSee log: {log_path}"
        _finish(False, msg)
        return False, msg

    # ── Step 5: tileset.json ─────────────────────────────────────────────
    _set_step(5)
    coords_parts = coords.replace(",", " ").split()
    ok5, err5 = run_cmd(
        [npx, "3d-tiles-tools", "createTilesetJson",
         "-i", glb_final, "-o", tileset_out,
         "--cartographicPositionDegrees"] + coords_parts,
        "3d-tiles-tools createTilesetJson",
    )
    if not ok5:
        msg = f"3d-tiles-tools failed: {err5}\nSee log: {log_path}"
        _finish(False, msg)
        return False, msg

    # ── Cleanup ──────────────────────────────────────────────────────────
    for tmp in [glb_temp, gltf_raw]:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except Exception: pass
    if gltf_injected != gltf_raw and os.path.exists(gltf_injected):
        try: os.remove(gltf_injected)
        except Exception: pass

    result = (
        f"Pipeline complete!\n"
        f"GLB     : {glb_final}\n"
        f"Tileset : {tileset_out}\n"
        f"Log     : {log_path}"
    )
    log(result)
    _finish(True, result)
    return True, result


# ---------------------------------------------------------------------------
# Cross-platform launcher
# ---------------------------------------------------------------------------
_SYSTEM = platform.system()


def get_platform() -> str:
    if _SYSTEM == "Windows": return "windows"
    if _SYSTEM == "Darwin":  return "macos"
    return "linux"


PLATFORM = get_platform()


def launch_pipeline_cross_platform(
    ifc_path:   str,
    output_dir: str,
    base_name:  str,
    coords:     str,
    python_exe: str,
    addon_dir:  str,
    get_ifc_fn: Callable,
    on_done_fn: Callable[[bool, str], None],
) -> tuple[str, str]:
    """
    Returns:
        ("USE_INLINE", glb_temp_path) — caller exports GLB on main thread,
                                         then starts Node thread.
        ("LAUNCHED",  message)        — pipeline launched externally.
        ("ERROR",     message)        — could not launch.
    """
    base     = os.path.join(output_dir, base_name)
    glb_temp = base + "_temp.glb"

    if PLATFORM == "windows":
        bat = os.path.join(addon_dir, "pipeline.bat")
        if os.path.exists(bat):
            cmd = (
                f'start "IFC2BHUMI Pipeline" cmd /k '
                f'""{bat}" "{ifc_path}" "{python_exe}" "{coords}""'
            )
            subprocess.Popen(cmd, shell=True)
            return "LAUNCHED", "Windows pipeline launched in new cmd window."

    sh          = os.path.join(addon_dir, "pipeline.sh")
    ifc_convert = find_ifc_convert(addon_dir)
    if os.path.exists(sh) and ifc_convert:
        os.chmod(sh, 0o755)
        coords_spaced = coords.replace(",", " ")
        if PLATFORM == "macos":
            script = f'"{sh}" "{ifc_path}" "{python_exe}" "{coords_spaced}"'
            subprocess.Popen(
                ["osascript", "-e", f'tell application "Terminal" to do script "{script}"']
            )
        else:
            launched = False
            for term in ("gnome-terminal", "xterm", "konsole", "x-terminal-emulator"):
                if shutil.which(term):
                    subprocess.Popen([term, "--", "bash", sh, ifc_path, python_exe, coords_spaced])
                    launched = True
                    break
            if not launched:
                subprocess.Popen(["bash", sh, ifc_path, python_exe, coords_spaced])
        return "LAUNCHED", f"Pipeline launched via pipeline.sh on {PLATFORM}."

    return "USE_INLINE", glb_temp


def start_node_thread(
    glb_temp:   str,
    output_dir: str,
    base_name:  str,
    coords:     str,
    addon_dir:  str,
    python_exe: str,
    ifc_path:   str,
    get_ifc_fn: Callable,
    on_done_fn: Callable[[bool, str], None],
) -> None:
    """Start steps 2–5 in a daemon background thread."""

    def _thread():
        ok, msg = run_node_pipeline(
            glb_temp   = glb_temp,
            output_dir = output_dir,
            base_name  = base_name,
            coords     = coords,
            addon_dir  = addon_dir,
            python_exe = python_exe,
            ifc_path   = ifc_path,
            get_ifc_fn = get_ifc_fn,
        )
        on_done_fn(ok, msg)

    threading.Thread(target=_thread, daemon=True).start()
