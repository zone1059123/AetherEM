import os
import unittest
from pathlib import Path
from unittest.mock import patch

from aetherem.physics import RigorousPhysicsEngine
from aetherem.runner import load_config, read_cases


class PatchProfiles(unittest.TestCase):
    def engine(self, profile=None, **env):
        root = Path(__file__).resolve().parents[1]
        config = load_config(root / "examples/default.yaml")
        _, case = read_cases(root / "cases_blind23.json")[0]
        with patch.dict(os.environ, env, clear=True):
            return RigorousPhysicsEngine(dict(config, **case, patch_profile=profile))

    def test_case_2005(self):
        for profile, er, y in [(None, 4.4, -9.65), ("p4", 4.3, -9.65), ("p5", 4.3, -20)]:
            with self.subTest(profile=profile):
                engine = self.engine(profile)
                top = engine.topology
                self.assertEqual(engine.material.epsilon_r, er)
                self.assertEqual(top.pec_patch, profile is not None)
                self.assertEqual(top.ports[0].y, y)
                self.assertEqual(top.polygons[0][0, 1], y)
                self.assertEqual(top.polygons[0][2, 1], -6.65)
                self.assertAlmostEqual(top.feed_length, -6.65 - y)

    def test_explicit_override(self):
        self.assertEqual(self.engine("p4", EM_EPSILON_R="4.4").material.epsilon_r, 4.4)

    def test_reject_solid_pec(self):
        with self.assertRaisesRegex(ValueError, "2d_sheet"):
            self.engine("p5", EM_METAL_MODEL="3d_solid", EM_COPPER_THICKNESS_MM="0.035")
