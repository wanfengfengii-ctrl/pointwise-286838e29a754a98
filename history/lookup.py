from dataclasses import asdict
from sqlite3 import Connection

from dial.playout import playback_dict
from dial.handoff import read_handoff_log
from history.playback_log import read_playback_log
from history.receipts import read_close_receipt


def get_call_history(db: Connection, call_id: str) -> dict:
    receipt = read_close_receipt(db, call_id)
    if receipt is None:
        return {'state': 'not_ready', 'call_id': call_id}
    history = {
        'state': 'closed',
        'receipt': asdict(receipt),
        'playback': [playback_dict(entry) for entry in read_playback_log(db, call_id)],
    }
    handoffs = read_handoff_log(db, call_id)
    if handoffs:
        history['handoffs'] = handoffs
    return history
