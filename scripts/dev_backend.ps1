# Start FastAPI backend on Windows (from repository root)
$env:PYTHONPATH = ".;shared;backend"
python -m uvicorn app.main:app --app-dir backend --reload --host 0.0.0.0 --port 8000
