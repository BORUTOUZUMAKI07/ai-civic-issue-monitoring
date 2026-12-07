#!/usr/bin/env python3
"""
Phase 4: Export reviewed uploads with AI pre-sort.

Two-pass process:
  Pass 1 — Admin-labeled photos go straight into class folders.
  Pass 2 — Unlabeled photos get a best-guess from the text classifier,
           sorted into "maybe_{label}/" folders for fast human review.

Usage:
    cd backend
    python scripts/export_reviewed_uploads.py
    python scripts/export_reviewed_uploads.py --dry-run       # preview only
    python scripts/export_reviewed_uploads.py --include-rejected

Output:
    data/reviewed/
      pothole/                  ← admin-labeled, ready for retrain
      non_civic/                ← admin-confirmed rejects (model reject class)
      maybe_pothole/            ← AI-guessed, human confirms
      unsure/                   ← no description or unknown legacy label
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import shutil
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "reviewed"

# Must stay aligned with `configs/class_names.json`: these are the only folder
# names the trainer accepts. The text fallback intentionally never guesses the
# `non_civic` reject class.
CIVIC_KEYWORDS: dict[str, list[str]] = {
    "pothole": ["pothole", "road damage", "road crack", "broken road", "asphalt", "road repair"],
    "garbage": ["garbage", "waste", "trash", "rubbish", "dump", "litter"],
    "debris": ["debris", "rubble", "construction waste", "illegal construction", "encroach"],
}

# Values written to `human_label` by older review flows used a 7-class
# vocabulary. Fold the ones that still have a canonical home; anything absent
# here (broken_streetlight, waterlogging, sewage) goes to `unsure` rather than
# creating a folder the model cannot learn.
HUMAN_LABEL_ALIASES: dict[str, str] = {
    "pothole": "pothole",
    "road_damage": "pothole",
    "garbage": "garbage",
    "trash": "garbage",
    "debris": "debris",
    "construction": "debris",
    "illegal_construction": "debris",
    "non_civic": "non_civic",
    "noncivic": "non_civic",
}


def canonical_human_label(raw: str | None) -> str | None:
    """Map a stored human label onto a trainable class folder."""
    if not raw:
        return None
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    return HUMAN_LABEL_ALIASES.get(key)


def guess_label_from_description(description: str) -> str | None:
    """Best-guess label from text description using keyword matching."""
    if not description:
        return None

    desc_lower = description.lower()
    best_label = None
    best_score = 0

    for label, keywords in CIVIC_KEYWORDS.items():
        score = sum(1 for kw in keywords if kw in desc_lower)
        if score > best_score:
            best_score = score
            best_label = label

    return best_label if best_score > 0 else None


async def copy_image(image_url: str, dest_dir: Path, dry_run: bool) -> bool:
    """Copy an image from local uploads or object storage to ``dest_dir``."""
    if not image_url:
        return False

    src = PROJECT_ROOT.parent / image_url.lstrip("/")
    if not src.exists():
        src = PROJECT_ROOT / image_url.lstrip("/")
    if src.exists():
        dest = dest_dir / src.name
        if dest.exists():
            return True
        if not dry_run:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        return True

    # Production stores uploads in an S3-compatible bucket, so the historical
    # filesystem lookup above cannot find them. Go through the same bounded
    # storage reader the API uses — never buffer an untrusted whole object.
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.core.storage import UploadNotFoundError, get_upload_bounded, object_key
    from src.shared.uploads import MAX_UPLOAD_BYTES

    try:
        content = await get_upload_bounded(image_url)
    except UploadNotFoundError:
        return False
    except Exception as exc:
        logger.warning("Could not read %s from object storage: %s", image_url, exc)
        return False

    if not content or len(content) > MAX_UPLOAD_BYTES:
        logger.warning("Skipping missing or oversized object: %s", image_url)
        return False

    dest = dest_dir / Path(object_key(image_url)).name
    if dest.exists():
        return True
    if not dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    return True


async def main() -> None:
    parser = argparse.ArgumentParser(description="Export and pre-sort reviewed uploads")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--include-rejected", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true", help="Preview without copying files")
    args = parser.parse_args()

    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

    from pymongo import MongoClient

    from src.core.config import settings

    client = MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DB]
    col = db["rejected_uploads"]

    query: dict = {}
    if not args.include_rejected:
        query["action_taken"] = "overridden_approved"

    cursor = col.find(query).sort("created_at", -1)
    if args.limit:
        cursor = cursor.limit(args.limit)

    stats: dict[str, int] = {}
    total = 0

    for doc in cursor:
        total += 1
        image_url = doc.get("image_url", "")
        human_label = doc.get("human_label")
        description = doc.get("description", "")

        if human_label:
            # Pass 1: admin already labeled → confirmed class folder. Unknown
            # legacy labels must not become unsupported training folders.
            canonical = canonical_human_label(human_label)
            if canonical is None:
                logger.warning("Unknown human label %r; exporting to unsure", human_label)
                canonical = "unsure"
            target = args.output / canonical
            await copy_image(image_url, target, args.dry_run)
            stats[canonical] = stats.get(canonical, 0) + 1
        else:
            # Pass 2: no label → AI pre-sort
            guessed = guess_label_from_description(description)
            if guessed:
                target = args.output / f"maybe_{guessed}"
                await copy_image(image_url, target, args.dry_run)
                stats[f"maybe_{guessed}"] = stats.get(f"maybe_{guessed}", 0) + 1
            else:
                target = args.output / "unsure"
                await copy_image(image_url, target, args.dry_run)
                stats["unsure"] = stats.get("unsure", 0) + 1

    client.close()

    mode = "DRY RUN" if args.dry_run else "EXPORTED"
    logger.info("[%s] %d documents processed → %s", mode, total, args.output)

    confirmed = {k: v for k, v in stats.items() if not k.startswith("maybe_") and k != "unsure"}
    guessed = {k: v for k, v in stats.items() if k.startswith("maybe_")}
    unsure = stats.get("unsure", 0)

    if confirmed:
        logger.info("\nConfirmed (ready for retrain):")
        for k, v in sorted(confirmed.items()):
            logger.info("  %s: %d", k, v)

    if guessed:
        logger.info("\nAI pre-sorted (review to confirm):")
        for k, v in sorted(guessed.items()):
            logger.info("  %s: %d", k, v)

    if unsure:
        logger.info("\nUnsure (no text signal — check manually): %d", unsure)

    logger.info(
        "\nNext step: open '%s' and confirm the maybe_* folders.",
        args.output,
    )


if __name__ == "__main__":
    asyncio.run(main())
