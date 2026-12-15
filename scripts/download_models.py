#!/usr/bin/env python3
"""Download lightweight 2025-2026 Chinese AIGC classifier weights into <SKILL_ROOT>/.hf_cache."""

from __future__ import annotations

import os
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get("HF_HOME", str(SKILL_ROOT / ".hf_cache")))
os.environ["HF_HOME"] = str(CACHE_DIR)
os.environ["HF_HUB_DISABLE_XET"] = "1"
os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "0"

MODELS = [
    "yuchuantian/AIGC_detector_zhv3",
    "AnxForever/chinese-ai-detector-bert",
]


def download_all() -> None:
    from huggingface_hub import snapshot_download

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for model_id in MODELS:
        print(f"[download] Fetching {model_id} -> {CACHE_DIR}", flush=True)
        try:
            path = snapshot_download(repo_id=model_id)
            print(f"[ok] {model_id} -> {path}", flush=True)
        except Exception as e:
            print(f"[warn] Direct download failed for {model_id}: {e}", file=sys.stderr, flush=True)
            print(f"[retry] Retrying {model_id} via https://hf-mirror.com ...", flush=True)
            path = snapshot_download(repo_id=model_id, endpoint="https://hf-mirror.com")
            print(f"[ok] {model_id} (mirror) -> {path}", flush=True)


if __name__ == "__main__":
    download_all()
