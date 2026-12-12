"""An authored two-view composition from a single recorded wide camera."""

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator


class WidePortrait(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    start: float = Field(ge=0)
    end: float = Field(gt=0)
    upper_center: float = Field(ge=0, le=1)
    lower_center: float = Field(ge=0, le=1)
    crop_width: float = Field(default=.53, ge=.4, le=.7)

    @model_validator(mode="after")
    def nonempty(self):
        if self.end <= self.start:
            raise ValueError("A two-person reframe requires an increasing source range.")
        return self

    def includes(self, source_time):
        return self.start <= source_time < self.end

    def compose(self, frame, width, height):
        """Preserve the source's top edge, including any attribution in the recorded crop."""
        source_h,source_w=frame.shape[:2]
        panel_h=round(height*.292)
        seam=max(2,round(height*.003))
        crop_w=max(1,round(source_w*self.crop_width))
        crop_h=max(1,min(source_h,round(crop_w*panel_h/width)))
        canvas=np.full((height,width,3),(23,21,19),np.uint8)
        for center,y in ((self.upper_center,0),(self.lower_center,panel_h+seam)):
            left=max(0,min(source_w-crop_w,round(source_w*center-crop_w/2)))
            crop=frame[:crop_h,left:left+crop_w]
            canvas[y:y+panel_h]=cv2.resize(crop,(width,panel_h),interpolation=cv2.INTER_LINEAR)
        return canvas
