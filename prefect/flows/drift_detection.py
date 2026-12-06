"""Drift detection flow: fetch recent predictions, write a drift report.

Monitors:
  - Confidence score distribution (mean, std)
  - Class distribution (predicted label frequencies)
  - Prediction entropy (model uncertainty across classes)

Baselines are computed from the first batch of predictions stored in
``drift_baselines`` (bootstrapped on first run) instead of hardcoded.

Alerts via Slack webhook and/or Gmail API (HTTPS) email when drift is detected.
On HIGH drift, emits ``civicpulse.drift.high`` so the retrain automation
can pick it up.

Schedule: daily 02:00 UTC.
"""
from __future__ import annotations

import base64
import math
import os
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import requests
from prefect import flow, get_run_logger, task

from connections import get_mongo_uri

MONGO_DB = "civicpulse_analytics"

# ── Thresholds ──────────────────────────────────────────────────────────
CONF_MEAN_DRIFT_WARN = 0.15      # 15 % relative drift → medium
CONF_MEAN_DRIFT_HIGH = 0.30      # 30 % → high
CONF_STD_DRIFT_WARN = 0.25
CONF_STD_DRIFT_HIGH = 0.50
CLASS_JS_WARN = 0.05             # Jensen-Shannon divergence warn
CLASS_JS_HIGH = 0.15             # JS high
ENTROPY_DRIFT_WARN = 0.15        # relative entropy change warn
ENTROPY_DRIFT_HIGH = 0.30        # relative entropy change high

MIN_SAMPLES = 10


# ── Baseline helpers ────────────────────────────────────────────────────

def _js_divergence(p: dict[str, float], q: dict[str, float]) -> float:
    """Jensen-Shannon divergence between two discrete distributions."""
    all_keys = set(p) | set(q)
    m = {}
    for k in all_keys:
        m[k] = 0.5 * (p.get(k, 0.0) + q.get(k, 0.0))

    def _kl(a: dict[str, float], b: dict[str, float]) -> float:
        s = 0.0
        for k in set(a) | set(b):
            av, bv = a.get(k, 0.0), b.get(k, 0.0)
            if av > 0 and bv > 0:
                s += av * math.log(av / bv)
        return s

    return 0.5 * _kl(p, m) + 0.5 * _kl(q, m)


def _entropy(dist: dict[str, float]) -> float:
    """Shannon entropy of a discrete distribution."""
    return -sum(v * math.log(v) for v in dist.values() if v > 0)


@task
def get_or_create_baselines(uri: str, current_model: str | None = None) -> dict | None:
    """Load stored baselines, refreshing them when the served model changes.

    The baseline is only meaningful for the model that produced it: comparing a
    newly deployed model's confidence/class distribution against its
    predecessor's baseline reports drift for the deployment itself, not for the
    data. So the baseline carries the model name and is rebuilt from that
    model's earliest predictions when the name differs.

    Returns None (instead of raising) when there is not enough prediction data
    yet, so the drift flow can exit cleanly rather than burning compute on a
    pointless retry that cannot succeed until more predictions arrive.
    """
    from pymongo import MongoClient

    logger = get_run_logger()
    with MongoClient(uri) as client:
        db = client[MONGO_DB]
        stored = db["drift_baselines"].find_one({"_id": "current"})

        model = current_model or _current_model(db)
        if stored and (not model or stored.get("model") == model):
            return stored

        if stored and model and stored.get("model") != model:
            logger.info(
                "Served model changed (%s -> %s); rebuilding the drift baseline.",
                stored.get("model"),
                model,
            )

        # Bootstrap: use the earliest 200 predictions from the current model as
        # the baseline period. Restricting by model keeps an old deployment's
        # predictions out of the new model's baseline.
        query = {"model": model} if model else {}
        bootstrap = list(
            db["predictions"].find(
                query,
                {"_id": 0, "predicted_label": 1, "confidence": 1},
            )
            .sort("created_at", 1)
            .limit(200)
        )
        if len(bootstrap) < MIN_SAMPLES:
            logger.info(
                "Not enough predictions to bootstrap baselines "
                "(%d/%d). Skipping drift detection until more data arrives.",
                len(bootstrap),
                MIN_SAMPLES,
            )
            return None

        confs = [p["confidence"] for p in bootstrap if p.get("confidence") is not None]
        labels = [p["predicted_label"] for p in bootstrap if p.get("predicted_label")]
        total = len(labels) if labels else 1
        class_dist = {k: v / total for k, v in Counter(labels).items()}

        baselines = {
            "_id": "current",
            "model": model,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "sample_count": len(confs),
            "mean_confidence": round(statistics.mean(confs), 4),
            "std_confidence": round(statistics.pstdev(confs), 4),
            "class_distribution": class_dist,
            "entropy": round(_entropy(class_dist), 4),
        }
        db["drift_baselines"].update_one(
            {"_id": "current"}, {"$set": baselines}, upsert=True
        )
        return baselines


def _current_model(db) -> str | None:
    """Name of the model on the most recent prediction (None when empty)."""
    latest = db["predictions"].find_one({}, {"_id": 0, "model": 1}, sort=[("created_at", -1)])
    return (latest or {}).get("model")


# ── Data fetching ───────────────────────────────────────────────────────

@task
def fetch_recent_predictions(uri: str, days: int = 7) -> list[dict]:
    from pymongo import MongoClient

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    with MongoClient(uri) as client:
        return list(
            client[MONGO_DB]["predictions"].find(
                {"created_at": {"$gte": cutoff}},
                {"_id": 0, "predicted_label": 1, "confidence": 1, "actual_label": 1, "model": 1},
            )
        )


# ── Core detection ──────────────────────────────────────────────────────

@task
def detect_drift(uri: str, predictions: list[dict], baselines: dict) -> dict | None:
    from pymongo import MongoClient

    logger = get_run_logger()

    if not predictions:
        logger.info("No predictions found, skipping drift detection")
        return None

    confidences = [p["confidence"] for p in predictions if p.get("confidence") is not None]
    labels = [p["predicted_label"] for p in predictions if p.get("predicted_label")]

    if len(confidences) < MIN_SAMPLES:
        logger.info("Not enough data for drift detection (%d samples)", len(confidences))
        return None

    # ── 1. Confidence score drift ───────────────────────────────────
    mean_conf = statistics.mean(confidences)
    std_conf = statistics.pstdev(confidences)
    base_mean = baselines["mean_confidence"]
    base_std = baselines["std_confidence"]

    mean_drift = abs(mean_conf - base_mean) / base_mean if base_mean else 0
    std_drift = abs(std_conf - base_std) / base_std if base_std else 0

    # ── 2. Class distribution drift (Jensen-Shannon divergence) ─────
    total = len(labels) if labels else 1
    current_dist = {k: v / total for k, v in Counter(labels).items()}
    base_dist = baselines.get("class_distribution", {})
    js_class = _js_divergence(current_dist, base_dist) if base_dist else 0

    # ── 3. Prediction entropy drift ─────────────────────────────────
    current_entropy = _entropy(current_dist) if current_dist else 0
    base_entropy = baselines.get("entropy", 0)
    entropy_drift = (
        abs(current_entropy - base_entropy) / base_entropy if base_entropy else 0
    )

    # ── Aggregate severity ──────────────────────────────────────────
    scores = [mean_drift, std_drift, js_class / CLASS_JS_WARN, entropy_drift / ENTROPY_DRIFT_WARN]
    max_norm = max(scores)

    if max_norm >= 2.0 or mean_drift > CONF_MEAN_DRIFT_HIGH or js_class > CLASS_JS_HIGH:
        severity = "high"
    elif max_norm >= 1.0 or mean_drift > CONF_MEAN_DRIFT_WARN or js_class > CLASS_JS_WARN:
        severity = "medium"
    else:
        severity = "low"

    drift_detected = severity in ("medium", "high")

    # ── 4. Ground-truth accuracy (admin-reviewed predictions) ───────
    # Only predictions an admin reviewed carry actual_label, so this is a
    # sampled (not population) accuracy. It is the one metric that says whether
    # the served model is still *right*, not merely still confident.
    labelled = [p for p in predictions if p.get("actual_label") and p.get("predicted_label")]
    labelled_count = len(labelled)
    accuracy = (
        sum(1 for p in labelled if p["actual_label"] == p["predicted_label"]) / labelled_count
        if labelled_count
        else None
    )
    model_counts = Counter(p["model"] for p in predictions if p.get("model"))
    served_model = model_counts.most_common(1)[0][0] if model_counts else baselines.get("model")

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sample_count": len(confidences),
        # model identity: a baseline belongs to the model that produced it
        "model": served_model,
        "baseline_model": baselines.get("model"),
        # confidence metrics
        "mean_confidence": round(mean_conf, 4),
        "std_confidence": round(std_conf, 4),
        "mean_drift_pct": round(mean_drift * 100, 2),
        "std_drift_pct": round(std_drift * 100, 2),
        # class distribution metrics
        "class_distribution": current_dist,
        "js_divergence": round(js_class, 4),
        # entropy metrics
        "current_entropy": round(current_entropy, 4),
        "entropy_drift_pct": round(entropy_drift * 100, 2),
        # ground truth
        "labelled_count": labelled_count,
        "ground_truth_accuracy": round(accuracy, 4) if accuracy is not None else None,
        # aggregate
        "drift_detected": drift_detected,
        "severity": severity,
    }

    with MongoClient(uri) as client:
        client[MONGO_DB]["drift_reports"].insert_one(report)
    if drift_detected and severity == "high":
        logger.warning(
            "HIGH drift detected! conf_mean: %.2f%%, JS class: %.4f, entropy: %.2f%%",
            mean_drift * 100,
            js_class,
            entropy_drift * 100,
        )
    logger.info("Drift report: %s", {k: v for k, v in report.items() if k != "class_distribution"})
    return report


# ── Alerting ────────────────────────────────────────────────────────────

@task
def send_alerts(report: dict) -> None:
    logger = get_run_logger()
    severity = report.get("severity", "low")
    if severity == "low":
        return

    title = f"🚨 CivicPulse Drift Alert — {severity.upper()}"
    body_lines = [
        f"Severity: {severity.upper()}",
        f"Model: {report.get('model')} (baseline {report.get('baseline_model')})",
        f"Sample count: {report['sample_count']}",
        f"Mean confidence: {report['mean_confidence']:.4f} (drift {report['mean_drift_pct']:.1f}%)",
        f"Std confidence: {report['std_confidence']:.4f} (drift {report['std_drift_pct']:.1f}%)",
        f"JS divergence (class dist): {report['js_divergence']:.4f}",
        f"Entropy drift: {report['entropy_drift_pct']:.1f}%",
        f"Class distribution: {report.get('class_distribution', {})}",
        f"Timestamp: {report['timestamp']}",
    ]
    if report.get("ground_truth_accuracy") is not None:
        body_lines.insert(
            2,
            f"Ground-truth accuracy: {report['ground_truth_accuracy']:.4f} "
            f"({report.get('labelled_count', 0)} labelled)",
        )
    body = "\n".join(body_lines)

    # ── Slack ───────────────────────────────────────────────────────
    slack_url = os.getenv("SLACK_WEBHOOK_URL", "")
    if slack_url:
        try:
            requests.post(
                slack_url,
                json={"text": f"*{title}*\n```{body}```"},
                timeout=10,
            )
            logger.info("Slack alert sent")
        except Exception as exc:
            logger.warning("Slack alert failed: %s", exc)

    # ── Email (Gmail API over HTTPS) ────────────────────────────────
    # Prefect Cloud is not on Render Free, but SMTP is removed everywhere so
    # there is only one mail path to configure and audit.
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    refresh_token = os.getenv("GMAIL_REFRESH_TOKEN", "")
    sender = os.getenv("GMAIL_FROM", "")
    alert_to = os.getenv("ALERT_EMAIL_TO", "")

    if client_id and client_secret and refresh_token and sender and alert_to:
        try:
            token_response = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=15,
            )
            token_response.raise_for_status()
            access_token = token_response.json().get("access_token")
            if not access_token:
                raise RuntimeError("missing Gmail access token")

            message = EmailMessage()
            message["Subject"] = title
            message["From"] = sender
            message["To"] = alert_to
            message.set_content(body)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")

            send_response = requests.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"raw": raw},
                timeout=15,
            )
            send_response.raise_for_status()
            logger.info("Email alert sent")
        except Exception:
            # Never echo addresses, tokens, or provider exception text.
            logger.warning("Email alert failed")


# ── Auto-retrain trigger ────────────────────────────────────────────────

@task
def maybe_trigger_retrain(report: dict) -> None:
    """Emit event to trigger retrain on HIGH drift."""
    if report.get("severity") != "high":
        return

    from prefect.events import emit_event

    logger = get_run_logger()
    emit_event(
        event="civicpulse.drift.high",
        resource={
            "prefect.resource.id": "civicpulse.drift",
            "prefect.resource.name": "drift-detection",
        },
        payload={
            "severity": "high",
            "mean_drift_pct": report.get("mean_drift_pct", 0),
            "js_divergence": report.get("js_divergence", 0),
            "ground_truth_accuracy": report.get("ground_truth_accuracy"),
            "model": report.get("model"),
        },
    )
    logger.warning("Emitted civicpulse.drift.high — retrain automation should pick this up")


# ── Flow ────────────────────────────────────────────────────────────────

@flow(
    name="drift-detection",
    description="Detect ML model drift: confidence, class distribution, and entropy",
    log_prints=True,
)
def drift_detection_flow() -> dict | None:
    uri = get_mongo_uri()
    baselines = get_or_create_baselines(uri)
    if baselines is None:
        logger = get_run_logger()
        logger.info("Skipping drift detection: not enough prediction data yet.")
        return None
    predictions = fetch_recent_predictions(uri)
    report = detect_drift(uri, predictions, baselines)
    if report and report.get("drift_detected"):
        send_alerts(report)
        maybe_trigger_retrain(report)
    return report
