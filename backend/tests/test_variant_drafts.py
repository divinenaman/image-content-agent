"""Every variant is editable, not only the winner."""
from types import SimpleNamespace

import pytest
from PIL import Image

from app import config, flow, store
from app.models import Brief, CopyBlock, EditDraft, Job, Variant


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BRANDS_DIR", tmp_path / "brands")
    (tmp_path / "brands").mkdir()
    store.create_brand("duo", "Duo")
    built = []

    def fake_manifest(bid, jid, vid, bg, brief):
        built.append(vid)
        return SimpleNamespace(layers=[1, 2, 3], model_dump_json=lambda indent=2: '{"layers": []}')

    monkeypatch.setattr(flow, "build_manifest", fake_manifest)
    return tmp_path, built


def test_each_finished_variant_gets_its_own_draft(ws):
    tmp, built = ws
    imgs = []
    for i in (1, 2):
        p = tmp / f"v{i}.png"
        Image.new("RGB", (8, 8)).save(p)
        imgs.append(str(p))
    brief = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"))
    job = Job(id="job_1", brand_id="duo", status="done", selected="job_1_v1",
              variants=[Variant(id=f"job_1_v{i}", status="done", image=imgs[i - 1], history=[imgs[i - 1]], brief=brief) for i in (1, 2)],
              edits=[EditDraft(id="generated", status="done")])
    store.save_job("duo", job)
    flow.ensure_variant_drafts("duo", "job_1")
    j = store.load_job("duo", "job_1")
    drafts = {e.id: e for e in j.edits}
    assert {"generated", "v1", "v2"} <= set(drafts)
    assert drafts["v2"].image == imgs[1] and drafts["v2"].manifest.endswith("edits/v2/manifest.json")
    assert built == ["job_1_v1", "job_1_v2"]
    flow.ensure_variant_drafts("duo", "job_1")  # idempotent
    assert built == ["job_1_v1", "job_1_v2"]
