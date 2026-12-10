"""Sample clean-plate faces and choose one stable caption position across a cut."""
from pathlib import Path

import cv2


def sample_faces(plate: Path, times: list[float]):
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(plate))
    try:
        if not cap.isOpened() or cascade.empty():
            raise ValueError("Cannot read plate or load OpenCV frontal-face classifier.")
        for time in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, time * 1000)
            ok, image = cap.read()
            if not ok:
                raise ValueError(f"Cannot decode plate at {time:.3f}s.")
            h, w = image.shape[:2]
            scale = min(1.0, 480 / w)
            gray = cv2.cvtColor(cv2.resize(image, (round(w*scale), round(h*scale))), cv2.COLOR_BGR2GRAY)
            for x, y, fw, fh in cascade.detectMultiScale(gray, 1.1, 5, minSize=(20, 20)):
                yield (x/gray.shape[1], y/gray.shape[0], (x+fw)/gray.shape[1], (y+fh)/gray.shape[0])
    finally:
        cap.release()


def caption_position(preferred, faces):
    """Approximate two-line caption band, penalizing overlap as a share of each face."""
    def score(y):
        overlap = 0.
        for left, top, right, bottom in faces:
            width = max(0., min(.90, right) - max(.10, left))
            height = max(0., min(y+.085, bottom) - max(y-.085, top))
            overlap += width*height / ((right-left)*(bottom-top))
        return overlap, abs(y-preferred)
    return min((preferred, .78, .57, .40), key=score)
