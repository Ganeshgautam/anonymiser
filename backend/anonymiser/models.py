import math
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, model_validator

Mode = Literal['redact', 'label', 'synthetic', 'mask', 'remove', 'custom']


class Selection(BaseModel):
    id: str = Field(max_length=100)
    page: int = Field(ge=0)
    box: List[float] = Field(min_length=4, max_length=4)
    category: str = Field(default='MANUAL', pattern=r'^[A-Z_0-9]{1,50}$')
    text: str = Field(default='', max_length=10000)
    confidence: float = Field(default=1, ge=0, le=1)
    selected: bool = True
    mode: Optional[Mode] = None
    replacement: Optional[str] = Field(default=None, max_length=500)
    retain: int = Field(default=0, ge=0, le=8)

    @model_validator(mode='after')
    def valid_box(self):
        x0, y0, x1, y1 = self.box
        if not all(math.isfinite(v) for v in self.box) or not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError('Box must be a finite, nonempty normalized rectangle')
        return self


class ExportOptions(BaseModel):
    selections: List[Selection] = Field(default_factory=list, max_length=10000)
    mode: Mode = 'redact'
    colour: Literal['black', 'white'] = 'black'
    output: Literal['pdf', 'png', 'jpg', 'tiff', 'webp'] = 'pdf'
    pdf_mode: Literal['secure', 'native'] = 'secure'
    searchable: bool = False
