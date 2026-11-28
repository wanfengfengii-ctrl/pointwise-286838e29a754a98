from dataclasses import asdict
from sqlite3 import Connection

from dial.handoff import list_call_handoffs
from dial.playout import Playback, list_playback


HistoryPlayback = Playback


def initialize_playback_log(db: Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS history_playback (
            call_id TEXT NOT NULL REFERENCES close_receipts, selection_id INTEGER NOT NULL,
            sequence INTEGER NOT NULL, version TEXT NOT NULL, recording_version TEXT NOT NULL,
            asset_id TEXT NOT NULL, digest TEXT NOT NULL, digits TEXT NOT NULL, tick INTEGER NOT NULL,
            origin_call_id TEXT, origin_selection_id INTEGER, handoff_id TEXT,
            PRIMARY KEY (call_id, sequence), UNIQUE (call_id, selection_id)
        )
    ''')
    columns = {item[1] for item in db.execute('PRAGMA table_info(history_playback)')}
    for name in ('origin_call_id', 'origin_selection_id', 'handoff_id'):
        if name not in columns:
            db.execute(f'ALTER TABLE history_playback ADD COLUMN {name}')


def freeze_playback_log(db: Connection, call_id: str, entries: list[HistoryPlayback]) -> None:
    if any(entry.call_id != call_id for entry in entries):
        raise ValueError('playback snapshot contains another call')
    db.executemany('''
        INSERT INTO history_playback VALUES (
            :call_id, :selection_id, :sequence, :version, :recording_version,
            :asset_id, :digest, :digits, :tick,
            :origin_call_id, :origin_selection_id, :handoff_id
        )
    ''', (asdict(entry) for entry in entries))


def read_playback_log(db: Connection, call_id: str) -> list[HistoryPlayback]:
    rows = db.execute('SELECT * FROM history_playback WHERE call_id = ? ORDER BY sequence', (call_id,))
    return [HistoryPlayback(**dict(row)) for row in rows]


def collect_playback_log(db: Connection, call_id: str) -> list[HistoryPlayback]:
    return list_playback(db, call_id)


def collect_handoff_log(db: Connection, call_id: str) -> list[dict]:
    return list_call_handoffs(db, call_id)
