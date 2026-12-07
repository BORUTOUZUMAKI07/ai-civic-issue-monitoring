# CivicPulse Interview Prep

Short, practical notes for explaining the project clearly in interviews.

## Resume bullets (pick 3-4 you can demo)

- Built CivicPulse, a full-stack civic-issue platform (Next.js 16 PWA + FastAPI) for geo-tagged reporting of potholes/garbage/debris, with ward routing, engineer assignment, and resolution tracking.
- Implemented an ML classification flow with MobileNetV2 (`pothole`/`garbage`/`debris` + `non_civic` reject class), ONNX inference, and a confidence-based admin review queue; versioned data/models with DVC/MLflow and scheduled drift checks with Prefect.
- Hardened the backend with JWT auth (2FA/OAuth), RBAC, rate limiting, request-size limits, idempotent writes, and PostgreSQL/Redis/Mongo-backed services.
- Built CI/CD with GitHub Actions (lint, typecheck, tests, security, integration, E2E/load checks) and CI-gated deploys to Vercel/Render, with post-deploy smoke verification.

## 60-second pitch

"CivicPulse is a web platform for municipal field teams to report civic issues like potholes, garbage, and debris. A worker uploads a geo-tagged photo, the backend classifies it with a MobileNetV2 model, maps it to the right ward, and routes it to an engineer. Low-confidence or non-civic images go to a review queue. I built the full stack: a Next.js PWA frontend, a FastAPI backend, and Postgres/Redis/Mongo for data and runtime services. I also added production pieces like 2FA/RBAC, CI-gated deploys to Vercel/Render, and ML monitoring with drift detection and a retrain workflow."

## 2-minute demo flow

Use `DEMO_SCRIPT.md` for the full script. Keep the demo to:
1. Landing/login -> dashboard (live issue stats).
2. Report an issue (photo + location) -> show classification, ward, and status.
3. Issue detail -> assignment/status/timeline and resolution photo.
4. Admin view -> review queue / users / engineers.
5. Mention CI/CD + drift monitoring (show GitHub Actions / README diagram).

## Core topics to own

### 1. Architecture / request flow
- Frontend: Next.js 16 (App Router) PWA.
- Backend: FastAPI (Python) with PostgreSQL, Redis, MongoDB.
- Flow: report form -> API validates/stores image -> classifier predicts label/confidence -> ward is resolved from coordinates -> issue is created/routed -> dashboard/detail pages track status to resolution.
- Be ready to explain where a request enters, how auth is checked, and how the response reaches the UI.

### 2. ML decision + safety
- Classes: `pothole`, `garbage`, `debris`, plus `non_civic` (reject irrelevant images).
- Low-confidence predictions are routed to review instead of being trusted blindly.
- Inference uses the trained model (ONNX path supported for serving).
- Data/model lifecycle: DVC for data/model artifacts, MLflow for tracking, Prefect for drift detection and retrain flow.

### 3. Auth and security tradeoffs
- JWT auth with 2FA and OAuth support.
- RBAC roles (field worker / engineer / admin / super admin) control access.
- Rate limiting, request body/size limits, and idempotent writes reduce abuse and duplicate side effects.
- Secrets stay in environment variables; no secrets in code or commits.

### 4. A real bug/tradeoff (pick one)

**Option A: Render cold start / smoke flake**
- Symptom: the first request to a free Render service can be slow or fail.
- Root cause: cold start on idle services.
- Fix: warm the health endpoint before smoke and keep smoke as a real post-deploy check.
- Verification: deployed smoke passes after warm-up.

**Option B: Taxonomy drift across layers**
- Symptom: model labels, backend enums, and frontend labels could drift apart.
- Root cause: issue types were represented in multiple places.
- Fix: made the class set canonical (`pothole`, `garbage`, `debris`, plus model-only `non_civic`) and added guards/tests.
- Verification: tests and CI pass; UI shows only the canonical labels.

### 5. What I would improve at 10x scale
- Move upload/classification to a background queue/worker so requests return fast.
- Add SLO alerts for latency, error rate, and confidence/model drift.
- Improve assignment rules (SLA, workload, skills) and add offline-first field capture sync.
- Add stricter model evaluation/promotion gates before serving a new model.

## Common questions

**Did you build this yourself or use AI?**  
"I used AI as a tool for scaffolding and cleanup, but I made the design decisions, verified changes with tests/CI, and I can walk through the code and tradeoffs."

**Why this stack?**  
"Next.js is a good fit for a fast PWA UI. FastAPI fits Python APIs and the ML stack. Postgres/Redis/Mongo cover core data, caching/rate-limits, and document-style telemetry."

**How do you prevent bad AI-generated code?**  
"Small scoped changes, lint/typecheck/tests, review against real behavior, and CI/deploy gates."

**What is not done yet?**  
"Richer end-to-end coverage, more polished offline sync, and tighter automated model-promotion/eval gates."
