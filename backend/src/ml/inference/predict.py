from __future__ import annotations

import concurrent.futures
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.core.observability import record_ml_inference

logger = logging.getLogger(__name__)


def _find_app_root() -> Path:
    """Walk up from this file to the app root (dir containing the `src` package).

    Anchor stays valid across a local checkout (`backend/`) and the containerized
    `/app` layout regardless of how many ancestor directories separate them.
    """
    current = Path(__file__).resolve().parent
    while current != current.parent:
        if (current / "src").is_dir():
            return current
        current = current.parent
    return current.parent


APP_ROOT = _find_app_root()

# `configs` always lives alongside `src`. `models` is a sibling of the app root
# on the host (repo root) but a sibling of `src` in the container (`/app/models`).
CONFIGS_DIR = APP_ROOT / "configs"
MODELS_DIR = APP_ROOT / "models" if (APP_ROOT / "models").is_dir() else APP_ROOT.parent / "models"

ADAPTER_DIR = MODELS_DIR / "adapter"
ONNX_PATH = MODELS_DIR / "model.onnx"
CLASS_NAMES_PATH = CONFIGS_DIR / "class_names.json"


def _get_model_path() -> Path:
    from src.core.config import settings

    p = Path(settings.MODEL_PATH)
    if not p.is_absolute():
        p = MODELS_DIR / p.name
    return p


MODEL_PATH = _get_model_path()


def _load_class_names() -> list[str]:
    """Load class names from config file, falling back to hardcoded default."""
    if CLASS_NAMES_PATH.exists():
        with open(CLASS_NAMES_PATH) as f:
            names = json.load(f)
        if isinstance(names, list) and names:
            return names
    return ["debris", "garbage", "non_civic", "pothole"]


CLASS_NAMES = _load_class_names()

_model = None
# Deliberately untyped: this holds a `torch.device` when torch is importable
# and a plain `"cpu"` string when it is not (ONNX-only deploys), and torch is
# an optional dependency here. Annotating it `None` made both of those
# assignments look like violations.
_device: Any = None
_model_type = None
_session = None

# Guards the lazy loaders below. Inference runs in worker threads
# (asyncio.to_thread in the issues routes), so this is a *threading* lock with
# double-checked locking — NOT asyncio.Lock, which is not thread-safe. Without
# a lock, N concurrent first requests would all see `None`, all start loading,
# and spike memory (the thundering-herd race). Loading is idempotent after the
# first thread finishes, so the double-check makes later arrivals return the
# already-set global instead of reloading.
_MODEL_LOAD_LOCK = threading.Lock()


_DEVICE_LOCK = threading.Lock()


def _get_device():
    global _device
    if _device is not None:
        return _device
    with _DEVICE_LOCK:
        if _device is not None:
            return _device
        try:
            import torch

            _device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        except ImportError:  # pragma: no cover - torch unavailable (ONNX-only deploys)
            _device = "cpu"
    return _device


def _get_onnx_session():
    global _session, _model_type
    if _session is not None:
        return _session

    if not ONNX_PATH.exists():
        return None

    with _MODEL_LOAD_LOCK:
        if _session is not None:
            return _session
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.inter_op_num_threads = 2
            opts.intra_op_num_threads = 2
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            _session = ort.InferenceSession(str(ONNX_PATH), opts)
            _model_type = "onnx"
            logger.info("Loaded ONNX model from %s", ONNX_PATH)
        except Exception as e:
            logger.warning("Failed to load ONNX model: %s", e)
    return _session


def _get_torch_model():
    global _model, _model_type
    if _model is not None:
        return _model

    with _MODEL_LOAD_LOCK:
        if _model is not None:
            return _model

        import torch

        from src.ml.models.build_model import build_model, robust_load_state_dict

        device = _get_device()

        if ADAPTER_DIR.exists() and any(ADAPTER_DIR.iterdir()):
            logger.info("Loading PEFT adapter from %s", ADAPTER_DIR)
            from peft import PeftModel

            base_model = build_model(len(CLASS_NAMES))
            peft_model = PeftModel.from_pretrained(base_model, str(ADAPTER_DIR))
            _model = peft_model.merge_and_unload()
            _model_type = "peft_merged"
            logger.info("Loaded PEFT adapter and merged into base model")

        elif MODEL_PATH.exists():
            logger.info("Loading standard model from %s", MODEL_PATH)
            _model = build_model(len(CLASS_NAMES))
            state_dict = torch.load(str(MODEL_PATH), map_location=device, weights_only=True)
            robust_load_state_dict(_model, state_dict)
            _model_type = "pytorch"

        else:
            logger.warning("No model found — using pretrained ImageNet weights")
            _model = build_model(len(CLASS_NAMES))
            _model_type = "pretrained"

        _model.to(device)
        _model.eval()
        return _model


_transform = None
_TRANSFORM_LOCK = threading.Lock()


def _get_transform():
    global _transform
    if _transform is not None:
        return _transform
    with _TRANSFORM_LOCK:
        if _transform is not None:
            return _transform
        from torchvision import transforms

        _transform = transforms.Compose(
            [
                transforms.Resize((224, 224)),
                transforms.Lambda(lambda img: img.convert("RGB")),
                transforms.ToTensor(),
                transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
            ]
        )
    return _transform


def _preprocess(image: Image.Image) -> np.ndarray:
    """Convert PIL image to normalized numpy array for ONNX."""
    img = image.convert("RGB").resize((224, 224))
    arr = np.array(img, dtype=np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    arr = (arr - mean) / std
    arr = arr.transpose(2, 0, 1)
    return np.expand_dims(arr, axis=0)


def predict_issue(image: Image.Image) -> dict:
    """Run inference on an image.

    Prefers ONNX Runtime (faster on CPU), falls back to PyTorch.
    Logs prediction to MongoDB for drift detection.

    Returns {"label": str, "confidence": float, "probabilities": dict,
    "prediction_id": str}. The id is the correlation key written to the MongoDB
    ``predictions`` document and stored on the Issue, so admin review can attach
    a human label to the exact prediction the drift flow will score.
    """
    start_time = time.perf_counter()
    prediction_id = uuid.uuid4().hex
    session = _get_onnx_session()

    if session is not None:
        input_data = _preprocess(image)
        outputs = session.run(None, {"input": input_data})
        logits = outputs[0]

        exp_logits = np.exp(logits - np.max(logits, axis=1, keepdims=True))
        probs = exp_logits / np.sum(exp_logits, axis=1, keepdims=True)

        pred_idx = int(np.argmax(probs, axis=1)[0])
        confidence = float(probs[0][pred_idx])
        all_probs = {CLASS_NAMES[i]: round(float(probs[0][i]), 4) for i in range(len(CLASS_NAMES))}
        model_type = "onnx"
        model_path = str(ONNX_PATH)
    else:
        import torch

        model = _get_torch_model()
        device = _get_device()
        img_tensor = _get_transform()(image).unsqueeze(0).to(device)

        with torch.no_grad():
            outputs = model(img_tensor)
            probs = torch.softmax(outputs, dim=1)

        # Unpack to scalars rather than leaving a 1-element tensor in each.
        # The ONNX branch above already yields `int`/`float`, so the two
        # branches produced different types for the same variables — and the
        # `isinstance` guards at the call site existed purely to paper over
        # that. Normalising here makes the guard's fast path the only path.
        conf_tensor, idx_tensor = torch.max(probs, dim=1)
        confidence = float(conf_tensor[0].item())
        pred_idx = int(idx_tensor[0].item())
        all_probs = {CLASS_NAMES[i]: round(probs[0][i].item(), 4) for i in range(len(CLASS_NAMES))}
        model_type = _model_type or "pytorch"
        model_path = str(MODEL_PATH)

    elapsed_ms = (time.perf_counter() - start_time) * 1000
    label = CLASS_NAMES[pred_idx] if isinstance(pred_idx, int) else CLASS_NAMES[int(pred_idx)]
    model_name = f"mobilenet_v2_{model_type}"
    confidence_value = round(confidence, 4) if isinstance(confidence, float) else round(float(confidence), 4)

    result = {
        "prediction_id": prediction_id,
        "label": label,
        "confidence": confidence_value,
        "probabilities": all_probs,
        "model": model_name,
        "model_path": model_path,
        "adapter_path": str(ADAPTER_DIR) if ADAPTER_DIR.exists() else None,
        "inference_time_ms": round(elapsed_ms, 2),
    }

    # Inference telemetry is a no-op until OTLP metrics are wired; it never
    # gates the response. Latency is recorded in seconds (OTel convention).
    record_ml_inference(
        label=label,
        confidence=confidence_value,
        model=model_name,
        duration_seconds=elapsed_ms / 1000.0,
    )
    _log_prediction_for_drift(result)
    return result


def log_prediction_for_drift(result: dict) -> None:
    """Public seam for inference paths that bypass ``predict_issue`` (A/B).

    Keeping the write in one place means the drift flow sees the exact same
    document shape and id contract no matter which path served the request.
    """
    _log_prediction_for_drift(result)


_MONGO_CLIENT: "object | None" = None
_MONGO_LOCK = threading.Lock()

# Bounded pool for fire-and-forget drift logging. daemon threads would otherwise
# be created one-per-prediction, which does not scale under upload bursts.
_DRIFT_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="drift-log")


def _get_mongo_client():
    """Return a lazily-created, process-wide MongoClient (reused across predictions).

    A single client is shared instead of creating one per prediction, and the server
    selection timeout is kept short so an unreachable MongoDB never blocks inference.
    """
    global _MONGO_CLIENT
    if _MONGO_CLIENT is not None:
        return _MONGO_CLIENT
    with _MONGO_LOCK:
        if _MONGO_CLIENT is None:
            from pymongo import MongoClient

            from src.core.config import settings

            _MONGO_CLIENT = MongoClient(
                settings.MONGODB_URI,
                serverSelectionTimeoutMS=1500,
                connectTimeoutMS=1500,
            )
        return _MONGO_CLIENT


def _log_prediction_for_drift(result: dict):
    """Log prediction to MongoDB for drift detection (non-blocking, fire-and-forget)."""
    prediction_id = result.get("prediction_id") or uuid.uuid4().hex
    record = {
        # The string id is the correlation key. Admin review writes the human
        # label back to this same document via the Issue.prediction_id column;
        # without an explicit _id the two could never be joined reliably.
        "_id": prediction_id,
        "prediction_id": prediction_id,
        "predicted_label": result["label"],
        "confidence": result["confidence"],
        "probabilities": result["probabilities"],
        "model": result["model"],
        "inference_time_ms": result["inference_time_ms"],
        "actual_label": None,
        "labeled_at": None,
        "labeled_by": None,
        "created_at": datetime.now(timezone.utc),
    }

    def _write():
        try:
            client = _get_mongo_client()
            db = client[_get_mongo_db()]
            db["predictions"].insert_one(record)
        except Exception as e:
            logger.debug("Drift logging failed (non-fatal): %s", e)

    # Bound the fire-and-forget writers so a burst of predictions cannot spawn
    # an unbounded number of OS threads (one per prediction) under load.
    _DRIFT_EXECUTOR.submit(_write)


def _get_mongo_db():
    from src.core.config import settings

    return settings.MONGODB_DB


def get_model_info() -> dict:
    onnx_exists = ONNX_PATH.exists()
    onnx_size = ONNX_PATH.stat().st_size / 1024 / 1024 if onnx_exists else 0

    adapter_exists = ADAPTER_DIR.exists() and any(ADAPTER_DIR.iterdir())
    adapter_size = 0
    if adapter_exists:
        adapter_size = sum(f.stat().st_size for f in ADAPTER_DIR.rglob("*") if f.is_file())

    return {
        "model_path": str(MODEL_PATH),
        "model_exists": MODEL_PATH.exists(),
        "model_size_mb": round(MODEL_PATH.stat().st_size / 1024 / 1024, 2) if MODEL_PATH.exists() else 0,
        "onnx_path": str(ONNX_PATH),
        "onnx_exists": onnx_exists,
        "onnx_size_mb": round(onnx_size, 2),
        "model_type": _model_type or "not_loaded",
        "adapter_exists": adapter_exists,
        "adapter_size_mb": round(adapter_size / 1024 / 1024, 2) if adapter_size else 0,
        "classes": CLASS_NAMES,
        "num_classes": len(CLASS_NAMES),
        "device": str(_get_device()),
    }


def warmup_model() -> None:
    """Preload the model so the first /issues/upload never pays the load cost
    (or races another request that is loading).

    Called once at startup from the FastAPI lifespan, in a worker thread (the
    load is sync/CPU-bound). Fail-open: when no on-disk artifact is present we
    deliberately *skip* rather than download pretrained ImageNet weights at
    boot — the lazy path in ``predict_issue`` keeps working unchanged and the
    pretrained fallback still only happens on a real first request.
    """
    if ONNX_PATH.exists():
        try:
            if _get_onnx_session() is not None:
                logger.info("Model warmup complete: onnx:%s", ONNX_PATH.name)
                return
        except Exception as e:
            logger.warning("Model warmup (ONNX) failed: %s", e)

    has_torch_artifact = (ADAPTER_DIR.exists() and any(ADAPTER_DIR.iterdir())) or MODEL_PATH.exists()
    if has_torch_artifact:
        try:
            if _get_torch_model() is not None:
                logger.info("Model warmup complete: pytorch artifact (%s)", _model_type)
                return
        except Exception as e:
            logger.warning("Model warmup (PyTorch) failed: %s", e)

    logger.info("No loadable model artifact at startup; first request will load it (or use pretrained fallback)")
