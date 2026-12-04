# 0002 Avoid unsigned native extensions
Status: accepted

The development PC enforces Windows Application Control, which blocked SQLAlchemy's compiled accelerators and `lxml`. The policy is respected, not bypassed.

- SQLAlchemy is built as pure Python (`tool.uv` in `backend/pyproject.toml`).
- `python-docx` needs `lxml`, so DOCX reading and writing use the standard library and `defusedxml` (`services/docx_io.py`).

Cost: slightly slower ORM row handling, and our own small OOXML writer to maintain.

The frontend build leaves CSS unminified for the same reason (`lightningcss` is blocked). It is compressed by the proxy anyway.

Console launchers such as `uvicorn.exe` and `pytest.exe` in the virtual environment are unsigned and blocked too. Scripts and docs use `python -m uvicorn` and `python -m pytest`.
