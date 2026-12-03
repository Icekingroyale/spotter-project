"""Route geometry helpers: polyline codec, simplification and linear referencing.

All functions are pure Python (no numpy/GEOS). Distances use a local
equirectangular projection per segment, which is accurate to well under 0.1%
at the 5-mile corridor scale used here; route-length figures come from the
routing provider, not from this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_RADIUS_MI = 3958.7613
_DEG = math.pi / 180.0


def decode_polyline(encoded: str, precision: int = 6) -> list[tuple[float, float]]:
    """Decode a Google-encoded polyline into [(lat, lon), ...]."""
    coords, index, lat, lon = [], 0, 0, 0
    factor = 10 ** precision
    length = len(encoded)
    while index < length:
        for is_lon in (False, True):
            shift, result = 0, 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append((lat / factor, lon / factor))
    return coords


def encode_polyline(coords: list[tuple[float, float]], precision: int = 6) -> str:
    factor = 10 ** precision
    out, prev_lat, prev_lon = [], 0, 0
    for lat, lon in coords:
        ilat, ilon = round(lat * factor), round(lon * factor)
        for delta in (ilat - prev_lat, ilon - prev_lon):
            v = ~(delta << 1) if delta < 0 else delta << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev_lat, prev_lon = ilat, ilon
    return "".join(out)


def _to_xy(lat: float, lon: float, lat0: float) -> tuple[float, float]:
    """Project to miles in a local equirectangular frame centred on lat0."""
    return (lon * _DEG * math.cos(lat0 * _DEG) * EARTH_RADIUS_MI, lat * _DEG * EARTH_RADIUS_MI)


def seg_len_mi(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat0 = (a[0] + b[0]) / 2
    ax, ay = _to_xy(a[0], a[1], lat0)
    bx, by = _to_xy(b[0], b[1], lat0)
    return math.hypot(bx - ax, by - ay)


def simplify(coords: list[tuple[float, float]], tolerance_mi: float) -> list[tuple[float, float]]:
    """Radial-distance prefilter followed by iterative Ramer–Douglas–Peucker.

    Points are projected once (x scaled by each point's own cos(lat)), which is
    locally accurate and plenty for choosing display vertices.
    """
    if len(coords) < 3:
        return list(coords)
    R = EARTH_RADIUS_MI * _DEG
    xy = [(lon * R * math.cos(lat * _DEG), lat * R) for lat, lon in coords]
    # radial prefilter: drop vertices closer than the tolerance to the last kept one
    idx = [0]
    lx, ly = xy[0]
    tol2 = tolerance_mi * tolerance_mi
    for k in range(1, len(xy) - 1):
        x, y = xy[k]
        if (x - lx) ** 2 + (y - ly) ** 2 > tol2:
            idx.append(k)
            lx, ly = x, y
    idx.append(len(xy) - 1)
    n = len(idx)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        ax, ay = xy[idx[i]]
        bx, by = xy[idx[j]]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        best_d, best_k = -1.0, -1
        for k in range(i + 1, j):
            px, py = xy[idx[k]]
            if seg2 == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / seg2
                t = 0.0 if t < 0 else 1.0 if t > 1 else t
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best_d:
                best_d, best_k = d, k
        if best_d > tol2:
            keep[best_k] = True
            stack.append((i, best_k))
            stack.append((best_k, j))
    return [coords[idx[k]] for k in range(n) if keep[k]]


@dataclass
class Projection:
    route_mile: float      # along-route position (provider-scaled miles)
    offset_mi: float       # straight-line distance from the route
    lat: float             # nearest point on the route
    lon: float


class LinearRoute:
    """A route polyline with cumulative distance, scaled to the provider distance."""

    def __init__(self, coords: list[tuple[float, float]], provider_miles: float | None = None):
        if len(coords) < 2:
            raise ValueError("route geometry needs at least two points")
        self.coords = coords
        cum = [0.0]
        for a, b in zip(coords, coords[1:]):
            cum.append(cum[-1] + seg_len_mi(a, b))
        self.geom_miles = cum[-1]
        self.scale = (provider_miles / self.geom_miles) if provider_miles and self.geom_miles > 0 else 1.0
        self.cum = cum

    @property
    def miles(self) -> float:
        return self.geom_miles * self.scale

    def point_at(self, route_mile: float) -> tuple[float, float]:
        target = max(0.0, min(self.geom_miles, route_mile / self.scale))
        lo, hi = 0, len(self.cum) - 1
        while lo < hi - 1:
            mid = (lo + hi) // 2
            if self.cum[mid] <= target:
                lo = mid
            else:
                hi = mid
        seg = self.cum[hi] - self.cum[lo]
        t = 0.0 if seg == 0 else (target - self.cum[lo]) / seg
        (a_lat, a_lon), (b_lat, b_lon) = self.coords[lo], self.coords[hi]
        return a_lat + t * (b_lat - a_lat), a_lon + t * (b_lon - a_lon)

    def project_points(self, points: dict, max_offset_mi: float, cell_deg: float = 0.1) -> dict:
        """Project candidate points onto the route.

        ``points`` maps key -> (lat, lon). Returns key -> Projection for points within
        ``max_offset_mi`` of the route, using the closest approach (first occurrence on
        ties). A uniform lat/lon grid keeps this ~O(segments + candidates).
        """
        coords, cum = self.coords, self.cum
        pad_lat = max_offset_mi / 69.0
        # 1) bucket every segment into the grid cells its padded bbox touches
        seg_grid: dict[tuple[int, int], list[int]] = {}
        floor = math.floor
        for i in range(len(coords) - 1):
            (a_lat, a_lon), (b_lat, b_lon) = coords[i], coords[i + 1]
            pad_lon = max_offset_mi / (69.17 * max(0.2, math.cos((a_lat + b_lat) * 0.5 * _DEG)))
            i0 = int(floor((min(a_lat, b_lat) - pad_lat) / cell_deg))
            i1 = int(floor((max(a_lat, b_lat) + pad_lat) / cell_deg))
            j0 = int(floor((min(a_lon, b_lon) - pad_lon) / cell_deg))
            j1 = int(floor((max(a_lon, b_lon) + pad_lon) / cell_deg))
            for gi in range(i0, i1 + 1):
                for gj in range(j0, j1 + 1):
                    seg_grid.setdefault((gi, gj), []).append(i)
        # 2) each point only tests the segments sharing its cell
        best: dict = {}
        for key, (lat, lon) in points.items():
            segs = seg_grid.get((int(floor(lat / cell_deg)), int(floor(lon / cell_deg))))
            if not segs:
                continue
            found = None
            for i in segs:   # ascending order => first occurrence wins ties
                (a_lat, a_lon), (b_lat, b_lon) = coords[i], coords[i + 1]
                lat0 = (a_lat + b_lat) / 2
                ax, ay = _to_xy(a_lat, a_lon, lat0)
                bx, by = _to_xy(b_lat, b_lon, lat0)
                px, py = _to_xy(lat, lon, lat0)
                dx, dy = bx - ax, by - ay
                seg2 = dx * dx + dy * dy
                t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
                if d <= max_offset_mi and (found is None or d < found[0] - 1e-9):
                    found = (d, i, t)
            if found:
                d, i, t = found
                (a_lat, a_lon), (b_lat, b_lon) = coords[i], coords[i + 1]
                best[key] = Projection(route_mile=(cum[i] + t * (cum[i + 1] - cum[i])) * self.scale,
                                       offset_mi=d, lat=a_lat + t * (b_lat - a_lat),
                                       lon=a_lon + t * (b_lon - a_lon))
        return best
