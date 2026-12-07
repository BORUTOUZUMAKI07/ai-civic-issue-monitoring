# PU Code Hackathon 3.0 - PPT Content

> Max 4 slides. Use bullet points. Save as PDF.

---

## Slide 1: Basic details

| Field | Value |
| :--- | :--- |
| **Problem statement** | AI-Based Civic Issue Monitoring System |
| **Track** | Smart Energy Monitoring & Optimization System |

---

## Slide 2: Idea / solution

### Problem
- Civic issues (potholes, garbage, debris) are mostly found through complaints.
- Many issues stay unresolved because there is no automated detection or routing.
- Field teams do not get a clear priority view.

### Solution
- Mobile-friendly web app for field workers to capture geo-tagged issue photos.
- Image model classifies the issue (pothole, garbage, debris) and flags non-civic images.
- Geo-fencing maps the report to the correct ward.
- The system assigns work to engineers and tracks the issue until resolution.
- Engineers close an issue by uploading a resolution photo.

### Process flow
```
[Capture photo] -> [AI classification] -> [Ward mapping] -> [Engineer assignment] -> [Resolution photo] -> [Closed]
```

### Tech stack
| Layer | Technology |
| :--- | :--- |
| **Frontend** | Next.js 16, React, Tailwind CSS, shadcn/ui |
| **Backend** | FastAPI (Python) |
| **ML** | PyTorch, MobileNetV2, ONNX inference |
| **Data** | PostgreSQL, Redis, MongoDB |
| **MLOps** | DVC, DagsHub, MLflow, Prefect |
| **DevOps** | Docker, GitHub Actions CI/CD |

---

## Slide 3: Use cases and value

### Use cases
1. **Field survey:** Worker captures a civic issue photo during a city round.
2. **Auto classification:** The model predicts pothole, garbage, or debris.
3. **Ward routing:** GPS coordinates map the issue to the correct ward.
4. **Resolution tracking:** Engineer updates status and uploads an after photo.
5. **Admin view:** Dashboard shows open, assigned, and resolved issues.

### What makes it useful
- **Review queue:** Low-confidence or unclear reports go to admin review.
- **Drift monitoring:** Prefect checks model drift on a schedule.
- **MLOps workflow:** Data, experiments, and model artifacts are versioned.
- **Production setup:** Auth, RBAC, rate limits, CI checks, and containerized deploy.

---

## Slide 4: Dependencies and future scope

### Dependencies
- Internet connection for upload and inference.
- GPS/location quality for ward mapping.
- Good training data for model accuracy.

### Mitigation
- Manual map pin when GPS is missing.
- Human review for low-confidence predictions.
- Retraining pipeline when data drifts.

### Future scope
- Add more classes (streetlights, waterlogging, sewage).
- Citizen reporting portal.
- SMS/WhatsApp notifications.
- Ward-level analytics for municipal leadership.
