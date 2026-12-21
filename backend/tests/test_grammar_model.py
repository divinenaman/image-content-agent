from app.models import Grammar


def test_numbers_from_the_vision_model_are_kept_as_strings():
    g = Grammar(typography={"headline_font": "Nunito", "confidence": 1.0, "notes": None},
                palette=[{"name": "Feather Green", "hex": "#58CC02", "weight": 0.4}])
    assert g.typography == {"headline_font": "Nunito", "confidence": "1.0", "notes": ""}
    assert g.palette[0]["weight"] == "0.4"
