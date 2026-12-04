"""Geometry used by both the search and the independent final clearance audit."""
from collections import defaultdict
from math import floor, hypot

EPS = 1e-8


def bounds(a, b, margin=0):
    return (min(a[0], b[0])-margin, min(a[1], b[1])-margin,
            max(a[0], b[0])+margin, max(a[1], b[1])+margin)


def point_distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy))) if dx or dy else 0
    return hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)


def segment_circle_distance(a, b, center, radius):
    """Shortest distance from a segment to the filled circular terminal."""
    return max(0.0, point_distance(center, a, b)-radius)


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def intersects(a, b, c, d):
    ab, cd = bounds(a, b), bounds(c, d)
    if ab[2]+EPS < cd[0] or cd[2]+EPS < ab[0] or ab[3]+EPS < cd[1] or cd[3]+EPS < ab[1]:
        return False
    return cross(a, b, c)*cross(a, b, d) <= EPS and cross(c, d, a)*cross(c, d, b) <= EPS


def segment_distance(a, b, c, d):
    if intersects(a, b, c, d):
        return 0.0
    return min(point_distance(a, c, d), point_distance(b, c, d),
               point_distance(c, a, b), point_distance(d, a, b))


def rect_edges(rect):
    x0, y0, x1, y1 = rect
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return list(zip(pts, pts[1:]+pts[:1]))


def segment_rect_distance(a, b, rect):
    x0, y0, x1, y1 = rect
    if any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in (a, b)):
        return 0.0
    return min(segment_distance(a, b, c, d) for c, d in rect_edges(rect))


def simplify(points):
    result = []
    for p in points:
        if result and hypot(p[0]-result[-1][0], p[1]-result[-1][1]) < EPS:
            continue
        while len(result) >= 2 and abs(cross(result[-2], result[-1], p)) < EPS:
            a, b = result[-2:]
            if (b[0]-a[0])*(p[0]-b[0])+(b[1]-a[1])*(p[1]-b[1]) < 0:
                break
            result.pop()
        result.append(p)
    return result


class SpatialIndex:
    def __init__(self, cell):
        self.cell = cell
        self.buckets = defaultdict(set)
        self.items = {}
        self.locations = {}

    def keys(self, box):
        x0, y0, x1, y1 = [floor(v/self.cell) for v in box]
        for i in range(x0, x1+1):
            for j in range(y0, y1+1):
                yield i, j

    def add(self, key, box, value):
        self.items[key] = value
        self.locations[key] = list(self.keys(box))
        for cell in self.locations[key]:
            self.buckets[cell].add(key)

    def remove(self, key):
        for cell in self.locations.pop(key, []):
            self.buckets[cell].discard(key)
            if not self.buckets[cell]:
                del self.buckets[cell]
        self.items.pop(key, None)

    def query(self, box):
        ids = set()
        for cell in self.keys(box):
            ids.update(self.buckets.get(cell, ()))
        return ((key, self.items[key]) for key in ids)
