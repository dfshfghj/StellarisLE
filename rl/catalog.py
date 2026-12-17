"""Static game catalog and directed technology dependency graph.

The catalog stores structured attributes (static definitions + optional effective/
runtime/relation annotations) for game objects referenced by Observation/Candidates.
It is intentionally data-driven: attributes can be extracted from game configs/engine
DBs later without changing the model. Unknown keys still receive a small hashed key
embedding and zero attribute vector.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict, deque

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CATALOG_PATH = os.path.join(ROOT, 'configs', 'static_catalog.json')

KIND_ALIASES = {
    'technologies': 'technology', 'techs': 'technology', 'tech': 'technology',
    'buildings': 'building', 'districts': 'district', 'jobs': 'job',
    'resources': 'resource', 'ship_hulls': 'ship_hull', 'hulls': 'ship_hull',
    'components': 'ship_component', 'traditions': 'tradition', 'edicts': 'edict',
    'civics': 'civic', 'origins': 'origin', 'species_traits': 'species_trait',
    'megastructures': 'megastructure', 'decisions': 'decision',
}


def _norm_kind(kind):
    k = str(kind or '').strip()
    return KIND_ALIASES.get(k, k)


class StaticCatalog:
    def __init__(self, schema_version=1, objects=None, relations=None, metadata=None):
        self.schema_version = int(schema_version)
        self.objects = {k: dict(v) for k, v in (objects or {}).items()}
        self.relations = list(relations or [])
        self.metadata = dict(metadata or {})

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        cat = cls(schema_version=data.get('schema_version', 1),
                  metadata=data.get('metadata') or {})
        objs = data.get('objects') or {}
        if not objs:
            objs = {k: v for k, v in data.items()
                    if k not in ('schema_version', 'relations', 'metadata') and
                    isinstance(v, dict)}
        for kind, entries in objs.items():
            nk = _norm_kind(kind)
            if not isinstance(entries, dict):
                continue
            bucket = cat.objects.setdefault(nk, {})
            for key, attrs in entries.items():
                if isinstance(attrs, dict):
                    bucket[str(key)] = dict(attrs)
                else:
                    bucket[str(key)] = {'value': attrs}
        for rel in data.get('relations') or []:
            if isinstance(rel, (list, tuple)) and len(rel) >= 5:
                cat.add_relation(rel[0], rel[1], rel[2], rel[3], rel[4])
            elif isinstance(rel, dict):
                cat.add_relation(rel.get('src_type'), rel.get('src'), rel.get('rel'),
                                 rel.get('dst_type'), rel.get('dst'),
                                 rel.get('meta') or {})
        return cat

    def to_dict(self):
        return {
            'schema_version': self.schema_version,
            'metadata': self.metadata,
            'objects': self.objects,
            'relations': self.relations,
        }

    def merge(self, other):
        other = other if isinstance(other, StaticCatalog) else StaticCatalog.from_dict(other)
        for kind, entries in other.objects.items():
            self.objects.setdefault(kind, {}).update(entries)
        self.relations.extend(other.relations)
        self.metadata.update(other.metadata)
        return self

    def add_object(self, kind, key, attrs):
        self.objects.setdefault(_norm_kind(kind), {})[str(key)] = dict(attrs or {})

    def add_relation(self, src_type, src, rel, dst_type, dst, meta=None):
        self.relations.append({
            'src_type': _norm_kind(src_type), 'src': str(src), 'rel': str(rel),
            'dst_type': _norm_kind(dst_type), 'dst': str(dst), 'meta': dict(meta or {})})

    def get(self, kind, key, default=None):
        return self.objects.get(_norm_kind(kind), {}).get(str(key), default)

    def keys(self, kind):
        return sorted(self.objects.get(_norm_kind(kind), {}).keys())

    def __len__(self):
        return sum(len(v) for v in self.objects.values())

    def save(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    def tech_graph(self):
        return TechGraph.from_catalog(self)


def load_catalog(path=None, auto_default=True):
    path = path or (DEFAULT_CATALOG_PATH if auto_default else None)
    if not path:
        return StaticCatalog()
    if os.path.isdir(path):
        cat = StaticCatalog()
        for name in sorted(os.listdir(path)):
            if name.endswith('.json'):
                cat.merge(StaticCatalog.from_dict(
                    json.load(open(os.path.join(path, name), 'r', encoding='utf-8'))))
        return cat
    if not os.path.exists(path):
        if auto_default:
            return StaticCatalog()
        raise FileNotFoundError(path)
    with open(path, 'r', encoding='utf-8') as f:
        return StaticCatalog.from_dict(json.load(f))


def _prereq_keys(attrs):
    raw = None
    for name in ('prerequisites', 'prereq', 'requires', 'prereqs'):
        if name in attrs:
            raw = attrs[name]
            break
    if raw is None:
        return [], False
    if isinstance(raw, str):
        return ([raw] if raw else []), False
    if isinstance(raw, (list, tuple)):
        out, complex_flag = [], False
        for item in raw:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict) and isinstance(item.get('tech'), str):
                out.append(item['tech'])
            elif isinstance(item, dict) and len(item) == 1:
                v = next(iter(item.values()))
                if isinstance(v, str):
                    out.append(v)
                else:
                    complex_flag = True
            else:
                complex_flag = True
        return out, complex_flag
    return [], True


class TechGraph:
    """Directed prerequisite graph over catalog technologies.

    Supports simple prerequisite lists only; complex scripted triggers are preserved in
    metadata as `complex_prereq_keys` instead of being treated as unconditional AND.
    """

    def __init__(self, nodes=None, edges=None, attributes=None, metadata=None):
        self.nodes = list(nodes or [])
        self.index = {k: i for i, k in enumerate(self.nodes)}
        self.edges = [(self.index[a], self.index[b]) for a, b in (edges or [])
                      if a in self.index and b in self.index]
        self.attributes = {k: dict(v) for k, v in (attributes or {}).items()}
        self.metadata = dict(metadata or {})
        self._compute()

    @classmethod
    def from_catalog(cls, catalog):
        keys = catalog.keys('technology')
        index = {k: i for i, k in enumerate(keys)}
        edges, attrs, complex_keys = [], {}, []
        for key in keys:
            a = dict(catalog.get('technology', key) or {})
            attrs[key] = a
            prereqs, is_complex = _prereq_keys(a)
            if is_complex:
                complex_keys.append(key)
            for p in prereqs:
                if p in index:
                    edges.append((p, key))
                else:
                    attrs[key].setdefault('_missing_prereqs', []).append(p)
        return cls(keys, edges, attrs, {
            'complex_prereq_keys': complex_keys,
            'edge_count': len(edges),
            'node_count': len(keys),
        })

    def _compute(self):
        n = len(self.nodes)
        self.forward = [[] for _ in range(n)]
        self.reverse = [[] for _ in range(n)]
        for a, b in self.edges:
            self.forward[a].append(b)
            self.reverse[b].append(a)
        # Kahn topological order for depth; cyclic nodes get best-effort depth.
        indeg = [len(self.reverse[i]) for i in range(n)]
        q = deque([i for i in range(n) if indeg[i] == 0])
        order = []
        while q:
            u = q.popleft()
            order.append(u)
            for v in self.forward[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    q.append(v)
        self.cycle_nodes = sorted(self.nodes[i] for i in range(n) if indeg[i] > 0)
        depth = [0] * n
        for u in order:
            for v in self.forward[u]:
                if depth[v] < depth[u] + 1:
                    depth[v] = depth[u] + 1
        for i in range(n):
            if indeg[i] > 0:
                depth[i] = min(depth[i], n)
        self.depth = depth
        # Topological order fallback for cycle nodes.
        self.topo_order = order + [i for i in range(n) if indeg[i] > 0]
        self._anc = [None] * n
        self._desc = [None] * n

    def ancestors(self, i):
        if self._anc[i] is None:
            seen, stack = set(), list(self.reverse[i])
            while stack:
                u = stack.pop()
                if u in seen:
                    continue
                seen.add(u)
                stack.extend(self.reverse[u])
            self._anc[i] = seen
        return self._anc[i]

    def descendants(self, i):
        if self._desc[i] is None:
            seen, stack = set(), list(self.forward[i])
            while stack:
                u = stack.pop()
                if u in seen:
                    continue
                seen.add(u)
                stack.extend(self.forward[u])
            self._desc[i] = seen
        return self._desc[i]

    def node_features(self, key, area_map=None):
        i = self.index.get(key)
        if i is None:
            return [0.0] * 16
        a = self.attributes.get(key, {})
        tier = _num(a.get('tier'), 0.0) / 10.0
        cost = _log_num(a.get('cost'), 0.0)
        area = str(a.get('area') or (area_map or {}).get(key) or '').lower()
        area_vec = [1.0 if area == x else 0.0 for x in
                    ('physics', 'society', 'engineering')]
        present = 1.0
        return [min(1.0, max(0.0, tier)), cost,
                min(1.0, self.depth[i] / 10.0),
                min(1.0, len(self.reverse[i]) / 4.0),
                min(1.0, len(self.forward[i]) / 4.0),
                min(1.0, len(self.ancestors(i)) / 20.0),
                min(1.0, len(self.descendants(i)) / 20.0)] + area_vec + [
            1.0 if key in self.metadata.get('complex_prereq_keys', []) else 0.0,
            present, _num(a.get('weight'), 0.0), 0.0, 0.0, 0.0][:16 - 10]


def _num(v, default=0.0):
    try:
        if v is None or isinstance(v, bool):
            return default if v is None else float(v)
        return float(v)
    except Exception:
        return default


def _log_num(v, default=0.0):
    try:
        x = float(v)
        if x <= 0:
            return 0.0
        import math
        return min(1.0, math.log1p(x) / 12.0)
    except Exception:
        return default


# Entity kind mapping for parameter/static candidates.
ENTITY_TO_KIND = {
    'planet': 'planet', 'colony': 'planet', 'fleet': 'fleet', 'system': 'system',
    'technology': 'technology', 'tech': 'technology', 'district': 'district',
    'building': 'building', 'job': 'job', 'resource': 'resource', 'species': 'species',
    'leader': 'leader', 'ship_design': 'ship_design', 'ship_hull_size': 'ship_hull',
    'ship_hull': 'ship_hull', 'component': 'ship_component', 'tradition': 'tradition',
    'edict': 'edict', 'civic': 'civic', 'origin': 'origin',
    'species_trait': 'species_trait', 'megastructure': 'megastructure',
    'army': 'army', 'event': 'event', 'decision': 'decision',
}


def catalog_attr_vector(catalog, kind, key, dim=16):
    attrs = catalog.get(kind, key, None) if catalog is not None else None
    if not isinstance(attrs, dict):
        return [0.0] * dim
    if _norm_kind(kind) == 'technology' and catalog is not None:
        g = catalog.tech_graph()
        vec = g.node_features(str(key))
    else:
        vec = []
        for name in ('cost', 'upkeep', 'build_time', 'tier', 'power', 'damage',
                     'hp', 'armor', 'shields', 'speed', 'jobs', 'housing'):
            if name in attrs:
                v = attrs.get(name)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vec.append(min(1.0, max(0.0, float(v) / 10000.0 if name in
                                                      ('cost', 'upkeep', 'build_time', 'hp')
                                                      else float(v) / 100.0)))
                else:
                    vec.append(1.0)
            else:
                vec.append(0.0)
        vec.extend([1.0 if attrs.get('area') == a else 0.0
                    for a in ('physics', 'society', 'engineering')])
        vec.append(1.0 if attrs.get('is_building') else 0.0)
    if len(vec) < dim:
        vec.extend([0.0] * (dim - len(vec)))
    return [float(x) for x in vec[:dim]]
