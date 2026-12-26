"""Focused planner/painter cases; no database, media files, network, or FFmpeg required."""

import unittest
from dataclasses import asdict, replace

import numpy as np

from clipflow.core.vox_graphics import VoxCalloutEvent, plan_vox_callouts, render_vox_callout_overlay


def words(tokens, start=3.0, step=0.23):
    return [
        {"word": word, "start": start + i * step, "end": start + i * step + 0.18}
        for i, word in enumerate(tokens)
    ]


def event(tokens):
    return plan_vox_callouts(words(tokens), 12.0, hook_duration_sec=0)[0]


def paint(ev, time=3.85):
    overlay = render_vox_callout_overlay(540, 960, ev, time, safe_top=75, scale_factor=0.5)
    assert overlay is not None
    return np.asarray(overlay)


def pigments(rgba, red=(220, 38, 38), track=(214, 206, 192)):
    colored = rgba[:, :, 3] > 0
    return tuple(np.all(rgba[:, :, :3] == c, axis=2) & colored for c in (red, track))


class TestGroundedPercentRail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        red, track = pigments(paint(event(["28", "percent"])))
        rows = np.flatnonzero((red.sum(axis=1) > 10) & (track.sum(axis=1) > 10))
        assert len(rows) >= 3, "expected a fully visible interior rail"
        cls.row = rows[len(rows) // 2]

    def test_distinct_values_and_inclusive_pixel_endpoints(self):
        for token in ("0", "0.5", "7.25", "28", "52.7", "73", "100"):
            with self.subTest(token=token):
                red, track = pigments(paint(event([token, "percent"])))
                count, remainder = red[self.row].sum(), track[self.row].sum()
                total = count + remainder
                self.assertGreater(total, 100)
                self.assertEqual(count, round(total * float(token) / 100))
                self.assertEqual(count == 0, float(token) == 0)
                self.assertEqual(remainder == 0, float(token) == 100)

    def test_no_rail_before_unit_and_no_false_intermediate_ratio(self):
        ev = event(["73", "percent"])
        self.assertEqual((ev.start_sec, ev.end_sec), (3.0, 6.4))
        unit = words(["73", "percent"])[1]["start"]
        self.assertEqual(ev.percent_rail.unit_start_sec, unit)
        for t in (3.18, unit):
            red, track = pigments(paint(ev, t))
            self.assertEqual((red[self.row].sum(), track[self.row].sum()), (0, 0))
        t = unit + 0.08
        amt = (t - unit) / 0.16
        def ink(color):
            return tuple(round(a + (b - a) * amt) for a, b in zip((244, 239, 230), color))
        red, track = pigments(paint(ev, t), ink((220, 38, 38)), ink((214, 206, 192)))
        n, g = red[self.row].sum(), track[self.row].sum()
        self.assertGreater(n + g, 100)
        self.assertEqual(n, round((n + g) * 0.73))

    def test_uncertain_or_unscaled_source_stays_text_only(self):
        for phrase in ("28 million", "73 trophies", "12,5 percent", "101 percent",
                       "minus 28 percent", "20 to 73 percent", "28 percent points",
                       "twenty 8 percent", "about 28 percent", "$28 percent"):
            with self.subTest(phrase=phrase):
                ev = event(phrase.split())
                self.assertEqual(ev.kind, "stat_bar")
                self.assertIsNone(ev.percent_rail)
                red, track = pigments(paint(ev, ev.start_sec + 0.85))
                self.assertEqual((red[self.row].sum(), track[self.row].sum()), (0, 0))

    def test_malformed_word_clock_does_not_authorize_a_chart(self):
        for onset in (3.1, 5.1, float("nan")):
            with self.subTest(onset=onset):
                ws = words(["28", "percent"])
                ws[1].update(start=onset, end=onset + 0.18)
                es = plan_vox_callouts(ws, 12.0, hook_duration_sec=0)
                self.assertEqual(es[0].kind, "stat_bar")
                self.assertIsNone(es[0].percent_rail)

    def test_legacy_and_unhydrated_events_stay_text_only(self):
        canonical = event(["73", "percent"])
        legacy = VoxCalloutEvent("stat_bar", canonical.headline, canonical.sublabel, 3.0, 6.4)
        dictionary = asdict(canonical)["percent_rail"]
        self.assertTrue(np.array_equal(paint(legacy), paint(replace(canonical, percent_rail=dictionary))))
        red, track = pigments(paint(legacy))
        self.assertEqual((red[self.row].sum(), track[self.row].sum()), (0, 0))

    def test_existing_raw_stat_timeline_and_quiet_styles_are_untouched(self):
        self.assertEqual(event(["28%"]).kind, "stat_card")
        self.assertIsNone(event(["28%"]).percent_rail)
        self.assertEqual(event(["4", "years"]).kind, "timeline_node")
        self.assertEqual(plan_vox_callouts([], 12.0), [])


if __name__ == "__main__":
    unittest.main()
