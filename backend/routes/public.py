"""Public endpoints used by the staff phone page. Rate limited; they expose no admin data.

Nobody has to be registered first: the person types their name, picks their unit, types their grade
(and the name of their institution if they are not hospital staff) and signs.
"""
from flask import Blueprint, current_app, jsonify, request

from ..attendance_service import attendance_state, get_meeting_by_token, record_attendance
from ..extensions import limiter
from ..firebase import get_db
from ..settings_service import public_settings
from ..signature_service import validate_signature
from ..standard_units import category_rank
from ..utils import ApiError, clean, clean_person_name, fmt_local

bp = Blueprint("public", __name__, url_prefix="/api/public")


def _limit():
    return current_app.config["PUBLIC_RATE_LIMIT"]


def _failed(resp):
    return resp.status_code >= 400


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Invalid request.", 400)
    return data


@bp.get("/settings")
@limiter.limit(_limit)
def settings():
    return jsonify(public_settings())


@bp.get("/meeting/<token>")
@limiter.limit(_limit)
def meeting_info(token):
    snap = get_meeting_by_token(token)
    m = snap.to_dict()
    is_open, message = attendance_state(m)
    departments = [
        {"id": d.id, "name": d.to_dict().get("name"), "category": d.to_dict().get("category", "")}
        for d in get_db().collection("departments").stream()
        if d.to_dict().get("active", True)
    ]
    departments.sort(key=lambda d: (category_rank(d["category"]), (d["name"] or "").lower()))
    return jsonify({
        "hospital": public_settings(),
        "meeting": {"title": m.get("title"), "description": m.get("description", ""), "date": m.get("date"),
                    "startTime": m.get("startTime", ""), "endTime": m.get("endTime", ""), "venue": m.get("venue")},
        "attendanceOpen": is_open,
        "message": message,
        "departments": departments,
    })


@bp.post("/submit")
@limiter.limit("120 per minute")
@limiter.limit("20 per minute", deduct_when=_failed)  # only FAILED attempts count against the stricter limit
def submit():
    """Everything is validated here on the server; browser-supplied times or ids are never trusted."""
    data = _json_body()
    meeting_snap = get_meeting_by_token(data.get("token"))
    is_open, message = attendance_state(meeting_snap.to_dict())
    if not is_open:
        raise ApiError(message, 403)

    name = clean_person_name(data.get("fullName"))
    unit = get_db().collection("departments").document(clean(data.get("departmentId"), 60) or "-").get()
    if not unit.exists or not unit.to_dict().get("active", True):
        raise ApiError("Please select your unit.")
    grade = clean(data.get("grade"), 60)
    if len(grade) < 2:
        raise ApiError("Please enter your grade.")
    institution = clean(data.get("institution"), 100)
    if institution and len(institution) < 2:
        raise ApiError("Please enter the full name of your institution, or leave it blank.")
    signature = validate_signature(data.get("signature"))
    if data.get("confirm") is not True:
        raise ApiError("Please confirm before submitting.", 400)

    record, _ = record_attendance(meeting_snap, {
        "fullName": name, "departmentId": unit.id, "departmentName": unit.to_dict().get("name"),
        "grade": grade, "institution": institution,
    }, method="QR", signature=signature)
    m = meeting_snap.to_dict()
    return jsonify({
        "message": "ATTENDANCE RECORDED SUCCESSFULLY",
        "fullName": record["fullName"],
        "departmentName": record["departmentName"],
        "grade": record["grade"],
        "institution": record["institution"],
        "meetingTitle": m.get("title"),
        "meetingDate": m.get("date"),
        "attendedAt": fmt_local(record["attendedAt"]),
    })
