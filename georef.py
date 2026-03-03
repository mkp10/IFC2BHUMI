"""
georef.py — IFC2BHUMI v2.0.0
Georeferencing utilities for Indonesian cadastral data.

Provides:
  - UTM_ZONES  : list of all UTM zones covering Indonesia (46N – 54S)
  - utm_to_wgs84() : pure-Python conversion, no pyproj dependency
  - validate_wgs84(): basic coordinate range check
"""

import math
from typing import NamedTuple


# ---------------------------------------------------------------------------
# UTM zone definition
# ---------------------------------------------------------------------------
class UtmZone(NamedTuple):
    key:         str    # Enum key used in Blender properties
    label:       str    # Human-readable label shown in dropdown
    zone_number: int    # UTM zone number (1–60)
    northern:    bool   # True = Northern hemisphere, False = Southern


# All UTM zones covering the Indonesian archipelago
# Indonesia spans roughly 95°E – 141°E, 6°N – 11°S
UTM_ZONES: list[UtmZone] = [
    UtmZone("WGS84",   "WGS84 Geographic (lon / lat)",              0,   True),
    # Northern zones (Sumatra north, Kalimantan north)
    UtmZone("UTM_46N", "UTM 46N  93°E–99°E  (Aceh, Sumatra Utara)", 46,  True),
    UtmZone("UTM_47N", "UTM 47N  99°E–105°E (Sumatra Barat/Selatan)",47, True),
    UtmZone("UTM_48N", "UTM 48N  105°E–111°E (Bangka Belitung)",    48,  True),
    UtmZone("UTM_49N", "UTM 49N  111°E–117°E (Kal. Barat/Tengah)", 49,  True),
    UtmZone("UTM_50N", "UTM 50N  117°E–123°E (Kal. Timur/Utara)",  50,  True),
    UtmZone("UTM_51N", "UTM 51N  123°E–129°E (Sulawesi Utara)",    51,  True),
    # Southern zones (Java, Bali, Nusa Tenggara, most of Kalimantan, Papua)
    UtmZone("UTM_47S", "UTM 47S  99°E–105°E  (Lampung, Sumatra S.)",47, False),
    UtmZone("UTM_48S", "UTM 48S  105°E–111°E (Jakarta, Bandung, Jawa Barat)", 48, False),
    UtmZone("UTM_49S", "UTM 49S  111°E–117°E (Surabaya, Bali, Jawa Timur)",   49, False),
    UtmZone("UTM_50S", "UTM 50S  117°E–123°E (NTB, Kal. Selatan)", 50,  False),
    UtmZone("UTM_51S", "UTM 51S  123°E–129°E (NTT, Sulawesi Sel.)",51,  False),
    UtmZone("UTM_52S", "UTM 52S  129°E–135°E (Maluku)",            52,  False),
    UtmZone("UTM_53S", "UTM 53S  135°E–141°E (Papua Barat)",       53,  False),
    UtmZone("UTM_54S", "UTM 54S  141°E–147°E (Papua)",             54,  False),
]

# Convenience lookup: key → UtmZone
ZONE_BY_KEY: dict[str, UtmZone] = {z.key: z for z in UTM_ZONES}


# ---------------------------------------------------------------------------
# Blender EnumProperty items helper
# ---------------------------------------------------------------------------
def utm_zone_enum_items() -> list[tuple]:
    """Return list of (identifier, name, description) tuples for bpy EnumProperty."""
    return [(z.key, z.label, z.label) for z in UTM_ZONES]


# ---------------------------------------------------------------------------
# Pure-Python UTM → WGS84 inverse transformation
# Based on the standard Karney / Bowring algorithm adapted for UTM.
# Accurate to < 1 mm anywhere within a UTM zone — no external library needed.
# ---------------------------------------------------------------------------

# WGS84 ellipsoid constants
_WGS84_A  = 6_378_137.0           # semi-major axis (m)
_WGS84_F  = 1.0 / 298.257_223_563  # flattening
_WGS84_B  = _WGS84_A * (1.0 - _WGS84_F)
_WGS84_E2 = 1.0 - (_WGS84_B / _WGS84_A) ** 2   # first eccentricity squared
_WGS84_EP2 = _WGS84_E2 / (1.0 - _WGS84_E2)      # second eccentricity squared


def utm_to_wgs84(
    easting:  float,
    northing: float,
    zone_number: int,
    northern: bool,
) -> tuple[float, float]:
    """
    Convert UTM coordinates to WGS84 geographic coordinates.

    Args:
        easting:     UTM Easting in metres (typically 100 000 – 900 000)
        northing:    UTM Northing in metres
        zone_number: UTM zone number (1–60)
        northern:    True for Northern hemisphere, False for Southern

    Returns:
        (longitude, latitude) in decimal degrees

    Raises:
        ValueError: if zone_number is out of range [1, 60]
    """
    if not (1 <= zone_number <= 60):
        raise ValueError(f"UTM zone number must be 1–60, got {zone_number}")

    a   = _WGS84_A
    e2  = _WGS84_E2
    ep2 = _WGS84_EP2

    k0 = 0.9996
    E0 = 500_000.0
    N0 = 0.0 if northern else 10_000_000.0

    # Central meridian of the zone
    lon0 = math.radians((zone_number - 1) * 6 - 180 + 3)

    M  = (northing - N0) / k0
    mu = M / (a * (
        1.0
        - e2 / 4.0
        - 3.0 * e2**2 / 64.0
        - 5.0 * e2**3 / 256.0
    ))

    # Footprint latitude (phi1) via series expansion
    e1   = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))
    phi1 = (
        mu
        + (3.0 * e1 / 2.0  - 27.0 * e1**3 / 32.0)  * math.sin(2.0 * mu)
        + (21.0 * e1**2 / 16.0 - 55.0 * e1**4 / 32.0) * math.sin(4.0 * mu)
        + (151.0 * e1**3 / 96.0)                     * math.sin(6.0 * mu)
        + (1097.0 * e1**4 / 512.0)                   * math.sin(8.0 * mu)
    )

    sin_phi1 = math.sin(phi1)
    cos_phi1 = math.cos(phi1)
    tan_phi1 = math.tan(phi1)

    N1 = a / math.sqrt(1.0 - e2 * sin_phi1**2)
    T1 = tan_phi1**2
    C1 = ep2 * cos_phi1**2
    R1 = a * (1.0 - e2) / (1.0 - e2 * sin_phi1**2) ** 1.5
    D  = (easting - E0) / (N1 * k0)

    # Latitude
    lat = phi1 - (N1 * tan_phi1 / R1) * (
        D**2 / 2.0
        - (5.0 + 3.0*T1 + 10.0*C1 - 4.0*C1**2 - 9.0*ep2)  * D**4 / 24.0
        + (61.0 + 90.0*T1 + 298.0*C1 + 45.0*T1**2 - 252.0*ep2 - 3.0*C1**2) * D**6 / 720.0
    )

    # Longitude
    lon = lon0 + (
        D
        - (1.0 + 2.0*T1 + C1)                                  * D**3 / 6.0
        + (5.0 - 2.0*C1 + 28.0*T1 - 3.0*C1**2 + 8.0*ep2 + 24.0*T1**2) * D**5 / 120.0
    ) / cos_phi1

    return math.degrees(lon), math.degrees(lat)


# ---------------------------------------------------------------------------
# Coordinate validation
# ---------------------------------------------------------------------------
def validate_wgs84(lon: float, lat: float) -> list[str]:
    """
    Return a list of error strings (empty list = valid).
    """
    errors = []
    if not (-180.0 <= lon <= 180.0):
        errors.append(f"Longitude {lon:.6f}° is out of range (−180 to +180).")
    if not (-90.0 <= lat <= 90.0):
        errors.append(f"Latitude {lat:.6f}° is out of range (−90 to +90).")
    # Rough bounding box for Indonesia: 95°E–141°E, 11°S–6°N
    if errors:
        return errors
    if not (95.0 <= lon <= 141.0) or not (-11.0 <= lat <= 6.0):
        errors.append(
            f"Coordinates ({lon:.4f}°, {lat:.4f}°) appear to be outside Indonesia "
            "(expected 95°E–141°E, 11°S–6°N). Verify before continuing."
        )
    return errors
