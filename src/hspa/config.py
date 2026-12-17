"""Project configuration: paths, study period, facilities and simulation parameters.

All facilities, patients and encounters are synthetic. Zone names follow Alberta's
five health zones; facility names are invented and do not refer to real sites.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANDING = ROOT / "data" / "landing"          # monthly source batches (parquet)
WAREHOUSE = ROOT / "data" / "warehouse.duckdb"
MODELS = ROOT / "models"
TARGET = ROOT / "target"                      # compiled SQL, manifest, test results
TABLEAU_OUT = ROOT / "tableau" / "extracts"
SITE = ROOT / "site"
FIGURES = ROOT / "docs" / "figures"

START = "2024-12-01"
END = "2026-11-30"
SEED = 2026

# KPI targets used for colouring and reference lines (illustrative, not official)
TARGETS = {
    "ed_los_p90_hours_discharged": 8.0,
    "ed_los_p90_hours_admitted": 24.0,
    "pia_p90_hours": 3.0,
    "lwbs_pct": 5.0,
    "return_72h_pct": 6.0,
    "readmit_30d_pct": 12.0,
}


@dataclass(frozen=True)
class Facility:
    code: str
    name: str
    zone: str
    city: str
    kind: str          # Tertiary / Regional / Community
    ed_visits_day: float
    beds: int
    occupancy: float   # baseline inpatient occupancy (1.0 = 100 %)


FACILITIES = [
    Facility("F01", "Aspen General Hospital", "Calgary", "Calgary", "Tertiary", 150, 225, 1.00),
    Facility("F02", "Bowmont Community Hospital", "Calgary", "Calgary", "Community", 75, 110, 0.97),
    Facility("F03", "Westbrook Health Centre", "Calgary", "Calgary", "Community", 85, 125, 0.96),
    Facility("F04", "Riverbend General Hospital", "Edmonton", "Edmonton", "Tertiary", 145, 220, 1.02),
    Facility("F05", "Northgate Community Hospital", "Edmonton", "Edmonton", "Community", 80, 115, 1.04),
    Facility("F06", "Capital Heights Health Centre", "Edmonton", "Edmonton", "Community", 70, 105, 0.95),
    Facility("F07", "Parkland Regional Hospital", "Central", "Red Deer", "Regional", 85, 125, 0.98),
    Facility("F08", "Lakeview Regional Hospital", "Central", "Camrose", "Regional", 40, 60, 0.92),
    Facility("F09", "Coulee Regional Hospital", "South", "Lethbridge", "Regional", 70, 105, 0.95),
    Facility("F10", "Badlands Regional Hospital", "South", "Medicine Hat", "Regional", 45, 70, 0.93),
    Facility("F11", "Peace Country Regional Hospital", "North", "Grande Prairie", "Regional", 55, 80, 0.96),
    Facility("F12", "Boreal Regional Hospital", "North", "Fort McMurray", "Regional", 40, 60, 0.90),
]
ZONES = ["Calgary", "Edmonton", "Central", "South", "North"]

# Planted, documented events: the analytics should find each one.
EVENTS = {
    "bed_expansion": {"facility": "F05", "date": "2025-09-01", "beds_after": 145},
    "physician_in_triage": {"facility": "F02", "date": "2025-04-01", "wait_factor": 0.55},
    "high_readmission_facility": {"facility": "F10", "logit_shift": 0.65},
    "respiratory_surge": {"start": "2025-12-01", "end": "2026-02-15", "volume_factor": 1.18},
}

CTAS = [1, 2, 3, 4, 5]
CTAS_PIA_MEDIAN_MIN = {1: 4, 2: 22, 3: 50, 4: 65, 5: 70}
COMPLAINTS = ["Respiratory", "Chest pain", "Abdominal pain", "Injury", "Mental health", "Neurological", "Other"]
DX_GROUPS = {   # inpatient diagnosis group: (median LOS days, LOS sigma, base readmit logit)
    "Respiratory": (5.0, 0.6, -3.4),
    "Cardiac": (4.5, 0.6, -3.2),
    "Digestive": (4.0, 0.6, -3.6),
    "Injury & musculoskeletal": (5.5, 0.7, -3.9),
    "Mental health": (9.0, 0.7, -3.1),
    "Neurological": (6.0, 0.7, -3.6),
    "Other medical": (4.0, 0.7, -3.6),
    "Elective surgery": (2.5, 0.5, -4.4),
}
COMPLAINT_TO_DX = {
    "Respiratory": "Respiratory", "Chest pain": "Cardiac", "Abdominal pain": "Digestive",
    "Injury": "Injury & musculoskeletal", "Mental health": "Mental health",
    "Neurological": "Neurological", "Other": "Other medical",
}
