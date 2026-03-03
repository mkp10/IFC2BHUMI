"""
validator.py — IFC2BHUMI v2.1.0
Full metadata validation: reads every property value back from the injected
GLTF binary buffers and compares 1-to-1 against the original IFC data map.

No sampling — every feature × every property is checked.

Public entry point:
    validate_injection(output_gltf_path, ifc_data_map, mesh_to_guid)
        → ValidationReport
"""

from __future__ import annotations

import base64
import json
import os
import struct
from dataclasses import dataclass, field
from typing import Any

from .schema import SCHEMA_PROPERTIES, KEY_TO_IFC

try:
    import numpy as np
    _NUMPY_OK = True
except ImportError:
    _NUMPY_OK = False


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class FieldMismatch:
    feature_index: int
    guid:          str
    prop_key:      str
    prop_name:     str
    expected:      Any
    actual:        Any

    def __str__(self) -> str:
        return (
            f"  Feature[{self.feature_index:04d}] GUID={self.guid}  "
            f"{self.prop_key} ({self.prop_name})\n"
            f"    IFC    : {repr(self.expected)}\n"
            f"    GLTF   : {repr(self.actual)}"
        )


@dataclass
class ValidationReport:
    total_features:    int = 0
    total_properties:  int = 0
    checks_performed:  int = 0
    mismatches:        list[FieldMismatch] = field(default_factory=list)
    warnings:          list[str]          = field(default_factory=list)
    error:             str | None         = None

    @property
    def passed(self) -> bool:
        return self.error is None and len(self.mismatches) == 0

    @property
    def mismatch_count(self) -> int:
        return len(self.mismatches)

    def print_to_console(self) -> None:
        sep = "=" * 64
        print(f"\n{sep}")
        print(" IFC2BHUMI — Metadata Validation Report")
        print(sep)

        if self.error:
            print(f"[FATAL ERROR] {self.error}")
            print(sep)
            return

        print(f"  Features checked  : {self.total_features}")
        print(f"  Properties/feature: {self.total_properties}")
        print(f"  Total checks      : {self.checks_performed}")
        print(f"  Mismatches        : {self.mismatch_count}")
        print(f"  Warnings          : {len(self.warnings)}")
        print()

        if self.warnings:
            print("WARNINGS:")
            for w in self.warnings:
                print(f"  ! {w}")
            print()

        if self.mismatches:
            print(f"MISMATCHES ({self.mismatch_count}):")
            for mm in self.mismatches:
                print(mm)
                print()
        else:
            print("  All values match — PASSED ✓")

        print(f"\nResult: {'PASSED ✓' if self.passed else 'FAILED ✗'}")
        print(sep + "\n")


# ---------------------------------------------------------------------------
# Buffer decoding helpers
# ---------------------------------------------------------------------------

def _load_buffer(gltf: dict, gltf_dir: str) -> bytes:
    """Decode the primary glTF buffer to raw bytes."""
    uri = gltf["buffers"][0].get("uri", "")
    if uri.startswith("data:application/octet-stream;base64,"):
        return base64.b64decode(uri.split(",", 1)[1])
    if uri:
        bin_path = os.path.join(gltf_dir, uri)
        with open(bin_path, "rb") as fh:
            return fh.read()
    raise ValueError("No readable buffer URI found in GLTF.")


def _read_buffer_view(gltf: dict, buf: bytes, bv_index: int) -> bytes:
    """Extract raw bytes for a bufferView index."""
    bv = gltf["bufferViews"][bv_index]
    offset = bv.get("byteOffset", 0)
    length = bv["byteLength"]
    return buf[offset: offset + length]


def _decode_string_property(
    gltf:          dict,
    buf:           bytes,
    prop_def:      dict,
    feature_count: int,
) -> list[str]:
    """
    Reconstruct a STRING property's values from binary bufferViews.

    EXT_structural_metadata STRING layout:
      - values        : UTF-8 concatenated strings
      - stringOffsets : UINT32[feature_count + 1] byte-start positions
    """
    raw_values  = _read_buffer_view(gltf, buf, prop_def["values"])
    raw_offsets = _read_buffer_view(gltf, buf, prop_def["stringOffsets"])

    n_offsets = (len(raw_offsets) // 4)
    offsets   = list(struct.unpack_from(f"<{n_offsets}I", raw_offsets))

    result: list[str] = []
    for i in range(feature_count):
        start = offsets[i]
        end   = offsets[i + 1] if (i + 1) < len(offsets) else len(raw_values)
        result.append(raw_values[start:end].decode("utf-8", errors="replace"))
    return result


def _decode_scalar_property(
    gltf:          dict,
    buf:           bytes,
    prop_def:      dict,
    prop_info:     dict,
    feature_count: int,
) -> list:
    """Reconstruct a SCALAR INT32 or FLOAT32 property from binary bufferView."""
    if not _NUMPY_OK:
        raise RuntimeError("numpy is required for scalar validation.")

    raw   = _read_buffer_view(gltf, buf, prop_def["values"])
    dtype = np.int32 if prop_info["componentType"] == "INT32" else np.float32
    arr   = np.frombuffer(raw, dtype=dtype)
    return arr[:feature_count].tolist()


# ---------------------------------------------------------------------------
# Main validation entry point
# ---------------------------------------------------------------------------

def validate_injection(
    output_gltf_path: str,
    ifc_data_map:     dict[str, dict],
    mesh_to_guid:     dict[int, str],
) -> ValidationReport:
    """
    Read back every property value from the injected GLTF and compare
    against the original IFC data map. Every feature × every property
    is checked — no sampling.

    Args:
        output_gltf_path: Path to the injected .gltf file.
        ifc_data_map:     Output of extract_ifc_metadata() — ground truth.
        mesh_to_guid:     Map of mesh_index → GlobalId (built during injection).

    Returns:
        ValidationReport with full results, printed to console.
    """
    report = ValidationReport(total_properties=len(SCHEMA_PROPERTIES))

    # ------------------------------------------------------------------
    # Load GLTF
    # ------------------------------------------------------------------
    if not os.path.exists(output_gltf_path):
        report.error = f"Output GLTF not found: {output_gltf_path}"
        report.print_to_console()
        return report

    try:
        with open(output_gltf_path, "r", encoding="utf-8") as fh:
            gltf: dict = json.load(fh)
        gltf_dir = os.path.dirname(os.path.abspath(output_gltf_path))
        buf      = _load_buffer(gltf, gltf_dir)
    except Exception as exc:
        report.error = f"Failed to load GLTF for validation: {exc}"
        report.print_to_console()
        return report

    # ------------------------------------------------------------------
    # Locate EXT_structural_metadata
    # ------------------------------------------------------------------
    ext = gltf.get("extensions", {}).get("EXT_structural_metadata")
    if not ext:
        report.error = "EXT_structural_metadata extension not found in output GLTF."
        report.print_to_console()
        return report

    prop_tables = ext.get("propertyTables", [])
    if not prop_tables:
        report.error = "No property tables found in EXT_structural_metadata."
        report.print_to_console()
        return report

    pt        = prop_tables[0]
    pt_props  = pt.get("properties", {})
    feature_count = pt.get("count", 0)
    report.total_features = feature_count

    if feature_count == 0:
        report.error = "Property table has count=0."
        report.print_to_console()
        return report

    # ------------------------------------------------------------------
    # Decode all properties from binary buffers
    # ------------------------------------------------------------------
    decoded: dict[str, list] = {}

    for prop_key, prop_info in SCHEMA_PROPERTIES.items():
        prop_def = pt_props.get(prop_key)
        if prop_def is None:
            report.warnings.append(
                f"Property '{prop_key}' missing from GLTF property table."
            )
            decoded[prop_key] = [prop_info["default"]] * feature_count
            continue

        try:
            if prop_info["type"] == "STRING":
                decoded[prop_key] = _decode_string_property(
                    gltf, buf, prop_def, feature_count
                )
            elif prop_info["type"] == "SCALAR":
                decoded[prop_key] = _decode_scalar_property(
                    gltf, buf, prop_def, prop_info, feature_count
                )
            else:
                report.warnings.append(
                    f"Unknown type '{prop_info['type']}' for property '{prop_key}' — skipped."
                )
                decoded[prop_key] = [prop_info["default"]] * feature_count

        except Exception as exc:
            report.warnings.append(
                f"Failed to decode '{prop_key}': {exc}"
            )
            decoded[prop_key] = [prop_info["default"]] * feature_count

    # ------------------------------------------------------------------
    # Compare every feature × every property against IFC ground truth
    # ------------------------------------------------------------------
    print("[IFC2BHUMI] Running full metadata validation...")
    print(f"[IFC2BHUMI]   Features  : {feature_count}")
    print(f"[IFC2BHUMI]   Properties: {len(SCHEMA_PROPERTIES)}")
    print(f"[IFC2BHUMI]   Checks    : {feature_count * len(SCHEMA_PROPERTIES)}")

    for mesh_index in range(feature_count):
        guid      = mesh_to_guid.get(mesh_index, "")
        ifc_props = ifc_data_map.get(guid, {})

        for prop_key, prop_info in SCHEMA_PROPERTIES.items():
            report.checks_performed += 1

            ifc_key  = KEY_TO_IFC[prop_key]
            expected = ifc_props.get(ifc_key, prop_info["default"])
            actual   = decoded[prop_key][mesh_index] if mesh_index < len(decoded[prop_key]) else prop_info["default"]

            # Normalise types for comparison
            expected_cmp, actual_cmp = _normalise_for_compare(
                expected, actual, prop_info
            )

            if not _values_match(expected_cmp, actual_cmp, prop_info):
                report.mismatches.append(FieldMismatch(
                    feature_index = mesh_index,
                    guid          = guid or "(no GUID)",
                    prop_key      = prop_key,
                    prop_name     = prop_info["name"],
                    expected      = expected,
                    actual        = actual,
                ))

    report.print_to_console()
    return report


# ---------------------------------------------------------------------------
# Comparison helpers
# ---------------------------------------------------------------------------

def _normalise_for_compare(expected: Any, actual: Any, prop_info: dict):
    """
    Normalise expected and actual values to a common type before comparison.

    - STRING: both cast to str, stripped of trailing whitespace
    - SCALAR INT32: both cast to int
    - SCALAR FLOAT32: both cast to float, rounded to 3 decimal places
      (accounts for float32 precision loss during binary round-trip)
    """
    if prop_info["type"] == "STRING":
        e = str(expected).strip() if expected is not None else ""
        a = str(actual).strip()   if actual   is not None else ""
        return e, a

    if prop_info["type"] == "SCALAR":
        if prop_info["componentType"] == "INT32":
            try:    e = int(expected)
            except: e = 0
            try:    a = int(actual)
            except: a = 0
            return e, a
        else:  # FLOAT32
            try:    e = round(float(expected), 3)
            except: e = 0.0
            try:    a = round(float(actual), 3)
            except: a = 0.0
            return e, a

    return expected, actual


def _values_match(expected: Any, actual: Any, prop_info: dict) -> bool:
    """Return True if expected == actual within acceptable tolerance."""
    if prop_info["type"] == "SCALAR" and prop_info.get("componentType") == "FLOAT32":
        # Allow ±0.001 tolerance for float32 precision loss
        try:
            return abs(float(expected) - float(actual)) <= 0.001
        except (TypeError, ValueError):
            return expected == actual
    return expected == actual
