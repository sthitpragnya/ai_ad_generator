"""Pydantic schemas shared by the Django API and the Temporal workers."""

import re
from typing import Annotated

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints, field_validator

HEX_COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")

MAX_COLOURS = 12
MAX_CLAIMS = 20

Claim = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class BrandKitIn(BaseModel):
    """Editable brand-kit fields. Font families are deferred (PRD)."""

    model_config = ConfigDict(extra="forbid")

    product_url: AnyHttpUrl | None = None
    colors: list[str] = Field(default_factory=list, max_length=MAX_COLOURS)
    claims: list[Claim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    tone_notes: Annotated[str, StringConstraints(max_length=2000)] = ""
    logo_asset_id: int | None = None
    # M3: product images used as references for every keyframe (MAI image edits)
    reference_asset_ids: list[int] = Field(default_factory=list, max_length=4)
    logo_as_reference: bool = False

    @field_validator("colors")
    @classmethod
    def _hex_colours(cls, value: list[str]) -> list[str]:
        for colour in value:
            if not HEX_COLOUR.match(colour):
                raise ValueError(f"{colour!r} is not a #RRGGBB hex colour")
        return [c.upper() for c in value]
