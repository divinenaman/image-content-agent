import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import config
from .fsutil import atomic_write_text
from .models import Asset, Brand, Grammar, Job

log = logging.getLogger("crux.store")

_lock = threading.RLock()
_migrated = False
_job_locks: dict[str, threading.RLock] = {}


def _read_json(path, default):
    if path.exists():
        return json.loads(path.read_text())
    return default


def _write_json(path, data):
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def resolve_workspace_path(path: str) -> str:
    """A stored absolute path that no longer exists (the workspace moved or was
    copied from another machine) is looked up again under the current
    workspace by its part after '/workspace/'. Nothing is rewritten on disk."""
    if not path or Path(path).exists():
        return path
    marker = "/workspace/"
    i = str(path).rfind(marker)
    if i < 0:
        return path
    candidate = config.WORKSPACE / str(path)[i + len(marker):]
    return str(candidate) if candidate.exists() else path


def ensure_migrated():
    global _migrated
    with _lock:
        if _migrated:
            return
        _migrated = True
        target = config.ensure_brand_dir("xero")
        if (target / "catalog.json").exists():
            _migrate_classification()
            return
        if config.CATALOG_PATH.exists():
            shutil.copy(config.CATALOG_PATH, target / "catalog.json")
        if config.GRAMMAR_PATH.exists():
            shutil.copy(config.GRAMMAR_PATH, target / "grammar" / "grammar.json")
        if config.LEGACY_JOBS_DIR.exists():
            for p in config.LEGACY_JOBS_DIR.iterdir():
                dest = config.brand_jobs_dir("xero") / p.name
                if not dest.exists():
                    if p.is_dir():
                        shutil.copytree(p, dest)
                    else:
                        shutil.copy(p, dest)
        save_brand(Brand(id="xero", name="Xero", created=time.time(), source_root=str(config.ROOT / "Brand Kit")))
        _migrate_classification()


def _migrate_classification():
    """Stamp element|reference + colourway groups on existing catalogs (idempotent)."""
    from .ingest import groups

    for b in list_brands():
        try:
            catalog = load_catalog(b.id)
            if not catalog:
                continue
            grammar = load_grammar(b.id)
            groups.enrich_classification(catalog, grammar)
            grammar.palette_refs = groups.pick_palette_refs(catalog, grammar)
            save_catalog(b.id, catalog)
            save_grammar(b.id, grammar)
        except Exception:
            log.warning("classification migration skipped for brand %s", b.id, exc_info=True)
            continue


def list_brands() -> list[Brand]:
    ensure_migrated()
    with _lock:
        out = []
        for p in sorted(config.BRANDS_DIR.iterdir()) if config.BRANDS_DIR.exists() else []:
            if not p.is_dir():
                continue
            meta = _read_json(p / "brand.json", {"id": p.name, "name": p.name})
            out.append(Brand.model_validate(meta))
        return out


def get_brand(brand_id: str) -> Optional[Brand]:
    ensure_migrated()
    with _lock:
        p = config.brand_path(brand_id) / "brand.json"
        if not p.exists():
            if (config.brand_catalog_path(brand_id)).exists():
                return Brand(id=brand_id, name=brand_id)
            return None
        return Brand.model_validate(_read_json(p, {"id": brand_id}))


def save_brand(brand: Brand):
    with _lock:
        config.ensure_brand_dir(brand.id)
        _write_json(config.brand_path(brand.id) / "brand.json", brand.model_dump())


def create_brand(brand_id: str, name: str = "", source_root: str = "", typeset: str = "brand") -> Brand:
    b = Brand(id=brand_id, name=name or brand_id, created=time.time(), source_root=source_root, typeset=typeset)
    save_brand(b)
    return b


def load_catalog(brand_id: str) -> list[Asset]:
    ensure_migrated()
    with _lock:
        return [Asset.model_validate(a) for a in _read_json(config.brand_catalog_path(brand_id), [])]


def save_catalog(brand_id: str, assets: list[Asset]):
    with _lock:
        _write_json(config.brand_catalog_path(brand_id), [a.model_dump() for a in assets])


def upsert_assets(brand_id: str, new_assets: list[Asset]) -> list[Asset]:
    with _lock:
        catalog = {a.id: a for a in load_catalog(brand_id)}
        for a in new_assets:
            catalog[a.id] = a
        out = list(catalog.values())
        save_catalog(brand_id, out)
        return out


def update_asset(brand_id: str, asset_id: str, fn: Callable[[Asset], object]) -> Optional[Asset]:
    """Reload the catalog under the lock, apply fn to the asset with exactly
    this id and save; None (nothing saved) when there is no such asset."""
    with _lock:
        catalog = load_catalog(brand_id)
        hit = next((a for a in catalog if a.id == asset_id), None)
        if hit is None:
            return None
        fn(hit)
        save_catalog(brand_id, catalog)
        return hit


def library(assets: list[Asset], chat_id: str = "") -> list[Asset]:
    """The brand library: chat-only uploads are left out, except this chat's own."""
    return [a for a in assets if not a.chat_id or (chat_id and a.chat_id == chat_id)]


def get_asset(brand_id: str, asset_id: str) -> Optional[Asset]:
    assets = load_catalog(brand_id)
    for a in assets:
        if a.id == asset_id:
            return a
    for a in assets:  # tolerate decorated ids (e.g. "..._Blooms" suffix)
        if asset_id.startswith(a.id):
            return a
    return None


def load_grammar(brand_id: str) -> Grammar:
    ensure_migrated()
    with _lock:
        raw = _read_json(config.brand_grammar_path(brand_id), None)
        if not raw:
            return Grammar()
        return Grammar.model_validate(raw)


def save_grammar(brand_id: str, grammar: Grammar):
    with _lock:
        _write_json(config.brand_grammar_path(brand_id), grammar.model_dump())


def save_job(brand_id: str, job: Job):
    with _lock:
        path = config.brand_jobs_dir(brand_id) / f"{job.id}.json"
        _write_json(path, job.model_dump(by_alias=True))


def load_job(brand_id: str, job_id: str) -> Optional[Job]:
    ensure_migrated()
    with _lock:
        path = config.brand_jobs_dir(brand_id) / f"{job_id}.json"
        if not path.exists():
            return None
        return Job.model_validate(_read_json(path, {}))


def find_job(job_id: str) -> Optional[tuple[str, Job]]:
    for b in list_brands():
        job = load_job(b.id, job_id)
        if job:
            return b.id, job
    return None


def list_jobs(brand_id: str) -> list[dict]:
    with _lock:
        out = []
        d = config.brand_jobs_dir(brand_id)
        for p in (d.glob("*.json") if d.exists() else []):
            raw = _read_json(p, {})
            variants = raw.get("variants") or []
            sel = raw.get("selected") or ""
            image = next((v.get("image") for v in variants if v.get("id") == sel and v.get("image")), "")
            if not image:
                image = next((v.get("image") for v in variants if v.get("image")), "")
            out.append(
                {
                    "id": raw.get("id"),
                    "use_case": raw.get("use_case"),
                    "status": raw.get("status"),
                    "selected": sel,
                    "folder": raw.get("folder"),
                    "brand_id": raw.get("brand_id"),
                    "ratio": raw.get("ratio"),
                    "n_variants": len(variants),
                    "n_edits": len(raw.get("edits") or []),
                    "image": image,
                    "error": raw.get("error") or "",
                }
            )
        out.sort(key=lambda j: _job_ts(str(j.get("id") or "")), reverse=True)
        return out


def _job_ts(job_id: str) -> float:
    tail = job_id.rsplit("_", 1)[-1]
    try:
        return float(tail)
    except ValueError:
        return 0.0


def job_dir(brand_id: str, job_id: str):
    d = job_path(brand_id, job_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_path(brand_id: str, job_id: str) -> Path:
    """The job's folder, without creating it (for reads)."""
    return config.brand_jobs_dir(brand_id) / job_id


def _job_lock(brand_id: str, job_id: str) -> threading.RLock:
    with _lock:
        return _job_locks.setdefault(f"{brand_id}/{job_id}", threading.RLock())


def mutate_job(brand_id: str, job_id: str, fn: Callable[[Job], object]) -> Optional[Job]:
    """Reload the job under its own lock, apply fn, save. fn may raise to abort
    (nothing is saved). Returns the saved job, or None when it does not exist."""
    with _job_lock(brand_id, job_id):
        job = load_job(brand_id, job_id)
        if job is None:
            return None
        fn(job)
        save_job(brand_id, job)
        return job


def iter_jobs(brand_id: str) -> list[str]:
    d = config.brand_jobs_dir(brand_id)
    return sorted(p.stem for p in d.glob("*.json")) if d.exists() else []


def query_assets(
    brand_id: str,
    folder: str = "",
    q: str = "",
    kind: str = "",
    color: str = "",
    use_case: str = "",
    mismatch: bool = False,
    chat_id: str = "",
) -> list[Asset]:
    out = library(load_catalog(brand_id), chat_id)
    if folder:
        out = [a for a in out if a.folder == folder or a.folder.startswith(folder.rstrip("/") + "/")]
    if kind:
        out = [a for a in out if a.kind == kind]
    if color:
        c = color.lower()
        out = [a for a in out if any(c in x.lower() for x in a.colors)]
    if use_case:
        u = use_case.lower()
        out = [a for a in out if any(u in x.lower() for x in a.use_cases) or u in a.semantic.lower()]
    if mismatch:
        out = [a for a in out if a.mismatches]
    if q:
        ql = q.lower()
        out = [
            a
            for a in out
            if ql in a.name.lower()
            or ql in a.semantic.lower()
            or any(ql in t.lower() for t in a.tags)
            or any(ql in t.lower() for t in a.use_cases)
            or ql in a.folder.lower()
        ]
    return out


def folder_tree(brand_id: str) -> list[dict]:
    counts: dict[str, int] = {}
    for a in load_catalog(brand_id):
        counts[a.folder or "."] = counts.get(a.folder or ".", 0) + 1
    nodes: dict[str, dict] = {}
    roots: list[dict] = []
    for folder in sorted(counts):
        parts = [] if folder in (".", "") else folder.split("/")
        path = ""
        parent = None
        for i, part in enumerate(parts):
            path = f"{path}/{part}" if path else part
            if path not in nodes:
                node = {"path": path, "name": part, "count": 0, "children": []}
                nodes[path] = node
                if parent is None:
                    roots.append(node)
                else:
                    parent["children"].append(node)
            parent = nodes[path]
        if parent is not None:
            parent["count"] += counts[folder]
        else:
            roots.append({"path": ".", "name": "(root)", "count": counts[folder], "children": []})
    return roots
