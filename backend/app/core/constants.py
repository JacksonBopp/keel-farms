"""Shared constants describing the sponsor's operating geography.

HOME_BASE_LAT/LON is the confirmed Keel Farms address (5202 Thonotosassa
Rd, Plant City, FL 33565), geocoded via OpenStreetMap Nominatim -- it
resolves to the road segment rather than the exact building (rural
roads often lack house-number-level data in OSM), so treat it as
accurate to within a few hundred meters, not exact. Good enough for
route ordering and synthetic data generation; not for turn-by-turn
navigation.
"""

HOME_BASE_LAT = 28.0289229
HOME_BASE_LON = -82.1561432
HOME_BASE_RADIUS_MILES = 50
