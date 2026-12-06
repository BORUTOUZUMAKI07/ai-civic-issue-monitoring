"""Attach the admin's human label to the ML prediction it reviewed.

The vision model writes one ``predictions`` document per inference to MongoDB
(keyed by ``prediction_id``) and the Issue row stores the same id. Admin review
is the only source of ground truth, so this is the write-back that makes the
drift flow's accuracy metric possible.

Deliberately fail-open: analytics storage being unreachable must never fail an
admin review or leave an issue half-mutated. The caller runs this off the event
loop (``asyncio.to_thread``) because the pymongo client is synchronous.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def record_actual_label(prediction_id: str | None, actual_label: str, labeled_by: int | None = None) -> bool:
    """Set ``actual_label`` on the prediction document. Returns whether it matched.

    Returns ``False`` (never raises) when there is no id, pymongo is absent, or
    MongoDB is unreachable. ``actual_label`` is one of the model's class names
    (``pothole``/``garbage``/``debris``/``non_civic``).
    """
    if not prediction_id:
        return False

    try:
        from pymongo import MongoClient

        from src.core.config import settings

        client: Any = MongoClient(
            settings.MONGODB_URI,
            serverSelectionTimeoutMS=1500,
            connectTimeoutMS=1500,
        )
        try:
            result = client[settings.MONGODB_DB]["predictions"].update_one(
                {"_id": prediction_id},
                {
                    "$set": {
                        "actual_label": actual_label,
                        "labeled_at": datetime.now(timezone.utc),
                        "labeled_by": labeled_by,
                    }
                },
            )
        finally:
            client.close()
        return bool(result.matched_count)
    except Exception:  # noqa: BLE001 - feedback is best-effort by design
        # Never echo connection details or provider exception text.
        logger.warning("Could not record ML feedback for prediction %s (non-fatal)", prediction_id)
        return False
