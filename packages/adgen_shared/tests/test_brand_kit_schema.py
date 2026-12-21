import pytest
from adgen_shared.schemas import BrandKitIn
from pydantic import ValidationError


def test_accepts_a_valid_brand_kit_and_normalises_colours_to_uppercase_hex():
    kit = BrandKitIn(
        product_url="https://example.com/product",
        colors=["#ff0000", "#00Ff00"],
        claims=["Ships in 24h"],
        tone_notes="Playful",
    )

    assert kit.colors == ["#FF0000", "#00FF00"]


def test_all_fields_are_optional_for_an_empty_kit():
    kit = BrandKitIn()

    assert kit.colors == [] and kit.claims == [] and kit.product_url is None


@pytest.mark.parametrize("bad", ["red", "#fff", "#12345G", "ff0000", "#ff00000"])
def test_rejects_colours_that_are_not_six_digit_hex(bad):
    with pytest.raises(ValidationError):
        BrandKitIn(colors=[bad])


def test_rejects_more_than_twelve_colours():
    with pytest.raises(ValidationError):
        BrandKitIn(colors=["#000000"] * 13)


def test_rejects_blank_or_overlong_claims():
    with pytest.raises(ValidationError):
        BrandKitIn(claims=["   "])
    with pytest.raises(ValidationError):
        BrandKitIn(claims=["x" * 201])


def test_rejects_non_http_product_url():
    with pytest.raises(ValidationError):
        BrandKitIn(product_url="javascript:alert(1)")
