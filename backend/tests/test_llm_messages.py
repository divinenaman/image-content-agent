"""The agent's message array, shaped for each provider at send time: Gemini
needs a thought signature on every tool call, the OpenAI-compatible providers
get the plain spec; stored images go as paths and are sent as pictures."""
from PIL import Image

from app import llm_messages as lm

CALL = {"role": "assistant", "content": "", "tool_calls": [
    {"id": "c1", "type": "function", "function": {"name": "brand_info", "arguments": "{}"}}]}
SIGNED = {"role": "assistant", "content": "", "tool_calls": [
    {"id": "c2", "type": "function", "function": {"name": "brand_info", "arguments": "{}"},
     "extra_content": {"google": {"thought_signature": "real"}}}]}


def test_gemini_keeps_real_signatures_and_marks_foreign_calls():
    out = lm.for_gemini([CALL, SIGNED])
    assert out[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == lm.GEMINI_SKIP_SIGNATURE
    assert out[1]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "real"
    assert "extra_content" not in CALL["tool_calls"][0]  # the stored log is not changed


def test_openai_spec_providers_get_no_provider_extras():
    out = lm.for_openai([SIGNED])
    assert "extra_content" not in out[0]["tool_calls"][0]
    assert SIGNED["tool_calls"][0]["extra_content"]  # the stored log keeps it for gemini


def test_stored_images_are_sent_as_pictures_only_the_newest(tmp_path):
    paths = []
    for i in range(3):
        p = tmp_path / f"r{i}.png"
        Image.new("RGB", (4, 4)).save(p)
        paths.append(str(p))
    msgs = [{"role": "user", "content": [{"type": "text", "text": "ref"}, *[lm.image_ref(p, f"ref {i}") for i, p in enumerate(paths)]]}]
    parts = lm.for_openai(msgs, max_images=2)[0]["content"]
    kinds = [p["type"] for p in parts]
    assert kinds == ["text", "text", "image_url", "image_url"]
    assert "ref 0" in parts[1]["text"]
    assert parts[2]["image_url"]["url"].startswith("data:image/png;base64,")


def test_a_missing_image_becomes_its_caption(tmp_path):
    msgs = [{"role": "user", "content": [lm.image_ref(str(tmp_path / "gone.png"), "old ref")]}]
    assert lm.for_openai(msgs)[0]["content"] == [{"type": "text", "text": "[image no longer available: old ref]"}]


def test_storable_drops_inline_image_data():
    msgs = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                                         {"type": "text", "text": "asset"}]}]
    assert lm.storable(msgs)[0]["content"] == [{"type": "text", "text": "[an image was shown here]"},
                                               {"type": "text", "text": "asset"}]


def test_trim_keeps_whole_turns():
    log = [{"role": "user", "content": "a"}, CALL, {"role": "tool", "tool_call_id": "c1", "content": "x"},
           {"role": "assistant", "content": "done"}, {"role": "user", "content": "b"}, {"role": "assistant", "content": "ok"}]
    assert lm.trim(log, 4) == log[4:]  # never starts on a tool result whose call was cut
    assert lm.trim(log, 10) == log
