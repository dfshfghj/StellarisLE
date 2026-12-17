"""Training configuration and reproducibility helpers.

Model/training configs are plain dataclasses serializable to JSON so checkpoints and
experiments can be reproduced without importing game/RPC code.
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import asdict, dataclass, field, fields


@dataclass
class ModelConfig:
    hidden_dim: int = 128
    entity_dim: int = 64
    empire_dim: int = 128
    core_dim: int = 192
    gnn_layers: int = 2
    tech_gnn_layers: int = 2
    core_attention_heads: int = 4
    memory_dim: int = 128
    dropout: float = 0.1
    key_buckets: int = 4096
    key_embed_dim: int = 16
    catalog_attr_dim: int = 16
    candidate_feat_dim: int = 24
    number_bins: int = 16
    max_sequence_steps: int = 8
    max_set_items: int = 16

    @classmethod
    def from_dict(cls, data):
        data = dict(data or {})
        valid = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in valid})

    def to_dict(self):
        return asdict(self)


@dataclass
class TrainConfig:
    seed: int = 0
    device: str = 'auto'
    lr: float = 1e-3
    weight_decay: float = 1e-4
    batch_size: int = 4
    epochs: int = 5
    max_train_steps: int = 0
    grad_clip: float = 1.0
    val_fraction: float = 0.35
    supervised_stages: list = field(default_factory=lambda: [
        'executed', 'queued_ai', 'posted_session', 'partial'])
    include_rejected_in_audit: bool = True
    max_action_steps: int = 4
    include_native: bool = True
    reward_executed: float = 1.0
    reward_rejected: float = -0.5
    reward_other: float = 0.1

    @classmethod
    def from_dict(cls, data):
        data = dict(data or {})
        valid = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in valid})

    def to_dict(self):
        return asdict(self)


@dataclass
class TrainingConfig:
    model: ModelConfig = field(default_factory=ModelConfig)
    train: TrainConfig = field(default_factory=TrainConfig)
    catalog_path: str = ''
    action_catalog_path: str = ''

    @classmethod
    def from_dict(cls, data):
        data = dict(data or {})
        return cls(model=ModelConfig.from_dict(data.get('model')),
                   train=TrainConfig.from_dict(data.get('train')),
                   catalog_path=str(data.get('catalog_path') or ''),
                   action_catalog_path=str(data.get('action_catalog_path') or ''))

    def to_dict(self):
        return {'model': self.model.to_dict(), 'train': self.train.to_dict(),
                'catalog_path': self.catalog_path,
                'action_catalog_path': self.action_catalog_path}


def load_config(path=None):
    if not path:
        return TrainingConfig()
    with open(path, 'r', encoding='utf-8') as f:
        return TrainingConfig.from_dict(json.load(f))


def save_config(config, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(config.to_dict() if hasattr(config, 'to_dict') else config, f,
                  ensure_ascii=False, indent=2)


def set_global_seed(seed):
    random.seed(int(seed))
    os.environ['PYTHONHASHSEED'] = str(int(seed))
    try:
        import numpy as np
        np.random.seed(int(seed))
    except Exception:
        pass
    try:
        import torch
        torch.manual_seed(int(seed))
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(int(seed))
    except Exception:
        pass


def stable_hash(value, buckets=4096):
    import zlib
    return 1 + (zlib.crc32(str(value).encode('utf-8')) % max(1, int(buckets) - 1))
