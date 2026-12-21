from app import brand_colors as bc

DUO = [{"name": "Feather Green", "hex": "#58CC02"}, {"name": "Bee", "hex": "#FFC800"},
       {"name": "Eel", "hex": "#4B4B4B"}, {"name": "Snow", "hex": "#FFFFFF"}]


def test_inks_come_from_the_brand_palette():
    assert bc.dark_ink(DUO) == "#4B4B4B"
    assert bc.light_ink(DUO) == "#FFFFFF"
    assert bc.readable_ink("#FFC800", DUO) == "#4B4B4B"
    assert bc.dark_ink([]) == bc.NEUTRAL_DARK


def test_a_colour_with_alpha_keeps_its_rgb():
    assert bc._rgb("#1a120bdd") == (26, 18, 11)
    assert bc._rgb("#fffa") == (255, 255, 255)
    assert bc.luminance("#1a120bdd") == bc.luminance("#1a120b")
