from sqlite3 import Connection

from dial.clock import advance_clock, read_tick, settle_current_tick
from dial.sessions import apply_digit, read_call, read_selection_result


def initialize_digit_operations(db: Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS digit_operations (
            call_id TEXT NOT NULL REFERENCES calls, operation_id TEXT NOT NULL,
            digit TEXT NOT NULL, selection_id INTEGER,
            origin_call_id TEXT,
            PRIMARY KEY (call_id, operation_id)
        )
    ''')
    columns = {item[1] for item in db.execute('PRAGMA table_info(digit_operations)')}
    if 'origin_call_id' not in columns:
        db.execute('ALTER TABLE digit_operations ADD COLUMN origin_call_id TEXT')


def _resolved_result(db: Connection, row) -> dict:
    origin = row['origin_call_id'] or row['call_id']
    result = read_selection_result(db, origin, row['selection_id'])
    return {**result, 'operation_id': row['operation_id']}


def submit_digit(
    db: Connection, call_id: str, operation_id: str, digit: str, tick: int | None = None
) -> dict:
    if not isinstance(digit, str) or len(digit) != 1 or digit not in '0123456789':
        raise ValueError('digit must be one ASCII digit')
    call = read_call(db, call_id)
    if call.closed_tick is not None:
        raise ValueError('call is closed')
    row = db.execute('''
        SELECT * FROM digit_operations WHERE call_id = ? AND operation_id = ?
    ''', (call_id, operation_id)).fetchone()
    if row is not None:
        if row['digit'] != digit:
            raise ValueError('digit operation already binds a different digit')
        if row['selection_id'] is not None:
            return _resolved_result(db, row)
    if tick is None:
        settle_current_tick(db)
    else:
        advance_clock(db, tick)
    result = apply_digit(db, call, digit, read_tick(db))
    selection = result['selection']
    selection_id = selection['selection_id'] if selection is not None else None
    origin_call_id = selection['call_id'] if selection is not None else None
    db.execute('''
        INSERT INTO digit_operations VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (call_id, operation_id) DO UPDATE SET
            selection_id = excluded.selection_id, origin_call_id = excluded.origin_call_id
    ''', (call_id, operation_id, digit, selection_id, origin_call_id))
    return {**result, 'operation_id': operation_id}
