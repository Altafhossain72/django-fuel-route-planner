"""Independent brute-force oracle for the segment spatial index."""
import math
import random
import unittest
from routes.engine import project_stations


def brute(coords, stations, distance):
    lengths = []
    for a, b in zip(coords, coords[1:]):
        k = math.cos(math.radians((a[1]+b[1])/2))
        lengths.append(math.hypot((b[0]-a[0])*k*69, (b[1]-a[1])*69))
    total = sum(lengths)
    found = {}
    for i, station in enumerate(stations):
        best = (float('inf'), 0)
        cumulative = 0
        for (x1,y1),(x2,y2),length in zip(coords,coords[1:],lengths):
            k = math.cos(math.radians((y1+y2)/2))
            dx,dy = (x2-x1)*k*69, (y2-y1)*69
            px,py = (station['lon']-x1)*k*69, (station['lat']-y1)*69
            t = max(0,min(1,(px*dx+py*dy)/(length*length))) if length else 0
            offset = math.hypot(px-t*dx,py-t*dy)
            if offset < best[0]:
                best = (offset,(cumulative+t*length)/total*distance)
            cumulative += length
        if best[0] <= 20:
            found[i] = best
    return found


class SpatialTests(unittest.TestCase):
    def test_index_matches_brute_force_for_multiple_routes(self):
        rng = random.Random(122)
        for _ in range(30):
            coords = [[rng.uniform(-100,-96),rng.uniform(35,39)] for _ in range(8)]
            stations = [{'id':i,'lon':rng.uniform(-101,-95),'lat':rng.uniform(34,40),'price':3} for i in range(300)]
            expected = brute(coords,stations,1000)
            actual = {s['id']:s for s in project_stations(coords,1000,stations)}
            self.assertEqual(set(actual),set(expected))
            for i in expected:
                self.assertAlmostEqual(actual[i]['offset_miles'],expected[i][0])
                self.assertAlmostEqual(actual[i]['mile'],expected[i][1])
