"""
core.py — IFC2BHUMI v2.1.1
Core metadata extraction and glTF EXT_structural_metadata injection.

Bugfix v2.1.1:
  Bonsai's glTF exporter does NOT put IFC GlobalId in node names.
  Node names are Blender object names like 'IfcBuildingElementProxy/Cube'.
  The actual IFC step IDs are in mesh.extras.ios_item_ids (e.g. [74, 74, ...]).

  Fix:
    - build_step_id_map(ifc) builds {step_id_int: GlobalId}
    - inject_metadata resolves mesh → GlobalId via ios_item_ids[0] → step_id → GlobalId
    - Falls back to node-name-as-GUID for any mesh without ios_item_ids (legacy)

Public entry points:
  extract_ifc_metadata(ifc)     → dict[GlobalId, dict[norm_key, value]]
  build_step_id_map(ifc)        → dict[int, GlobalId]
  inject_metadata(in, out, ifc_data_map, step_id_to_guid=None)
                                → (bool, str|None)
"""

from __future__ import annotations

import base64
import json
import os
import struct
from typing import Any

from .schema import (
    SCHEMA_PROPERTIES,
    KEY_TO_IFC,
    GLTF_SCHEMA_BLOCK,
    PROPERTY_TABLE_NAME,
    PROPERTY_TABLE_CLASS,
    normalize_ifc_key,
)

try:
    import numpy as np
    _NUMPY_OK = True
except ImportError:
    _NUMPY_OK = False


# ---------------------------------------------------------------------------
# Buffer helpers
# ---------------------------------------------------------------------------

def _pad(buf: bytearray) -> None:
    while len(buf) % 4:
        buf.append(0)


def _write_string_property(values: list, buf: bytearray) -> dict:
    safe: list[str] = [str(v) if v is not None else "" for v in values]
    if not any(safe):
        safe.append(" ")
    concat: bytes = "".join(safe).encode("utf-8") or b"\x00"

    _pad(buf)
    vals_offset = len(buf)
    buf.extend(concat)

    offsets: list[int] = [0]
    cur = 0
    for s in safe:
        cur += len(s.encode("utf-8"))
        offsets.append(cur)

    _pad(buf)
    off_offset = len(buf)
    buf.extend(struct.pack(f"<{len(offsets)}I", *offsets))
    _pad(buf)

    return {
        "values":        {"byteOffset": vals_offset,  "byteLength": len(concat)},
        "stringOffsets": {"byteOffset": off_offset,   "byteLength": len(offsets) * 4},
    }


def _write_scalar_property(values: list, buf: bytearray, numpy_type, default_value: Any = 0) -> dict:
    safe = []
    for v in values:
        try:    safe.append(numpy_type(v))
        except: safe.append(numpy_type(default_value))
    data = np.array(safe, dtype=numpy_type)
    _pad(buf)
    byte_offset = len(buf)
    buf.extend(data.tobytes())
    _pad(buf)
    return {"values": {"byteOffset": byte_offset, "byteLength": len(data.tobytes())}}


# ---------------------------------------------------------------------------
# IFC metadata extraction
# ---------------------------------------------------------------------------

def _get_all_psets(product: Any) -> dict:
    from ifcopenshell.util import element as eu
    try:
        return eu.get_psets(product, include_inherited=True) or {}
    except TypeError:
        base: dict = eu.get_psets(product) or {}
        out = dict(base)
        for rel in getattr(product, "IsDefinedBy", []) or []:
            if rel.is_a("IfcRelDefinesByType"):
                relating_type = getattr(rel, "RelatingType", None)
                if relating_type:
                    for k, v in (eu.get_psets(relating_type) or {}).items():
                        out.setdefault(k, {}).update(v)
        return out


def extract_ifc_metadata(ifc: Any) -> dict[str, dict[str, Any]]:
    """
    Extract all Pset properties keyed by GlobalId.
    Returns: {GlobalId: {normalized_key: value}}
    """
    ifc_data_map: dict[str, dict] = {}
    for product in ifc.by_type("IfcProduct"):
        psets = _get_all_psets(product)
        merged: dict[str, Any] = {}
        for _pset_name, props in psets.items():
            for k, v in props.items():
                # ifcopenshell returns enumeration values as a list, e.g. ['HUNIAN'].
                # Unwrap single-element lists/tuples to their bare string value.
                if isinstance(v, (list, tuple)):
                    v = v[0] if len(v) == 1 else (v[0] if v else "")
                merged[normalize_ifc_key(str(k))] = v
        if merged:
            ifc_data_map[str(product.GlobalId)] = merged
    print(f"[IFC2BHUMI] Extracted metadata for {len(ifc_data_map)} IFC products.")
    return ifc_data_map


def build_step_id_map(ifc: Any) -> dict[int, str]:
    """
    Build a map of IFC step file ID → GlobalId covering BOTH:

      1. IfcProduct step IDs directly (legacy / IfcConvert)
      2. Geometry item step IDs (IfcPolygonalFaceSet, IfcMappedItem, etc.)
         traced back to their owning IfcProduct via the representation chain.

    Bonsai stores geometry item IDs — not IfcProduct IDs — in
    mesh.extras.ios_item_ids. The full chain is:

        ios_item_id (e.g. #74 IfcPolygonalFaceSet)
            → IfcShapeRepresentation (#75)
            → IfcProductDefinitionShape
            → IfcProduct (#76, GlobalId = "2AYcm8...")

    Returns: {74: "2AYcm8...", 76: "2AYcm8...", ...}
    """
    step_map: dict[int, str] = {}

    for product in ifc.by_type("IfcProduct"):
        try:
            guid = str(product.GlobalId)

            # 1. Map the IfcProduct step ID directly
            step_map[product.id()] = guid

            # 2. Map all geometry item step IDs for this product
            rep = getattr(product, "Representation", None)
            if not rep:
                continue
            for shape_rep in (rep.Representations or []):
                for item in (shape_rep.Items or []):
                    step_map[item.id()] = guid
                    # Follow IfcMappedItem one level deep
                    if item.is_a("IfcMappedItem"):
                        try:
                            mapped_rep = item.MappingSource.MappedRepresentation
                            for inner in (mapped_rep.Items or []):
                                step_map[inner.id()] = guid
                        except Exception:
                            pass
        except Exception:
            pass

    prod_ids = {product.id() for product in ifc.by_type("IfcProduct")}
    geom_count = sum(1 for k in step_map if k not in prod_ids)
    print(
        f"[IFC2BHUMI] Built step ID map: {len(step_map)} entries "
        f"({len(prod_ids)} IfcProduct IDs + {geom_count} geometry item IDs)."
    )
    return step_map


# ---------------------------------------------------------------------------
# Buffer loading
# ---------------------------------------------------------------------------

def _load_buffer(gltf: dict, gltf_dir: str) -> bytearray:
    if not gltf.get("buffers"):
        raise ValueError("GLTF has no buffers array.")
    uri = gltf["buffers"][0].get("uri", "")
    if uri.startswith("data:application/octet-stream;base64,"):
        return bytearray(base64.b64decode(uri.split(",", 1)[1]))
    if uri:
        bin_path = os.path.join(gltf_dir, uri)
        if not os.path.exists(bin_path):
            raise ValueError(f"External buffer not found: {bin_path}")
        with open(bin_path, "rb") as fh:
            return bytearray(fh.read())
    raise ValueError("Buffer has no URI. Convert GLB to GLTF first via gltf-pipeline.")


# ---------------------------------------------------------------------------
# mesh → GlobalId resolution
# ---------------------------------------------------------------------------

def _build_mesh_to_guid(
    gltf:             dict,
    ifc_data_map:     dict[str, dict],
    step_id_to_guid:  dict[int, str] | None,
) -> dict[int, str]:
    """
    Resolve each mesh index to its IFC GlobalId.

    Resolution priority per mesh:
      1. mesh.extras.ios_item_ids[0] → step_id → GlobalId via step_id_to_guid
         (Bonsai-exported GLTF always has ios_item_ids)
      2. node name used directly as GlobalId
         (legacy / IfcConvert-exported GLTF)

    Logs a warning for any mesh that cannot be resolved.
    """
    # Build node → mesh index map
    node_to_mesh: dict[int, str] = {}   # mesh_idx → node name
    for node in gltf.get("nodes", []):
        if "mesh" in node:
            node_to_mesh[node["mesh"]] = node.get("name", "")

    mesh_to_guid: dict[int, str] = {}
    unresolved = 0

    for mesh_index, mesh in enumerate(gltf.get("meshes", [])):
        guid = None

        # Strategy 1: ios_item_ids → step ID → GlobalId
        if step_id_to_guid:
            item_ids = mesh.get("extras", {}).get("ios_item_ids", [])
            if item_ids:
                step_id = item_ids[0]
                guid = step_id_to_guid.get(step_id)
                if guid:
                    mesh_to_guid[mesh_index] = guid
                    continue

        # Strategy 2: node name as direct GlobalId (IfcConvert-style)
        node_name = node_to_mesh.get(mesh_index, "")
        if node_name and node_name in ifc_data_map:
            mesh_to_guid[mesh_index] = node_name
            continue

        # Unresolved
        unresolved += 1
        print(
            f"[IFC2BHUMI] WARNING: mesh[{mesh_index}] "
            f"(node='{node_to_mesh.get(mesh_index, '?')}', "
            f"mesh='{mesh.get('name', '?')}') "
            f"could not be matched to any IFC product — "
            f"will use default empty values."
        )

    resolved = len(mesh_to_guid)
    total    = len(gltf.get("meshes", []))
    print(
        f"[IFC2BHUMI] mesh→GUID resolution: "
        f"{resolved}/{total} matched, {unresolved} unresolved."
    )
    return mesh_to_guid


# ---------------------------------------------------------------------------
# Injection
# ---------------------------------------------------------------------------

def inject_metadata(
    input_gltf_path:  str,
    output_gltf_path: str,
    ifc_data_map:     dict[str, dict],
    step_id_to_guid:  dict[int, str] | None = None,
) -> tuple[bool, str | None]:
    """
    Inject Pset_HMSRS_Unit metadata into a GLTF file, then validate.

    Args:
        input_gltf_path:  Raw .gltf from gltf-pipeline.
        output_gltf_path: Output path for injected .gltf.
        ifc_data_map:     From extract_ifc_metadata() — {GlobalId: {key: val}}.
        step_id_to_guid:  From build_step_id_map() — {step_id: GlobalId}.
                          Required for Bonsai-exported GLTF (ios_item_ids).
                          Optional for IfcConvert-exported GLTF.

    Returns (True, None) on success, (False, error) on failure.
    """
    if not _NUMPY_OK:
        return False, "numpy not available in Blender Python."
    if not ifc_data_map:
        return False, "ifc_data_map is empty — nothing to inject."
    if not os.path.exists(input_gltf_path):
        return False, f"Input GLTF not found: {input_gltf_path}"

    try:
        print(f"[IFC2BHUMI] Injecting Pset_HMSRS_Unit into: {input_gltf_path}")

        with open(input_gltf_path, "r", encoding="utf-8") as fh:
            gltf: dict = json.load(fh)

        gltf_dir     = os.path.dirname(os.path.abspath(input_gltf_path))
        buffer_bytes = _load_buffer(gltf, gltf_dir)
        _pad(buffer_bytes)

        # Collect primitives
        all_primitives = [
            p
            for mesh in gltf.get("meshes", [])
            for p in mesh.get("primitives", [])
        ]
        feature_count = len(all_primitives)
        if feature_count == 0:
            return False, "No mesh primitives found in GLTF."

        # Resolve mesh index → GlobalId
        mesh_to_guid = _build_mesh_to_guid(gltf, ifc_data_map, step_id_to_guid)

        # Collect one value per mesh for each of the 17 properties
        final_values: dict[str, list] = {k: [] for k in SCHEMA_PROPERTIES}
        for mesh_index, _mesh in enumerate(gltf.get("meshes", [])):
            guid      = mesh_to_guid.get(mesh_index)
            ifc_props = ifc_data_map.get(guid, {}) if guid else {}
            for prop_key in SCHEMA_PROPERTIES:
                ifc_key = KEY_TO_IFC[prop_key]
                val     = ifc_props.get(ifc_key, SCHEMA_PROPERTIES[prop_key]["default"])
                final_values[prop_key].append(val)

        # Write property buffers
        buffer_locs: dict[str, dict] = {}
        for prop_key, prop_info in SCHEMA_PROPERTIES.items():
            vals = final_values[prop_key]
            if prop_info["type"] == "STRING":
                buffer_locs[prop_key] = _write_string_property(vals, buffer_bytes)
            elif prop_info["type"] == "SCALAR":
                ntype = np.int32 if prop_info["componentType"] == "INT32" else np.float32
                buffer_locs[prop_key] = _write_scalar_property(
                    vals, buffer_bytes, ntype, prop_info["default"]
                )

        # Assign feature IDs
        fid_counter = 0
        for primitive in all_primitives:
            vc       = gltf["accessors"][primitive["attributes"]["POSITION"]]["count"]
            fid_data = np.full(vc, fid_counter, dtype=np.uint16)
            _pad(buffer_bytes)
            fid_off  = len(buffer_bytes)
            buffer_bytes.extend(fid_data.tobytes())

            fid_bv = len(gltf.setdefault("bufferViews", []))
            gltf["bufferViews"].append({
                "buffer": 0, "byteOffset": fid_off,
                "byteLength": len(fid_data.tobytes()), "target": 34962,
            })
            fid_acc = len(gltf.setdefault("accessors", []))
            gltf["accessors"].append({
                "bufferView": fid_bv, "componentType": 5123,
                "count": vc, "type": "SCALAR",
            })
            primitive["attributes"]["_FEATURE_ID_0"] = fid_acc
            primitive.setdefault("extensions", {})["EXT_mesh_features"] = {
                "featureIds": [{"featureCount": feature_count, "attribute": 0, "propertyTable": 0}]
            }
            fid_counter += 1

        # Assemble property table
        gltf["buffers"][0]["byteLength"] = len(buffer_bytes)
        pt_properties: dict[str, dict] = {}
        for prop_key, locs in buffer_locs.items():
            prop_def: dict = {}
            for sub_key, loc in locs.items():
                bv_idx = len(gltf.setdefault("bufferViews", []))
                gltf["bufferViews"].append({"buffer": 0, **loc})
                prop_def[sub_key] = bv_idx
            if SCHEMA_PROPERTIES[prop_key]["type"] == "STRING":
                prop_def["offsetType"] = "UINT32"
            pt_properties[prop_key] = prop_def

        gltf.setdefault("extensions", {})["EXT_structural_metadata"] = {
            "schema":         GLTF_SCHEMA_BLOCK,
            "propertyTables": [{
                "name":       PROPERTY_TABLE_NAME,
                "class":      PROPERTY_TABLE_CLASS,
                "count":      feature_count,
                "properties": pt_properties,
            }],
        }
        ext_used = set(gltf.setdefault("extensionsUsed", []))
        ext_used.update(["EXT_structural_metadata", "EXT_mesh_features"])
        gltf["extensionsUsed"] = sorted(ext_used)

        gltf["buffers"][0]["uri"] = (
            "data:application/octet-stream;base64,"
            + base64.b64encode(buffer_bytes).decode("utf-8")
        )

        os.makedirs(os.path.dirname(os.path.abspath(output_gltf_path)), exist_ok=True)
        with open(output_gltf_path, "w", encoding="utf-8") as fh:
            json.dump(gltf, fh, indent=2, ensure_ascii=False)

        print(
            f"[IFC2BHUMI] Injection complete — "
            f"{feature_count} features, {len(SCHEMA_PROPERTIES)} properties"
        )

        # Full round-trip validation
        try:
            from .validator import validate_injection
            validate_injection(output_gltf_path, ifc_data_map, mesh_to_guid)
        except Exception as val_exc:
            print(f"[IFC2BHUMI] Validation exception: {val_exc}")

        return True, None

    except Exception as exc:
        import traceback
        return False, f"{exc}\n{traceback.format_exc()}"
