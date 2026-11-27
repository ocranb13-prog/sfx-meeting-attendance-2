import { api } from "../api.js";
import { $, esc, modal, toast, deptOptions } from "../ui.js";

const REQ = `<span style="color:var(--bad)" title="Required">*</span>`;
const OPT = `<span class="muted small" style="font-weight:400"> (optional)</span>`;

/** Opens the create/edit meeting dialog. `meeting` is null for a new meeting.
 *  Required: title, description, date, venue. Everything else is optional. */
export async function openMeetingForm(ctx, meeting, onSaved) {
  const { departments } = await api("/departments");
  const cats = ctx.settings.categories;
  const m = meeting || {};
  const activeDepts = departments.filter((d) => d.active || d.id === m.departmentId);

  modal({
    title: meeting ? "Edit meeting" : "Create meeting",
    wide: true,
    submitLabel: meeting ? "Save changes" : "Create meeting",
    body: `
      <p class="muted small" style="margin-top:0">Fields marked ${REQ} are required. All other fields are optional.</p>
      <div class="field"><label>Meeting title ${REQ}</label><input name="title" maxlength="150" value="${esc(m.title || "")}" required></div>
      <div class="field"><label>Description ${REQ}</label><textarea name="description" maxlength="1000" required>${esc(m.description || "")}</textarea></div>
      <div class="row2">
        <div class="field"><label>Meeting date ${REQ}</label><input type="date" name="date" value="${esc(m.date || "")}" required></div>
        <div class="field"><label>Venue ${REQ}</label><input name="venue" maxlength="150" value="${esc(m.venue || "")}" required></div>
      </div>
      <div class="row2">
        <div class="field"><label>Start time${OPT}</label><input type="time" name="startTime" value="${esc(m.startTime || "")}"></div>
        <div class="field"><label>End time${OPT}</label><input type="time" name="endTime" value="${esc(m.endTime || "")}"></div>
      </div>
      <div class="row2">
        <div class="field"><label>Meeting category${OPT}</label><select name="category">
          <option value="">No category</option>${cats.map((c) => `<option ${c === m.category ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <div class="field"><label>Target audience${OPT}</label><select name="audience" id="audience">
          <option value="hospital" ${m.audience !== "department" ? "selected" : ""}>Hospital-wide</option>
          <option value="department" ${m.audience === "department" ? "selected" : ""}>Selected unit</option></select></div>
      </div>
      <div class="field ${m.audience === "department" ? "" : "hidden"}" id="dept-field"><label>Unit</label>
        <select name="departmentId">${deptOptions(activeDepts, m.departmentId || "")}</select></div>
      <div class="row2">
        <div class="field"><label>Attendance opens${OPT}</label><input type="datetime-local" name="openingTime" value="${esc(m.openingTime || "")}"></div>
        <div class="field"><label>Attendance closes${OPT}</label><input type="datetime-local" name="closingTime" value="${esc(m.closingTime || "")}"></div>
      </div>
      <p class="muted small">Without a start/end time, attendance is open for the whole meeting day. With them, attendance opens ${ctx.settings.defaultOpenMinutesBefore} min before the start and closes ${ctx.settings.defaultCloseMinutesAfter} min after the end (change these in Settings), unless you set the opening and closing times yourself.</p>`,
    onOpen: (overlay) => {
      $("#audience", overlay).addEventListener("change", (e) => {
        $("#dept-field", overlay).classList.toggle("hidden", e.target.value !== "department");
      });
    },
    onSubmit: async (data, _f, close) => {
      if (meeting) await api("/meetings/" + meeting.id, { method: "PUT", body: data });
      else await api("/meetings", { method: "POST", body: data });
      close();
      toast(meeting ? "Meeting updated." : "Meeting created. Its QR code is ready.");
      if (onSaved) await onSaved();
    },
  });
}
