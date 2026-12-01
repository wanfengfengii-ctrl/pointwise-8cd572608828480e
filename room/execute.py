from http_json import ApiError, identifier
from room.adjustment import GainChange, GainRangeError, project_levels
from room.history import append_operation, find_remote_result, record_remote_result
from room.levels import read_levels, write_levels
from room import trial
from session.store import get_session


def _probe(levels, change):
    try:
        return project_levels(levels, change)
    except GainRangeError:
        return None


def execute_adjustment(database, hall, body):
    request_id = identifier(body.get("request_id"))
    change = GainChange.from_payload(body.get("change"))
    parameters = change.to_payload()
    with database.write_transaction() as connection:
        previous = find_remote_result(connection, hall, request_id)
        if previous is not None:
            if previous["change"] != parameters:
                raise ApiError("parameter_conflict", 409)
            return previous

        if get_session(connection, hall)["status"] != "open":
            raise ApiError("closed_session", 409)

        current_trial = trial.read_trial(connection, hall)
        active = current_trial is not None and current_trial["status"] == "active"
        levels = read_levels(connection, hall)
        identity = {"hall": hall, "request_id": request_id, "change": parameters}

        if not active:
            try:
                after = project_levels(levels, change)
            except GainRangeError as error:
                result = {**identity, "status": "rejected", "reason": error.code}
            else:
                before = {channel: levels[channel] for channel in after}
                write_levels(connection, hall, after)
                result = append_operation(connection, hall, "remote", request_id, {
                    **identity, "status": "applied", "before": before, "after": after,
                })
            record_remote_result(connection, hall, request_id, result)
            return result

        # A trial is active: check the actual view and the untouched reference view.
        reference_levels = current_trial["reference_levels"]
        actual_projected = _probe(levels, change)
        reference_projected = _probe(reference_levels, change)

        if actual_projected is None and reference_projected is None:
            result = {**identity, "status": "rejected", "reason": "range_exceeded"}
            record_remote_result(connection, hall, request_id, result)
            return result

        if actual_projected is None:
            # Only the reference view admits the order.
            if trial.TRIAL_POLICY == "keep_trial":
                result = {**identity, "status": "rejected", "reason": "trial_conflict"}
                record_remote_result(connection, hall, request_id, result)
                return result
            reference_after = {**reference_levels, **reference_projected}
            result = trial.apply_formal_and_discard(
                connection, hall, request_id, change, parameters, reference_after,
            )
            record_remote_result(connection, hall, request_id, result)
            return result

        if reference_projected is None:
            # Only the actual view is legal.
            result = {**identity, "status": "rejected", "reason": "trial_conflict"}
            record_remote_result(connection, hall, request_id, result)
            return result

        # Both views are legal: apply normally and advance the reference view.
        before = {channel: levels[channel] for channel in actual_projected}
        write_levels(connection, hall, actual_projected)
        result = append_operation(connection, hall, "remote", request_id, {
            **identity, "status": "applied", "before": before, "after": actual_projected,
        })
        reference_before = {channel: reference_levels[channel] for channel in actual_projected}
        reference_after = {**reference_levels, **reference_projected}
        trial.update_reference(connection, hall, reference_projected)
        trial.record_reference_operation(
            connection, hall, result["sequence"], reference_before,
            {channel: reference_after[channel] for channel in actual_projected},
        )
        record_remote_result(connection, hall, request_id, result)
        return result
