from dataclasses import dataclass
import json
from sqlite3 import Connection

from dial.clock import read_tick, settle_current_tick
from dial.sessions import read_call, read_selection_result, read_selection_row


@dataclass(frozen=True)
class Handoff:
    handoff_id: str
    from_call_id: str
    selection_id: int
    to_call_id: str
    tick: int
    state: str
    result: dict | None


def _handle(row) -> Handoff:
    return Handoff(
        row['handoff_id'], row['from_call_id'], row['selection_id'], row['to_call_id'],
        row['tick'], row['state'],
        json.loads(row['result_json']) if row['result_json'] is not None else None,
    )


def initialize_handoffs(db: Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS handoffs (
            handoff_id TEXT PRIMARY KEY, from_call_id TEXT NOT NULL REFERENCES calls,
            selection_id INTEGER NOT NULL, to_call_id TEXT NOT NULL REFERENCES calls,
            tick INTEGER NOT NULL, state TEXT NOT NULL, result_json TEXT,
            FOREIGN KEY (from_call_id, selection_id) REFERENCES selections (call_id, selection_id)
        )
    ''')
    db.execute('''
        CREATE UNIQUE INDEX IF NOT EXISTS one_handoff_per_round
        ON handoffs (from_call_id, selection_id) WHERE state = 'handed_off'
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS history_handoffs (
            call_id TEXT NOT NULL REFERENCES close_receipts, handoff_id TEXT NOT NULL,
            from_call_id TEXT NOT NULL, selection_id INTEGER NOT NULL,
            to_call_id TEXT NOT NULL, tick INTEGER NOT NULL,
            PRIMARY KEY (call_id, handoff_id)
        )
    ''')


def _receipt(handoff: Handoff) -> dict:
    return {
        'handoff_id': handoff.handoff_id,
        'from_call_id': handoff.from_call_id,
        'selection_id': handoff.selection_id,
        'to_call_id': handoff.to_call_id,
        'tick': handoff.tick,
        'state': handoff.state,
        'result': handoff.result,
    }


def _lookup(db: Connection, handoff_id: str) -> Handoff | None:
    row = db.execute('SELECT * FROM handoffs WHERE handoff_id = ?', (handoff_id,)).fetchone()
    return _handle(row) if row is not None else None


def _already_handed(db: Connection, from_call_id: str, selection_id: int) -> bool:
    row = db.execute('''
        SELECT 1 FROM handoffs
        WHERE from_call_id = ? AND selection_id = ? AND state = 'handed_off'
    ''', (from_call_id, selection_id)).fetchone()
    return row is not None


def handoff_selection(
    db: Connection, handoff_id: str, from_call_id: str, selection_id: int, to_call_id: str
) -> dict:
    existing = _lookup(db, handoff_id)
    if existing is not None:
        if (existing.from_call_id, existing.selection_id, existing.to_call_id) != (
                from_call_id, selection_id, to_call_id):
            raise ValueError('handoff number already identifies different parameters')
        return _receipt(existing)

    source = read_call(db, from_call_id)
    target = read_call(db, to_call_id)
    if source.call_id == target.call_id:
        raise ValueError('handoff requires two different calls')
    if source.line_id != target.line_id:
        raise ValueError('handoff requires calls on the same line')
    row = read_selection_row(db, from_call_id, selection_id)

    settle_current_tick(db)
    row = read_selection_row(db, from_call_id, selection_id)
    tick = read_tick(db)

    if row['state'] != 'waiting':
        result = read_selection_result(db, from_call_id, selection_id)
        handoff = Handoff(handoff_id, from_call_id, selection_id, to_call_id, tick, 'settled', result)
        db.execute('''
            INSERT INTO handoffs VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (handoff_id, from_call_id, selection_id, to_call_id, tick, 'settled',
              json.dumps(result, sort_keys=True)))
        return _receipt(handoff)

    if row['handoff_id'] is not None or _already_handed(db, from_call_id, selection_id):
        raise ValueError('selection has already been handed off')
    if target.closed_tick is not None:
        raise ValueError('target call is closed')
    busy = db.execute('''
        SELECT 1 FROM selections WHERE holder_call_id = ? AND state = 'waiting'
    ''', (to_call_id,)).fetchone()
    if busy is not None:
        raise ValueError('target call already has a waiting selection')

    db.execute('''
        INSERT INTO handoffs VALUES (?, ?, ?, ?, ?, ?, NULL)
    ''', (handoff_id, from_call_id, selection_id, to_call_id, tick, 'handed_off'))
    db.execute('''
        UPDATE selections SET holder_call_id = ?, handoff_id = ?
        WHERE call_id = ? AND selection_id = ?
    ''', (to_call_id, handoff_id, from_call_id, selection_id))
    return _receipt(Handoff(
        handoff_id, from_call_id, selection_id, to_call_id, tick, 'handed_off', None,
    ))


def list_call_handoffs(db: Connection, call_id: str) -> list[dict]:
    rows = db.execute('''
        SELECT * FROM handoffs WHERE state = 'handed_off'
          AND (from_call_id = ? OR to_call_id = ?)
        ORDER BY tick, handoff_id
    ''', (call_id, call_id)).fetchall()
    return [
        {
            'handoff_id': row['handoff_id'],
            'from_call_id': row['from_call_id'],
            'selection_id': row['selection_id'],
            'to_call_id': row['to_call_id'],
            'tick': row['tick'],
        }
        for row in rows
    ]


def freeze_call_handoffs(db: Connection, call_id: str, entries: list[dict]) -> None:
    db.executemany('''
        INSERT INTO history_handoffs VALUES (
            :call_id, :handoff_id, :from_call_id, :selection_id, :to_call_id, :tick
        )
    ''', ({'call_id': call_id, **entry} for entry in entries))


def read_handoff_log(db: Connection, call_id: str) -> list[dict]:
    rows = db.execute('''
        SELECT handoff_id, from_call_id, selection_id, to_call_id, tick
        FROM history_handoffs WHERE call_id = ? ORDER BY tick, handoff_id
    ''', (call_id,))
    return [dict(row) for row in rows]
