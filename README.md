# SemTrack — Academic Progress & Grading Policy Platform

**Understand every mark. Plan every next step.**  
A grading-rule-aware academic progress platform built with **HTML + CSS + JavaScript + Chart.js**, **Python + Flask**, and **SQLite**.

## Key Features
- **Deterministic Rules Engine (`rules_engine.py`)**: Explicit Python rules (`best_n`, `drop_lowest`, `all_weighted`) using `(score / maximum) × assessment_weight`, preserving full precision until the final total.
- **Explainable Calculation Trail**: Shows every `KEEP` / `DROP` / `PENDING` decision and exact step-by-step arithmetic.
- **Target Planner & What-If Simulator**: Calculates exact remaining points & average percentage needed to reach any target score, plus live hypothetical what-if simulations.
- **Course Templates & Custom Rule Builder**: Reusable course templates (`DES102 HCI`, `CSE101 Programming`, `ECE111 Digital Circuits`, `MTH100 Linear Algebra`) plus custom rule builder.
- **Privacy & Sample Student Accounts**: Student-scoped SQLite records with sample accounts (`Aarav Sharma` and `Meera Nair`) and sharing preferences.

## Running Locally

```bash
cd /Users/hardik/.gemini/antigravity/scratch/semtrack
.venv/bin/python app.py
```

Open `http://127.0.0.1:5050` in your browser.

## Running Tests

```bash
.venv/bin/pytest -v
```
