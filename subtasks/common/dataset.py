from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any


def make_run_id(prefix: str = "run") -> str:
    ts = time.strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{ts}"


def safe_tag(text: str, max_len: int = 24) -> str:
    tag = re.sub(r"[^A-Za-z0-9_]", "_", str(text))
    if not tag or not tag[0].isalpha():
        tag = "t_" + tag
    return tag[:max_len]


class RunWriter:
    def __init__(self, out_dir: Path | str):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._handles: dict[str, Any] = {}
        self._log_fh = open(self.dir / "run.log", "w", encoding="utf-8")

    def log(self, msg: str = "") -> None:
        line = str(msg)
        print(line, flush=True)
        self._log_fh.write(line + "\n")
        self._log_fh.flush()

    def jsonl(self, name: str):
        if name not in self._handles:
            self._handles[name] = open(self.dir / name, "w", encoding="utf-8")
        return self._handles[name]

    def append_jsonl(self, name: str, obj: Any) -> None:
        fh = self.jsonl(name)
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
        fh.flush()

    def write_json(self, name: str, obj: Any) -> Path:
        p = self.dir / name
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        return p

    def close(self) -> None:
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
