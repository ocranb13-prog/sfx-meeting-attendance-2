"""Super Admin cleanup: permanently removes OLD meetings together with their attendance
records and QR codes. Staff, units, administrators, settings and audit logs are never touched.

Safety rules enforced on the server:
  * only Super Admins
  * only completed/cancelled meetings older than the cutoff (minimum 30 days)
  * an Excel export of exactly those records must have been downloaded in the last 2 hours
  * the request must carry the confirmation word DELETE
"""
from datetime import timedelta
from io import BytesIO

from firebase_admin import firestore
from flask import Blueprint, g, jsonify, request, send_file

from ..attendance_service import shape_attendance, shape_meeting
from ..audit import log_action
from ..auth import require_auth
from ..firebase import get_db
from ..report_service import build_cleanup_xlsx
from ..settings_service import get_settings
from ..utils import ApiError, doc_dict, now_utc, to_local

bp = Blueprint("cleanup", __name__, url_prefix="/api/admin/cleanup")

MIN_DAYS = 30
EXPORT_VALID_FOR = timedelta(hours=2)
MARKER = ("systemSettings", "cleanupExport")


def _cutoff(days_raw):
    try:
        days = int(days_raw)
    except (TypeError, ValueError):
        raise ApiError("Enter the number of days as a whole number.")
    if days < MIN_DAYS:
        raise ApiError(f"Records newer than {MIN_DAYS} days cannot be deleted.")
    cutoff = (to_local(now_utc()) - timedelta(days=days)).strftime("%Y-%m-%d")
    return days, cutoff


def _old_meetings(cutoff):
    rows = []
    for snap in get_db().collection("meetings").stream():
        m = shape_meeting(doc_dict(snap))
        if m["phase"] in ("completed", "cancelled") and (m.get("date") or "9999-99-99") < cutoff:
            rows.append(m)
    rows.sort(key=lambda m: m.get("date", ""))
    return rows


def _attendance_refs(meeting_id):
    return list(get_db().collection("attendance").where("meetingId", "==", meeting_id).stream())


@bp.get("/preview")
@require_auth(super_only=True)
def preview():
    days, cutoff = _cutoff(request.args.get("days"))
    counts = {}
    for s in get_db().collection("attendance").select(["meetingId"]).stream():
        mid = s.to_dict().get("meetingId")
        counts[mid] = counts.get(mid, 0) + 1
    meetings = _old_meetings(cutoff)
    rows = [{"id": m["id"], "title": m.get("title"), "date": m.get("date"), "records": counts.get(m["id"], 0)}
            for m in meetings]
    return jsonify({"days": days, "cutoff": cutoff, "meetings": rows,
                    "totals": {"meetings": len(rows), "attendance": sum(r["records"] for r in rows)}})


@bp.get("/export.xlsx")
@require_auth(super_only=True)
def export():
    days, cutoff = _cutoff(request.args.get("days"))
    meetings = _old_meetings(cutoff)
    if not meetings:
        raise ApiError("There are no old meetings to export.")
    records = {}
    for m in meetings:
        rows = [shape_attendance(s.to_dict(), s.id) for s in _attendance_refs(m["id"])]
        rows.sort(key=lambda r: r.get("attendedAt", ""))
        records[m["id"]] = rows
    data = build_cleanup_xlsx(meetings, records, get_settings(), g.user["name"] or g.user["email"])
    get_db().collection(MARKER[0]).document(MARKER[1]).set({
        "cutoff": cutoff, "meetings": len(meetings), "exportedBy": g.user["uid"],
        "exportedAt": firestore.SERVER_TIMESTAMP,
    })
    log_action("cleanup_exported", "cleanup", cutoff, {"meetings": len(meetings), "days": days})
    return send_file(BytesIO(data), as_attachment=True, download_name=f"attendance-archive-before-{cutoff}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _delete_in_batches(refs):
    db = get_db()
    for i in range(0, len(refs), 400):
        batch = db.batch()
        for ref in refs[i:i + 400]:
            batch.delete(ref)
        batch.commit()


@bp.post("/run")
@require_auth(super_only=True)
def run():
    data = request.get_json(silent=True) or {}
    days, cutoff = _cutoff(data.get("days"))
    if data.get("confirm") != "DELETE":
        raise ApiError("Type DELETE to confirm.")

    marker = get_db().collection(MARKER[0]).document(MARKER[1]).get()
    info = marker.to_dict() if marker.exists else None
    if not info or info.get("cutoff") != cutoff or not info.get("exportedAt") \
            or now_utc() - info["exportedAt"] > EXPORT_VALID_FOR:
        raise ApiError("Download the Excel export for this cutoff first (it stays valid for 2 hours).")

    meetings = _old_meetings(cutoff)
    if not meetings:
        raise ApiError("There are no old meetings to delete.")
    if len(meetings) > info.get("meetings", 0):
        raise ApiError("Records changed since your export. Please download a fresh export, then try again.")

    db = get_db()
    refs, attendance_count = [], 0
    for m in meetings:
        att = _attendance_refs(m["id"])
        attendance_count += len(att)
        refs += [s.reference for s in att]
        for name in ("meetingQR", "attendanceCodes", "signatures", "meetingCodes"):
            refs += [s.reference for s in db.collection(name).where("meetingId", "==", m["id"]).stream()]
        refs.append(db.collection("meetings").document(m["id"]))
    _delete_in_batches(refs)
    db.collection(MARKER[0]).document(MARKER[1]).delete()  # export must be repeated for the next cleanup
    log_action("cleanup_deleted", "cleanup", cutoff,
               {"meetings": len(meetings), "attendanceRecords": attendance_count, "days": days})
    return jsonify({"meetings": len(meetings), "attendance": attendance_count})
