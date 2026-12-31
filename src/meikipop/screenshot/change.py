# meikipop/screenshot/change.py
"""Says if two screenshots differ enough to be worth another OCR run."""
import numpy as np
from PIL import Image

PIXEL_CHANGED = 24  # of 255. Fainter changes are noise, or a background behind a see-through text box
CELL = 16  # pixels
CELL_CHANGED = 8  # changed pixels in one cell. A single small character changes more


def _gray(shot):
    return np.asarray(Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").convert("L"), dtype=np.int16)


def barely_changed(old, new) -> bool:
    """True if `new` has no new text compared to `old`. When in doubt, it is False."""
    if old.size != new.size:
        return False
    changed = np.abs(_gray(old) - _gray(new)) > PIXEL_CHANGED
    if not changed.any():
        return True
    height, width = changed.shape
    rows = np.add.reduceat(changed, np.arange(0, height, CELL), axis=0, dtype=np.int32)
    cells = np.add.reduceat(rows, np.arange(0, width, CELL), axis=1)
    return bool(cells.max() < CELL_CHANGED)
