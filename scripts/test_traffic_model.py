import unittest
from traffic_model import Traversal, estimate_segment, estimate_path

class TrafficTests(unittest.TestCase):
    def setUp(self):
        self.s=("pattern","A","B")
        self.now=2000
    def obs(self, vehicle, duration, end=1900, segment=None):
        return Traversal(vehicle, segment or self.s, end-duration, end)
    def test_slow(self):
        result=estimate_segment(self.s,[self.obs("a",150),self.obs("b",160),self.obs("c",170)],self.now,100)
        self.assertEqual(result["seconds"],160)
        self.assertEqual(result["congestion"],"slower_than_baseline")
    def test_fast(self):
        result=estimate_segment(self.s,[self.obs("a",50),self.obs("b",60),self.obs("c",70)],self.now,100)
        self.assertEqual(result["congestion"],"faster_than_baseline")
    def test_duplicate_and_stale(self):
        result=estimate_segment(self.s,[self.obs("a",150),self.obs("a",160),self.obs("b",170,500),self.obs("c",200,2100)],self.now,100)
        self.assertEqual(result["samples"],1)
        self.assertEqual(result["congestion"],"unknown")
    def test_wrong_direction(self):
        result=estimate_segment(self.s,[self.obs("a",150,segment=("pattern","B","A"))],self.now,100)
        self.assertEqual(result["source"],"baseline")
    def test_path(self):
        s2=("pattern","B","C")
        result=estimate_path([self.s,s2],[],self.now,{self.s:100,s2:200})
        self.assertEqual(result["seconds"],300)
        self.assertEqual(result["observed_segments"],0)
    def test_invalid_baseline(self):
        with self.assertRaises(ValueError):
            estimate_segment(self.s,[],self.now,0)
if __name__=="__main__":
    unittest.main()
