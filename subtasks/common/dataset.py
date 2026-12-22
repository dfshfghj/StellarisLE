from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .leb import LebWriter

SCHEMA_DIR = Path(__file__).resolve().parent / "leb_schemas"


def make_run_id(prefix: str = "run") -> str:
    ts = time.strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{ts}"


def safe_tag(text: str, max_len: int = 24) -> str:
    tag = re.sub(r"[^A-Za-z0-9_]", "_", str(text))
    if not tag or not tag[0].isalpha():
        tag = "t_" + tag
    return tag[:max_len]


class RunWriter:
    """Writes the per-run dataset.

    Records are written as columnar LEB files (``.leb``, see ``subtasks/common/leb.py``) by
    default -- the schema lives in ``subtasks/common/leb_schemas/<name>.json`` so no
    JSON->binary conversion pass is needed.  The JSONL path is kept for reference
    (``binary=False``) and is still used as a fallback for datasets without a schema
    (e.g. ``reinforcements.jsonl``, which has dynamic map keys).
    """

    def __init__(self, out_dir: Path | str, binary: bool = True):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.binary = binary
        self._handles: dict[str, Any] = {}
        self._leb: dict[str, Any] = {}
        self._leb_schemas: dict[str, dict | None] = {}
        self._log_fh = open(self.dir / "run.log", "w", encoding="utf-8")

    def log(self, msg: str = "") -> None:
        line = str(msg)
        print(line, flush=True)
        self._log_fh.write(line + "\n")
        self._log_fh.flush()

    # ---- JSONL (kept; only used when binary=False or no schema) -------------
    def jsonl(self, name: str):
        if name not in self._handles:
            self._handles[name] = open(self.dir / name, "w", encoding="utf-8")
        return self._handles[name]

    def _append_jsonl(self, name: str, obj: Any) -> None:
        fh = self.jsonl(name)
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        fh.flush()

    # ---- LEB (default) ------------------------------------------------------
    @staticmethod
    def _base_name(name: str) -> str:
        return name[:-6] if name.endswith(".jsonl") else name

    def _schema_for(self, name: str) -> dict | None:
        base = self._base_name(name)
        if base not in self._leb_schemas:
            p = SCHEMA_DIR / (base + ".json")
            self._leb_schemas[base] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        return self._leb_schemas[base]

    def _leb_writer(self, name: str):
        w = self._leb.get(name)
        if w is None:
            schema = self._schema_for(name)
            if schema is None:
                return None
            w = LebWriter(self.dir / (self._base_name(name) + ".leb"), schema=schema)
            self._leb[name] = w
        return w

    def append_jsonl(self, name: str, obj: Any) -> None:
        """Append one record.  Binary by default; the JSONL path is kept but unused."""
        if self.binary:
            w = self._leb_writer(name)
            if w is not None:
                w.write(obj)
                return
            self.log(f"[dataset] no LEB schema for {name}; falling back to JSONL")
        self._append_jsonl(name, obj)

    def write_json(self, name: str, obj: Any) -> Path:
        p = self.dir / name
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return p

    def close(self) -> None:
        for name, w in self._leb.items():
            try:
                w.close()
            except Exception as exc:
                # never drop a stream silently: a failing block write used to leave only
                # the header+schema and the round showed up as "incomplete battles"
                self.log(f"[dataset] ERROR closing {name}: {exc!r}")
        self._leb.clear()
        for fh in self._handles.values():
            try:
                fh.close()
            except Exception:
                pass
        self._handles.clear()
        try:
            self._log_fh.close()
        except Exception:
            pass
