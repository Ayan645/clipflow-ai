"""Ground automatic ledger text in words actually heard on the output clock."""

import unittest

from clipflow.core.dialogue_direction import plan_editorial_events
from clipflow.core.graphics_timeline import GraphicsTimeline
from clipflow.core.vox_graphics import plan_analytical_pillars


def _words(sentence, step=0.4):
    return [
        {"word": token, "start": round(i * step, 3), "end": round(i * step + 0.24, 3)}
        for i, token in enumerate(sentence.split())
    ]


def _events(words, duration=10):
    return plan_editorial_events(GraphicsTimeline(captions_override=words, plate_duration_sec=duration))


def _ledger(words):
    ledger, = (event for event in _events(words) if event.kind == "ledger")
    return ledger


class TestLedgerWordReadiness(unittest.TestCase):
    def test_parallel_labels_keep_their_rail_clocks_but_wait_for_their_words(self):
        ws = _words("we can fold copper seams, and can seal paper edges, and can test metal joints.")
        ev = _ledger(ws)
        nodes = ev.payload["nodes"]
        self.assertEqual(ev.payload["pattern"], "parallel_clauses")
        self.assertEqual([n["label"] for n in nodes], ["fold copper seams", "seal paper edges", "test metal joints"])
        self.assertEqual([n["offset"] for n in nodes], [0, 2, 4])
        for n, last in zip(nodes, (4, 9, 14)):
            self.assertAlmostEqual(ev.start + n["label_ready_offset"], ws[last]["end"])
            self.assertNotIn("sublabel_ready_offset", n)

    def test_parallel_fallback_keeps_end_of_last_visible_word(self):
        ws = _words("we can wait, and we can stay.", step=.6)
        ev = _ledger(ws)
        self.assertEqual([n["label"] for n in ev.payload["nodes"]], ["can wait", "can stay"])
        for n, last in zip(ev.payload["nodes"], (2, 6)):
            self.assertAlmostEqual(ev.start + n["label_ready_offset"], ws[last]["end"])

    def test_truncated_label_does_not_wait_for_an_unprinted_word(self):
        ws = _words("we can magnetoelectrohydrodynamically adjust valves, and can test paper seals.")
        ev = _ledger(ws)
        node = ev.payload["nodes"][0]
        self.assertEqual(node["label"], ws[2]["word"][:26])
        self.assertAlmostEqual(ev.start + node["label_ready_offset"], ws[2]["end"])

    def test_milestones_split_named_heading_from_count_and_unit(self):
        ws = _words("Copper Bay four years, we moved to Willow Mill six months.")
        ev = _ledger(ws)
        self.assertEqual(ev.payload["pattern"], "temporal_milestones")
        for node, name, term, count_i, unit_i in zip(
            ev.payload["nodes"], ["Copper Bay", "Willow Mill"], ["4 YEARS", "6 MONTHS"], (2, 9), (3, 10)
        ):
            self.assertEqual((node["label"], node["sublabel"]), (name, term))
            self.assertAlmostEqual(ev.start + node["label_ready_offset"], ws[count_i]["start"])
            self.assertAlmostEqual(ev.start + node["sublabel_ready_offset"], ws[unit_i]["end"])

    def test_unnamed_milestones_do_not_guess_the_unit_when_the_number_starts(self):
        ws = _words("it was four years, and now it is six months.")
        ev = _ledger(ws)
        for node, label, idx in zip(ev.payload["nodes"], ("4 YEARS", "6 MONTHS"), (3, 9)):
            self.assertEqual((node["label"], node["sublabel"]), (label, ""))
            self.assertAlmostEqual(ev.start + node["label_ready_offset"], ws[idx]["end"])
            self.assertNotIn("sublabel_ready_offset", node)

    def test_overlap_cannot_advance_a_label_before_all_contributing_words_finish(self):
        ws = _words("we can fold copper seams, and can seal paper edges.")
        # Positive, start-ordered word intervals need not have monotone endings.
        ws[3]["end"] = 1.95041
        ev = _ledger(ws)
        self.assertAlmostEqual(ev.start + ev.payload["nodes"][0]["label_ready_offset"], ws[3]["end"])

    def test_nested_non_destructive_trims_keep_original_ready_thresholds(self):
        ws = _words("we can fold copper seams, and can seal paper edges, and can test metal joints.")
        timeline = GraphicsTimeline(captions_override=ws, plate_duration_sec=10, editorial_events=[_ledger(ws)])
        trimmed = timeline.edit("Keep 1.5 to 7 seconds").edit("Keep 1 to 4 seconds")
        ev, = trimmed.editorial_events
        second = ev.payload["nodes"][1]
        self.assertAlmostEqual(ev.start - ev.motion_offset + second["label_ready_offset"], ws[9]["end"] - 2.5)

    def test_quiet_numeric_ownership_and_insufficient_evidence_controls(self):
        for sentence in ["the table is still.", "the edge rests on the pad."]:
            self.assertFalse(any(e.kind == "ledger" for e in _events(_words(sentence))))
        # A diagram retains ownership when it overlaps the planned ledger.
        ws = _words("we can fold copper seams, and can cut 70% waste.")
        events = _events(ws)
        self.assertTrue(any(e.kind == "diagram" for e in events))
        self.assertFalse(any(e.kind == "ledger" for e in events))
        # A direct caller without an intermediate contributing word end supplies no proof.
        ws = _words("we can fold copper seams, and can seal paper edges.")
        del ws[3]["end"]
        self.assertEqual(plan_analytical_pillars(ws, duration=10), [])


if __name__ == "__main__":
    unittest.main()
