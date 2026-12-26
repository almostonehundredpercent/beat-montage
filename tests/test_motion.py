import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/beat-montage/skills/beat-montage/scripts"))
import motion
import reference_timing as timing


class MotionTests(unittest.TestCase):
    def test_curves_and_rebound(self):
        for curve in motion.CURVES:
            values = [motion.ease(i/30,curve) for i in range(31)]
            self.assertEqual((values[0],values[-1]), (0,1))
            self.assertTrue(np.all(np.diff(values)>=0))
        self.assertLess(1, motion.bounce_scale(-3))
        self.assertGreater(motion.bounce_scale(1), motion.bounce_scale(7))
        self.assertEqual(motion.bounce_scale(10),1)

    def test_hold_and_repeat(self):
        event=dict(start=154,end=169,shape="strip",mask=dict(ease="linear",progress=[[0,0],[.16,.42],[.92,.42],[1,1]]))
        shot=timing.settings(event, False, False)
        self.assertEqual(motion.lead(shot),15)
        self.assertEqual(timing.boundaries([event],596,1192)[1]["end"],765)
        a=np.zeros((90,160,3),np.uint8)
        def sample(t):
            return motion.reveal(a,255-a,t,shot["mask"])
        np.testing.assert_array_equal(sample(.3), sample(.85))
        self.assertEqual(sample(0).max(),0)
        self.assertEqual(sample(1).min(),255)

    def test_flash_includes_both_endpoints(self):
        points=[[.3,.3],[.7,.3],[.7,.7],[.3,.7]]
        event=dict(start=14,end=17,shape="flash-cutout",mask=dict(keys=[dict(t=t,points=points) for t in (0,1)]))
        shot=timing.settings(event,False,False)
        motion.validate([dict(shot,frames=17),dict(fx="")])
        self.assertEqual(motion.lead(shot),3)
        self.assertEqual(shot["bounce"],0)
        a=np.zeros((90,160,3),np.uint8)
        for t in [0,.5,1]:
            result=motion.reveal(a,a+80,t,shot["mask"])
            self.assertEqual(result[45,80,0],255)
            self.assertEqual(result[0,0,0],0)

    def test_invalid_ranges(self):
        with self.assertRaises(ValueError):
            timing.boundaries([dict(start=10,end=22),dict(start=18,end=30)],60,60)
        with self.assertRaises(ValueError):
            motion.validate([dict(fx="M",frames=8),dict(fx="")])
