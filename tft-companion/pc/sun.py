"""Sunrise and sunset in Cairo, worked out offline (NOAA's formula).

The board uses them to colour the sky behind Mayoy.
"""
from datetime import datetime
from math import acos, cos, degrees, pi, radians, sin, tan

LATITUDE, LONGITUDE = 30.0444, 31.2357  # Cairo


def sun_times(now=None):
    """(sunrise, sunset) for that day, in minutes after midnight, PC time."""
    now = now or datetime.now()
    noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
    # Windows knows Egypt's summer time, so the offset is right all year
    offset = noon.astimezone().utcoffset().total_seconds() / 60

    year = 2 * pi / 365 * (noon.timetuple().tm_yday - 1)
    # how far the sun runs ahead of or behind the clock, in minutes
    drift = 229.18 * (0.000075 + 0.001868 * cos(year) - 0.032077 * sin(year)
                      - 0.014615 * cos(2 * year) - 0.040849 * sin(2 * year))
    tilt = (0.006918 - 0.399912 * cos(year) + 0.070257 * sin(year)
            - 0.006758 * cos(2 * year) + 0.000907 * sin(2 * year)
            - 0.002697 * cos(3 * year) + 0.00148 * sin(3 * year))
    # 90.833 degrees: the top edge of the sun touching the horizon
    latitude = radians(LATITUDE)
    half_day = degrees(acos(cos(radians(90.833)) / (cos(latitude) * cos(tilt))
                            - tan(latitude) * tan(tilt)))
    middle = 720 - 4 * LONGITUDE - drift + offset
    return round(middle - 4 * half_day), round(middle + 4 * half_day)
