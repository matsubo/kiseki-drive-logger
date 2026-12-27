# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Factory specifications and editable defaults for the current car."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Vehicle:
    model: str
    transmission: str
    ratios: tuple[float, ...]
    final: float
    tires: tuple[str, ...]  # stock first
    shift_rpm: int
    redline_rpm: int
    oil_warning_c: int
    coolant_warning_c: int


VEHICLE = Vehicle(
    # Suzuki Swift Sport spec sheets, 2017-09 and 2024-01 (6MT).
    model='ZC33S', transmission='6MT',
    ratios=(3.615, 2.047, 1.518, 1.156, 0.918, 0.794), final=3.944,
    tires=('195/45R17', '205/45R17', '215/45R17', '205/40R17', '215/40R17',
           '195/50R16', '205/50R16', '205/55R16'),
    # Application defaults, not manufacturer limits.
    shift_rpm=6000, redline_rpm=6300, oil_warning_c=115, coolant_warning_c=102,
)
