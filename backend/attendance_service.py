"""Core business logic: meeting state, token lookup, attendance creation and statistics.

Staff do NOT have to be registered to record attendance. A person is identified for duplicate
protection by (name, unit, institution): the attendance document id is derived from them plus the
meeting id, and the record is written with create(), so the same person cannot be recorded twice
in one meeting, even for simultaneous submissions.
"""
import hashlib
import re
from datetime import timedelta

from firebase_admin import firestore
from google.api_core.exceptions import AlreadyExists

from .firebase import get_db
from .utils import ApiError, clean, doc_dict, fmt_local, hash_token, now_utc, parse_local, serialize, to_local


# ---------- meeting state ----------
def attendance_state(meeting, now=None):
    """Returns (is_open, message). Manual 'open' overrides times; otherwise the
    opening/closing window decides. Cancelled/closed meetings never accept attendance."""
    now = now or now_utc()
    status = meeting.get("status")
    if status == "cancelled":
        return False, "This meeting has been cancelled."
    if status == "closed":
        return False, "Attendance for this meeting is closed."
    if status == "open":
        return True, ""
    opening = parse_local(meeting.get("openingTime"))
    closing = parse_local(meeting.get("closingTime"))
    if closing and now > closing:
        return False, "Attendance for this meeting has closed."
    if opening and now >= opening:
        return True, ""
    return False, "Attendance for this meeting is not open yet."


def meeting_phase(meeting, now=None):
    now = now or now_utc()
    if meeting.get("status") == "cancelled":
        return "cancelled"
    is_open, _ = attendance_state(meeting, now)
    if is_open:
        return "active"
    if meeting.get("status") == "closed":
        return "completed"
    end = parse_local(f"{meeting.get('date')}T{meeting.get('endTime') or '23:59'}")
    if end and now > end:
        return "completed"
    return "upcoming"


def shape_meeting(meeting_dict, now=None):
    """Adds computed fields and strips internal ones. Input is already serialised."""
    now = now or now_utc()
    is_open, message = attendance_state(meeting_dict, now)
    out = dict(meeting_dict)
    for internal in ("qrId", "meetingCode", "codePrefix", "codeOrg"):
        out.pop(internal, None)
    out["attendanceOpen"] = is_open
    out["attendanceMessage"] = message
    out["phase"] = meeting_phase(meeting_dict, now)
    return out


# ---------- supervisor department scope (scope=None means unrestricted) ----------
def meeting_visible(meeting, scope):
    """Supervisors see hospital-wide meetings and meetings for their own units only."""
    if scope is None or meeting.get("audience") != "department":
        return True
    return meeting.get("departmentId") in scope


def ensure_meeting_visible(meeting, scope):
    if not meeting_visible(meeting, scope):
        raise ApiError("You do not have access to this meeting.", 403)


def scope_records(records, scope):
    return records if scope is None else [r for r in records if r.get("departmentId") in scope]


def scope_staff(staff_list, scope):
    return staff_list if scope is None else [s for s in staff_list if s.get("departmentId") in scope]


def get_meeting(meeting_id):
    snap = get_db().collection("meetings").document(meeting_id).get()
    if not snap.exists:
        raise ApiError("Meeting not found.", 404)
    return snap


# ---------- token lookup ----------
def get_meeting_by_token(token):
    token = clean(token, 100)
    if len(token) < 20:
        raise ApiError("This QR code is not valid.", 404)
    qr = get_db().collection("meetingQR").document(hash_token(token)).get()
    if not qr.exists or not (qr.to_dict() or {}).get("active"):
        raise ApiError("This QR code is not valid or is no longer active.", 404)
    snap = get_db().collection("meetings").document(qr.to_dict()["meetingId"]).get()
    if not snap.exists:
        raise ApiError("This QR code is not valid.", 404)
    return snap


# ---------- registered staff (optional: used only for the expected-attendee estimate) ----------
def all_staff():
    return [doc_dict(s) for s in get_db().collection("staff").stream()]


def expected_staff(meeting, staff_list):
    """Registered, active staff the meeting is expected to be attended by (an estimate)."""
    active = [s for s in staff_list if s.get("status") == "active"]
    if meeting.get("audience") == "department":
        return [s for s in active if s.get("departmentId") == meeting.get("departmentId")]
    return active


# ---------- people & attendance ----------
def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def person_key(full_name, department_id, institution=""):
    """Identifies a person for duplicate protection: name + unit + institution (case/spacing/punctuation ignored)."""
    return f"{_norm(full_name)}|{department_id}|{_norm(institution)}"


def attendance_doc_id(meeting_id, key):
    return f"{meeting_id}_{hashlib.sha256(key.encode()).hexdigest()[:32]}"


def record_attendance(meeting_snap, person, method="QR", created_by=None, reason="", signature=None):
    """Creates the attendance record atomically (record + signature in one batch).
    `person` = {fullName, departmentId, departmentName, grade, institution}."""
    meeting = meeting_snap.to_dict()
    now = now_utc()
    key = person_key(person["fullName"], person["departmentId"], person.get("institution", ""))
    db = get_db()
    ref = db.collection("attendance").document(attendance_doc_id(meeting_snap.id, key))
    record = {
        "meetingId": meeting_snap.id,
        "meetingTitle": meeting.get("title", ""),
        "fullName": person["fullName"],
        "departmentId": person["departmentId"],
        "departmentName": person["departmentName"],
        "grade": person.get("grade", ""),
        "institution": person.get("institution", ""),
        "staffId": "",
        "method": method,
        "status": "Present",
        "attendedAt": now,  # trusted server time
        "date": to_local(now).strftime("%Y-%m-%d"),
        "createdBy": created_by,
        "reason": reason,
        "history": [],
        "signed": bool(signature),
    }
    if signature:
        record["signatureRef"] = ref.id
    try:
        if signature:
            batch = db.batch()
            batch.create(ref, record)
            batch.set(db.collection("signatures").document(ref.id), {
                "meetingId": meeting_snap.id, "fullName": person["fullName"], "image": signature,
                "createdAt": firestore.SERVER_TIMESTAMP,
            })
            batch.commit()
        else:
            ref.create(record)
    except AlreadyExists:
        raise ApiError("Attendance has already been recorded for this person in this meeting.", 409)
    return record, ref.id


def shape_attendance(data, doc_id=None):
    """Prepare an attendance dict (raw Firestore values) for JSON output."""
    d = dict(data)
    if doc_id:
        d["id"] = doc_id
    at = d.get("attendedAt")
    d["attendedAtLocal"] = fmt_local(at) if at else ""
    d["time"] = d["attendedAtLocal"][11:] if at else ""
    return serialize(d)


def meeting_attendance(meeting_id, include_voided=True):
    snaps = get_db().collection("attendance").where("meetingId", "==", meeting_id).stream()
    rows = [shape_attendance(s.to_dict(), s.id) for s in snaps]
    if not include_voided:
        rows = [r for r in rows if r.get("status") == "Present"]
    rows.sort(key=lambda r: r.get("attendedAt", ""))
    for i, r in enumerate(rows, 1):
        r["serial"] = i
    return rows


def meeting_stats(meeting, records, staff_list):
    """Attended = everyone recorded (registered or not). Expected/not-yet use REGISTERED staff only;
    a registered staff member counts as attended when someone with the same name and unit signed."""
    expected = expected_staff(meeting, staff_list)
    present = [r for r in records if r.get("status") == "Present"]
    seen = {f"{_norm(r.get('fullName'))}|{r.get('departmentId')}" for r in present if not r.get("institution")}
    not_yet = [s for s in expected if f"{_norm(s.get('fullName'))}|{s.get('departmentId')}" not in seen]
    n_expected = len(expected)
    pct = round(min(len(present) / n_expected, 1) * 100, 1) if n_expected else 0
    return {
        "expected": n_expected,
        "attended": len(present),
        "notYet": len(not_yet),
        "percentage": pct,
        "note": "Expected counts are estimates from REGISTERED staff. People who are not registered are still counted as attended.",
    }, [
        {"id": s["id"], "fullName": s.get("fullName"), "staffId": s.get("staffId"),
         "departmentId": s.get("departmentId"), "departmentName": s.get("departmentName")}
        for s in sorted(not_yet, key=lambda s: (s.get("fullName") or "").lower())
    ]


def default_window(date, start_time, end_time, settings):
    """Default attendance window. Start/end times are optional: without them attendance is open all day."""
    start = parse_local(f"{date}T{start_time or '00:00'}")
    end = parse_local(f"{date}T{end_time or '23:59'}")
    opening = start - timedelta(minutes=int(settings["defaultOpenMinutesBefore"])) if start_time else start
    closing = end + timedelta(minutes=int(settings["defaultCloseMinutesAfter"])) if end_time else end
    return opening.strftime("%Y-%m-%dT%H:%M"), closing.strftime("%Y-%m-%dT%H:%M")
