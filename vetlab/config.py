"""Settings, read from environment variables so nothing is hard-coded per machine."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_DIR = PROJECT_ROOT / "db"

# Where the DuckDB file lives. Override with VETLAB_DB_PATH.
DB_PATH = Path(os.environ.get("VETLAB_DB_PATH", PROJECT_ROOT / "data" / "vetlab.duckdb"))

# The sample data is generated up to this date, and "days waiting" is measured from it,
# so the demo looks the same whenever it is run. Override with VETLAB_AS_OF=YYYY-MM-DD.
AS_OF = date.fromisoformat(os.environ.get("VETLAB_AS_OF", "2026-12-15"))

# Where the Streamlit app finds the REST API.
API_URL = os.environ.get("VETLAB_API_URL", "http://127.0.0.1:8000")
