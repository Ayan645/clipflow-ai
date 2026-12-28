"""A conservative transition can never bypass an already-resolved preservation policy."""

import json
from types import SimpleNamespace
import unittest

import numpy as np

from clipflow.core.dialogue_direction import plan_editorial_events
from clipflow.core.graphics_timeline import GraphicsTimeline
from clipflow.core.motion_layers import apply_mask_wipe
from clipflow.services.editor import EditorService


class PreserveTransitionTest(unittest.TestCase):
    def setUp(self):
        self.svc = object.__new__(EditorService)
        self.shots = [
            SimpleNamespace(out_start=0.0, out_end=2.0,
                            shot_type="single_closeup", reason="Original shot A"),
            SimpleNamespace(out_start=2.0, out_end=7.0,
                            shot_type="single_closeup", reason="Original shot B"),
        ]

    def resolve(self, rules=None, *, transition="mask_wipe", preserve=False,
                preview_override=None):
        stored = json.dumps({
            "transition_style": transition,
            "effects": {"film_burn_intensity": 0.35,
                        "preserve_original_edit": preserve},
            "sound_design": {"sound_design_enabled": True,
                             "ambient_bed_intensity": 0.12},
        })
        clip = SimpleNamespace(style_overrides_json=stored,
                               broll_path="/synthetic-broll", hook_style="none",
                               hook_text="")
        campaign = (None if rules is None else
                    SimpleNamespace(footage_rules="", editing_rules=rules,
                                    overlay_logo_allowed=True, music_policy=None))
        vis = self.svc._resolve_clip_visual_config(
            None, clip, campaign, override_dict=preview_override,
        )
        self.assertEqual(clip.style_overrides_json, stored)
        timeline = GraphicsTimeline(
            **self.svc._graphics_type(vis),
            source_ranges=[(0.0, 7.0)], plate_duration_sec=7.0,
            captions_override=[], transition_style=vis["transition_style"],
        )
        return vis, plan_editorial_events(timeline, shots=self.shots)

    def test_campaign_preservation_cannot_be_overridden_by_wipe(self):
        for rules in ("no effects", "minimal edits only", "preserve original"):
            with self.subTest(rules=rules):
                vis, events = self.resolve(rules)
                dry, dry_events = self.resolve(rules, transition="cut")
                self.assertTrue(vis["effects"].preserve_original_edit)
                self.assertFalse(vis["allow_broll"])
                self.assertFalse(vis["sound"].sound_design_enabled)
                self.assertEqual(vis, dry)
                self.assertEqual(events, dry_events)
                self.assertFalse(any(e.kind == "transition" for e in events))

    def test_explicit_user_preserve_and_preview_override(self):
        vis, events = self.resolve(preserve=True)
        self.assertTrue(vis["effects"].preserve_original_edit)
        self.assertEqual(vis["transition_style"], "cut")
        self.assertFalse(any(e.kind == "transition" for e in events))
        vis, events = self.resolve("no effects", transition="cut",
                                   preview_override={"transition_style": "mask_wipe"})
        self.assertEqual(vis["transition_style"], "cut")
        self.assertFalse(any(e.kind == "transition" for e in events))

    def test_selective_campaign_rules_do_not_remove_authored_wipe(self):
        old = np.full((960, 540, 3), (10, 60, 220), dtype=np.uint8)
        new = np.full((960, 540, 3), (210, 90, 20), dtype=np.uint8)
        for rules in (None, "licensed transitions accepted", "no film burn", "no b-roll"):
            with self.subTest(rules=rules):
                vis, events = self.resolve(rules)
                self.assertFalse(vis["effects"].preserve_original_edit)
                self.assertEqual(vis["transition_style"], "mask_wipe")
                wipe, = [e for e in events if e.kind == "transition"]
                self.assertEqual((wipe.decision, wipe.start, wipe.end),
                                 ("mask_wipe", 2.0, 2.14))
                np.testing.assert_array_equal(
                    apply_mask_wipe(old, new, wipe, t_out=2.0), old,
                )
                mid = apply_mask_wipe(old, new, wipe, t_out=2.0 + 1/24)
                self.assertTrue(np.any(mid != old))
                self.assertTrue(np.any(mid != new))
                np.testing.assert_array_equal(
                    apply_mask_wipe(old, new, wipe, t_out=2.14), new,
                )

    def test_hard_cut_and_no_cut_plan_are_unchanged(self):
        vis, events = self.resolve(transition="cut")
        self.assertEqual(vis["transition_style"], "cut")
        self.assertFalse(any(e.kind == "transition" for e in events))
        authored, _ = self.resolve()
        no_change_events = plan_editorial_events(
            GraphicsTimeline(
                **self.svc._graphics_type(authored), source_ranges=[(0.0, 7.0)],
                plate_duration_sec=7.0, captions_override=[], transition_style="mask_wipe",
            ),
            shots=[SimpleNamespace(out_start=0.0, out_end=7.0,
                                   shot_type="single_closeup", reason="Continuous")],
        )
        self.assertFalse(any(e.kind == "transition" for e in no_change_events))


if __name__ == "__main__":
    unittest.main()
