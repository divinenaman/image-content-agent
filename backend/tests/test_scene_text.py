"""The planner's scene text is cleaned before any painter sees it: a sentence
asking for lettering goes (the painter obeys 'no text' by painting blank label
chips instead), pixel sizes go, and a palette name that does not match its
hex is corrected."""
from app.compose import fill

PLANNED = (
    "1:1 square canvas, flat vector illustration. Deep Polar (#4B4B4B) background. "
    "Outer circle radius 38% of canvas: 2px Feather Green (#58CC02) stroke. "
    "On it, 12 white rounded phrase chips (Nunito Regular, 14pt equivalent) reading 'Order coffee', "
    "'Hail a cab', 'Check in', evenly spaced. "
    "Inside it, one centred chat bubble: rounded rectangle 60x36px, Feather Green fill. "
    "Leave calm zones: outside outer ring (for circular text), inside inner ring (for centre text). "
    "Clean crisp edges (8 px radius)."
)
PALETTE = [{"name": "Eel", "hex": "#4B4B4B"}, {"name": "Polar", "hex": "#F7F7F7"},
           {"name": "Feather Green", "hex": "#58CC02"}]


def test_sentences_that_ask_for_lettering_are_dropped():
    out = fill.clean_scene_text(PLANNED, PALETTE)
    assert "Order coffee" not in out and "chips" not in out and "Nunito" not in out
    assert "circular text" not in out  # its calm zones contradicted the real layout
    assert "chat bubble" in out and "Outer circle" in out  # the picture itself stays


def test_pixel_sizes_go_and_the_sentence_still_reads():
    out = fill.clean_scene_text(PLANNED, PALETTE)
    assert "px" not in out
    assert "Feather Green (#58CC02) stroke" in out
    assert "()" not in out and "  " not in out


def test_a_palette_name_that_does_not_match_its_hex_is_corrected():
    out = fill.clean_scene_text(PLANNED, PALETTE)
    assert "Deep Eel (#4B4B4B)" in out and "Polar (#4B4B4B)" not in out


def test_negated_lettering_rules_are_kept_or_harmless():
    out = fill.clean_scene_text("A rooftop at dusk. No lettering, no numbers, no signs.", [])
    assert out.startswith("A rooftop at dusk.")


def test_the_painter_prompt_uses_the_cleaned_scene():
    from app.models import Brief, CopyBlock

    b = Brief(job_id="j", use_case="x", ratio="1:1", copy=CopyBlock(headline="h"), bg_prompt=PLANNED)
    p = fill.bg_prompt(b, reference="full")
    assert "Order coffee" not in p and "60x36px" not in p


def test_a_negated_mention_never_costs_the_sentence():
    text = ("Abstract speech bubble shapes (no text) hint at multilingual greetings. "
            "No lettering, no logos, no characters. A text-free sky.")
    assert fill.clean_scene_text(text, []) == text


def test_a_calm_zone_keeps_its_place_and_loses_only_its_purpose():
    text = ("Keep the entire left half and lower band calm, bright, and uncluttered for dark and coloured typography. "
            "Calm zones: top 15% (behind 'Learn a language'), bottom 15% (behind CTA and logo).")
    out = fill.clean_scene_text(text, [])
    assert out == ("Keep the entire left half and lower band calm, bright, and uncluttered. "
                   "Calm zones: top 15%, bottom 15%.")


def test_layout_first_drops_the_planners_copy_zones():
    text = "A flame rises at the left. Leave calm zones: inside inner ring (for centre text), top-left (for logo)."
    assert fill.clean_scene_text(text, [], drop_zones=True) == "A flame rises at the left."


def test_a_pixel_parenthesis_goes_whole():
    assert fill.clean_scene_text("Five rounded panels (radius 16px) in a row.", []) == "Five rounded panels in a row."


def test_the_planner_is_told_to_keep_the_hero_off_the_copy_and_words_out():
    from app.brief import critic, fastplan

    src = open(fastplan.__file__).read()
    assert "never under a text piece's rect" in src and "labelled chips" in src
    assert "hero must sit where the copy goes" in critic.CRITIC_SYSTEM


def test_a_one_sentence_scene_keeps_its_subject_when_a_zone_clause_goes():
    # the planner wrote the whole scene as one sentence ending in a copy zone:
    # only that clause is stale, the subject must still reach the painter
    text = ("Cinematic macro photography of a cafe counter, a porcelain cup of espresso with golden crema, "
            "bokeh fairy lights in the background, leaving the lower third dark and calm for typography.")
    out = fill.clean_scene_text(text, [], drop_zones=True)
    assert "porcelain cup of espresso" in out and "fairy lights" in out
    assert "typography" not in out and "lower third" not in out


def test_the_brand_name_goes_but_the_scene_it_describes_stays():
    """'Coca-Cola' in the logo's file name made every clause naming the brand
    go: 'two friends sharing a chilled Coca-Cola bottle' left only the light."""
    scene = ("A painterly illustration of two friends sharing a chilled Coca-Cola bottle "
             "in a sunlit meadow, golden hour light. The bottom 30% is a solid Coca-Cola red band.")
    out = fill.scrub_story(scene, {"coca", "cola", "logo", "wordmark"}, brand="Coca-Cola")
    assert "two friends sharing a chilled bottle" in out
    assert "solid red band" in out
    assert "coca" not in out.lower()


def test_a_placed_asset_still_takes_its_clause_with_it():
    scene = "Kids cheer on a hill, a glow where the streak flame sits, warm dusk light."
    out = fill.scrub_story(scene, {"streak", "flame", "duolingo"}, brand="Duolingo")
    assert "flame" not in out and "Kids cheer on a hill" in out and "warm dusk light" in out
