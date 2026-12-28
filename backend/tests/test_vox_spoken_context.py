"""A number-card caption must not spoil speech that hasn't happened yet."""
import unittest

from clipflow.core.vox_graphics import plan_vox_callouts


def token(word, start, end):
    return {"word": word, "start": start, "end": end}


def cards(words, **kwargs):
    return plan_vox_callouts(words, 11.0, hook_duration_sec=0.0, **kwargs)


class SpokenNumberContextTest(unittest.TestCase):
    def test_later_reaction_not_printed_with_the_number(self):
        words = [token("tile", 1.5, 1.71), token("retained", 1.8, 2.14),
                 token("42%", 2.375, 2.86), token("then", 4.15, 4.3),
                 token("cracked.", 4.55, 4.94)]
        event, = cards(words)
        self.assertEqual((event.headline, event.sublabel, event.start_sec, event.end_sec),
                         ("42%", "tile retained", 2.38, 5.78))

    def test_use_contiguous_past_words_without_guessing(self):
        for bad in (None, float("nan"), float("inf"), True, "not-a-time", -1.0, 2.55):
            with self.subTest(end=bad):
                event, = cards([token("not", 1.6, 1.89), token("retained", 2.0, bad),
                                token("42%", 2.4, 2.69)])
                self.assertEqual(event.sublabel, "")
        # A valid last word survives, but do not splice the older, mistimed word back in.
        event, = cards([token("wins", 4.2, 4.5), token("retained", 1.8, 2.1),
                        token("42%", 2.4, 2.7)])
        self.assertEqual(event.sublabel, "retained")

    def test_earliest_exposure_uses_rounded_cue_and_actual_onset(self):
        # 2.374 rounds down to 2.37, so the 2.373 word isn't complete yet.
        a, = cards([token("result", 1.7, 2.373), token("15%", 2.374, 2.6)])
        # 2.376 rounds up, but don't use the extra .004s to print a word.
        b, = cards([token("result", 1.7, 2.378), token("15%", 2.376, 2.6)])
        c, = cards([token("result", 1.7, 2.370), token("15%", 2.374, 2.6)])
        self.assertEqual((a.sublabel, b.sublabel, c.sublabel), ("", "", "result"))

    def test_invalid_figure_timestamp_does_not_authorize_a_card(self):
        for bad in (None, "oops", float("nan"), float("inf"), -1, True):
            with self.subTest(start=bad):
                self.assertEqual(cards([token("25%", bad, 3.)]), [])

    def test_no_broken_word_or_fabricated_excerpt(self):
        event, = cards([token("A" * 45, 1.6, 1.9), token("increased", 2., 2.1),
                        token("63%", 2.4, 2.7)])
        self.assertEqual(event.sublabel, "increased")
        event, = cards([token("A" * 45, 2., 2.1), token("63%", 2.4, 2.7)])
        self.assertEqual(event.sublabel, "")

    def test_other_kinds_and_title_protection_are_preserved(self):
        self.assertEqual(cards([]), [])
        self.assertEqual(cards([token("finished", 4., 4.3)]), [])
        self.assertEqual(cards([token("7%", 1.7, 1.8)]), [])
        self.assertEqual(plan_vox_callouts([token("7%", 2.5, 2.7)], 8., hook_duration_sec=3.), [])
        # Unattached nouns and a preposition are not evidence of a containment claim.
        self.assertEqual(cards([token("entry", 2., 2.2), token("into", 2.4, 2.5),
                                token("folder", 2.7, 2.9)]), [])
        folder, = cards([token("put", 1.4, 1.6), token("an", 1.7, 1.9),
                         token("entry", 2., 2.2), token("into", 2.4, 2.5),
                         token("folder", 2.7, 2.9)])
        self.assertEqual((folder.kind, folder.headline, folder.sublabel),
                         ("folder_diagram", "Folder", "Entry"))

    def test_separate_unit_never_enters_sublabel(self):
        event, = cards([token("only", 1.95, 2.2), token("73", 2.5, 2.8),
                        token("percent", 3.2, 3.55), token("opened", 4.4, 4.8)])
        self.assertEqual((event.kind, event.sublabel), ("stat_bar", "only"))


if __name__ == "__main__":
    unittest.main()
