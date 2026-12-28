"""Folder inserts require a local affirmative spoken relationship."""
from dataclasses import replace
import unittest
import numpy as np

from clipflow.core.vox_graphics import plan_vox_callouts, render_vox_callout_overlay


def words(text):
    return [dict(word=w, start=round(i * .48, 3), end=round(i * .48 + .38, 3))
            for i, w in enumerate(text.split())]


def folder(ws, duration=20):
    return [e for e in plan_vox_callouts(ws, duration, hook_duration_sec=0)
            if e.kind == "folder_diagram"]


class FolderEvidenceTests(unittest.TestCase):
    def test_affirmative_action_and_argument_variants(self):
        for text in (
            "We can put this entry into a folder.",
            "You drag an entry straight into your folder.",
            "We move a new entry into the shared folder.",
            "We can put entries into folders.",
            "That entry goes into a folder.",
            "The entry can move directly into the folder.",
        ):
            with self.subTest(text=text):
                ws = words(text)
                event, = folder(ws)
                self.assertAlmostEqual(event.start_sec, ws[-1]["end"])
                self.assertIsNone(event.sharing_sec)
                self.assertAlmostEqual(event.end_sec - event.start_sec, 2.4)
                self.assertIsNone(render_vox_callout_overlay(540, 960, event, event.start_sec - .001))

    def test_no_false_full_picture_insert(self):
        for text in (
            "Do not put this entry into the folder. Sharing is not handled by folders.",
            "An entry was entered into the search. The folder is empty. Sharing failed.",
            "Did you put this entry into the folder?",
            "We do not think an entry goes into the folder.",
            "They told us to put an entry into the folder.",
            "Maybe the entry goes into a folder.",
            "That entry won't go into a folder.",
            "The entry goes into a folder?",
            "We put an entry into the search and checked the folder.",
            "Sharing is handled by folders, but an unrelated entry goes into the search.",
            "The workshop looked still, and the air rested.",
            "Make an entry in a notebook then open a folder.",
            "We failed to put an entry into the folder.",
            "I forgot to move the entry into the folder.",
            "I tried to drag the entry into the folder.",
            "We were unable to put the entry into the folder.",
            "We attempted to put the entry into the folder.",
        ):
            with self.subTest(text=text):
                self.assertEqual(folder(words(text)), [])

    def test_sharing_uses_the_actual_complete_affirmative_phrase(self):
        for clause in (
            "Sharing is handled by folders.",
            "Sharing happens at the folder level.",
            "Sharing is managed through folders.",
            "Sharing is controlled on the folder.",
            "Sharing is handled through a folder.",
            "Sharing occurs at the folder level.",
        ):
            ws = words("We can put the entry into the folder. " + clause)
            with self.subTest(clause=clause):
                event, = folder(ws)
                self.assertEqual(event.sharing_text, clause.rstrip("."))
                self.assertAlmostEqual(event.sharing_sec, ws[-1]["end"])
                self.assertLessEqual(event.end_sec - event.sharing_sec, 1.500001)
                no_text = replace(event, sharing_sec=None, sharing_text=None)
                t = event.sharing_sec - .001
                a = np.asarray(render_vox_callout_overlay(540, 960, event, t))
                b = np.asarray(render_vox_callout_overlay(540, 960, no_text, t))
                np.testing.assert_array_equal(a, b)
                t = event.sharing_sec + .1
                a = np.asarray(render_vox_callout_overlay(540, 960, event, t))
                b = np.asarray(render_vox_callout_overlay(540, 960, no_text, t))
                ys, xs = np.where(np.any(a != b, axis=-1))
                self.assertGreater(len(xs), 100)
                self.assertGreaterEqual(int(xs.min()), 54)
                self.assertLess(int(xs.max()), 486)
                self.assertGreaterEqual(int(ys.min()), 493)

    def test_false_unrelated_or_incomplete_sharing_never_prints_a_claim(self):
        for clause in (
            "Sharing is not handled by folders.",
            "Sharing failed.",
            "I don't think sharing is handled by folders.",
            "They claimed sharing is handled by folders.",
            "Is sharing handled by folders?",
            "Sharing is handled by folders?",
            "Then check sharing.",
            "Sharing is handled by folders and tags.",
        ):
            with self.subTest(clause=clause):
                event, = folder(words("We can put the entry into the folder. " + clause))
                self.assertIsNone(event.sharing_sec)
                self.assertIsNone(event.sharing_text)

    def test_uncertain_clock_abstains(self):
        for mode in ("overlap", "gap", "interpolated", "missing_end"):
            ws = words("We put an entry into a folder.")
            i = next(i for i, w in enumerate(ws) if w["word"] == "into")
            if mode == "overlap":
                ws[i]["start"] = ws[i - 1]["end"] - .1
            elif mode == "gap":
                for w in ws[i:]:
                    w["start"] += 1.2
                    w["end"] += 1.2
            elif mode == "interpolated":
                ws[i]["timing_source"] = "interpolated"
            else:
                del ws[i]["end"]
            with self.subTest(mode=mode):
                self.assertEqual(folder(ws), [])
        ws = words("Do not put an entry into a folder.")
        for w in ws[2:]:
            w["start"] += 1.
            w["end"] += 1.
        self.assertEqual(folder(ws), [])

    def test_preserve_explicit_reaction_and_bounded_hold(self):
        self.assertEqual(folder(words("We put an entry into a folder. Really?")), [])
        ws = words("We put an entry into a folder. Really?")
        ws[-1]["start"] += 1.6
        ws[-1]["end"] += 1.6
        event, = folder(ws)
        self.assertAlmostEqual(event.end_sec, ws[-1]["start"])
        self.assertGreaterEqual(event.end_sec - event.start_sec, 1.5)
        self.assertLessEqual(event.end_sec - event.start_sec, 2.4)
        self.assertIsNone(render_vox_callout_overlay(540, 960, event, event.end_sec))

    def test_nonfolder_stat_path_still_exists(self):
        ws = words("Today our water gauge recorded exactly 42 percent of capacity.")
        events = plan_vox_callouts(ws, 14., hook_duration_sec=0)
        self.assertTrue(any(e.kind == "stat_bar" for e in events))
        self.assertFalse(any(e.kind == "folder_diagram" for e in events))


if __name__ == "__main__":
    unittest.main()
