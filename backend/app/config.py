import logging
import os
from pathlib import Path
from dotenv import load_dotenv

_log = logging.getLogger("ica.config")

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / "backend" / ".env")

WORKSPACE = Path(os.getenv("WORKSPACE_DIR", ROOT / "workspace"))
BRANDS_DIR = WORKSPACE / "brands"
ASSETS_DIR = WORKSPACE / "assets"
OUT_DIR = WORKSPACE / "out"

for d in (BRANDS_DIR, ASSETS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def brand_path(brand_id: str) -> Path:
    """Where a brand lives — read-only: never creates anything (a GET for an
    unknown brand must not leave a phantom brand folder behind)."""
    return BRANDS_DIR / brand_id


def ensure_brand_dir(brand_id: str) -> Path:
    """The brand folder with its sub-folders, created if missing (writers only)."""
    d = brand_path(brand_id)
    for sub in ("assets", "jobs", "out", "grammar"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


# writers outside the store (pipeline stats) still expect the folder to exist
brand_dir = ensure_brand_dir


def brand_assets_dir(brand_id: str) -> Path:
    return ensure_brand_dir(brand_id) / "assets"  # ingest writes rasters here


def brand_jobs_dir(brand_id: str) -> Path:
    return brand_path(brand_id) / "jobs"


def brand_out_dir(brand_id: str) -> Path:
    return ensure_brand_dir(brand_id) / "out"


def brand_catalog_path(brand_id: str) -> Path:
    return brand_path(brand_id) / "catalog.json"


def brand_grammar_path(brand_id: str) -> Path:
    return brand_path(brand_id) / "grammar" / "grammar.json"


def _env_list(name: str, default: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


# browser origins allowed to call the API (the Vite dev server by default)
CORS_ORIGINS = _env_list("ICA_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
# /ingest limits: how many image files one run may index, upload size per file
INGEST_MAX_FILES = int(os.getenv("ICA_INGEST_MAX_FILES", "500"))
UPLOAD_MAX_BYTES = int(os.getenv("ICA_UPLOAD_MAX_BYTES", str(25 * 1024 * 1024)))
# an upload queued behind a running ingest gives up waiting after this long
INGEST_WAIT_S = float(os.getenv("ICA_INGEST_WAIT_S", "1800"))


def ingest_roots() -> list[Path]:
    """Folders an ingest may read from (anything else is refused): the workspace,
    which holds uploads/ and assets/."""
    return [WORKSPACE]


OPENAI_IMAGE_KEY = os.getenv("OPENAI_IMAGE_KEY", "")

# LiteLLM gateway (single endpoint for text/vision + image gen)
LITELLM_KEY = os.getenv("LITELLM_KEY", "")
LLM_BASE = os.getenv("LLM_BASE", "https://grid.ai.juspay.net").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "open-fast")  # text + vision
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "gemini-3.1-pro")  # via litellm chat (fallback)

# Image backend: "fal" | "cloudflare" | "openai" | "qwen" | "litellm"
IMAGE_BACKEND = os.getenv("IMAGE_BACKEND", "fal")

# OpenAI GPT image (IMAGE_BACKEND=openai). gpt-image-2.5-flare is the cheapest.
# OPENAI_IMAGE_MODE: "direct" (one Images API call per draw) or "batch" (draws
# arriving within OPENAI_BATCH_WINDOW_S go out as one Batch API job: ~half the
# price, but results can take up to OpenAI's 24 h completion window).
OPENAI_IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
OPENAI_IMAGE_BASE = os.getenv("OPENAI_IMAGE_BASE", "")
OPENAI_IMAGE_MODE = os.getenv("OPENAI_IMAGE_MODE", "direct").strip().lower()
OPENAI_BATCH_WINDOW_S = float(os.getenv("OPENAI_BATCH_WINDOW_S", "3"))
OPENAI_BATCH_POLL_S = float(os.getenv("OPENAI_BATCH_POLL_S", "15"))
OPENAI_BATCH_TIMEOUT_S = float(os.getenv("OPENAI_BATCH_TIMEOUT_S", "86400"))

# qwen: a local bridge, configured in qwen_bridge.py (QWEN_BRIDGE_*)

# fal.ai (queue API) — edit model paints the background from the wireframe
FAL_KEY = os.getenv("FAL_KEY", "")
FAL_IMAGE_MODEL = os.getenv("FAL_IMAGE_MODEL", "fal-ai/bytedance/seedream/v5/lite/edit")  # edit (i2i) endpoint
FAL_T2I_MODEL = os.getenv("FAL_T2I_MODEL", "fal-ai/bytedance/seedream/v5/lite/text-to-image")  # t2i fallback
# Generation resolution tier for the fill stage: "1k" (default) | "2k" | "4k"
# Scales the base ratio sizes (1:1=1024, 4:5=1024x1280, 9:16=1024x1536, 16:9=1536x1024).
IMAGE_RES = os.getenv("IMAGE_RES", "1k").lower()
# What each image backend does well. "trajectories": the ways designs are made
# ("layout": paint around a layout reference; "bg": paint a clean scene with no
# reference, then place the pieces on it). "reference": what a layout-first
# painting is sent ("full": the whole layout, copy included, on mid grey, and
# the painter returns the plate behind it; "art": the brand art and logo at
# their final positions on white, no text; "none": the prompt alone). Small
# FLUX models copy whatever they are shown, so they paint without a reference;
# gpt-image designs the scene around the full layout and leaves its copy out;
# Seedream (fal) keeps the art reference until it is tested with the full one.
_IMAGE_PROFILES = {
    "cloudflare": {"trajectories": ["bg"], "reference": "none"},
    "qwen": {"trajectories": ["bg"], "reference": "none"},
    "openai": {"trajectories": ["layout", "bg"], "reference": "full"},
    "fal": {"trajectories": ["layout", "bg"], "reference": "art"},
}
_DEFAULT_PROFILE = {"trajectories": ["layout", "bg"], "reference": "art"}
# none: prompt only · art: brand art + logo on white · full: the whole layout,
# copy included, on mid grey (the painter returns the plate behind it)
_REFERENCES = ("none", "art", "full")

def image_model_label() -> str:
    """The model the configured image backend paints with (health, variant records)."""
    return {
        "fal": FAL_IMAGE_MODEL,
        "cloudflare": CF_IMAGE_MODEL,
        "openai": f"{OPENAI_IMAGE_MODEL} ({OPENAI_IMAGE_MODE})",
        "qwen": f"{os.getenv('QWEN_BRIDGE_IMAGE_MODEL', 'qwen')} (bridge)",
    }.get(IMAGE_BACKEND, IMAGE_MODEL)


_RES_SCALE = {"1k": 1.0, "2k": 1.5, "4k": 2.0}.get(IMAGE_RES, 1.0)

def _res_scale() -> float:
    return _RES_SCALE

# Cloudflare Workers AI (free tier) — fallback image backend
def cloudflare_credentials() -> list[tuple[str, str]]:
    """[(token, account_id)], paired by position in comma-separated lists."""
    toks = [t.strip() for t in (os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CF_KEY", "")).split(",") if t.strip()]
    accs = [a.strip() for a in (os.getenv("CLOUDFLARE_ACCOUNT_ID") or os.getenv("CF_ACCOUNT_ID", "")).split(",") if a.strip()]
    return list(zip(toks, accs))


# several free accounts rotate when one runs out of its daily allocation;
# the single-account names below are the first pair (CF text/vision calls)
CLOUDFLARE_CREDENTIALS = cloudflare_credentials()
CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID = CLOUDFLARE_CREDENTIALS[0] if CLOUDFLARE_CREDENTIALS else ("", "")
# FLUX.2 [klein] takes one reference image (the layout wireframe) and draws at
# an exact size; 9b is the stronger, 4b the cheaper (~1/3 the neurons).
CF_IMAGE_MODEL = os.getenv("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-9b")
CF_T2I_MODEL = os.getenv("CF_T2I_MODEL", "@cf/black-forest-labs/flux-1-schnell")
CF_I2I_MODEL = os.getenv("CF_I2I_MODEL", "@cf/runwayml/stable-diffusion-v1-5-inpainting")

# Text/vision agent backend ("litellm" | "nvidia" | "gemini" | "cloudflare"; "auto" = first with secrets)
LLM_TEXT_BACKEND = os.getenv("LLM_TEXT_BACKEND", "auto").lower()
CF_LLM_TEXT_MODEL = os.getenv("CF_LLM_TEXT_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
CF_LLM_VISION_MODEL = os.getenv("CF_LLM_VISION_MODEL", "@cf/meta/llama-4-scout-17b-16e-instruct")
# the chat agent on Cloudflare: calls its tools for real (llama-4-scout writes the
# calls as text) and sees the images its tools return
CF_LLM_AGENT_MODEL = os.getenv("CF_LLM_AGENT_MODEL", "@cf/qwen/qwen3.8-27b")
def gemini_key() -> str:
    """The Google AI Studio key, under either name."""
    return os.getenv("GEMINI_KEY") or os.getenv("GOOGLE_GENAI_KEY", "")


GEMINI_KEY = gemini_key()


def _csv(name: str, default: str = "") -> list[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


# NVIDIA NIM (free, OpenAI-compatible). Each role is a fallback chain: a busy
# or failing model hands the call to the next one.
NVIDIA_BASE = os.getenv("NVIDIA_BASE", "https://integrate.api.nvidia.com/v1")
NVIDIA_API_KEYS = _csv("NVIDIA_API_KEY")
# text: planning, copy, layout specs (reasoning matters most; text-only is fine).
# A model that errors (5xx), hangs or replies unusably hands the call to the next.
NVIDIA_TEXT_MODELS = _csv(
    "NVIDIA_TEXT_MODELS",
    # the small lightning model is last: fast, and up when the big ones are not
    "nvidia/nemotron-3-ultra-550b-a55b,thinkingmachines/inkling-2-mini,minimaxai/minimax-m3.1-flash,z-ai/glm-5.3-flash,"
    "nvidia/nemotron-3.5-lightning-30b-a3b",
)
# reply budget of a text call: reasoning models think for up to ~8k tokens
# before a design spec, so the answer needs room after that
NVIDIA_TEXT_MAX_TOKENS = int(os.getenv("NVIDIA_TEXT_MAX_TOKENS", "16384"))
# a hung NIM request is cut off here and the call moves to the next model
NVIDIA_TIMEOUT_S = float(os.getenv("NVIDIA_TIMEOUT_S", "150"))
# text calls plan whole designs with reasoning on: they get longer
NVIDIA_TEXT_TIMEOUT_S = float(os.getenv("NVIDIA_TEXT_TIMEOUT_S", "300"))
# a rate-limited (429) call waits this long x attempt before trying the same model again
NVIDIA_RATE_WAIT_S = float(os.getenv("NVIDIA_RATE_WAIT_S", "10"))
# vision calls (judges, classification) skip nemotron's reasoning phase: ~4x faster
NVIDIA_VISION_THINKING = os.getenv("NVIDIA_VISION_THINKING", "0") == "1"
# vision: judges and the edit agent (its tools return images)
NVIDIA_VISION_MODELS = _csv(
    "NVIDIA_VISION_MODELS",
    "nvidia/nemotron-3.5-super-vl-120b-a12b,thinkingmachines/inkling-2-mini,minimaxai/minimax-m3.1-flash",
)
def gemini_text_models() -> list[str]:
    """GEMINI_TEXT_MODEL may list several models, comma separated: each has its
    own daily quota, so a spent one hands over to the next."""
    return [m.strip() for m in os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite").split(",") if m.strip()]


GEMINI_TEXT_MODELS = gemini_text_models() or ["gemini-3.5-flash-lite"]
GEMINI_TEXT_MODEL = GEMINI_TEXT_MODELS[0]
def gemini_vision_models() -> list[str]:
    """GEMINI_VISION_MODEL may list several models, like GEMINI_TEXT_MODEL."""
    return [m.strip() for m in os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").split(",") if m.strip()]


GEMINI_VISION_MODELS = gemini_vision_models() or ["gemini-3.5-flash-lite"]
GEMINI_VISION_MODEL = GEMINI_VISION_MODELS[0]
# the chat agent on Gemini (tool calls through the OpenAI-compatible endpoint)
GEMINI_AGENT_MODEL = os.getenv("GEMINI_AGENT_MODEL", "gemini-3.5-flash-lite")
# providers tried, in order, after LLM_TEXT_BACKEND when it cannot answer
# (each only when its credentials are set)
LLM_FALLBACKS = [p.strip() for p in os.getenv("LLM_FALLBACKS", "nvidia,gemini,cloudflare").split(",") if p.strip()]


def resolve_text_backend() -> str:
    be = LLM_TEXT_BACKEND
    if be == "auto":
        be = (
            "litellm" if LITELLM_KEY
            else "nvidia" if NVIDIA_API_KEYS
            else "gemini" if GEMINI_KEY
            else "cloudflare" if CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN
            else "litellm"
        )
    return be

_GROK_BRIDGE_MODELS = {"grok-build", "grok", "grok-image", "cursor-agent"}


def image_profile() -> dict:
    """{"trajectories": [...], "reference": "none" | "art" | "full"} for IMAGE_BACKEND.
    TRAJECTORIES (comma list of layout, bg) and FILL_REFERENCE (none, art, full) in
    the environment override the profile when set to a usable value. Variants
    alternate the trajectories; wins are tallied per brand (trajectory_stats.json)."""
    if IMAGE_BACKEND == "qwen" and os.getenv("QWEN_BRIDGE_IMAGE_MODEL", "").strip().lower() in _GROK_BRIDGE_MODELS:
        base = {"trajectories": ["layout", "bg"], "reference": "art"}
    else:
        base = _IMAGE_PROFILES.get(IMAGE_BACKEND, _DEFAULT_PROFILE)
    prof = {"trajectories": list(base["trajectories"]), "reference": base["reference"]}
    if "TRAJECTORIES" in os.environ:
        ways = [t.strip() for t in os.environ["TRAJECTORIES"].split(",") if t.strip() in ("layout", "bg")]
        if ways:
            prof["trajectories"] = ways
        else:
            _log.warning("TRAJECTORIES=%r has no usable value (layout, bg); keeping %s",
                         os.environ["TRAJECTORIES"], prof["trajectories"])
    if "FILL_REFERENCE" in os.environ:
        ref = os.environ["FILL_REFERENCE"].strip().lower()
        if ref in _REFERENCES:
            prof["reference"] = ref
        else:
            _log.warning("FILL_REFERENCE=%r is not one of %s; keeping %s", ref, _REFERENCES, prof["reference"])
    return prof

MAX_ASSET_REFS = int(os.getenv("MAX_ASSET_REFS", "2"))
ASSETS_PER_COMPOSITION = int(os.getenv("ASSETS_PER_COMPOSITION", "4"))  # fixed asset count per design
MAX_JUDGE_ROUNDS = int(os.getenv("MAX_JUDGE_ROUNDS", "2"))
# background-first layout review: "rubric" (yes/no checks, the model picks fixes from a menu)
# or "holistic" (one judge answer with free x/y fixes, layout/refine.py)
LAYOUT_JUDGE = os.getenv("LAYOUT_JUDGE", "rubric")
IMAGE_QUALITY = os.getenv("IMAGE_QUALITY", "low")
VARIANTS = 4
BRAND_FONT = os.getenv("BRAND_FONT", "Figtree")
BRAND_FONT_FALLBACK = "system-ui, sans-serif"
