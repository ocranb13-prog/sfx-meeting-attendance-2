"""Digital signatures: validation of what the browser sends, and loading them for reports.

Signatures are small PNG images stored in the `signatures` collection (doc id = attendance doc id),
written in the same atomic batch as the attendance record.
"""
import base64
import io

from PIL import Image

from .firebase import get_db
from .utils import ApiError

SIGNATURES = "signatures"


def validate_signature(data_url):
    """Returns the cleaned PNG data URL, or raises ApiError. Checked on the server: format,
    size, that it really is a PNG image, sensible dimensions and that something was drawn."""
    prefix = "data:image/png;base64,"
    if not isinstance(data_url, str) or not data_url.startswith(prefix) or len(data_url) > 150000:
        raise ApiError("Please sign in the box before submitting.")
    try:
        raw = base64.b64decode(data_url[len(prefix):], validate=True)
        Image.open(io.BytesIO(raw)).verify()
        img = Image.open(io.BytesIO(raw)).convert("RGBA")
    except Exception:
        raise ApiError("The signature could not be read. Please sign again.")
    w, h = img.size
    if not (100 <= w <= 1200 and 40 <= h <= 600):
        raise ApiError("The signature could not be read. Please sign again.")
    ink = sum(1 for r, g, b, a in img.getdata() if a > 40 and (r + g + b) < 600)
    if ink < 150:
        raise ApiError("Your signature looks empty. Please sign in the box.")
    return data_url


def meeting_signatures(meeting_id):
    """attendance doc id -> PNG bytes, for reports."""
    out = {}
    for d in get_db().collection(SIGNATURES).where("meetingId", "==", meeting_id).stream():
        image = (d.to_dict() or {}).get("image", "")
        if "," in image:
            try:
                out[d.id] = base64.b64decode(image.split(",", 1)[1])
            except Exception:
                pass
    return out
