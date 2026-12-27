# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Synthetic laps only. Smooth braking zones with different apexes on a common line."""

from math import exp, hypot, sin


# GLT's synthetic-pair profile fixes the device, unit and valid interval per channel.
MAX_GAP_NS = 250_000_000
CHANNELS = {
    "speed_kmh": ("gps", "km/h"), "distance_m": ("gps", "m"),
    "lon_g": ("imu", "g"), "lat_g": ("imu", "g"), "combined_g": ("imu", "g"),
    "rpm": ("obd", "rpm"), "gear": ("obd", "gear"), "boost_bar": ("obd", "bar"),
    "pedal_pct": ("obd", "%"), "throttle_pct": ("obd", "%"),
    "coolant_c": ("obd", "°C"), "oil_c": ("obd", "°C"), "intake_c": ("obd", "°C"),
}


def traces(duration_ns, variant):
    # Signed corner strength, braking width, exit width and reference apex offset.
    corners = ((207, .82, 45, 87, -15), (417, -.54, 38, 54, 9),
               (615, -1., 53, 87, 24), (881, .63, 47, 53, -18),
               (1035, -.73, 39, 81, 8), (1360, .9, 53, 86, -22),
               (1548, -.58, 34, 62, 12))
    speeds, lateral, times = [], [], [0.0]
    for s in range(0, 1801, 2):
        speed, side = 39 + 1.5 * sin(s / 65), 0
        for apex, strength, entry, exit_width, shift in corners:
            z = s - apex - variant * shift
            width = entry if z < 0 else exit_width
            speed -= (24 - variant * 1.5) * abs(strength) * exp(-.5 * (z / width)**2)
            side += 1.12 * strength * exp(-.5 * (z / (entry * .82))**2)
        if speeds:
            times.append(times[-1] + 4 / (speed + speeds[-1]))
        speeds.append(speed)
        lateral.append(side)

    # Integrating ds/v sets each observation time; scale v to the stated lap duration.
    scale = times[-1] * 1e9 / duration_ns
    previous = speeds[0]
    boost = .6
    gear = 4
    for i, (raw, lat, elapsed) in enumerate(zip(speeds, lateral, times)):
        t = round(elapsed / times[-1] * duration_ns)
        kmh = raw * scale * 3.6
        lon = (raw**2 - previous**2) * scale**2 / (4 * 9.81)
        previous = raw
        if gear < 5 and kmh > (0, 46, 74, 108, 139)[gear]:
            gear += 1
        elif gear > 2 and kmh < (0, 0, 0, 62, 90, 123)[gear]:
            gear -= 1
        rpm = kmh * (0, 140, 88, 61, 47, 38)[gear]
        pedal = max(0, min(100, 48 + 140 * lon + 27 * sin(i / 23) - 22 * abs(lat)))
        throttle = 4 + .89 * pedal + 2 * sin(i / 14)
        boost += .14 * (-.66 + .019 * throttle - boost)
        yield t, {
            "distance_m": 2 * i, "speed_kmh": round(kmh, 3), "rpm": round(rpm), "gear": gear,
            "boost_bar": None if 700 <= 2 * i <= 745 and not variant else round(boost, 3),
            "pedal_pct": round(pedal, 2), "throttle_pct": round(throttle, 2),
            "lon_g": round(lon, 3), "lat_g": round(lat, 3), "combined_g": round(hypot(lat, lon), 3),
            "coolant_c": round(88 + 3 * i / 900 + .55 * sin(i / 47), 2),
            "oil_c": round(101 + 4 * i / 900 - .25 * sin(i / 90), 2),
            "intake_c": round(39 - kmh / 13 + 2 * sin(i / 88), 2),
        }
