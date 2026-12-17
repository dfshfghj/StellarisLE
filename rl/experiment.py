"""Experiment manager: reproducible run directories, streaming JSONL logs,
config snapshots and checkpoint metadata."""
from __future__ import annotations

import json
import os
import time

from rl.config import TrainingConfig, save_config


class Experiment:
    def __init__(self, run_dir, config=None):
        self.run_dir = os.path.abspath(run_dir)
        os.makedirs(self.run_dir, exist_ok=True)
        self.config = config or TrainingConfig()
        save_config(self.config, os.path.join(self.run_dir, 'config.json'))
        self.metrics_path = os.path.join(self.run_dir, 'metrics.jsonl')
        self.manifest = {
            'created_at': time.time(),
            'config': self.config.to_dict() if hasattr(self.config, 'to_dict') else self.config,
        }
        self._write_manifest()

    def _write_manifest(self):
        with open(os.path.join(self.run_dir, 'manifest.json'), 'w', encoding='utf-8') as f:
            json.dump(self.manifest, f, ensure_ascii=False, indent=2)

    def log_metrics(self, row):
        rec = dict(row)
        rec.setdefault('time', time.time())
        with open(self.metrics_path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        return rec

    def artifact(self, name):
        return os.path.join(self.run_dir, name)

    def record_checkpoint(self, path, metrics=None):
        self.manifest.setdefault('checkpoints', []).append({
            'path': os.path.abspath(path), 'metrics': metrics or {},
            'time': time.time(),
        })
        self._write_manifest()

    def record_dataset(self, summary):
        self.manifest['dataset'] = summary
        self._write_manifest()
