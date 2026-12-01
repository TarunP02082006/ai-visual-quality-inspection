# AI Visual Quality Inspection System

A production-grade Django web application designed for screening product images for visible defects using the frozen computer vision classifier `BIT-PLATE-CV-1.0`.

---

## 1. System Overview & Tech Stack

- **Target Product**: `P-PLATE01` ("Demonstration metal plate")
- **Classes**: `Normal` (Class 0) and `Defective` (Class 1)
- **Frontend**: HTML5, CSS3, JavaScript (Vanilla ES6), Bootstrap 5.3
- **Typography**: Inter (Google Fonts) with system sans-serif fallback, tabular numerals for confidence metrics
- **Backend**: Django 5.1 & Django REST Framework (DRF)
- **Database**: PostgreSQL 18 (credentials loaded strictly via environment variables)
- **Asynchronous Processing**: Celery 5.4 + Redis (Memurai on Windows port 6379)
- **Computer Vision Model**: Frozen reference feature extraction and logistic regression (`Model/inference.py` and `Model/classifier.npz`)
- **Testing**: `pytest` and Django test runner

---

## 2. Role-Based Access Control (RBAC)

The application enforces three distinct roles in the backend:
1. **Administrator**:
   - Manages product metadata (`P-PLATE01`) via Django Admin (`/admin/`).
2. **Engineer**:
   - Submits single image inspections and batch uploads (1 to 10 files).
   - Views **only their own** inspection history and detail records.
   - Any attempt to submit a review via API (`POST /api/inspections/<id>/review/`) or URL (`POST /inspections/<id>/review/`) is strictly denied with **HTTP 403 Forbidden**.
3. **Supervisor**:
   - Views **all** factory inspection records across all users.
   - Authorized to confirm or correct completed inspections with an optional comment.
   - Reviews are stored in a dedicated `InspectionReview` table; the original model output fields remain strictly **immutable**.
   - Image upload features (`/inspect/single/`, `/inspect/batch/`, and upload APIs) are strictly restricted for Supervisors (HTTP 403 Forbidden); navigation displays only Dashboard and History.

---

## 3. Upload Validation Pipeline

Every file uploaded is validated using Pillow before any inference call:
- Decodes actual byte stream; never trusts file extensions or MIME headers.
- Strictly accepts decoded **JPEG** or **PNG** only.
- Max file size: $\le 5\text{ MiB}$.
- Dimensions: each dimension must be between **64 and 4096 pixels** inclusive.
- Batch constraint: 1 to 10 files. Empty (0) and oversized ($>10$) batches are rejected with HTTP 400.
- Invalid files are recorded as `failed` with readable reasons (e.g., *"File is not a valid image"*, *"Image is corrupt or truncated"*, *"Image is smaller than 64x64 pixels"*, *"File exceeds 5 MiB"*).
- Invalid files **never** halt or prevent valid files in the same batch from completing.

---

## 4. Setup & Running Instructions

### 4.1 Prerequisites
- Python 3.13
- PostgreSQL 18 running on port 5432
- Redis / Memurai running on port 6379

### 4.2 Installation
```bash
# Install exact pinned dependencies
python -m pip install -r requirements.txt
```

### 4.3 Environment Configuration
Copy `.env.example` to `.env` and verify database and broker credentials:
```ini
DJANGO_SECRET_KEY=django-insecure-hackathon-ai-quality-inspection-key-2026!
DJANGO_DEBUG=True
DB_NAME=quality_inspection_db
DB_USER=postgres
DB_PASSWORD=tarun@2006
DB_HOST=127.0.0.1
DB_PORT=5432
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
ADMIN_USERNAME=admin
ADMIN_PASSWORD=AdminPassword@123
ENGINEER_USERNAME=engineer
ENGINEER_PASSWORD=EngineerPassword@123
SUPERVISOR_USERNAME=supervisor
SUPERVISOR_PASSWORD=SupervisorPassword@123
```

### 4.4 Database Migration & Seeding
```bash
# Apply database migrations
python manage.py migrate

# Seed roles, demo accounts, and P-PLATE01 product
python manage.py seed_data
```

### 4.5 Start Background Celery Worker
On Windows, run Celery with the `solo` pool:
```bash
celery -A quality_inspection worker --pool=solo --loglevel=info
```

### 4.6 Start Web Application Server
```bash
python manage.py runserver 127.0.0.1:8000
```

### 4.7 Run Automated Tests
```bash
# Using Django Test Runner
python manage.py test inspections

# Or using Pytest
pytest
```

---

## 5. Metrics & Sample Evaluation

Run the evaluation command to process all 60 labeled samples from `Samples/`:
```bash
python manage.py evaluate_samples
```

### 5.1 Confusion Matrix & Recall Report
```
=======================================================
             2x2 CONFUSION MATRIX
=======================================================
                Predicted Normal    Predicted Defective
Actual Normal         TN = 30           FP = 0           
Actual Defective      FN = 0            TP = 30          
-------------------------------------------------------

=======================================================
                EVALUATION METRICS
=======================================================
Total Samples Evaluated: 60
True Positives  (TP)   : 30
False Negatives (FN)   : 0
False Positives (FP)   : 0
True Negatives  (TN)   : 30
Defect Recall (TP/(TP+FN)): 100.0%

Missing Samples: None (0 missing)
Failed Pipeline Validations: None (0 failed)

=======================================================
                    SANITY CHECK
=======================================================
PASS: Output matches baseline (TP=30, FN=0, FP=0, TN=30, Recall=100.0%).
=======================================================
```

### 5.2 Technical Explanations & Limitations
1. **Confusion Matrix Formulation**:
   - Defective is defined as the positive class ($1$).
   - **True Positives (TP)**: Actual Defective plate predicted as Defective ($30$).
   - **False Negatives (FN)**: Actual Defective plate predicted as Normal ($0$).
   - **False Positives (FP)**: Actual Normal plate predicted as Defective ($0$).
   - **True Negatives (TN)**: Actual Normal plate predicted as Normal ($30$).
2. **Defect Recall**:
   $$\text{Defect Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}} = \frac{30}{30 + 0} = 100.0\%$$
   This indicates that on this development set, every defective part was caught by the classifier.
3. **Model & Dataset Limitations**:
   - **Synthetic Procedural Images**: The dataset consists of procedurally rendered plates with synthetic scratch/pit artifacts, not physical factory parts.
   - **Fixed Framing Requirement**: The classifier contract assumes the plate is centered with standard border dimensions ($128 \times 128$ crop of rows/cols 16:112). Rotated, shifted, or differently framed images will yield degraded accuracy.
   - **Uncalibrated Model Scores**: The sigmoid output represents relative classifier confidence, not calibrated probabilities of physical mechanical reliability.
   - **Binary Classification Only**: The model does not localize defects (no bounding boxes or segmentation) and does not categorize defect types (e.g. scratch vs pit).
   - **Sample Set Size**: 60 development samples are insufficient to demonstrate generalizability in high-throughput manufacturing lines. Human supervisor verification remains essential.

