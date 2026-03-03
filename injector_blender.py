#!/usr/bin/env python3
"""
injector_blender.py — IFC2BHUMI v2.0.0
CLI fallback injector for use outside Blender (e.g. pipeline.sh, CI/CD).

Usage:
    python injector_blender.py <input.ifc> <input.gltf> <output.gltf>

Requires:
    pip install ifcopenshell numpy

This script is a thin wrapper around the shared logic in core.py and schema.py.
When running inside Blender, the addon uses core.py directly via the live
Bonsai IFC handle — no file I/O, no subprocess needed.
"""

import os
import sys


def main() -> int:
    if len(sys.argv) < 4:
        print("Usage: injector_blender.py <input.ifc> <input.gltf> <output.gltf>")
        return 1

    ifc_path        = sys.argv[1]
    input_gltf_path = sys.argv[2]
    output_gltf_path = sys.argv[3]

    # ---------------------------------------------------------------------------
    # Import dependencies
    # ---------------------------------------------------------------------------
    try:
        import ifcopenshell  # noqa: F401
    except ImportError:
        print("[injector] ERROR: ifcopenshell is not installed.")
        print("           Run: pip install ifcopenshell")
        return 1

    try:
        import numpy  # noqa: F401
    except ImportError:
        print("[injector] ERROR: numpy is not installed.")
        print("           Run: pip install numpy")
        return 1

    # ---------------------------------------------------------------------------
    # When called as a standalone script, schema.py and core.py live in the
    # same directory as this file — add that directory to sys.path so the
    # relative imports (from .schema import ...) work.
    # ---------------------------------------------------------------------------
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(script_dir)

    # Try package import first (if called from within the addon package context)
    try:
        from ifc2bhumi.core import extract_ifc_metadata, build_step_id_map, inject_metadata
    except ImportError:
        # Standalone: import schema and core directly from sibling modules
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)

        # Patch the relative imports in schema.py / core.py by injecting a
        # synthetic package namespace so "from .schema import ..." resolves.
        import importlib
        import types

        pkg = types.ModuleType("ifc2bhumi")
        pkg.__path__ = [script_dir]
        pkg.__package__ = "ifc2bhumi"
        sys.modules["ifc2bhumi"] = pkg

        schema_mod = importlib.import_module("ifc2bhumi.schema")
        core_mod   = importlib.import_module("ifc2bhumi.core")

        extract_ifc_metadata = core_mod.extract_ifc_metadata
        build_step_id_map    = core_mod.build_step_id_map
        inject_metadata      = core_mod.inject_metadata

    # ---------------------------------------------------------------------------
    # Validate inputs
    # ---------------------------------------------------------------------------
    if not os.path.exists(ifc_path):
        print(f"[injector] ERROR: IFC file not found: {ifc_path}")
        return 1
    if not os.path.exists(input_gltf_path):
        print(f"[injector] ERROR: Input GLTF not found: {input_gltf_path}")
        return 1

    # ---------------------------------------------------------------------------
    # Extract and inject
    # ---------------------------------------------------------------------------
    import ifcopenshell as ifc_lib
    print(f"[injector] Opening IFC: {ifc_path}")
    ifc = ifc_lib.open(ifc_path)

    ifc_data_map    = extract_ifc_metadata(ifc)
    step_id_to_guid = build_step_id_map(ifc)

    if not ifc_data_map:
        print("[injector] WARNING: No Pset_HMSRS_Unit properties found in IFC.")

    ok, error = inject_metadata(input_gltf_path, output_gltf_path, ifc_data_map, step_id_to_guid)

    if ok:
        print(f"[injector] Done → {output_gltf_path}")
        return 0
    else:
        print(f"[injector] ERROR: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
