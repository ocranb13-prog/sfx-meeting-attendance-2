"""Admin routes: attendance monitoring, manual additions and authorised corrections."""
from firebase_admin import firestore
from flask import Blueprint, g, jsonify, request

from ..attendance_service import (all_staff, ensure_meeting_visible, get_meeting, meeting_attendance, meeting_stats,
                                  record_attendance, scope_records, scope_staff, shape_attendance, shape_meeting)
from ..audit import log_action
from ..auth import require_auth, scope_departments
from ..firebase import get_db
from ..signature_service import SIGNATURES
from ..utils import ApiError, clean, clean_person_name, doc_dict, now_utc, parse_local, to_local

bp = Blueprint("attendance", __name__, url_prefix="/api/admin")


def _json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Invalid request.", 400)
    return data


def _reason(data):
    reason = clean(data.get("reason"), 300)
    if len(reason) < 5:
        raise ApiError("A reason of at least 5 characters is required.")
    return reason


@bp.get("/meetings/<meeting_id>/attendance")
@require_auth("attendance_view")
def meeting_attendance_route(meeting_id):
    snap = get_meeting(meeting_id)
    meeting = shape_meeting(doc_dict(snap))
    scope = scope_departments()
    ensure_meeting_visible(meeting, scope)
    records = scope_records(meeting_attendance(meeting_id), scope)
    stats, not_yet = meeting_stats(meeting, records, scope_staff(all_staff(), scope))
    return jsonify({"meeting": meeting, "records": records, "stats": stats, "notAttended": not_yet})


@bp.post("/meetings/<meeting_id>/attendance/manual")
@require_auth("attendance_manual")
def manual_attendance(meeting_id):
    data = _json()
    reason = _reason(data)
    meeting_snap = get_meeting(meeting_id)
    if meeting_snap.to_dict().get("status") == "cancelled":
        raise ApiError("This meeting has been cancelled.")
    name = clean_person_name(data.get("fullName"))
    unit = get_db().collection("departments").document(clean(data.get("departmentId"), 60) or "-").get()
    if not unit.exists:
        raise ApiError("Please select the unit.")
    grade = clean(data.get("grade"), 60)
    if len(grade) < 2:
        raise ApiError("Please enter the grade.")
    record, doc_id = record_attendance(meeting_snap, {
        "fullName": name, "departmentId": unit.id, "departmentName": unit.to_dict().get("name"),
        "grade": grade, "institution": clean(data.get("institution"), 100),
    }, method="Manual", created_by=g.user["uid"], reason=reason)
    log_action("attendance_manual_added", "attendance", doc_id,
               {"meeting": record["meetingTitle"], "name": record["fullName"], "reason": reason})
    return jsonify({"id": doc_id}), 201


@bp.put("/attendance/<att_id>")
@require_auth("attendance_manual")
def correct_attendance(att_id):
    """Corrections never delete or silently overwrite: the old values are appended to the
    record's history and the change is written to the audit log."""
    data = _json()
    reason = _reason(data)
    ref = get_db().collection("attendance").document(att_id)
    snap = ref.get()
    if not snap.exists:
        raise ApiError("Attendance record not found.", 404)
    old = snap.to_dict()

    status = clean(data.get("status"), 10) or old.get("status")
    if status not in ("Present", "Voided"):
        raise ApiError("Status must be Present or Voided.")
    update = {"status": status}
    new_time = clean(data.get("attendedAt"), 16)
    if new_time:
        dt = parse_local(new_time)
        if not dt:
            raise ApiError("Enter a valid attendance date and time.")
        update["attendedAt"] = dt
        update["date"] = to_local(dt).strftime("%Y-%m-%d")

    entry = {
        "changedAt": now_utc(), "changedBy": g.user["email"], "reason": reason,
        "previousStatus": old.get("status"),
        "previousAttendedAt": old.get("attendedAt"),
    }
    update["history"] = firestore.ArrayUnion([entry])
    update["lastCorrection"] = reason
    ref.update(update)
    log_action("attendance_corrected", "attendance", att_id,
               {"name": old.get("fullName"), "meeting": old.get("meetingTitle"),
                "from": old.get("status"), "to": status, "reason": reason})
    return jsonify({"ok": True})


@bp.get("/attendance")
@require_auth("attendance_view")
def attendance_history():
    meeting_id = clean(request.args.get("meetingId"), 60)
    dept = clean(request.args.get("departmentId"), 60)
    date_from, date_to = clean(request.args.get("dateFrom"), 10), clean(request.args.get("dateTo"), 10)
    q = clean(request.args.get("q"), 80).lower()

    query = get_db().collection("attendance")
    if meeting_id:
        query = query.where("meetingId", "==", meeting_id)
    rows = [shape_attendance(s.to_dict(), s.id) for s in query.limit(5000).stream()]
    rows = scope_records(rows, scope_departments())
    if dept:
        rows = [r for r in rows if r.get("departmentId") == dept]
    if date_from:
        rows = [r for r in rows if r.get("date", "") >= date_from]
    if date_to:
        rows = [r for r in rows if r.get("date", "") <= date_to]
    if q:
        rows = [r for r in rows if q in " ".join(str(r.get(k) or "") for k in ("fullName", "grade", "institution", "departmentName")).lower()]
    rows.sort(key=lambda r: r.get("attendedAt", ""), reverse=True)
    rows = rows[:1000]
    for i, r in enumerate(rows, 1):
        r["serial"] = i
        r.pop("history", None)
    return jsonify({"records": rows})


@bp.get("/attendance/<att_id>/signature")
@require_auth("attendance_view")
def attendance_signature(att_id):
    rec = get_db().collection("attendance").document(att_id).get()
    if not rec.exists:
        raise ApiError("Attendance record not found.", 404)
    scope = scope_departments()
    if scope is not None and rec.to_dict().get("departmentId") not in scope:
        raise ApiError("You do not have access to this record.", 403)
    sig = get_db().collection(SIGNATURES).document(att_id).get()
    if not sig.exists:
        raise ApiError("No signature was recorded for this attendance.", 404)
    return jsonify({"image": sig.to_dict().get("image")})
