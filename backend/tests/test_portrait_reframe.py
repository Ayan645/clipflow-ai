import numpy as np
import pytest
from pydantic import ValidationError

from clipflow.core.portrait_reframe import WidePortrait


def test_both_panels_use_the_same_source_frame_and_keep_the_visible_top_corner():
    frame=np.empty((360,640,3),dtype=np.uint8)
    frame[:,:320]=(20,40,190)
    frame[:,320:]=(100,70,25)
    frame[8:40,560:600]=(249,250,251)
    reframe=WidePortrait(start=7,end=12,upper_center=.735,lower_center=.268)
    assert reframe.includes(7) and not reframe.includes(12)
    canvas=reframe.compose(frame,360,640)
    assert (canvas[90,240]==(100,70,25)).all()
    assert (canvas[275,90]==(20,40,190)).all()
    assert ((canvas[:187]==(249,250,251)).all(axis=-1)).any()


def test_reversed_camera_span_is_not_accepted():
    with pytest.raises(ValidationError):
        WidePortrait(start=12,end=7,upper_center=.735,lower_center=.268)
