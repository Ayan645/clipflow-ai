"""Only verified automatic ledger text waits for its supporting words."""
from copy import deepcopy
import unittest

import numpy as np

from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline
from clipflow.core.motion_layers import render_analytical_ledger


class LedgerSpokenReadinessTests(unittest.TestCase):
    def event(self, pattern="parallel_clauses"):
        return EditorialEvent(
            kind="ledger", start=0.5, end=5.5, decision="two steps", reason="test",
            payload={"pattern": pattern, "nodes": [
                {"label": "fold copper", "offset": 0.0, "label_ready_offset": 1.0},
                {"label": "seal edges", "offset": 2.0, "label_ready_offset": 2.75},
            ]},
        )

    def frame(self, event, time):
        return np.asarray(render_analytical_ledger(event, time, 540, 960))

    def variant(self, event, index, **values):
        payload = deepcopy(event.payload)
        payload["nodes"][index].update(values)
        return event.model_copy(update={"payload": payload})

    def visible(self, event, time, index, field="label"):
        # Vary only the text run. Any changed pixel proves its presence.
        other = self.variant(event, index, **{field: "other"})
        return not np.array_equal(self.frame(event, time), self.frame(other, time))

    def test_waits_for_whole_phrase_and_progresses(self):
        ev = self.event()
        self.assertFalse(self.visible(ev, 1.0, 0))
        self.assertFalse(self.visible(ev, 1.5, 0))
        self.assertTrue(self.visible(ev, 1.625, 0))
        for t in (1.25, 2.5, 2.875, 3.25):
            with self.subTest(t=t):
                self.assertFalse(self.visible(ev, t, 1))
        self.assertTrue(self.visible(ev, 3.375, 1))
        # Layout rails stay in place, including before either phrase lands.
        self.assertGreater(self.frame(ev, 1.0)[:, :, 3].max(), 0)
        settled = self.frame(ev, 4.0)
        authored = ev.model_copy(update={"payload": {**ev.payload, "pattern": "authored"}})
        np.testing.assert_array_equal(settled, self.frame(authored, 4.0))

    def test_entity_and_duration_have_separate_reveals(self):
        ev = self.variant(self.event("temporal_milestones"), 1, label="Copper Bay",
                          sublabel="4 YEARS", label_ready_offset=1.5, sublabel_ready_offset=2.5)
        # Even an already spoken entity doesn't appear in an inactive future node.
        self.assertFalse(self.visible(ev, 2.375, 1))
        self.assertTrue(self.visible(ev, 2.75, 1))
        self.assertFalse(self.visible(ev, 2.75, 1, "sublabel"))
        self.assertFalse(self.visible(ev, 3.0, 1, "sublabel"))
        self.assertTrue(self.visible(ev, 3.125, 1, "sublabel"))

    def test_authored_and_legacy_keep_preactivation_style(self):
        ev = self.event("authored")
        no_fields = deepcopy(ev.payload)
        for n in no_fields["nodes"]:
            n.pop("label_ready_offset")
        for t in (1.0, 1.5, 2.5, 3.0, 4.0):
            with self.subTest(t=t):
                ref = self.frame(ev, t)
                for pattern in ("authored", "parallel_clauses", "temporal_milestones"):
                    legacy = ev.model_copy(update={"payload": {**no_fields, "pattern": pattern}})
                    np.testing.assert_array_equal(self.frame(legacy, t), ref)
        self.assertTrue(self.visible(ev, 1.0, 1))

    def test_retain_clock_after_trim(self):
        ev = self.event()
        timeline = GraphicsTimeline(plate_duration_sec=6.0, captions_override=[], editorial_events=[ev])
        trimmed, = timeline.edit("Keep 1.25 to 5.75 seconds").editorial_events
        self.assertEqual(trimmed.motion_offset, 0.75)
        for original_time in (1.5, 1.75, 2.75, 3.25, 3.375, 4.0):
            with self.subTest(t=original_time):
                np.testing.assert_array_equal(self.frame(trimmed, original_time - 1.25),
                                              self.frame(ev, original_time))

    def test_malformed_explicit_evidence_abstains_and_protected_lane_stays_clear(self):
        ev = self.event()
        for value in (-0.25, float("nan"), float("inf"), None, True, "0.25"):
            with self.subTest(value=value):
                self.assertFalse(self.visible(self.variant(ev, 1, label_ready_offset=value), 4.0, 1))
        self.assertIsNone(render_analytical_ledger(ev, 0.25, 540, 960))
        self.assertIsNone(render_analytical_ledger(ev, 5.5, 540, 960))
        self.assertIsNone(render_analytical_ledger(ev, 4.0, 540, 960, protected_bottom=450))


if __name__ == "__main__":
    unittest.main()
