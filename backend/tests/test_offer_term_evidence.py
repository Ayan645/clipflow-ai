"""Don't attach a nearby unrelated duration to a spoken offer."""
import unittest
import numpy as np
from clipflow.core.vox_graphics import plan_offer_terms, plan_numeric_anchors
from clipflow.core.editorial_insert import plan_offer_support, blend_offer_support
from clipflow.core.dialogue_direction import plan_editorial_events
from clipflow.core.graphics_timeline import GraphicsTimeline


def timed(text):
    return [dict(word=t, start=round(.3 + i*.42,3), end=round(.3 + i*.42+.31,3))
            for i,t in enumerate(text.split())]


def get(text):
    words=timed(text);duration=words[-1]["end"]+1.5
    return words,duration,plan_offer_terms(words,duration)


def normal_event(words, duration):
    tl=GraphicsTimeline(source_ranges=[(0.,duration)],plate_duration_sec=duration,
                        captions_override=words,hook_style="none")
    return [e for e in plan_editorial_events(tl) if e.kind=="diagram"]


class OfferTermEvidenceTest(unittest.TestCase):
    def test_independent_duration_does_not_fabricate_term_on_either_path(self):
        cases=[
            "The board received an offer of 12 million dollars. The old turbine ran for four years before failing.",
            "The council received an offer of 12 million dollars. For four years, the old turbine ran.",
            "The board received an offer of 12 million dollars four years ago.",
            "The board received an offer of 12 million dollars and we had worked there for four years.",
            "The board received an offer of 12 million dollars and the turbine ran for four years.",
            "The board received an offer of 12 million dollars, I worked there for four years.",
            "The board received an offer of 12 million dollars; the turbine ran for four years.",
            "The board received an offer of 12 million dollars for four or five years.",
            "The board received an offer of 12 million dollars. Later an engineer worked there for four years.",
            "The board received an offer of 12 million dollars or 18 million dollars for four years.",
            "The board received an offer of 12 million dollars or 18 million for four years.",
            "The board received an offer of 12 million dollars and $6m incentives for four years.",
        ]
        for text in cases:
            with self.subTest(text=text):
                words,duration,offer=get(text)
                self.assertIsNone(offer)
                self.assertIsNone(plan_offer_support(words,duration))
                for es in (plan_numeric_anchors(words,duration),normal_event(words,duration)):
                    self.assertTrue(es)
                    self.assertTrue(any(e.payload.get("headline")=="12M" for e in es))
                    self.assertFalse(any(e.payload.get("eyebrow")=="OFFER DISCUSSED" for e in es))
                    self.assertFalse(any(e.payload.get("sublabel")=="4 YEARS" for e in es))

    def test_real_linked_terms_preserved_including_adjacent_elaboration(self):
        cases=[
            ("They turned down an offer of 350 million pounds for two years yesterday.","£350m","2 years"),
            ("The studio offered for 120 million dollars across three seasons.","$120m","3 seasons"),
            ("The board received an offer of 12 million dollars to refurbish the turbine for four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars. For four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars, four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars for the next four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars for a total of four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars with a term of four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars and the agreement runs for four years.","$12m","4 years"),
            ("The board received an offer of 12 million dollars to design and build for four years.","$12m","4 years"),
        ]
        for text,amount,term in cases:
            with self.subTest(text=text):
                words,duration,offer=get(text)
                self.assertIsNotNone(offer)
                self.assertEqual((offer.headline,offer.sublabel),(amount,term))
                count=next(w for w in words if w["word"].lower() in {"two","three","four"})
                self.assertEqual(offer.sharing_sec,count["start"])
                self.assertEqual(plan_offer_support(words,duration).sublabel,term)
                event=normal_event(words,duration)[0]
                self.assertEqual(event.payload["sublabel"],term.upper())
                canvas=np.full((960,540,3),27,np.uint8)
                painted=blend_offer_support(canvas.copy(),offer,min(offer.sharing_sec+.5,offer.end_sec-.4),
                                            safe_left=32,safe_right=460,safe_bottom=210)
                self.assertGreater(int((abs(painted[:,323:].astype(int)-canvas[:,323:].astype(int)).mean(2)>25).sum()),100)
                self.assertTrue(np.array_equal(blend_offer_support(canvas.copy(),offer,offer.end_sec,
                                                                  safe_left=32,safe_right=460,safe_bottom=210),canvas))

    def test_adjacent_fragment_needs_contiguous_observed_clock(self):
        words,duration,offer=get("The board received an offer of 12 million dollars. For four years.")
        self.assertIsNotNone(offer)
        j=next(i for i,w in enumerate(words) if w["word"]=="For")
        for k in range(j,len(words)):
            words[k]["start"]+=1.0;words[k]["end"]+=1.0
        self.assertIsNone(plan_offer_terms(words,duration+2.0))
        words,duration,offer=get("The board received an offer of 12 million dollars. For four years.")
        words[j]["timing_source"]="interpolated"
        self.assertIsNone(plan_offer_terms(words,duration))
        words,duration,offer=get("The board received an offer of 12 million dollars. For four years.")
        words[j]["end"]=words[j]["start"]
        self.assertIsNone(plan_offer_terms(words,duration))

    def test_independent_offer_can_supply_own_amount_and_term(self):
        words,duration,offer=get("The board received an offer of 12 million dollars. Another offer of 18 million dollars for four years.")
        self.assertIsNotNone(offer)
        self.assertEqual((offer.headline,offer.sublabel),("$18m","4 years"))

    def test_prefix_sentence_and_negative_quiet_control(self):
        for txt in ("The council considered an offer. 12 million dollars for four years.",
                    "The old water tank looked clear and the air was calm."):
            words,duration,offer=get(txt)
            self.assertIsNone(offer)

if __name__=="__main__":
    unittest.main()
