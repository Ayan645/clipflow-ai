from clipflow.core.dialogue_direction import direct_dialogue
from clipflow.core.graphics_timeline import GraphicsTimeline


def timeline(text):
    words = [dict(word=token, start=i*.4, end=(i+1)*.4)
             for i, token in enumerate(text.split())]
    return GraphicsTimeline(plate_duration_sec=17., captions_override=words)


def test_motion_events_use_spoken_amount_term_and_reaction_clock():
    result = direct_dialogue(timeline(
        "Could they offer 350 million pounds to play football for two years? "
        "Hard. Hard. But I still play and attract people."
    ))
    assert result["deal"]["headline"] == "£350m"
    assert result["deal"]["sublabel"] == "2 years"
    assert result["sport"] == 8*.4
    assert result["reaction"] == [12*.4,13*.4]
    assert result["payoff"] == 19*.4


def test_unknown_dialogue_keeps_spoken_anchors_without_forcing_a_sports_scene():
    result = direct_dialogue(timeline("this is why our family mattered more than anything Hard. Hard."))
    assert result["deal"] is None and result["sport"] is None
    assert result["reaction"] == [] and result["payoff"] is None
    assert result["focus"] == [{"time":1.6,"word":"family"}]
