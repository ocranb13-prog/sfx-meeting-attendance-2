"""End-to-end test of the main workflow against an in-memory Firestore fake.

Run from the project root:   python -m tests.test_workflow
"""
import base64
import io
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import firebase_admin  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from tests.fake_firestore import FakeDB  # noqa: E402

firebase_admin._apps["test"] = object()  # make init_firebase() a no-op

import backend.firebase as fb  # noqa: E402

db = FakeDB()
fb._db = db

from backend import create_app  # noqa: E402
from backend.extensions import limiter  # noqa: E402

app = create_app()
limiter.enabled = False  # switched on again for the dedicated brute-force test at the end
client = app.test_client()
FAILS = []


def check(name, cond, extra=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def signature_png(ink=True):
    im = Image.new("RGBA", (600, 200), (0, 0, 0, 0))
    if ink:
        ImageDraw.Draw(im).line([(40, 150), (150, 40), (260, 160), (380, 60), (540, 140)], fill=(0, 0, 0, 255), width=6)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def as_user(uid, role="super_admin", perms=None, departmentIds=None):
    db.data.setdefault("users", {})[uid] = {"email": f"{uid}@x.org", "name": uid, "role": role, "active": True,
                                           "permissions": perms or [], "departmentIds": departmentIds or []}
    return {"Authorization": "Bearer t"}


TZ = ZoneInfo("Africa/Accra")
today = datetime.now(TZ).strftime("%Y-%m-%d")
yesterday = (datetime.now(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
tomorrow = (datetime.now(TZ) + timedelta(days=2)).strftime("%Y-%m-%d")

with mock.patch("backend.auth.fb_auth.verify_id_token", side_effect=lambda t, check_revoked=True: {"uid": CURRENT["uid"]}):
    CURRENT = {"uid": "boss"}
    H = as_user("boss")

    # ---------- units; staff registration still works (but is NOT needed to attend) ----------
    for name in ("Eye Unit", "IT"):
        r = client.post("/api/admin/departments", json={"name": name}, headers=H)
        check(f"create unit {name}", r.status_code == 201, r.get_data(as_text=True))
    depts = client.get("/api/admin/departments", headers=H).get_json()["departments"]
    eye = next(d for d in depts if d["name"] == "Eye Unit")["id"]
    it = next(d for d in depts if d["name"] == "IT")["id"]
    r = client.post("/api/admin/staff", json={"fullName": "Mary Asare", "staffId": "SF001", "departmentId": eye}, headers=H)
    check("register staff feature still works", r.status_code == 201, r.get_data(as_text=True))
    check("duplicate Staff ID still rejected on registration",
          client.post("/api/admin/staff", json={"fullName": "X Y", "staffId": "sf001", "departmentId": eye}, headers=H).status_code == 409)

    # ---------- organising a meeting: only title, description, date, venue are required ----------
    full = {"title": "Monthly Staff Meeting", "description": "Monthly review", "date": today, "venue": "Hall"}
    for missing in ("title", "description", "date", "venue"):
        body = {k: v for k, v in full.items() if k != missing}
        r = client.post("/api/admin/meetings", json=body, headers=H)
        check(f"meeting without {missing} is rejected", r.status_code == 400 and missing[:4] in r.get_json()["error"].lower(), r.get_data(as_text=True))
    r = client.post("/api/admin/meetings", json={**full, "description": "  "}, headers=H)
    check("blank description is rejected", r.status_code == 400)
    r = client.post("/api/admin/meetings", json=full, headers=H)
    check("meeting with ONLY the 4 required fields is created", r.status_code == 201, r.get_data(as_text=True))
    mid = r.get_json()["id"]
    m = client.get(f"/api/admin/meetings/{mid}", headers=H).get_json()["meeting"]
    check("optional fields default sensibly (no times, no category, hospital-wide)",
          m["startTime"] == "" and m["endTime"] == "" and m["category"] == "" and m["audience"] == "hospital")
    r = client.post("/api/admin/meetings", json={**full, "title": "Full detail meeting", "startTime": "09:00", "endTime": "10:30",
                                                 "category": "Management Meeting", "audience": "department", "departmentId": eye}, headers=H)
    check("meeting with all optional fields is also accepted", r.status_code == 201, r.get_data(as_text=True))
    check("only a start time is accepted", client.post("/api/admin/meetings", json={**full, "title": "Only start", "startTime": "09:00"}, headers=H).status_code == 201)
    check("unknown category rejected", client.post("/api/admin/meetings", json={**full, "category": "Nonsense"}, headers=H).status_code == 400)
    check("end time before start time rejected", client.post("/api/admin/meetings", json={**full, "startTime": "10:00", "endTime": "09:00"}, headers=H).status_code == 400)

    # ---------- the staff page: Name, Unit, Grade, (Institution), Signature - NO registration ----------
    token = next(v["token"] for v in db.data["meetingQR"].values() if v["meetingId"] == mid and v["active"])
    pub = lambda **j: client.post("/api/public/submit", json={"token": token, **j})
    info = client.get(f"/api/public/meeting/{token}").get_json()
    check("QR opens the right meeting", info["meeting"]["title"] == "Monthly Staff Meeting")
    check("a meeting without times is open all day", info["attendanceOpen"] is True, str(info))
    check("units are offered for selection", {d["name"] for d in info["departments"]} == {"Eye Unit", "IT"})
    check("public page does not expose any code, Staff ID or staff list", "staffId" not in str(info) and "code" not in str(info).lower() and "fullName" not in str(info))

    ok = dict(confirm=True, fullName="Benard Ocran", departmentId=it, grade="IT Officer", signature=signature_png())
    for field, bad in (("fullName", ""), ("fullName", "Jo"), ("fullName", "B3nard <script>"), ("departmentId", ""), ("departmentId", "nope"),
                       ("grade", ""), ("signature", None), ("signature", "data:image/png;base64,AAAA")):
        r = pub(**{**ok, field: bad})
        check(f"rejected: {field} = {bad!r}", r.status_code == 400, r.get_data(as_text=True))
    check("blank signature rejected", pub(**{**ok, "signature": signature_png(False)}).status_code == 400)
    check("missing confirmation rejected", pub(**{k: v for k, v in ok.items() if k != "confirm"}).status_code == 400)
    check("nothing saved by the rejected attempts", not db.data.get("attendance"))

    r = pub(**ok)
    check("an UNREGISTERED person can record attendance", r.status_code == 200 and r.get_json()["message"] == "ATTENDANCE RECORDED SUCCESSFULLY", r.get_data(as_text=True))
    check("success screen returns name, unit and grade", r.get_json()["fullName"] == "Benard Ocran" and r.get_json()["departmentName"] == "IT" and r.get_json()["grade"] == "IT Officer")
    check("no staff record was created by attending", len(db.data["staff"]) == 1)
    r = pub(**{**ok, "fullName": "  benard   OCRAN "})
    check("duplicate (same name + unit, different case/spacing) rejected", r.status_code == 409)
    r = pub(**{**ok, "departmentId": eye})
    check("same name in a different unit is a different person", r.status_code == 200)

    # visitors from another institution
    r = pub(**{**ok, "fullName": "Kofi Visitor", "grade": "Lecturer", "institution": "KNUST"})
    check("institution is optional and accepted for non-staff", r.status_code == 200 and r.get_json()["institution"] == "KNUST")
    check("institution can be left blank", pub(**{**ok, "fullName": "Ama Local", "institution": ""}).status_code == 200)
    r = pub(**{**ok, "fullName": "Kofi Visitor", "grade": "Lecturer", "institution": "UG"})
    check("same name from a different institution is allowed", r.status_code == 200)

    # ---------- admin dashboard sees the records ----------
    att = client.get(f"/api/admin/meetings/{mid}/attendance", headers=H).get_json()
    rows = {(r["fullName"], r["departmentName"]): r for r in att["records"]}
    rec = rows[("Benard Ocran", "IT")]
    check("admin sees name, unit, grade, method and server time",
          rec["grade"] == "IT Officer" and rec["method"] == "QR" and rec["signed"] is True and rec["attendedAtLocal"] != "")
    check("admin sees the institution for visitors", rows[("Kofi Visitor", "IT")]["institution"] in ("KNUST", "UG"))
    check("5 attendance records in the meeting", att["stats"]["attended"] == 5, str(att["stats"]))
    sig = client.get(f"/api/admin/attendance/{rec['id']}/signature", headers=H)
    check("admin can view the signature", sig.status_code == 200 and sig.get_json()["image"].startswith("data:image/png"))
    dash = client.get("/api/admin/dashboard", headers=H)
    check("dashboard still loads and counts the attendance", dash.status_code == 200 and dash.get_json()["stats"]["attendanceRecords"] >= 5, dash.get_data(as_text=True)[:200])

    # a registered staff member who signs counts as attended (matched by name + unit)
    check("registered staff member is in the 'not yet attended' list before signing",
          any(x["fullName"] == "Mary Asare" for x in att["notAttended"]))
    pub(**{**ok, "fullName": "mary asare", "departmentId": eye, "grade": "Nurse"})
    att = client.get(f"/api/admin/meetings/{mid}/attendance", headers=H).get_json()
    check("... and is removed from it after signing (same name + unit)", not any(x["fullName"] == "Mary Asare" for x in att["notAttended"]))

    # ---------- times: closing rules still enforced on the server ----------
    def new_meeting(**kw):
        mid_ = client.post("/api/admin/meetings", json={**full, **kw}, headers=H).get_json()["id"]
        tok = next(v["token"] for v in db.data["meetingQR"].values() if v["meetingId"] == mid_ and v["active"])
        return mid_, (lambda **j: client.post("/api/public/submit", json={"token": tok, **j}))
    past_id, past_pub = new_meeting(title="Yesterday meeting", date=yesterday, startTime="09:00", endTime="10:00")
    r = past_pub(**ok)
    check("submitting after the attendance period closed is rejected", r.status_code == 403 and "closed" in r.get_json()["error"].lower(), r.get_data(as_text=True))
    check("browser-supplied time cannot bypass the closed period", past_pub(**ok, attendedAt="2000-01-01").status_code == 403)
    check("nothing saved for the closed meeting", not [a for a in db.data["attendance"].values() if a["meetingId"] == past_id])
    _, future_pub = new_meeting(title="Future meeting", date=tomorrow, startTime="09:00", endTime="10:00")
    check("before the attendance period opens is rejected", future_pub(**ok).status_code == 403)
    manual_id, manual_pub = new_meeting(title="Manually closed")
    client.post(f"/api/admin/meetings/{manual_id}/close", headers=H)
    check("manually closed meeting rejects attendance", manual_pub(**ok).status_code == 403)
    client.post(f"/api/admin/meetings/{manual_id}/open", headers=H)
    check("reopened meeting accepts attendance again", manual_pub(**ok).status_code == 200)
    client.post(f"/api/admin/meetings/{manual_id}/cancel", json={"reason": "no longer needed"}, headers=H)
    check("cancelled meeting rejects attendance", manual_pub(**{**ok, "fullName": "Someone Else"}).status_code == 403)
    check("invalid QR token rejected", client.post("/api/public/submit", json={"token": "x" * 40, **ok}).status_code == 404)

    # ---------- admin: manual attendance, corrections, history ----------
    r = client.post(f"/api/admin/meetings/{mid}/attendance/manual", json={"fullName": "Late Person", "departmentId": it, "grade": "Driver", "reason": "phone battery died"}, headers=H)
    check("admin can add attendance manually (name, unit, grade, reason)", r.status_code == 201, r.get_data(as_text=True))
    check("manual entry needs a reason", client.post(f"/api/admin/meetings/{mid}/attendance/manual", json={"fullName": "No Reason", "departmentId": it, "grade": "Driver"}, headers=H).status_code == 400)
    check("manual duplicate rejected", client.post(f"/api/admin/meetings/{mid}/attendance/manual", json={"fullName": "late person", "departmentId": it, "grade": "Driver", "reason": "again again"}, headers=H).status_code == 409)
    r = client.put(f"/api/admin/attendance/{rec['id']}", json={"status": "Voided", "reason": "entered by mistake"}, headers=H)
    check("admin can void a record with a reason (nothing deleted)", r.status_code == 200 and rec["id"] in db.data["attendance"])
    hist = client.get("/api/admin/attendance?q=lecturer", headers=H).get_json()["records"]
    check("attendance history can be searched by grade", hist and all(h["grade"] == "Lecturer" for h in hist))
    hist = client.get("/api/admin/attendance?q=knust", headers=H).get_json()["records"]
    check("... and by institution", len(hist) == 1 and hist[0]["institution"] == "KNUST")

    # ---------- reports and printing ----------
    check("PDF register generates (grade, institution, signatures)", client.get(f"/api/admin/reports/meeting/{mid}.pdf", headers=H).data[:4] == b"%PDF")
    check("Excel register generates", client.get(f"/api/admin/reports/meeting/{mid}.xlsx", headers=H).status_code == 200)
    check("summary report generates", client.get("/api/admin/reports/summary", headers=H).status_code == 200)
    check("QR PNG generates", client.get(f"/api/admin/meetings/{mid}/qr.png", headers=H).data[:4] == b"\x89PNG")
    check("QR PDF generates for a meeting without times", client.get(f"/api/admin/meetings/{mid}/qr.pdf", headers=H).data[:4] == b"%PDF")

    # ---------- the old code features are gone ----------
    check("staff codes endpoint is gone", client.get(f"/api/admin/meetings/{mid}/codes", headers=H).status_code == 404)
    check("old verify / code endpoints are gone", client.post("/api/public/verify", json={"token": token}).status_code in (404, 405)
          and client.post("/api/public/submit-code", json={"token": token}).status_code in (404, 405))
    check("no codes are stored anywhere", not db.data.get("attendanceCodes") and not db.data.get("meetingCodes"))
    check("meeting data carries no code fields", not any(k in client.get(f"/api/admin/meetings/{mid}", headers=H).get_json()["meeting"] for k in ("meetingCode", "codePrefix", "codeOrg")))

    # ---------- permissions ----------
    CURRENT["uid"] = "sup"
    HS = as_user("sup", "supervisor", departmentIds=[it])
    sup = client.get(f"/api/admin/meetings/{mid}/attendance", headers=HS).get_json()
    check("supervisor only sees records for assigned units", sup["records"] and all(r["departmentId"] == it for r in sup["records"]))
    check("supervisor cannot view a signature from another unit",
          client.get(f"/api/admin/attendance/{next(r['id'] for r in att['records'] if r['departmentId'] == eye)}/signature", headers=HS).status_code == 403)
    check("supervisor cannot create meetings", client.post("/api/admin/meetings", json=full, headers=HS).status_code == 403)
    CURRENT["uid"] = "plain"
    HP = as_user("plain", "admin", ["attendance_view"])
    check("admin without permission cannot add attendance manually", client.post(f"/api/admin/meetings/{mid}/attendance/manual", json={}, headers=HP).status_code == 403)

    # ---------- repeated failed attempts are throttled ----------
    CURRENT["uid"] = "boss"
    limiter.enabled = True
    limiter.reset()
    statuses = [pub(**{**ok, "grade": ""}).status_code for _ in range(30)]
    check("repeated failed attempts are blocked (429)", 429 in statuses, str(set(statuses)))
    limiter.reset()
    limiter.enabled = False

print()
print("ALL PASSED" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
