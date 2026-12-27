"""Avoid assigning temporal durations to an earlier, unrelated capitalized word."""

import unittest

from clipflow.core.vox_graphics import plan_analytical_pillars


def words(text):
    return [{"word": token, "start": round(i * .45, 3), "end": round(i * .45 + .25, 3)}
            for i, token in enumerate(text.split())]


def ledger(text_or_words):
    ws = words(text_or_words) if isinstance(text_or_words, str) else text_or_words
    event, = plan_analytical_pillars(ws, duration=18.0)
    assert event.payload["pattern"] == "temporal_milestones"
    return event


def labels(text_or_words):
    return [(x["label"], x["sublabel"]) for x in ledger(text_or_words).payload["nodes"]]


class TestLocalMilestoneHeading(unittest.TestCase):
    def test_fresh_roles_associate_with_their_own_count(self):
        ws = words("Forge one year, Inspect three months.")
        ev = ledger(ws)
        self.assertEqual(labels(ws), [("Forge", "1 YEAR"), ("Inspect", "3 MONTHS")])
        for n, count, unit in zip(ev.payload["nodes"], (1, 4), (2, 5)):
            self.assertAlmostEqual(ev.start + n["label_ready_offset"], ws[count]["start"])
            self.assertAlmostEqual(ev.start + n["sublabel_ready_offset"], ws[unit]["end"])

    def test_previous_short_heading_is_not_reused_after_an_intervening_word(self):
        self.assertEqual(labels("Forge one year, later three months."),
                         [("Forge", "1 YEAR"), ("3 MONTHS", "")])
        self.assertEqual(labels("We worked four years, Then rested six months."),
                         [("4 YEARS", ""), ("6 MONTHS", "")])

    def test_sentence_boundary_and_list_are_not_entity_evidence(self):
        self.assertEqual(labels("Atlas. Four years, Beacon. Six months."),
                         [("4 YEARS", ""), ("6 MONTHS", "")])
        self.assertEqual(labels("Atlas and Beacon four years, we moved to Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("Atlas, Beacon four years, we moved to Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])

    def test_explicit_plus_list_is_ambiguous_not_a_single_named_duration(self):
        self.assertEqual(labels("Atlas plus Beacon four years, Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("Atlas Plus Beacon four years, Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("OnePlus Labs four years, Cedar Mill six months."),
                         [("OnePlus Labs", "4 YEARS"), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("Atlas. Plus Beacon four years, Cedar Mill six months."),
                         [("Beacon", "4 YEARS"), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("one plus two years, and then six months."),
                         [("2 YEARS", ""), ("6 MONTHS", "")])

    def test_adjacent_multiword_roles_and_existing_qualified_leading_clause(self):
        self.assertEqual(labels("Northstar Labs four years, Willow Mill six months."),
                         [("Northstar Labs", "4 YEARS"), ("Willow Mill", "6 MONTHS")])
        self.assertEqual(labels("After Northstar Labs 4 years I joined Meridian Bio 3 years later."),
                         [("Northstar Labs", "4 YEARS"), ("Meridian Bio", "3 YEARS")])

    def test_do_not_truncate_a_long_capitalized_heading(self):
        self.assertEqual(labels("Blue Ridge Copper Foundry four years, Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])
        self.assertEqual(labels("Electromechanical Assemblies four years, Cedar Mill six months."),
                         [("4 YEARS", ""), ("Cedar Mill", "6 MONTHS")])

    def test_gap_or_overlapping_heading_defeats_attribution_not_duration(self):
        ws = words("Forge one year, Inspect three months.")
        for i in range(1, len(ws)):
            ws[i]["start"] += 1.5
            ws[i]["end"] += 1.5
        self.assertEqual(labels(ws), [("1 YEAR", ""), ("Inspect", "3 MONTHS")])
        ws = words("Forge one year, Inspect three months.")
        ws[0]["end"] = ws[1]["start"] + .1
        self.assertEqual(labels(ws), [("1 YEAR", ""), ("Inspect", "3 MONTHS")])
        self.assertEqual(labels("it was four years, and now it is six months."),
                         [("4 YEARS", ""), ("6 MONTHS", "")])


if __name__ == "__main__":
    unittest.main()
