"""
schema.py — IFC2BHUMI v2.0.0
Single source of truth for the Pset_HMSRS_Unit property set schema.

Mirrors the IFC4 property set template defined in ATR/BPN regulation:
  Pset_HMSRS_Unit_3dkadastral.ifc (DJSPPR / ATR-BPN)

All 17 properties are listed here with their:
  - glTF EXT_structural_metadata type (STRING / SCALAR)
  - human-readable display name
  - default value
  - explicit normalized IFC lookup key (no implicit string magic)
"""

import re

# ---------------------------------------------------------------------------
# Key normalisation — one canonical function used everywhere
# ---------------------------------------------------------------------------
def normalize_ifc_key(key: str) -> str:
    """
    Canonical IFC property lookup key.
    Converts to lowercase and strips all non-alphanumeric characters.

    Examples:
        "NIBUnit"        → "nibunit"
        "Luas_Lantai"    → "luaslantai"
        "NomorHMSRS"     → "nomorhmsrs"
    """
    return re.sub(r'[^a-z0-9]', '', key.lower())


# ---------------------------------------------------------------------------
# Pset_HMSRS_Unit — all 17 properties
#
# IFC4 types map to glTF EXT_structural_metadata types as follows:
#   IfcInteger       → SCALAR / INT32
#   IfcAreaMeasure   → SCALAR / FLOAT32
#   IfcLabel         → STRING
#   IfcIdentifier    → STRING
#   IfcText          → STRING
#   PEnum_*          → STRING  (enum values stored as plain strings)
# ---------------------------------------------------------------------------
PSET_NAME = "Pset_HMSRS_Unit"

SCHEMA_PROPERTIES: dict = {
    # P1 — NomorUrut (IfcInteger)
    "nomorUrut": {
        "name":          "Nomor Urut",
        "description":   "Nomor urut objek dalam daftar HMSRS.",
        "type":          "SCALAR",
        "componentType": "INT32",
        "default":       0,
    },
    # P2 — Kabupaten (IfcLabel)
    "kabupaten": {
        "name":        "Kabupaten",
        "description": "Kabupaten berdasarkan Hak Tanah Bersama / HMSRS.",
        "type":        "STRING",
        "default":     "",
    },
    # P3 — Kecamatan (IfcLabel)
    "kecamatan": {
        "name":        "Kecamatan",
        "description": "Kecamatan berdasarkan Hak Tanah Bersama / HMSRS.",
        "type":        "STRING",
        "default":     "",
    },
    # P4 — DesaKelurahan (IfcLabel)
    "desaKelurahan": {
        "name":        "Desa/Kelurahan",
        "description": "Desa atau Kelurahan berdasarkan Hak Tanah Bersama / HMSRS.",
        "type":        "STRING",
        "default":     "",
    },
    # P5 — IDBagian (IfcIdentifier)
    "iDBagian": {
        "name":        "ID Bagian",
        "description": "ID unik tiap bagian satuan rumah susun.",
        "type":        "STRING",
        "default":     "",
    },
    # P6 — NomorGambarDenah (IfcLabel)
    "nomorGambarDenah": {
        "name":        "Nomor Gambar Denah",
        "description": "Nomor Gambar Denah (GD) untuk setiap ruang khusus dan ruang umum.",
        "type":        "STRING",
        "default":     "",
    },
    # P7 — NomorHMSRS (IfcIdentifier)
    "nomorHMSRS": {
        "name":        "Nomor HMSRS",
        "description": "Nomor Hak Milik Atas Satuan Rumah Susun (HMSRS).",
        "type":        "STRING",
        "default":     "",
    },
    # P8 — NamaUnit (IfcLabel)
    "namaUnit": {
        "name":        "Nama Unit",
        "description": "Nama atau nomor unit bagian sesuai data input ABD.",
        "type":        "STRING",
        "default":     "",
    },
    # P9 — NamaLantai (IfcLabel)
    "namaLantai": {
        "name":        "Nama Lantai",
        "description": "Nama lantai setiap bagian sesuai data input ABD.",
        "type":        "STRING",
        "default":     "",
    },
    # P10 — LuasLantai (IfcAreaMeasure, m²)
    "luasLantai": {
        "name":          "Luas Lantai (m2)",
        "description":   "Luas lantai setiap bagian sesuai dokumen pertelaan (m2).",
        "type":          "SCALAR",
        "componentType": "FLOAT32",
        "default":       0.0,
    },
    # P11 — NamaBangunan (IfcLabel)
    "namaBangunan": {
        "name":        "Nama Bangunan",
        "description": "Nama bangunan sesuai data input ABD.",
        "type":        "STRING",
        "default":     "",
    },
    # P12 — FungsiBangunan (PEnum_FungsiBangunan: HUNIAN | BUKAN_HUNIAN)
    "fungsiBangunan": {
        "name":        "Fungsi Bangunan",
        "description": "Fungsi bangunan: HUNIAN atau BUKAN_HUNIAN.",
        "type":        "STRING",
        "default":     "",
    },
    # P13 — PenggunaanBangunan (PEnum_PenggunaanBangunan: RUANG_UMUM | RUANG_KHUSUS)
    "penggunaanBangunan": {
        "name":        "Penggunaan Bangunan",
        "description": "Bagian yang merupakan RUANG_UMUM atau RUANG_KHUSUS.",
        "type":        "STRING",
        "default":     "",
    },
    # P14 — Alamat (IfcText, ISO 19160-4:2023)
    "alamat": {
        "name":        "Alamat",
        "description": "Alamat sesuai ISO 19160-4:2023.",
        "type":        "STRING",
        "default":     "",
    },
    # P15 — NIBTanahBersama (IfcIdentifier, ISO 19160-4:2023)
    "nIBTanahBersama": {
        "name":        "NIB Tanah Bersama",
        "description": "NIB tanah bersama dimana unit ruang didirikan (ISO 19160-4:2023).",
        "type":        "STRING",
        "default":     "",
    },
    # P16 — NIBUnit (IfcIdentifier)
    "nIBUnit": {
        "name":        "NIB Unit",
        "description": "NIB Unit satuan rumah susun.",
        "type":        "STRING",
        "default":     "",
    },
    # P17 — Keterangan (IfcText)
    "keterangan": {
        "name":        "Keterangan",
        "description": "Keterangan tambahan (opsional).",
        "type":        "STRING",
        "default":     "",
    },
}

# ---------------------------------------------------------------------------
# Explicit IFC lookup keys — all 17 properties
# Maps schema key → normalized IFC property name (output of normalize_ifc_key)
# No implicit / coincidental normalization anywhere.
# ---------------------------------------------------------------------------
KEY_TO_IFC: dict[str, str] = {
    "nomorUrut":          "nomorurut",
    "kabupaten":          "kabupaten",
    "kecamatan":          "kecamatan",
    "desaKelurahan":      "desakelurahan",
    "iDBagian":           "idbagian",
    "nomorGambarDenah":   "nomorgambardenah",
    "nomorHMSRS":         "nomorhmsrs",
    "namaUnit":           "namaunit",
    "namaLantai":         "namalantai",
    "luasLantai":         "luaslantai",
    "namaBangunan":       "namabangunan",
    "fungsiBangunan":     "fungsibangunan",
    "penggunaanBangunan": "penggunaanbangunan",
    "alamat":             "alamat",
    "nIBTanahBersama":    "nibtanahbersama",
    "nIBUnit":            "nibunit",
    "keterangan":         "keterangan",
}

assert set(SCHEMA_PROPERTIES.keys()) == set(KEY_TO_IFC.keys()), (
    "SCHEMA_PROPERTIES and KEY_TO_IFC must contain identical keys"
)

# ---------------------------------------------------------------------------
# glTF EXT_structural_metadata schema block
# Used verbatim in the injected GLTF extension
# ---------------------------------------------------------------------------
GLTF_SCHEMA_BLOCK: dict = {
    "id":          "PSET_HMSRS_UNIT_SCHEMA",
    "name":        "Pset_HMSRS_Unit",
    "description": "Hak Milik Rumah Susun — ATR/BPN Land Administration (DJSPPR)",
    "version":     "2.0",
    "classes": {
        "hmsrsUnit": {
            "name":        "HMSRS Unit",
            "description": "Satuan rumah susun dengan properti sesuai regulasi ATR/BPN.",
            "properties":  SCHEMA_PROPERTIES,
        }
    },
}

PROPERTY_TABLE_NAME  = "Pset_HMSRS_Unit"
PROPERTY_TABLE_CLASS = "hmsrsUnit"
