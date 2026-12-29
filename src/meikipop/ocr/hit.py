# meikipop/ocr/hit.py
from dataclasses import dataclass


@dataclass(frozen=True)
class Hit:
    """The character under the mouse."""
    line: str  # the whole line, from the hook or from OCR
    index: int  # the place of the character in it

    @property
    def text(self) -> str:
        """The line from the character on: this is looked up."""
        return self.line[self.index:]
