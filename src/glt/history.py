# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Closed synthetic HISTORY snapshots, separate from the dashboard replay clock."""

from .advice import findings
from .analysis import Lap, _payload, demo_laps


def demo_archive(laps: tuple[Lap, Lap] | None = None) -> dict:
    """Use the qualified latest-first pair returned by load_laps, or the built-in demo."""
    latest, prior = demo_laps() if laps is None else laps
    if latest.synthetic is not True or prior.synthetic is not True:
        raise ValueError("HISTORY accepts only synthetic laps")
    return {"logged": laps is not None, "laps": [_payload(latest), _payload(prior)],
            "findings": findings((latest, prior))}
