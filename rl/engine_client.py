"""Stellaris Engine API client (binary protocol, no MCP/JSON dependency).

Usage:
    from rl.engine_client import EngineClient
    c = EngineClient()            # abstract socket @le_engine
    print(c.hello())
    snap = c.snapshot()
    print(snap.date, snap.table('countries')['name_key'][:3])
    c.select_research(country_id, 0, 'tech_admin_ai')
"""
from __future__ import annotations

import json
import os
import socket
import struct
import time

try:
    import numpy as _np
except Exception:  # pure-python fallback
    _np = None

MAGIC = 0x5041454C
PROTO_VERSION = 2
ACTION_RESULT_VERSION = 1

OP_PING = 1
OP_HELLO = 2
OP_CATALOG = 3
OP_SNAPSHOT = 4
OP_EXECUTE = 5
OP_LIST_ACTIONS = 6
OP_EXECUTE_BATCH = 7
# Reserved interface slots (raise EngineError with status ST_NOT_IMPLEMENTED for now).
OP_OBSERVE = 8
OP_QUERY_MASK = 9
OP_ADVANCE = 10
OP_CHECKPOINT = 11
OP_RESTORE = 12
OP_POLL_EVENTS = 13
OP_CONTROLLER_CONFIG = 14
OP_CONTROLLER_STATUS = 15
OP_CONTROLLER_POLL = 16
OP_CONTROLLER_SUBMIT = 17
OP_TRACE_QUERY = 18
OP_RECEIPTS_QUERY = 19
OP_ACTION_CATALOG = 20
OP_TRAJECTORY_QUERY = 21
OP_ENV_RESET = 22
OP_CANDIDATES = 23
# In-process save/load: keep one engine resident and switch game states without restarting.
OP_SAVEGAME = 24
OP_LOADSAVE = 25
OP_OBSERVE_FLEETS = 26
OP_SHIP_ATTRIBUTES = 27

ST_OK = 0
ST_BAD_FRAME = 1
ST_BAD_VERSION = 2
ST_UNKNOWN_OP = 3
ST_INTERNAL = 4
ST_NOT_IN_GAME = 5
ST_NOT_FOUND = 6
ST_INVALID = 7
ST_ENGINE_REJECT = 8
ST_IO = 9
ST_NOT_IMPLEMENTED = 10

# ActionResult semantics (mirror engine_api/include/engine/actions.hpp)
STATUS_REJECTED = 0
STATUS_APPLIED = 1
STATUS_QUEUED = 2
STATUS_PENDING = 3
STATUS_NAMES = {STATUS_REJECTED: 'REJECTED', STATUS_APPLIED: 'APPLIED',
                STATUS_QUEUED: 'QUEUED', STATUS_PENDING: 'PENDING'}

ERR_OK = 0
ERR_INVALID_PARAM = 1
ERR_NOT_FOUND = 2
ERR_ENGINE_REJECTED = 3
ERR_BAD_REQUEST = 4
ERR_INTERNAL = 5
ERR_UNKNOWN_ACTION = 6
ERR_CONFLICT = 7
ERR_NOT_IMPLEMENTED = 8
ERROR_NAMES = {
    ERR_OK: 'OK', ERR_INVALID_PARAM: 'INVALID_PARAM', ERR_NOT_FOUND: 'NOT_FOUND',
    ERR_ENGINE_REJECTED: 'ENGINE_REJECTED', ERR_BAD_REQUEST: 'BAD_REQUEST',
    ERR_INTERNAL: 'INTERNAL', ERR_UNKNOWN_ACTION: 'UNKNOWN_ACTION',
    ERR_CONFLICT: 'CONFLICT', ERR_NOT_IMPLEMENTED: 'NOT_IMPLEMENTED',
}

TASK_KINDS = {
    0: 'UNKNOWN', 1: 'BUILDING', 2: 'DISTRICT', 3: 'BUILDING_UPGRADE',
    4: 'CLEAR_BLOCKER', 5: 'SHIP_BUILD', 6: 'ARMY_RECRUIT', 7: 'RESEARCH',
    8: 'FLEET_ORDER', 9: 'COLONIZATION', 10: 'TERRAFORMING', 11: 'MEGASTRUCTURE',
    12: 'ANOMALY_RESEARCH', 13: 'SPECIAL_PROJECT', 14: 'EXCAVATION',
    15: 'DECISION', 16: 'MONTHLY_TRADE', 17: 'SPECIES_MODIFICATION',
    18: 'EVENT', 19: 'AGENDA', 20: 'SITUATION',
}

ENTITY_KINDS = {
    1: 'COUNTRY', 2: 'PLANET', 3: 'COLONY', 4: 'FLEET', 5: 'SYSTEM', 6: 'SHIP',
    7: 'LEADER', 8: 'SPECIES', 9: 'SHIP_DESIGN', 10: 'STARBASE',
    11: 'MEGASTRUCTURE', 12: 'ARMY', 13: 'SITE', 14: 'BYPASS',
    15: 'FLEET_TEMPLATE', 16: 'SITUATION', 17: 'TASK',
}
ENTITY_CHANGES = {0: 'CREATED', 1: 'UPDATED', 2: 'REMOVED'}

DIRTY_SCOPES = {
    1: 'COUNTRIES', 2: 'SYSTEMS', 3: 'HYPERLANES', 4: 'PLANETS', 5: 'FLEETS',
    6: 'RESEARCH', 7: 'TASKS', 8: 'CATALOG', 9: 'DECISIONS', 10: 'DIPLOMACY',
    11: 'EVENTS', 12: 'SHIP_DESIGNS', 13: 'SPECIES', 14: 'LEADERS', 15: 'ARMIES',
    16: 'MEGASTRUCTURES',
}
INVALID_ID = 0xFFFFFFFF

CT_U8, CT_U16, CT_U32, CT_I32, CT_U64, CT_I64, CT_F32, CT_F64, CT_STR = range(9)
_DTYPES = {
    CT_U8: ('B', 1), CT_U16: ('H', 2), CT_U32: ('I', 4), CT_I32: ('i', 4),
    CT_U64: ('Q', 8), CT_I64: ('q', 8), CT_F32: ('f', 4), CT_F64: ('d', 8),
}
_TABLE_NAMES = {
    1: 'countries', 2: 'systems', 3: 'hyperlanes', 4: 'planets',
    5: 'fleets', 6: 'research', 7: 'resources', 8: 'technologies',
    9: 'actions',
}
_HDR = struct.Struct('<IHHHHII')


class EngineError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def u8(self):
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self):
        v = struct.unpack_from('<H', self.data, self.pos)[0]
        self.pos += 2
        return v

    def u32(self):
        v = struct.unpack_from('<I', self.data, self.pos)[0]
        self.pos += 4
        return v

    def i32(self):
        v = struct.unpack_from('<i', self.data, self.pos)[0]
        self.pos += 4
        return v

    def u64(self):
        v = struct.unpack_from('<Q', self.data, self.pos)[0]
        self.pos += 8
        return v

    def f32(self):
        v = struct.unpack_from('<f', self.data, self.pos)[0]
        self.pos += 4
        return v

    def f64(self):
        v = struct.unpack_from('<d', self.data, self.pos)[0]
        self.pos += 8
        return v

    def string(self):
        n = self.u32()
        s = self.data[self.pos:self.pos + n]
        self.pos += n
        return s.decode('utf-8', errors='replace')

    def bytes(self, n):
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b


def _decode_tables(r):
    n_str = r.u32()
    strings = [r.string() for _ in range(n_str)]
    n_tables = r.u32()
    tables = {}
    kinds = {}
    for _ in range(n_tables):
        kind = r.u32()
        rows = r.u32()
        ncols = r.u32()
        cols = {}
        for _c in range(ncols):
            name_id = r.u32()
            ctype = r.u8()
            r.u8()
            r.u16()
            elem_size = r.u32()
            byte_len = r.u32()
            raw = r.bytes(byte_len)
            name = strings[name_id] if name_id < len(strings) else 'col_%d' % name_id
            if ctype == CT_STR:
                idx = struct.unpack('<%dI' % (len(raw) // 4), raw) if raw else ()
                cols[name] = [strings[i] if i < len(strings) else '' for i in idx]
            else:
                fmt, size = _DTYPES[ctype]
                n = len(raw) // size
                if _np is not None:
                    cols[name] = _np.frombuffer(raw, dtype=_np.dtype('<' + fmt), count=n).copy()
                else:
                    cols[name] = list(struct.unpack('<%d%s' % (n, fmt), raw[:n * size])) if n else []
        tname = _TABLE_NAMES.get(kind, 'table_%d' % kind)
        kind_name = tname
        tables[kind_name] = cols
        kinds[kind] = kind_name
    return strings, tables


def _decode_action_result(r):
    aid = r.u32()
    request_id = r.u32()
    result_version = r.u16()
    status_code = r.u8()
    r.u8()
    error_code = r.u16()
    r.u16()
    if result_version != ACTION_RESULT_VERSION:
        raise EngineError('unsupported ActionResult version %d' % result_version)
    before = r.u64()
    after = r.u64()
    message = r.string()
    task_refs = []
    for _ in range(r.u32()):
        kind = r.u32()
        owner_id = r.u32()
        target_id = r.u32()
        slot = r.u32()
        progress = r.f32()
        remaining_days = r.u32()
        key = r.string()
        task_refs.append({
            'kind': kind,
            'kind_name': TASK_KINDS.get(kind, 'KIND_%d' % kind),
            'owner_id': owner_id,
            'target_id': target_id,
            'slot': slot,
            'progress': progress,
            'remaining_days': remaining_days,
            'key': key,
        })
    resources = []
    for _ in range(r.u32()):
        resources.append({
            'country_id': r.u32(),
            'resource_id': r.u32(),
            'stock_delta': r.f64(),
            'income_delta': r.f64(),
        })
    entities = []
    for _ in range(r.u32()):
        kind = r.u32()
        eid = r.u32()
        change = r.u8()
        r.u8()
        r.u16()
        entities.append({
            'kind': kind,
            'kind_name': ENTITY_KINDS.get(kind, 'KIND_%d' % kind),
            'id': eid,
            'change': ENTITY_CHANGES.get(change, 'CHANGE_%d' % change),
        })
    dirty = []
    for _ in range(r.u32()):
        scope = r.u32()
        did = r.u32()
        dirty.append({
            'scope': scope,
            'scope_name': DIRTY_SCOPES.get(scope, 'SCOPE_%d' % scope),
            'id': did,
        })
    status_name = STATUS_NAMES.get(status_code, 'STATUS_%d' % status_code)
    return {
        'action_id': aid,
        'request_id': request_id,
        'status': status_name,
        'status_code': status_code,
        'error_code': error_code,
        'error_name': ERROR_NAMES.get(error_code, 'ERROR_%d' % error_code),
        'ok': status_code != STATUS_REJECTED and error_code == ERR_OK,
        'code': error_code,  # legacy numeric alias
        'state_version_before': before,
        'state_version_after': after,
        'state_rev': after & 0xFFFFFFFF,  # legacy alias
        'message': message,
        'task_refs': task_refs,
        'instant_changes': {
            'resources': resources,
            'entities': entities,
        },
        'dirty': dirty,
    }


class Snapshot:
    def __init__(self, meta, strings, tables):
        self.meta = meta
        self.strings = strings
        self.tables = tables
        for k, v in meta.items():
            setattr(self, k, v)

    def table(self, name):
        return self.tables.get(name, {})

    def __repr__(self):
        return 'Snapshot(date=%04d.%02d.%02d day=%d world_version=%d tables=%s)' % (
            self.meta.get('year', 0), self.meta.get('month', 0), self.meta.get('day', 0),
            self.meta.get('game_day', 0), self.meta.get('world_version', 0),
            {k: len(next(iter(v.values()), [])) for k, v in self.tables.items()})


def _encode_params(params):
    out = bytearray()
    for typ, val in params:
        if typ == 0:
            data = struct.pack('<I', int(val) & 0xFFFFFFFF)
        elif typ == 1:
            data = struct.pack('<q', int(val))
        elif typ == 2:
            data = val.encode('utf-8') if isinstance(val, str) else bytes(val)
        elif typ == 3:
            data = struct.pack('<%dI' % len(val), *[int(x) & 0xFFFFFFFF for x in val])
        elif typ == 4:
            parts = []
            for sval in val:
                b = sval.encode('utf-8') if isinstance(sval, str) else bytes(sval)
                parts.append(struct.pack('<I', len(b)) + b)
            data = struct.pack('<I', len(parts)) + b''.join(parts)
        else:
            raise ValueError('unknown param type %r' % (typ,))
        out += struct.pack('<B3xI', typ, len(data)) + data
    return bytes(out)


class EngineClient:
    def __init__(self, name=None, timeout=60.0):
        self.name = name or os.environ.get('LE_ENGINE_SOCK', 'le_engine')
        self.timeout = timeout
        self.sock = None
        self.seq = 0
        self.connect()

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(b'\0' + self.name.encode())
        self.sock = s

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _call(self, op, payload=b''):
        if self.sock is None:
            self.connect()
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        req_id = self.seq
        hdr = _HDR.pack(MAGIC, PROTO_VERSION, op, 0, 0, req_id, len(payload))
        self.sock.sendall(hdr + payload)
        rh = self._recv_exact(20)
        magic, ver, rop, status, flags, rreq, plen = _HDR.unpack(rh)
        if magic != MAGIC:
            raise EngineError('bad response magic 0x%x' % magic, status)
        if ver != PROTO_VERSION:
            raise EngineError('bad protocol version %d' % ver, status)
        if rreq != req_id:
            raise EngineError('req id mismatch %d != %d' % (rreq, req_id), status)
        body = self._recv_exact(plen) if plen else b''
        if status != ST_OK:
            raise EngineError('engine API status %d' % status, status)
        return body

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise EngineError('connection closed')
            buf += chunk
        return bytes(buf)

    def ping(self, payload=b'ping'):
        t0 = time.perf_counter()
        r = self._call(OP_PING, payload)
        return r, (time.perf_counter() - t0) * 1000.0

    def hello(self):
        r = _Reader(self._call(OP_HELLO))
        out = {
            'api_version': r.u32(),
            'protocol_version': r.u32(),
            'schema_version': r.u32(),
            'static_version': r.u64(),
            'caps': r.u32(),
            'game_day': r.u32(),
            'year': r.u16(),
            'month': r.u8(),
            'day': r.u8(),
            'raw_date': r.u32(),
            'speed': r.u32(),
            'paused': bool(r.u8()),
            'popup': bool(r.u8()),
            'in_game': bool(r.u8()),
            'reserved': r.u8(),
            'player_country_id': r.u32(),
            'version_string': r.string(),
        }
        return out

    def catalog(self):
        r = _Reader(self._call(OP_CATALOG))
        schema = r.u32()
        static_version = r.u64()
        strings, tables = _decode_tables(r)
        return {'schema_version': schema, 'static_version': static_version,
                'strings': strings, 'tables': tables}

    def snapshot(self):
        raw = self._call(OP_SNAPSHOT)
        r = _Reader(raw)
        meta = {
            'schema_version': r.u32(),
            'world_version': r.u64(),
            'static_version': r.u64(),
            'game_day': r.u32(),
            'year': r.u16(),
            'month': r.u8(),
            'day': r.u8(),
            'raw_date': r.u32(),
            'speed': r.u32(),
            'paused': bool(r.u8()),
            'popup': bool(r.u8()),
            'in_game': bool(r.u8()),
            'reserved': r.u8(),
            'player_country_id': r.u32(),
            'wire_bytes': len(raw),
        }
        strings, tables = _decode_tables(r)
        return Snapshot(meta, strings, tables)

    def _execute_raw(self, action_id, params):
        payload = struct.pack('<II', int(action_id), len(params)) + _encode_params(params)
        raw = self._call(OP_EXECUTE, payload)
        return _decode_action_result(_Reader(raw))

    def execute(self, action_id, params):
        return self._execute_raw(action_id, params)

    def execute_by_name(self, name, params):
        acts = self.list_actions()['actions']
        match = [a for a in acts if a['name'] == name]
        if not match:
            raise EngineError('unknown action %r' % name)
        return self._execute_raw(match[0]['id'], params)

    def list_actions(self):
        r = _Reader(self._call(OP_LIST_ACTIONS))
        schema = r.u32()
        strings, tables = _decode_tables(r)
        t = tables.get('actions', {})
        ids = t.get('id', [])
        names = t.get('name', [])
        params = t.get('params', [])
        descs = t.get('description', [])
        statuses = t.get('default_status', [])
        actions = []
        for i in range(len(ids)):
            actions.append({
                'id': int(ids[i]),
                'name': names[i],
                'params': params[i].split(',') if params[i] else [],
                'description': descs[i] if i < len(descs) else '',
                'default_status': statuses[i] if i < len(statuses) else 'APPLIED',
            })
        return {'schema_version': schema, 'strings': strings, 'table': t,
                'actions': actions}

    def execute_batch(self, actions, stop_on_error=False):
        """actions: list of (action_id, params) or {'action_id':..,'params':..}."""
        flags = 1 if stop_on_error else 0
        payload = bytearray(struct.pack('<II', flags, len(actions)))
        for item in actions:
            if isinstance(item, dict):
                aid = int(item['action_id'])
                params = item.get('params') or []
            else:
                aid, params = item
                aid = int(aid)
            payload += struct.pack('<II', aid, len(params))
            payload += _encode_params(params)
        raw = self._call(OP_EXECUTE_BATCH, bytes(payload))
        r = _Reader(raw)
        n = r.u32()
        results = []
        for _ in range(n):
            results.append(_decode_action_result(r))
        return results

    def _json_call(self, op, payload_obj=None):
        payload = (json.dumps(payload_obj, separators=(',', ':')) if payload_obj is not None
                   else b'')
        if isinstance(payload, str):
            payload = payload.encode('utf-8')
        raw = self._call(op, payload)
        if not raw:
            return {}
        return json.loads(raw.decode('utf-8'))

    def observe(self, country_ids=None, war_ids=None):
        body = {} if country_ids is None else {'country_ids': list(country_ids)}
        if war_ids:
            body['war_ids'] = [int(w) for w in war_ids]
        return self._json_call(OP_OBSERVE, body)

    def observe_fleets(self, country_ids=None, war_ids=None):
        body = {} if country_ids is None else {'country_ids': list(country_ids)}
        if war_ids:
            body['war_ids'] = [int(w) for w in war_ids]
        return self._json_call(OP_OBSERVE_FLEETS, body)

    def ship_attributes(self, ship_ids):
        """Batch post-modifier ship attributes (evasion/hardening/weapons)."""
        return self._json_call(OP_SHIP_ATTRIBUTES,
                               {'ship_ids': [int(x) & 0xFFFFFF for x in ship_ids]})

    def query_mask(self, country_id, domain='research'):
        return self._json_call(OP_QUERY_MASK, {'country_id': int(country_id),
                                               'domain': domain})

    def controller_config(self, country_id=None, mode='auto', domains=None,
                          trace=None, timeout_ms=None, clear_trace=None, action=None,
                          gate=None, gate_mode=None, episode_id=None,
                          reset_episode=None, trajectory=None, trajectory_file=None,
                          trajectory_clear=None, native_background=None):
        body = {}
        if action is not None:
            body['action'] = action
        if country_id is not None:
            body['country_id'] = int(country_id)
            body['mode'] = mode
            if domains is not None:
                body['domains'] = list(domains)
        if trace is not None:
            body['trace'] = bool(trace)
        if timeout_ms is not None:
            body['timeout_ms'] = int(timeout_ms)
        if clear_trace is not None:
            body['clear_trace'] = bool(clear_trace)
        if gate is not None:
            body['gate'] = dict(gate)
        if gate_mode is not None:
            body['gate_mode'] = gate_mode
        if episode_id is not None:
            body['episode_id'] = str(episode_id)
        if reset_episode is not None:
            body['reset_episode'] = bool(reset_episode)
        if trajectory is not None:
            body['trajectory'] = bool(trajectory)
        if trajectory_file is not None:
            body['trajectory_file'] = trajectory_file
        if trajectory_clear is not None:
            body['trajectory_clear'] = bool(trajectory_clear)
        if native_background is not None:
            body['native_background'] = bool(native_background)
        return self._json_call(OP_CONTROLLER_CONFIG, body)

    def controller_status(self):
        return self._json_call(OP_CONTROLLER_STATUS, {})

    def controller_poll(self, timeout_ms=500):
        return self._json_call(OP_CONTROLLER_POLL, {'timeout_ms': int(timeout_ms)})

    def controller_submit(self, request_id, actions):
        return self._json_call(OP_CONTROLLER_SUBMIT, {'request_id': int(request_id),
                                                      'actions': list(actions)})

    def controller_receipts(self, request_id=None):
        body = {} if request_id is None else {'request_id': int(request_id)}
        return self._json_call(OP_RECEIPTS_QUERY, body)

    def trace_query(self, clear=False, type=None, limit=None, enable=None):
        body = {'clear': bool(clear)}
        if type is not None:
            body['type'] = type
        if limit is not None:
            body['limit'] = int(limit)
        if enable is not None:
            body['enable'] = bool(enable)
        return self._json_call(OP_TRACE_QUERY, body)

    def advance(self, days=None, until_day=None, timeout_ms=15000, speed=5,
                stop_on_popup=True, pause_after=True):
        body = {}
        if days is not None:
            body['days'] = int(days)
        if until_day is not None:
            body['until_day'] = int(until_day)
        body['timeout_ms'] = int(timeout_ms)
        body['speed'] = int(speed)
        body['stop_on_popup'] = bool(stop_on_popup)
        body['pause_after'] = bool(pause_after)
        return self._json_call(OP_ADVANCE, body)

    def checkpoint(self, id=None):
        body = {} if id is None else {'id': str(id)}
        return self._json_call(OP_CHECKPOINT, body)

    def restore(self, id):
        return self._json_call(OP_RESTORE, {'id': str(id)})

    def poll_events(self, country_ids=None):
        body = {} if country_ids is None else {'country_ids': list(country_ids)}
        return self._json_call(OP_POLL_EVENTS, body)

    def env_reset(self, episode_id=None, clear_controllers=False, clear_trace=True,
                  clear_trajectory=True):
        body = {'clear_controllers': bool(clear_controllers),
                'clear_trace': bool(clear_trace),
                'clear_trajectory': bool(clear_trajectory)}
        if episode_id is not None:
            body['episode_id'] = str(episode_id)
        return self._json_call(OP_ENV_RESET, body)

    def action_catalog(self):
        return self._json_call(OP_ACTION_CATALOG, {})

    def candidates(self, country_id):
        return self._json_call(OP_CANDIDATES, {'country_id': int(country_id)})

    def savegame(self, name):
        """Save the running game in place (engine API call, no restart).

        Writes "save games/<empire folder>/<name>.sav"; returns once the engine accepted the
        request ({'ok': true, ...}) - the file appears asynchronously (usually < 1 s).
        """
        return self._json_call(OP_SAVEGAME, {'name': str(name)})

    def loadsave(self, path, wait_ms=0):
        """Load a save into the running engine (no restart).

        `path` is game-relative, e.g. "save games/<folder>/<name>.sav" (without ".sav" also works
        if the engine appends it).  With wait_ms > 0 the call blocks until the load completed and
        returns loaded=True and the new day; otherwise it returns as soon as the request is stored.
        """
        body = {'path': str(path)}
        if wait_ms:
            body['wait_ms'] = int(wait_ms)
        return self._json_call(OP_LOADSAVE, body)

    def trajectory_query(self, clear=False, type=None, limit=None, enable=None, file=None):
        body = {'clear': bool(clear)}
        if type is not None:
            body['type'] = type
        if limit is not None:
            body['limit'] = int(limit)
        if enable is not None:
            body['enable'] = bool(enable)
        if file is not None:
            body['file'] = file
        return self._json_call(OP_TRAJECTORY_QUERY, body)

    def select_research(self, country_id, area, tech_key):
        return self.execute(1, [(0, country_id), (0, area), (2, tech_key)])

    def cancel_research(self, country_id, area):
        return self.execute(2, [(0, country_id), (0, area)])
