from dataclasses import asdict, dataclass
from sqlite3 import Connection

from recordings.lookup import resolve_recording_asset


@dataclass(frozen=True)
class Playback:
    call_id: str
    selection_id: int
    sequence: int
    version: str
    recording_version: str
    asset_id: str
    digest: str
    digits: str
    tick: int
    origin_call_id: str | None = None
    origin_selection_id: int | None = None
    handoff_id: str | None = None


PLAYBACK_COLUMNS = (
    'call_id', 'selection_id', 'sequence', 'version', 'recording_version',
    'asset_id', 'digest', 'digits', 'tick',
    'origin_call_id', 'origin_selection_id', 'handoff_id',
)

_SCHEMA = '''
    CREATE TABLE playback (
        call_id TEXT NOT NULL, selection_id INTEGER NOT NULL, sequence INTEGER NOT NULL,
        version TEXT NOT NULL REFERENCES installed_versions,
        recording_version TEXT NOT NULL REFERENCES recordings,
        asset_id TEXT NOT NULL, digest TEXT NOT NULL, digits TEXT NOT NULL, tick INTEGER NOT NULL,
        origin_call_id TEXT, origin_selection_id INTEGER, handoff_id TEXT,
        PRIMARY KEY (call_id, selection_id), UNIQUE (call_id, sequence)
    )
'''


def _rebuild(db: Connection) -> None:
    db.execute('ALTER TABLE playback RENAME TO playback_old')
    db.execute(_SCHEMA)
    legacy = ('call_id', 'selection_id', 'sequence', 'version', 'recording_version',
              'asset_id', 'digest', 'digits', 'tick')
    db.execute(f'''
        INSERT INTO playback ({', '.join(PLAYBACK_COLUMNS)})
        SELECT {', '.join(legacy)}, NULL, NULL, NULL
        FROM playback_old ORDER BY call_id, sequence
    ''')
    db.execute('DROP TABLE playback_old')


def initialize_playout(db: Connection) -> None:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'playback'"
    ).fetchone()
    if row is None:
        db.execute(_SCHEMA)
        return
    columns = {item[1] for item in db.execute('PRAGMA table_info(playback)')}
    if 'origin_call_id' not in columns:
        _rebuild(db)


def playback_dict(playback: Playback) -> dict:
    data = asdict(playback)
    if data['handoff_id'] is None:
        del data['origin_call_id']
        del data['origin_selection_id']
        del data['handoff_id']
    return data


def read_playback(db: Connection, call_id: str, selection_id: int) -> Playback | None:
    row = db.execute('SELECT * FROM playback WHERE call_id = ? AND selection_id = ?', (
        call_id, selection_id,
    )).fetchone()
    return Playback(**dict(row)) if row is not None else None


def read_origin_playback(db: Connection, origin_call_id: str, origin_selection_id: int) -> Playback | None:
    """Find the one playback produced for a selection, whatever call aired it."""
    row = db.execute('''
        SELECT * FROM playback
        WHERE (origin_call_id IS NULL AND call_id = ? AND selection_id = ?)
           OR (origin_call_id = ? AND origin_selection_id = ?)
    ''', (origin_call_id, origin_selection_id, origin_call_id, origin_selection_id)).fetchone()
    return Playback(**dict(row)) if row is not None else None


def list_playback(db: Connection, call_id: str) -> list[Playback]:
    rows = db.execute('SELECT * FROM playback WHERE call_id = ? ORDER BY sequence', (call_id,))
    return [Playback(**dict(row)) for row in rows]


def next_local_number(db: Connection, call_id: str) -> int:
    selections = db.execute(
        'SELECT COALESCE(MAX(selection_id), 0) FROM selections WHERE call_id = ?', (call_id,)
    ).fetchone()[0]
    aired = db.execute(
        'SELECT COALESCE(MAX(selection_id), 0) FROM playback WHERE call_id = ?', (call_id,)
    ).fetchone()[0]
    return max(selections, aired) + 1


def record_playback(
    db: Connection, playback_call_id: str, origin_call_id: str, origin_selection_id: int,
    version: str, recording_version: str, digits: str, tick: int,
    handoff_id: str | None = None,
) -> Playback:
    existing = read_origin_playback(db, origin_call_id, origin_selection_id)
    if existing is not None:
        if (existing.call_id, existing.version, existing.recording_version, existing.digits,
                existing.tick, existing.handoff_id) != (
                playback_call_id, version, recording_version, digits, tick, handoff_id):
            raise ValueError('selection already has a different fixed playback')
        return existing
    asset = resolve_recording_asset(db, recording_version)
    sequence = db.execute('''
        SELECT COALESCE(MAX(sequence), 0) + 1 FROM playback WHERE call_id = ?
    ''', (playback_call_id,)).fetchone()[0]
    if playback_call_id == origin_call_id and handoff_id is None:
        local_number = origin_selection_id
    else:
        local_number = next_local_number(db, playback_call_id)
    playback = Playback(
        playback_call_id, local_number, sequence, version, recording_version,
        asset.asset_id, asset.digest, digits, tick,
        origin_call_id if handoff_id is not None else None,
        origin_selection_id if handoff_id is not None else None,
        handoff_id,
    )
    db.execute(f'''
        INSERT INTO playback ({', '.join(PLAYBACK_COLUMNS)})
        VALUES ({', '.join(':' + name for name in PLAYBACK_COLUMNS)})
    ''', asdict(playback))
    return playback
