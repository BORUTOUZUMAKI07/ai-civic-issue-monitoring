# Demo Script

A short walkthrough of CivicPulse for the Vadodara Municipal Corporation.

## 1. Before the demo

1. Start the backend:
   ```bash
   pixi run start
   ```
2. Start the frontend:
   ```bash
   pixi run frontend
   ```
3. Check:
   - Frontend: http://localhost:3000
   - Backend API docs: http://localhost:8000/docs
   - Health: `Invoke-RestMethod http://localhost:8000/health` (should show `"database": true`)
4. Log in with a field-worker account (or create one from the Register page).

## 2. Demo flow

### Act 1: The problem (1 min)
- **Show:** Login page, then Dashboard.
- **Say:** "Civic issues like potholes, garbage, and debris are usually found only when someone complains. Many problems go unnoticed for days, and there is no clear way to prioritize or route them."

### Act 2: Dashboard (1 min)
- **Show:** Dashboard after login.
- **Say:** "Field workers capture issues on their phones. The system classifies the report, maps it to the right ward using GPS, and routes it to an engineer."
- **Point to:** KPI cards (Total Reports, In Progress, Assigned, Resolved), Issue Status chart, Issues by Category chart, and Top Wards.
- **Say:** "These numbers come from live issue data."

### Act 3: Reporting an issue (1.5 min)
- **Show:** Issues page, then click "Report an issue".
- **Action:** Upload a photo. GPS is read from the image first, then device location, then a manual map pin if needed.
- **Say:** "The report is classified and assigned to the correct ward."
- **Show:** The issue detail page.
- **Point to:** detected category, confidence, severity, similar reports, and the Actions panel.
- **Say:** "Similar past reports help engineers spot repeat problem areas."

### Act 4: Resolution (1 min)
- **Show:** The Actions panel on an open issue.
- **Say:** "An issue moves from assigned to in progress, then the engineer uploads a resolution photo to close it."
- **Show:** The timeline and the updated dashboard numbers.

### Act 5: MLOps (1 min)
- **Show:** DagsHub / GitHub repo.
- **Say:** "Datasets and models are versioned with DVC, experiments are tracked with MLflow on DagsHub, and Prefect runs scheduled drift checks. If real-world data shifts, we can retrain the model."
- **Close:** "That keeps the system reliable as conditions change. Thank you."

## 3. Tips

- Speak slowly and let each page load.
- Pause briefly between actions so updates are easy to see.
- If the Issues page shows "Offline", the live feed reconnects automatically.
- Use the Map page to show citywide coverage.

## 4. Q&A notes

- **How does classification work?** A MobileNetV2 image model classifies the photo into pothole, garbage, debris, or non-civic. A keyword fallback is used when image inference is unavailable. Low-confidence reports go to review.
- **How do you handle bad GPS?** If photo/device coordinates are missing, the field worker can drop a pin on the map. The ward is resolved from geo-fencing.
- **What makes this production-ready?** Hosted Postgres and Redis, Docker, CI/CD on GitHub Actions, DVC versioning, MLflow tracking, and scheduled drift monitoring.
