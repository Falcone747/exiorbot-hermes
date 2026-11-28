#!/usr/bin/env python3
"""Restore/push Hermes memory to a private Hugging Face dataset. Never logs secrets."""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

DATA = Path(os.environ.get("HERMES_HOME", "/opt/data"))
REPO = os.environ.get("HF_MEMORY_REPO", "exior-guillaume/exiorbot-memory")
TOKEN = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")

SYNC_DIRS = ("memories", "sessions")
SYNC_FILES = ("SOUL.md",)  # persona; no .env

STOP = False


def log(msg: str) -> None:
    print(f"[memory-sync] {msg}", flush=True)


def _token() -> str:
    if not TOKEN:
        raise SystemExit("HF_TOKEN missing")
    return TOKEN


def staging_from_data(dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for name in SYNC_DIRS:
        src = DATA / name
        if not src.exists():
            continue
        target = dest / name
        if target.exists():
            shutil.rmtree(target)
        def ignore(dirpath, names):
            return [x for x in names if x.endswith((".lock", "-shm", "-wal", ".tmp")) or x.startswith(".")]
        shutil.copytree(src, target, ignore=ignore)
        n += 1
    for name in SYNC_FILES:
        src = DATA / name
        if src.is_file() and src.stat().st_size:
            shutil.copy2(src, dest / name)
            n += 1
    return n


def restore() -> None:
    from huggingface_hub import snapshot_download, hf_hub_download
    from huggingface_hub.utils import RepositoryNotFoundError, EntryNotFoundError, HfHubHTTPError

    dest_tmp = Path(tempfile.mkdtemp(prefix="exior-mem-"))
    try:
        try:
            snapshot_download(
                repo_id=REPO,
                repo_type="dataset",
                token=_token(),
                local_dir=str(dest_tmp),
                allow_patterns=["memories/**", "sessions/**", "SOUL.md", "USER.md", "MEMORY.md"],
            )
        except (RepositoryNotFoundError, HfHubHTTPError) as e:
            log(f"restore: nothing to download ({type(e).__name__})")
            return
        # copy into DATA without deleting existing newer? startup disk is empty
        for name in SYNC_DIRS:
            src = dest_tmp / name
            if src.exists():
                target = DATA / name
                target.mkdir(parents=True, exist_ok=True)
                for p in src.rglob("*"):
                    if p.is_file() and not p.name.endswith((".lock", "-shm", "-wal")):
                        rel = p.relative_to(src)
                        out = target / rel
                        out.parent.mkdir(parents=True, exist_ok=True)
                        if not out.exists():
                            shutil.copy2(p, out)
        for name in SYNC_FILES:
            src = dest_tmp / name
            if src.is_file() and not (DATA / name).exists():
                shutil.copy2(src, DATA / name)
        log("restore done")
    finally:
        shutil.rmtree(dest_tmp, ignore_errors=True)


def push() -> None:
    from huggingface_hub import HfApi
    from huggingface_hub.utils import HfHubHTTPError

    stage = Path(tempfile.mkdtemp(prefix="exior-push-"))
    try:
        n = staging_from_data(stage)
        if n == 0:
            log("push: nothing to upload")
            return
        # marker so the repo is never empty
        (stage / "README.md").write_text(
            "---\nlicense: other\n---\n\nPrivate memory snapshot for EXIORBOT. Do not share.\n"
        )
        api = HfApi(token=_token())
        api.upload_folder(
            repo_id=REPO,
            repo_type="dataset",
            folder_path=str(stage),
            commit_message="exiorbot memory snapshot",
            ignore_patterns=["*.lock", "*-shm", "*-wal", ".git*", ".cache/**"],
        )
        log("push done")
    except HfHubHTTPError as e:
        log(f"push failed ({type(e).__name__})")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--interval", type=int, default=120)
    args = parser.parse_args()

    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "logs").mkdir(parents=True, exist_ok=True)

    def handle(sig, frame):
        global STOP
        STOP = True
        try:
            push()
        finally:
            sys.exit(0)

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)

    if args.restore:
        restore()
        return 0
    if args.push:
        push()
        return 0
    if args.loop:
        # first push after the agent has had a moment to start
        time.sleep(20)
        while not STOP:
            push()
            for _ in range(max(args.interval, 30)):
                if STOP:
                    break
                time.sleep(1)
        push()
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
