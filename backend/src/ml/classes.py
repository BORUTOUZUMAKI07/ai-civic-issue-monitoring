"""Single source of truth for the trained image model's class names.

``configs/class_names.json`` is written by the training pipeline and read by
inference. Training, A/B testing, ONNX export and the deployed predictor all
import this list so they cannot drift apart (the order is the output index
order of the model).
"""

from __future__ import annotations

import json
from pathlib import Path

# ``classes.py`` always lives at ``<app root>/src/ml/classes.py``, and
# ``configs`` is a sibling of ``src``: ``backend/configs`` on the host and
# ``/app/configs`` in the container.
CONFIGS_DIR = Path(__file__).resolve().parent.parent.parent / "configs"
CLASS_NAMES_PATH = CONFIGS_DIR / "class_names.json"

# Used only when the config file is absent (e.g. a stripped-down test image).
FALLBACK_CLASS_NAMES = ["debris", "garbage", "non_civic", "pothole"]


def load_class_names(path: Path = CLASS_NAMES_PATH) -> list[str]:
    """Load the class list from JSON, falling back to the known default."""
    if path.exists():
        names = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(names, list) and names and all(isinstance(n, str) for n in names):
            return names
    return list(FALLBACK_CLASS_NAMES)


CLASS_NAMES = load_class_names()
