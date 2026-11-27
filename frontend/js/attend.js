// Public staff page. It never loads Firebase or any admin code: it only talks to /api/public/*.
(function () {
  const $ = (id) => document.getElementById(id);
  const token = decodeURIComponent(location.pathname.split("/").filter(Boolean).pop() || "");
  const showError = (msg) => {
    $("error").textContent = msg;
    $("error").classList.remove("hidden");
    $("error").scrollIntoView({ behavior: "smooth", block: "center" }); // visible even when the page is scrolled down
  };
  const clearError = () => $("error").classList.add("hidden");

  // ---------- signature pad ----------
  const canvas = $("sig");
  const pen = canvas.getContext("2d");
  let drawing = false;
  let hasInk = false;

  function setupPad() {
    const rect = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * ratio);
    canvas.height = Math.round(rect.height * ratio);
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
    pen.lineWidth = 2.6;
    pen.lineCap = "round";
    pen.lineJoin = "round";
    pen.strokeStyle = "#000";
    hasInk = false;
  }
  const point = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  canvas.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    canvas.setPointerCapture(e.pointerId);
    drawing = true;
    const p = point(e);
    pen.beginPath();
    pen.moveTo(p.x, p.y);
    pen.lineTo(p.x + 0.01, p.y + 0.01);
    pen.stroke();
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    e.preventDefault();
    const p = point(e);
    pen.lineTo(p.x, p.y);
    pen.stroke();
    hasInk = true;
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((ev) => canvas.addEventListener(ev, () => { drawing = false; }));
  $("sig-clear").addEventListener("click", () => { pen.clearRect(0, 0, canvas.width, canvas.height); hasInk = false; });

  function signatureData() {
    const out = document.createElement("canvas");
    out.width = 600;
    out.height = Math.max(60, Math.round(600 * canvas.height / canvas.width));
    out.getContext("2d").drawImage(canvas, 0, 0, out.width, out.height);
    return out.toDataURL("image/png");
  }

  // ---------- load meeting ----------
  async function init() {
    try {
      const res = await fetch("/api/public/meeting/" + encodeURIComponent(token));
      const data = await res.json();
      $("loading").classList.add("hidden");
      if (!res.ok) { showError(data.error || "This QR code is not valid."); return; }
      $("hospital").textContent = data.hospital.hospitalName;
      if (data.hospital.logo) $("logo").src = data.hospital.logo;
      $("institution-label").textContent = "Name of institution (only if you are not " + data.hospital.hospitalName + " staff)";

      const m = data.meeting;
      const box = $("meeting");
      box.innerHTML = "";
      const title = document.createElement("b"); title.textContent = m.title; box.appendChild(title);
      const when = m.date + (m.startTime ? ", " + m.startTime : "");
      [["Date", when], ["Venue", m.venue]].forEach(([k, v]) => {
        const s = document.createElement("span"); s.textContent = k + ": " + v; box.appendChild(s);
      });
      box.classList.remove("hidden");
      document.title = m.title + " - attendance";
      if (!data.attendanceOpen) { showError(data.message || "Attendance is not open."); return; }

      const sel = $("department");
      sel.innerHTML = '<option value="">Select your unit</option>';
      const groups = {};
      data.departments.forEach((d) => {
        const key = d.category || "";
        let parent = sel;
        if (key) {
          if (!groups[key]) { groups[key] = document.createElement("optgroup"); groups[key].label = key; sel.appendChild(groups[key]); }
          parent = groups[key];
        }
        const o = document.createElement("option"); o.value = d.id; o.textContent = d.name; parent.appendChild(o);
      });
      $("form").classList.remove("hidden");
      setupPad();
    } catch (e) {
      $("loading").classList.add("hidden");
      showError("Could not load this meeting. Check your connection and scan again.");
    }
  }

  // ---------- submit ----------
  $("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearError();
    const body = {
      token,
      fullName: $("fullName").value.trim(),
      departmentId: $("department").value,
      grade: $("grade").value.trim(),
      institution: $("institution").value.trim(),
      confirm: true,
    };
    if (body.fullName.length < 3) return showError("Please enter your name.");
    if (!body.departmentId) return showError("Please select your unit.");
    if (body.grade.length < 2) return showError("Please enter your grade.");
    if (!hasInk) return showError("Please sign in the box with your finger.");
    body.signature = signatureData();

    const btn = $("submit");
    btn.disabled = true; btn.textContent = "Submitting...";
    try {
      const res = await fetch("/api/public/submit", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.error || "Something went wrong. Please try again.");
      $("s-name").textContent = d.fullName;
      $("s-dept").textContent = d.departmentName;
      $("s-grade").textContent = d.grade;
      $("s-inst").textContent = d.institution || "";
      $("s-inst-box").classList.toggle("hidden", !d.institution);
      $("s-meeting").textContent = d.meetingTitle;
      $("s-date").textContent = d.meetingDate;
      $("s-time").textContent = d.attendedAt;
      $("form").classList.add("hidden");
      $("success").classList.remove("hidden");
    } catch (err) {
      showError(err.message);
    } finally {
      btn.disabled = false; btn.textContent = "Submit attendance";
    }
  });

  init().finally(() => {
    const l = $("loader");
    if (l) { l.classList.add("done"); setTimeout(() => l.remove(), 400); }
  });
})();
