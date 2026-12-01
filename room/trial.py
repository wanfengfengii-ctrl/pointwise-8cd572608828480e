import json

from http_json import ApiError, identifier
from room.adjustment import GainChange, GainRangeError, project_levels
from room.history import insert_operation, next_sequence
from room.levels import read_levels, write_levels


# One published policy for the whole service. "keep_trial" keeps an active trial
# when only the reference view admits a formal order; "apply_formal" discards the
# trial and completes the formal order in the same effect.
TRIAL_POLICY = "keep_trial"


def initialize_trials(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS trials (
            hall TEXT PRIMARY KEY REFERENCES sessions (hall),
            status TEXT NOT NULL CHECK (status IN ('active', 'kept', 'discarded')),
            reference_levels TEXT NOT NULL,
            begin_change TEXT NOT NULL
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS trial_receipts (
            hall TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            request_id TEXT,
            action TEXT NOT NULL CHECK (action IN ('begin', 'keep', 'discard')),
            result TEXT NOT NULL,
            PRIMARY KEY (hall, sequence)
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS trial_formal_operations (
            hall TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            result TEXT NOT NULL,
            PRIMARY KEY (hall, sequence)
        )
    ''')


def read_trial(connection, hall):
    row = connection.execute(
        "SELECT status, reference_levels, begin_change FROM trials WHERE hall = ?", (hall,)
    ).fetchone()
    if row is None:
        return None
    return {
        "status": row["status"],
        "reference_levels": json.loads(row["reference_levels"]),
        "begin_change": json.loads(row["begin_change"]),
    }


def require_trial(connection, hall):
    trial = read_trial(connection, hall)
    if trial is None:
        raise ApiError("unknown_trial", 404)
    return trial


def find_receipt(connection, hall, request_id):
    if request_id is None:
        return None
    row = connection.execute(
        "SELECT result FROM trial_receipts WHERE hall = ? AND request_id = ?",
        (hall, request_id),
    ).fetchone()
    return None if row is None else json.loads(row["result"])


def list_receipts(connection, hall):
    rows = connection.execute(
        "SELECT result FROM trial_receipts WHERE hall = ? ORDER BY sequence", (hall,)
    )
    return [json.loads(row["result"]) for row in rows]


def _parse_change(payload):
    return GainChange.from_payload(payload)


def begin_trial(connection, hall, body):
    request_id = identifier(body.get("request_id"))
    # The same identifier space as ordinary actions inside a hall, so apply the
    # usual identifier validation even though trial request ids are separate.
    previous = find_receipt(connection, hall, request_id)
    if previous is not None:
        if previous["action"] == "begin" and previous["change"] == _payload_change(body):
            return previous
        raise ApiError("trial_conflict", 409)
    trial = read_trial(connection, hall)
    if trial is not None:
        raise ApiError("trial_conflict", 409)
    from session.store import get_session
    if get_session(connection, hall)["status"] != "open":
        raise ApiError("closed_session", 409)
    change = _trial_change(body)
    levels = read_levels(connection, hall)
    change.require_channels(levels)
    before = {channel: levels[channel] for channel in levels}
    try:
        projected = project_levels(levels, change)
    except GainRangeError:
        raise ApiError("range_exceeded", 422)
    write_levels(connection, hall, projected)
    after = {**before, **projected}
    sequence = next_sequence(connection, hall)
    result = {
        "hall": hall, "request_id": request_id, "action": "begin",
        "status": "active", "sequence": sequence,
        "change": change.to_payload(), "before": before, "after": after,
    }
    connection.execute('''
        INSERT INTO trial_receipts (hall, sequence, request_id, action, result)
        VALUES (?, ?, ?, 'begin', ?)
    ''', (hall, sequence, request_id, json.dumps(result)))
    connection.execute('''
        INSERT INTO trials (hall, status, reference_levels, begin_change)
        VALUES (?, 'active', ?, ?)
    ''', (hall, json.dumps(before), json.dumps(change.to_payload())))
    return result


def dispose_trial(connection, hall, body, action):
    request_id = identifier(body.get("request_id"))
    previous = find_receipt(connection, hall, request_id)
    if previous is not None:
        if previous["action"] == action:
            return previous
        raise ApiError("trial_conflict", 409)
    trial = require_trial(connection, hall)
    if trial["status"] != "active":
        raise ApiError("trial_conflict", 409)
    from session.store import get_session
    if get_session(connection, hall)["status"] != "open":
        raise ApiError("closed_session", 409)
    status = "kept" if action == "keep" else "discarded"
    actual = read_levels(connection, hall)
    before = {channel: actual[channel] for channel in actual}
    if action == "discard":
        write_levels(connection, hall, trial["reference_levels"])
        after = {channel: trial["reference_levels"][channel] for channel in actual}
    else:
        after = dict(before)
    sequence = next_sequence(connection, hall)
    result = {
        "hall": hall, "request_id": request_id, "action": action,
        "status": status, "sequence": sequence, "before": before, "after": after,
    }
    _store_disposal(connection, hall, sequence, request_id, action, result,
                    trial["reference_levels"], status)
    return result


def _store_disposal(connection, hall, sequence, request_id, action, result,
                    reference_levels, status, trigger_request_id=None):
    stored = dict(result)
    if trigger_request_id is not None:
        stored["trigger_request_id"] = trigger_request_id
    connection.execute('''
        INSERT INTO trial_receipts (hall, sequence, request_id, action, result)
        VALUES (?, ?, ?, ?, ?)
    ''', (hall, sequence, request_id, action, json.dumps(stored)))
    connection.execute(
        "UPDATE trials SET status = ?, reference_levels = ? WHERE hall = ?",
        (status, json.dumps(reference_levels), hall),
    )


def _trial_change(body):
    change = _parse_change(body.get("change"))
    # Opening a trial is limited to one positive-gain transfer.
    if change.kind != "transfer" or not isinstance(change.steps, int) or not 1 <= change.steps <= 10:
        raise ApiError("invalid_change")
    return change


def _payload_change(body):
    return GainChange.from_payload(body.get("change")).to_payload()


def trial_snapshot(connection, hall):
    trial = require_trial(connection, hall)
    return {
        "hall": hall,
        "status": trial["status"],
        "policy": TRIAL_POLICY,
        "levels": read_levels(connection, hall),
        "reference_levels": trial["reference_levels"],
        "receipts": list_receipts(connection, hall),
    }


def update_reference(connection, hall, projected):
    trial = read_trial(connection, hall)
    if trial is None or trial["status"] != "active":
        return
    reference = {**trial["reference_levels"], **projected}
    connection.execute(
        "UPDATE trials SET reference_levels = ? WHERE hall = ?",
        (json.dumps(reference), hall),
    )


def record_reference_operation(connection, hall, sequence, reference_before, reference_after):
    trial = read_trial(connection, hall)
    if trial is None or trial["status"] != "active":
        return
    connection.execute('''
        INSERT INTO trial_formal_operations (hall, sequence, result) VALUES (?, ?, ?)
    ''', (hall, sequence, json.dumps({
        "sequence": sequence,
        "reference_before": reference_before,
        "reference_after": reference_after,
    })))


def apply_formal_and_discard(connection, hall, request_id, change, parameters, reference_after):
    # Single effect: the formal order lands and the active trial is discarded.
    actual = read_levels(connection, hall)
    before = {channel: actual[channel] for channel in actual}
    trial = require_trial(connection, hall)
    reference_before = dict(trial["reference_levels"])
    # Actual view was out of range; take the target levels directly from the
    # reference projection's affected channels, which is exactly the order asked.
    target = {channel: reference_after[channel] for channel in (change.source, change.target)}
    write_levels(connection, hall, target)
    after = {**before, **target}
    sequence = next_sequence(connection, hall)
    receipt = {
        "hall": hall, "request_id": request_id, "change": parameters,
        "status": "applied", "sequence": sequence, "before": before, "after": after,
    }
    insert_operation(connection, hall, sequence, "remote", request_id, receipt)
    discard = {
        "hall": hall, "request_id": request_id, "action": "discard",
        "status": "discarded", "sequence": sequence, "before": before, "after": after,
        "trigger_request_id": request_id,
    }
    _store_disposal(connection, hall, sequence, request_id, "discard", discard,
                    reference_before, "discarded", trigger_request_id=request_id)
    return receipt


def trial_report_block(connection, hall):
    trial = read_trial(connection, hall)
    if trial is None:
        return None
    rows = connection.execute(
        "SELECT result FROM trial_formal_operations WHERE hall = ? ORDER BY sequence", (hall,)
    )
    formal_operations = [json.loads(row["result"]) for row in rows]
    return {
        "hall": hall,
        "status": trial["status"],
        "policy": TRIAL_POLICY,
        "levels": read_levels(connection, hall),
        "reference_levels": trial["reference_levels"],
        "receipts": list_receipts(connection, hall),
        "formal_operations": formal_operations,
    }


def ensure_closeable(connection, hall):
    trial = read_trial(connection, hall)
    if trial is not None and trial["status"] == "active":
        raise ApiError("trial_active", 409)
