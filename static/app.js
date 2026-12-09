/* SemTrack Frontend Application (HTML/CSS/JS + Chart.js) */

const state = {
  user: null,
  demoAccounts: [],
  courses: [],
  templates: [],
  selectedCourseId: null,
  activeTab: "rules",
  showTrail: false,
  chartInstance: null,
  selectedTemplateSlug: null,
  customComponents: [],
  simOverrides: {},
  csrf: "",
  institutions: [],
  view: null, // null = server default (current semester); number | "none" | "all"
  semesters: [],
  courseSetupId: null, // when set, the course modal configures an existing course
  importData: null,
  importSelected: new Set(),
  distRows: [],
};

// ── Utilities ────────────────────────────────────────────────────────────

async function api(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;
  let res;
  try {
    res = await fetch(url, { ...options, headers, credentials: "same-origin" });
  } catch (err) {
    throw new Error("Can't reach SemTrack. Check your connection and try again.");
  }
  const data = await res.json().catch(() => ({}));
  if (data.csrf_token) state.csrf = data.csrf_token;
  if (!res.ok) {
    const error = new Error(data.error || `Request failed (${res.status})`);
    error.status = res.status;
    error.data = data;
    throw error;
  }
  return data;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmt2(n) {
  return Number(n || 0).toFixed(2);
}

function fmtNum(n) {
  const v = Number(n);
  return Number.isInteger(v) ? String(v) : String(v);
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3000);
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function selectedCourse() {
  return state.courses.find((c) => c.id === state.selectedCourseId) || state.courses[0] || null;
}

// ── Boot & Auth Flow ─────────────────────────────────────────────────────

async function boot() {
  bindEvents();
  bindPlatformEvents();
  let me;
  try {
    [me] = await Promise.all([api("/api/auth/me"), loadInstitutions()]);
  } catch (err) {
    showAuthView();
    showToast(err.message);
    return;
  }
  state.demoAccounts = me.demo_accounts || [];
  state.user = me.user;
  renderDemoAccounts();

  if (state.user) {
    await enterWorkspace();
  } else {
    showAuthView();
  }
}

function showAuthView() {
  document.getElementById("auth-view").classList.remove("hidden");
  document.getElementById("app-view").classList.add("hidden");
}

async function enterWorkspace() {
  document.getElementById("auth-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");

  renderStudentMeta();
  state.view = null;

  const resetBtn = document.getElementById("btn-reset-demo");
  if (state.user.is_demo) {
    resetBtn.classList.remove("hidden");
  } else {
    resetBtn.classList.add("hidden");
  }

  await Promise.all([loadDashboard(), loadTemplates()]);
  if (!state.user.onboarded) {
    openProfileModal({ onboarding: true });
  }
}

async function loadDashboard() {
  const query = state.view === null ? "" : `?semester=${encodeURIComponent(state.view)}`;
  const data = await api(`/api/dashboard${query}`);
  state.view = data.view;
  state.semesters = data.semesters || [];
  state.courses = data.courses || [];
  renderSemesterSelect(data);
  if (!state.courses.some((c) => c.id === state.selectedCourseId)) {
    state.selectedCourseId = state.courses[0]?.id ?? null;
  }
  renderDashboard(data.summary);
}

async function loadTemplates() {
  const data = await api("/api/templates");
  state.templates = data.templates || [];
  if (!state.selectedTemplateSlug && state.templates.length) {
    state.selectedTemplateSlug = state.templates[0].slug;
  }
}

function renderDemoAccounts() {
  document.getElementById("sample-section").classList.toggle("hidden", !state.demoAccounts.length);
  const container = document.getElementById("demo-accounts-list");
  container.innerHTML = state.demoAccounts
    .map(
      (acc) => `
      <button type="button" class="demo-account-btn" data-demo-email="${escapeHtml(acc.email)}">
        <div>
          <strong>${escapeHtml(acc.full_name)}</strong>
          <span>${escapeHtml(acc.program)}</span>
        </div>
        <span class="demo-go">Open</span>
      </button>
    `
    )
    .join("");

  container.querySelectorAll("[data-demo-email]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api("/api/auth/demo", {
          method: "POST",
          body: JSON.stringify({ email: btn.dataset.demoEmail }),
        });
        state.user = res.user;
        state.selectedCourseId = null;
        await enterWorkspace();
        showToast(`Signed in as ${state.user.full_name}`);
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

// ── Dashboard Rendering ──────────────────────────────────────────────────

function renderDashboard(summary) {
  const kpiEl = document.getElementById("summary-kpis");
  kpiEl.innerHTML = `
    <div class="kpi-item">
      <span>Courses</span>
      <strong>${summary.course_count}</strong>
    </div>
    <div class="kpi-item">
      <span>Pending Items</span>
      <strong>${summary.pending_count}</strong>
    </div>
    <div class="kpi-item" title="Average of your own pace across these courses (marks earned ÷ marks graded so far)">
      <span>Your Avg Pace</span>
      <strong>${summary.overall_pace_pct !== null ? `${summary.overall_pace_pct}%` : "—"}</strong>
    </div>
  `;

  const grid = document.getElementById("courses-grid");
  const emptyState = document.getElementById("empty-courses-state");
  const workspace = document.getElementById("course-workspace");
  const setupCard = document.getElementById("course-setup");

  if (!state.courses.length) {
    grid.innerHTML = "";
    emptyState.classList.remove("hidden");
    workspace.classList.add("hidden");
    setupCard.classList.add("hidden");
    document.getElementById("btn-empty-import").classList.toggle("hidden", !catalogAvailable() || typeof state.view !== "number");
    return;
  }

  emptyState.classList.add("hidden");

  grid.innerHTML = state.courses
    .map((c) => {
      const isSelected = c.id === state.selectedCourseId;
      const pct = c.completed_weight > 0 ? Math.min(100, (c.earned_display / c.completed_weight) * 100) : 0;
      const statusLabel = !c.components.length
        ? `<span class="badge badge-amber">Set up grading</span>`
        : c.next_due_label
        ? `<span class="badge badge-amber">${escapeHtml(c.next_due_label)}</span>`
        : c.pending_count > 0
        ? `<span class="badge badge-amber">${c.pending_count} pending</span>`
        : `<span class="badge badge-emerald">Complete</span>`;

      return `
        <button type="button" class="course-card ${isSelected ? "active" : ""}" data-course-id="${c.id}">
          <div class="course-card-top">
            <span class="course-code">${escapeHtml(c.code)}</span>
            ${statusLabel}
          </div>
          <h3 class="course-title">${escapeHtml(c.name)}</h3>
          ${courseSubline(c)}
          <div class="course-score-big">${fmt2(c.earned_display)} <span class="course-score-denom">/ ${fmtNum(c.completed_weight)}</span></div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${pct.toFixed(1)}%"></div>
          </div>
          <div class="course-meta-row">
            ${c.components.length
              ? `<span>Target: ${fmtNum(c.target_score)} / ${fmtNum(c.configured_weight)}</span>
                 <span>${c.current_pace_pct !== null ? `${c.current_pace_pct}% pace` : "No marks yet"}</span>`
              : `<span>Grading policy not set up yet</span>`}
          </div>
        </button>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-course-id]").forEach((card) => {
    card.addEventListener("click", () => {
      state.selectedCourseId = Number(card.dataset.courseId);
      state.simOverrides = {};
      renderDashboard(summary);
    });
  });

  renderSelectedCourse();
}

function renderSelectedCourse() {
  const course = selectedCourse();
  if (!course) return;

  const workspace = document.getElementById("course-workspace");
  const setupCard = document.getElementById("course-setup");
  if (!course.components.length) {
    workspace.classList.add("hidden");
    setupCard.classList.remove("hidden");
    document.getElementById("setup-course-title").textContent = `${course.name} (${course.code})`;
    document.getElementById("setup-course-meta").textContent = [
      course.term,
      course.credits ? `${course.credits} credits` : null,
      course.catalog_source ? `Imported from ${course.catalog_source}` : null,
    ].filter(Boolean).join(" · ");
    return;
  }
  setupCard.classList.add("hidden");
  workspace.classList.remove("hidden");

  renderComparison(course);
  renderTargetPlanner(course);
  renderChart(course);
  renderComponentsBreakdown(course);
  renderSimulator(course);
}

function renderTargetPlanner(course) {
  const tp = course.target_plan;
  document.getElementById("tp-course-title").textContent = `${course.name} (${course.code})`;

  const neededEl = document.getElementById("tp-needed-value");
  const captionEl = document.getElementById("tp-needed-caption");
  const msgEl = document.getElementById("tp-message");
  const pillEl = document.getElementById("tp-status-pill");

  neededEl.textContent = `${fmt2(tp.needed_points)} / ${fmtNum(tp.remaining_weight)}`;
  captionEl.textContent = `Required to reach ${fmtNum(tp.target_total)} / ${fmtNum(course.configured_weight)}`;
  msgEl.textContent = tp.message;

  pillEl.className = "badge";
  if (tp.status === "achieved") {
    pillEl.classList.add("badge-emerald");
    pillEl.textContent = "Achieved";
  } else if (tp.status === "unreachable") {
    pillEl.classList.add("badge-danger");
    pillEl.textContent = "Exceeds Maximum";
  } else if (tp.status === "stretch") {
    pillEl.classList.add("badge-amber");
    pillEl.textContent = "Stretch Target";
  } else {
    pillEl.classList.add("badge-emerald");
    pillEl.textContent = "On Track";
  }

  document.getElementById("tp-target-input").value = course.target_score;
  document.getElementById("tp-target-slider").value = course.target_score;
}

function renderChart(course) {
  // Pick the most informative multi-assessment component (prefer one with KEEP/DROP or multiple items)
  const multiComp =
    course.components.find((comp) => comp.evaluations.some((e) => e.decision === "DROP")) ||
    course.components.find((comp) => comp.evaluations.length > 1) ||
    course.components[0];

  const titleEl = document.getElementById("chart-title");
  const captionEl = document.getElementById("chart-caption");
  const canvas = document.getElementById("trend-chart");

  if (!multiComp || !multiComp.evaluations.length) {
    titleEl.textContent = "Assessment trend";
    captionEl.textContent = "Add marks to visualize weighted contributions.";
    if (state.chartInstance) {
      state.chartInstance.destroy();
      state.chartInstance = null;
    }
    return;
  }

  titleEl.textContent = `Weighted ${multiComp.name.toLowerCase()} trend`;
  captionEl.textContent = `${multiComp.rule_summary} · Earned ${fmt2(multiComp.earned_display)} / ${fmtNum(multiComp.total_weight)} pts`;

  const labels = multiComp.evaluations.map((ev) => ev.title);
  const values = multiComp.evaluations.map((ev) =>
    ev.status === "graded" ? ev.weighted_display : 0
  );
  const colors = multiComp.evaluations.map((ev) => {
    if (ev.decision === "DROP") return "#D97706";
    if (ev.decision === "PENDING") return "#CBD5E1";
    return "#1E3A8A";
  });

  if (typeof Chart === "undefined") {
    captionEl.textContent += " (Chart library unavailable)";
    return;
  }

  if (state.chartInstance) {
    state.chartInstance.destroy();
  }

  state.chartInstance = new Chart(canvas, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Weighted Contribution",
          data: values,
          backgroundColor: colors,
          borderRadius: 8,
          maxBarThickness: 48,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const ev = multiComp.evaluations[ctx.dataIndex];
              if (ev.status === "pending") {
                return `Pending (max weight ${ev.weight_possible} pts)`;
              }
              return `${ev.weighted_display.toFixed(2)} / ${ev.weight_possible} pts (Raw ${ev.score}/${ev.maximum}) · ${ev.decision}`;
            },
          },
        },
      },
      scales: {
        y: {
          beginAtZero: true,
          suggestedMax: multiComp.item_weight,
          grid: { color: "#E2E8F0" },
          ticks: { font: { family: "JetBrains Mono", size: 11 } },
        },
        x: {
          grid: { display: false },
          ticks: { font: { family: "Inter", weight: "600", size: 11 } },
        },
      },
    },
  });
}

function renderComponentsBreakdown(course) {
  const container = document.getElementById("components-container");
  const trailBtn = document.getElementById("btn-toggle-trail");
  trailBtn.textContent = state.showTrail ? "Hide Calculation Trail" : "Show Calculation Trail";

  container.innerHTML = course.components
    .map((comp) => {
      const rowsHtml = comp.evaluations
        .map((ev) => {
          const rowClass =
            ev.decision === "DROP"
              ? "row-drop"
              : ev.decision === "PENDING"
              ? "row-pending"
              : "";
          const decisionClass =
            ev.decision === "KEEP"
              ? "decision-keep"
              : ev.decision === "DROP"
              ? "decision-drop"
              : "decision-pending";
          const rawStr =
            ev.status === "graded"
              ? `${fmtNum(ev.score)} / ${fmtNum(ev.maximum)}`
              : `— / ${fmtNum(ev.maximum)}${ev.due_label ? ` (${escapeHtml(ev.due_label)})` : ""}`;
          const weightedStr =
            ev.status === "graded" ? fmt2(ev.weighted_display) : "Pending";
          const trailHtml = state.showTrail
            ? `<span class="trail-line">${escapeHtml(ev.formula_text)}</span>`
            : "";

          return `
            <tr class="${rowClass}">
              <td>
                <strong>${escapeHtml(ev.title)}</strong>
                ${trailHtml}
              </td>
              <td class="mono-cell">${rawStr}</td>
              <td class="mono-cell">${weightedStr}</td>
              <td class="${decisionClass}">${ev.decision}</td>
              <td>
                <div class="row-actions">
                  <button type="button" class="icon-btn" data-edit-assessment="${ev.id}" data-comp-id="${comp.id}">
                    ${ev.status === "pending" ? "Enter Score" : "Edit"}
                  </button>
                  <button type="button" class="icon-btn icon-btn-del" data-delete-assessment="${ev.id}">
                    Delete
                  </button>
                </div>
              </td>
            </tr>
          `;
        })
        .join("");

      return `
        <article class="component-card">
          <div class="component-header">
            <div class="component-title-wrap">
              <h4>${escapeHtml(comp.name)}</h4>
              <span class="rule-pill">Policy: ${escapeHtml(comp.rule_summary)}</span>
            </div>
            <div class="component-score-box">
              <span class="comp-earned">${fmt2(comp.earned_display)} / ${fmtNum(comp.total_weight)}</span>
              <button type="button" class="btn btn-sm btn-outline" data-add-to-comp="${comp.id}">Add Item</button>
            </div>
          </div>
          <table class="rules-table">
            <thead>
              <tr>
                <th>Assessment</th>
                <th>Raw Marks</th>
                <th>Weighted / ${fmtNum(comp.item_weight)}</th>
                <th>Decision</th>
                <th style="text-align:right;">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${rowsHtml || `<tr><td colspan="5" class="muted-text">No assessments added in this component yet.</td></tr>`}
            </tbody>
          </table>
        </article>
      `;
    })
    .join("");

  container.querySelectorAll("[data-add-to-comp]").forEach((btn) => {
    btn.addEventListener("click", () =>
      openMarksModal({ courseId: course.id, componentId: Number(btn.dataset.addToComp) })
    );
  });

  container.querySelectorAll("[data-edit-assessment]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const assessmentId = Number(btn.dataset.editAssessment);
      const compId = Number(btn.dataset.compId);
      const comp = course.components.find((c) => c.id === compId);
      const item = comp?.evaluations.find((e) => e.id === assessmentId);
      if (item) {
        openMarksModal({ courseId: course.id, componentId: compId, assessment: item });
      }
    });
  });

  container.querySelectorAll("[data-delete-assessment]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.deleteAssessment);
      try {
        await api(`/api/assessments/${id}`, { method: "DELETE" });
        await loadDashboard();
        showToast("Assessment removed and policy recalculated.");
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

// ── What-If Scenario Simulator ───────────────────────────────────────────

function renderSimulator(course) {
  document.getElementById("sim-current-score").textContent = `${fmt2(course.earned_display)} / ${fmtNum(course.completed_weight)}`;

  const pendingItems = [];
  course.components.forEach((comp) => {
    comp.evaluations.forEach((ev) => {
      if (ev.status === "pending") {
        pendingItems.push({ comp, ev });
      }
    });
  });

  const listEl = document.getElementById("sim-inputs-list");
  if (!pendingItems.length) {
    listEl.innerHTML = `<p class="muted-text">All existing assessments are graded. Use the hypothetical assessment box below to simulate an extra quiz or retake.</p>`;
  } else {
    listEl.innerHTML = pendingItems
      .map(({ comp, ev }) => {
        const val =
          state.simOverrides[ev.id] !== undefined
            ? state.simOverrides[ev.id]
            : Math.round(ev.maximum * 0.78);
        return `
          <div class="sim-item-row">
            <div>
              <strong>${escapeHtml(ev.title)}</strong>
              <small>${escapeHtml(comp.name)} · Weight ${fmtNum(ev.weight_possible)} pts · Max ${fmtNum(ev.maximum)}</small>
            </div>
            <input type="range" min="0" max="${ev.maximum}" step="0.5" value="${val}" data-sim-range="${ev.id}" />
            <input type="number" min="0" max="${ev.maximum}" step="0.5" value="${val}" data-sim-num="${ev.id}" />
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-sim-range]").forEach((rangeEl) => {
      const id = Number(rangeEl.dataset.simRange);
      const numEl = listEl.querySelector(`[data-sim-num="${id}"]`);
      rangeEl.addEventListener("input", () => {
        numEl.value = rangeEl.value;
        state.simOverrides[id] = Number(rangeEl.value);
        runSimulation(course);
      });
      numEl.addEventListener("input", () => {
        const clamped = Math.max(0, Math.min(Number(numEl.max), Number(numEl.value) || 0));
        rangeEl.value = clamped;
        state.simOverrides[id] = clamped;
        runSimulation(course);
      });
    });
  }

  const hypSelect = document.getElementById("sim-hyp-component");
  hypSelect.innerHTML = course.components
    .map((c) => `<option value="${c.id}">${escapeHtml(c.name)} (${escapeHtml(c.rule_summary)})</option>`)
    .join("");

  runSimulation(course);
}

async function runSimulation(course, extraHypothetical = null) {
  const overrides = [];
  course.components.forEach((comp) => {
    comp.evaluations.forEach((ev) => {
      if (ev.status === "pending") {
        const val =
          state.simOverrides[ev.id] !== undefined
            ? state.simOverrides[ev.id]
            : Math.round(ev.maximum * 0.78);
        overrides.push({ id: ev.id, score: val, maximum: ev.maximum });
      }
    });
  });

  try {
    const res = await api(`/api/courses/${course.id}/simulate`, {
      method: "POST",
      body: JSON.stringify({
        overrides,
        hypothetical: extraHypothetical ? [extraHypothetical] : [],
      }),
    });
    const sim = res.simulated;
    document.getElementById("sim-projected-score").textContent = `${fmt2(sim.earned_display)} / ${fmtNum(sim.completed_weight)}`;
    const targetHit = sim.earned_display >= sim.target_score;
    document.getElementById("sim-target-status").textContent = targetHit
      ? `Meets ${fmtNum(sim.target_score)} target!`
      : `${fmt2(sim.target_score - sim.earned_display)} pts below ${fmtNum(sim.target_score)}`;
  } catch (err) {
    document.getElementById("sim-target-status").textContent = err.message;
  }
}

// ── Modals: Marks, Courses, Privacy ──────────────────────────────────────

function openMarksModal({ courseId, componentId = null, assessment = null } = {}) {
  const gradable = state.courses.filter((c) => c.components.length);
  if (!gradable.length) {
    const course = selectedCourse();
    if (course) {
      showToast("Set up this course's grading policy before adding marks.");
      openCourseModal(course);
    }
    return;
  }
  const courseSelect = document.getElementById("marks-course");
  courseSelect.innerHTML = gradable
    .map((c) => `<option value="${c.id}">${escapeHtml(c.code)} — ${escapeHtml(c.name)}</option>`)
    .join("");

  const activeCourseId = courseId || selectedCourse()?.id;
  if (activeCourseId && gradable.some((c) => c.id === activeCourseId)) courseSelect.value = String(activeCourseId);

  populateMarksComponents(componentId);

  document.getElementById("marks-error").classList.add("hidden");
  if (assessment) {
    document.getElementById("modal-marks-title").textContent = `Edit ${assessment.title}`;
    document.getElementById("marks-assessment-id").value = assessment.id;
    document.getElementById("marks-title").value = assessment.title;
    document.getElementById("marks-status").value = assessment.status === "pending" ? "graded" : assessment.status;
    document.getElementById("marks-score").value = assessment.score ?? "";
    document.getElementById("marks-max").value = assessment.maximum;
    document.getElementById("marks-due").value = assessment.due_label || "";
  } else {
    document.getElementById("modal-marks-title").textContent = "Add Assessment Marks";
    document.getElementById("marks-assessment-id").value = "";
    document.getElementById("marks-title").value = "";
    document.getElementById("marks-status").value = "graded";
    document.getElementById("marks-score").value = "";
    document.getElementById("marks-max").value = "30";
    document.getElementById("marks-due").value = "";
  }
  syncMarksModalFields();
  updateMarksPreview();
  openModal("modal-marks");
}

function populateMarksComponents(preferredCompId = null) {
  const courseId = Number(document.getElementById("marks-course").value);
  const course = state.courses.find((c) => c.id === courseId);
  const compSelect = document.getElementById("marks-component");
  if (!course) {
    compSelect.innerHTML = "";
    return;
  }
  compSelect.innerHTML = course.components
    .map((comp) => `<option value="${comp.id}">${escapeHtml(comp.name)} (${escapeHtml(comp.rule_summary)})</option>`)
    .join("");
  if (preferredCompId) {
    compSelect.value = String(preferredCompId);
  }
}

function syncMarksModalFields() {
  const status = document.getElementById("marks-status").value;
  const scoreWrap = document.getElementById("marks-score-wrap");
  const dueWrap = document.getElementById("marks-due-wrap");
  const scoreInput = document.getElementById("marks-score");

  if (status === "pending") {
    scoreWrap.classList.add("hidden");
    dueWrap.classList.remove("hidden");
    scoreInput.required = false;
  } else {
    scoreWrap.classList.remove("hidden");
    dueWrap.classList.add("hidden");
    scoreInput.required = true;
  }
}

function updateMarksPreview() {
  const preview = document.getElementById("marks-live-preview");
  const status = document.getElementById("marks-status").value;
  const courseId = Number(document.getElementById("marks-course").value);
  const compId = Number(document.getElementById("marks-component").value);
  const course = state.courses.find((c) => c.id === courseId);
  const comp = course?.components.find((x) => x.id === compId);
  if (!comp) return;

  if (status === "pending") {
    preview.textContent = `Pending item under ${comp.name} (${comp.item_weight} pts slot weight).`;
    return;
  }
  const score = Number(document.getElementById("marks-score").value);
  const max = Number(document.getElementById("marks-max").value);
  if (!max || max <= 0 || Number.isNaN(score) || document.getElementById("marks-score").value === "") {
    preview.textContent = `Formula: (score / maximum) × ${comp.item_weight} pts`;
    return;
  }
  if (score < 0 || score > max) {
    preview.textContent = "Score must be between 0 and maximum marks.";
    return;
  }
  const weighted = (score / max) * comp.item_weight;
  preview.textContent = `Preview: (${score} / ${max}) × ${comp.item_weight} = ${weighted.toFixed(2)} pts`;
}

function openCourseModal(setupCourse = null) {
  state.courseSetupId = setupCourse ? setupCourse.id : null;
  document.getElementById("modal-course-title").textContent = setupCourse
    ? `Grading policy for ${setupCourse.code}`
    : "Add Course & Grading Policy";
  document.getElementById("tpl-overrides").classList.toggle("hidden", Boolean(setupCourse));
  document.getElementById("custom-course-fields").classList.toggle("hidden", Boolean(setupCourse));
  ["custom-code", "custom-name", "custom-target"].forEach((id) => {
    document.getElementById(id).required = !setupCourse;
  });
  document.getElementById("tpl-course-error").classList.add("hidden");
  document.getElementById("custom-course-error").classList.add("hidden");
  renderTemplatesPicker();
  if (!state.customComponents.length) {
    state.customComponents = [
      { name: "Quizzes", rule_type: "best_n", rule_param: 3, expected_count: 4, total_weight: 20 },
      { name: "Midsem Exam", rule_type: "all_weighted", rule_param: 0, expected_count: 1, total_weight: 30 },
      { name: "Endsem Exam", rule_type: "all_weighted", rule_param: 0, expected_count: 1, total_weight: 50 },
    ];
  }
  renderCustomComponents();
  openModal("modal-course");
}

function renderTemplatesPicker() {
  const grid = document.getElementById("templates-grid");
  grid.innerHTML = state.templates
    .map(
      (tpl) => `
      <button type="button" class="template-card ${tpl.slug === state.selectedTemplateSlug ? "selected" : ""}" data-tpl-slug="${escapeHtml(tpl.slug)}">
        <span class="course-code">${escapeHtml(tpl.code)} · ${escapeHtml(tpl.campus)}</span>
        <strong>${escapeHtml(tpl.name)}</strong>
        <p>${escapeHtml(tpl.description)}</p>
      </button>
    `
    )
    .join("");

  grid.querySelectorAll("[data-tpl-slug]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedTemplateSlug = btn.dataset.tplSlug;
      const tpl = state.templates.find((t) => t.slug === state.selectedTemplateSlug);
      if (tpl) {
        document.getElementById("tpl-target").value = tpl.target_score;
      }
      renderTemplatesPicker();
    });
  });
}

function renderCustomComponents() {
  const list = document.getElementById("custom-components-list");
  list.innerHTML = state.customComponents
    .map(
      (comp, idx) => `
      <div class="custom-comp-row" data-comp-idx="${idx}">
        <input type="text" value="${escapeHtml(comp.name)}" placeholder="Component name" data-field="name" />
        <select data-field="rule_type">
          <option value="best_n" ${comp.rule_type === "best_n" ? "selected" : ""}>Best N</option>
          <option value="drop_lowest" ${comp.rule_type === "drop_lowest" ? "selected" : ""}>Drop Lowest</option>
          <option value="all_weighted" ${comp.rule_type === "all_weighted" ? "selected" : ""}>All Weighted</option>
        </select>
        <input type="number" min="0" value="${comp.rule_param}" title="N / Drop K" data-field="rule_param" />
        <input type="number" min="1" value="${comp.expected_count}" title="Total Items" data-field="expected_count" />
        <input type="number" min="1" step="0.5" value="${comp.total_weight}" title="Total Weight" data-field="total_weight" />
        <button type="button" class="icon-btn icon-btn-del" data-remove-comp="${idx}">&times;</button>
      </div>
    `
    )
    .join("");

  const totalW = state.customComponents.reduce((acc, c) => acc + Number(c.total_weight || 0), 0);
  const sumBadge = document.getElementById("custom-weight-sum");
  sumBadge.textContent = `Total: ${totalW} pts`;
  sumBadge.className = `badge ${Math.abs(totalW - 100) < 0.01 ? "badge-emerald" : "badge-amber"}`;

  list.querySelectorAll("[data-comp-idx]").forEach((row) => {
    const idx = Number(row.dataset.compIdx);
    row.querySelectorAll("[data-field]").forEach((input) => {
      input.addEventListener("input", () => {
        const field = input.dataset.field;
        state.customComponents[idx][field] =
          input.type === "number" ? Number(input.value) : input.value;
        const w = state.customComponents.reduce((acc, c) => acc + Number(c.total_weight || 0), 0);
        sumBadge.textContent = `Total: ${w} pts`;
        sumBadge.className = `badge ${Math.abs(w - 100) < 0.01 ? "badge-emerald" : "badge-amber"}`;
      });
    });
  });

  list.querySelectorAll("[data-remove-comp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.customComponents.length <= 1) return;
      state.customComponents.splice(Number(btn.dataset.removeComp), 1);
      renderCustomComponents();
    });
  });
}

// ── Event Binding ────────────────────────────────────────────────────────

function bindEvents() {
  // Auth tabs
  document.querySelectorAll("[data-auth-tab]").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("[data-auth-tab]").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      const mode = tab.dataset.authTab;
      document.getElementById("login-form").classList.toggle("hidden", mode !== "login");
      document.getElementById("register-form").classList.toggle("hidden", mode !== "register");
    });
  });

  // Login form
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: fd.get("email"),
          password: fd.get("password"),
        }),
      });
      state.user = res.user;
      await enterWorkspace();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Register form
  document.getElementById("register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("register-error");
    errEl.classList.add("hidden");
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({
          full_name: fd.get("full_name"),
          roll_number: fd.get("roll_number"),
          program: fd.get("program"),
          email: fd.get("email"),
          password: fd.get("password"),
        }),
      });
      state.user = res.user;
      await enterWorkspace();
      showToast("Account created. Next, set up your profile.");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Logout & Reset Demo
  document.getElementById("btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    state.courses = [];
    state.view = null;
    closeAllModals();
    showAuthView();
  });

  document.getElementById("btn-reset-demo").addEventListener("click", async () => {
    if (!confirm("Restore the sample accounts to their original marks?")) return;
    const res = await api("/api/demo/reset", { method: "POST" });
    state.user = res.user;
    state.selectedCourseId = null;
    state.simOverrides = {};
    await enterWorkspace();
    showToast("Demo records restored to default state.");
  });

  // Topbar actions
  document.getElementById("btn-add-marks").addEventListener("click", () => {
    if (!state.courses.length) {
      openCourseModal();
      return;
    }
    openMarksModal();
  });
  document.getElementById("btn-add-course").addEventListener("click", () => openCourseModal());
  document.getElementById("btn-empty-add-course").addEventListener("click", () => openCourseModal());

  // Privacy modal
  document.getElementById("btn-privacy").addEventListener("click", () => {
    document.getElementById("pref-share-templates").checked = Boolean(state.user?.share_anonymous_templates);
    document.getElementById("pref-advisor-preview").checked = Boolean(state.user?.allow_advisor_preview);
    openModal("modal-privacy");
  });

  document.getElementById("btn-save-privacy").addEventListener("click", async () => {
    try {
      const res = await api("/api/preferences", {
        method: "PATCH",
        body: JSON.stringify({
          share_anonymous_templates: document.getElementById("pref-share-templates").checked,
          allow_advisor_preview: document.getElementById("pref-advisor-preview").checked,
        }),
      });
      state.user = res.user;
      closeModal("modal-privacy");
      showToast("Privacy preferences saved.");
    } catch (err) {
      showToast(err.message);
    }
  });

  // Modal close buttons
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
  });

  // Target planner controls
  const tpInput = document.getElementById("tp-target-input");
  const tpSlider = document.getElementById("tp-target-slider");
  tpSlider.addEventListener("input", () => {
    tpInput.value = tpSlider.value;
    previewLocalTarget(Number(tpSlider.value));
  });
  tpInput.addEventListener("input", () => {
    tpSlider.value = tpInput.value;
    previewLocalTarget(Number(tpInput.value));
  });
  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const target = Number(chip.dataset.target);
      tpInput.value = target;
      tpSlider.value = target;
      await saveCourseTarget(target);
    });
  });
  document.getElementById("btn-save-target").addEventListener("click", async () => {
    await saveCourseTarget(Number(tpInput.value));
  });

  // Workspace tabs
  document.querySelectorAll("[data-ws-tab]").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("[data-ws-tab]").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      state.activeTab = tab.dataset.wsTab;
      document.getElementById("tab-rules").classList.toggle("hidden", state.activeTab !== "rules");
      document.getElementById("tab-simulator").classList.toggle("hidden", state.activeTab !== "simulator");
    });
  });

  document.getElementById("btn-toggle-trail").addEventListener("click", () => {
    state.showTrail = !state.showTrail;
    const course = selectedCourse();
    if (course) renderComponentsBreakdown(course);
  });

  document.getElementById("btn-delete-course").addEventListener("click", async () => {
    const course = selectedCourse();
    if (!course) return;
    if (!confirm(`Remove ${course.code} and all of its marks? This cannot be undone.`)) return;
    try {
      await api(`/api/courses/${course.id}`, { method: "DELETE" });
      state.selectedCourseId = null;
      await loadDashboard();
      showToast(`Deleted ${course.name}.`);
    } catch (err) {
      showToast(err.message);
    }
  });

  // Simulator controls
  document.getElementById("btn-sim-reset").addEventListener("click", () => {
    state.simOverrides = {};
    const course = selectedCourse();
    if (course) renderSimulator(course);
  });

  document.getElementById("btn-sim-run-hyp").addEventListener("click", () => {
    const course = selectedCourse();
    if (!course) return;
    const compId = Number(document.getElementById("sim-hyp-component").value);
    const title = document.getElementById("sim-hyp-title").value || "Quiz (What-if)";
    const score = Number(document.getElementById("sim-hyp-score").value);
    const max = Number(document.getElementById("sim-hyp-max").value);
    runSimulation(course, { component_id: compId, title, score, maximum: max });
    showToast(`Simulated "${title}" (${score}/${max})`);
  });

  // Marks form
  document.getElementById("marks-course").addEventListener("change", () => {
    populateMarksComponents();
    updateMarksPreview();
  });
  document.getElementById("marks-component").addEventListener("change", updateMarksPreview);
  document.getElementById("marks-status").addEventListener("change", () => {
    syncMarksModalFields();
    updateMarksPreview();
  });
  document.getElementById("marks-score").addEventListener("input", updateMarksPreview);
  document.getElementById("marks-max").addEventListener("input", updateMarksPreview);

  document.getElementById("marks-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("marks-error");
    errEl.classList.add("hidden");

    const assessmentId = document.getElementById("marks-assessment-id").value;
    const componentId = Number(document.getElementById("marks-component").value);
    const status = document.getElementById("marks-status").value;
    const payload = {
      title: document.getElementById("marks-title").value.trim(),
      status,
      maximum: Number(document.getElementById("marks-max").value),
      score: status === "graded" ? Number(document.getElementById("marks-score").value) : null,
      due_label: status === "pending" ? document.getElementById("marks-due").value.trim() : null,
    };

    try {
      if (assessmentId) {
        await api(`/api/assessments/${assessmentId}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      } else {
        await api(`/api/components/${componentId}/assessments`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      state.selectedCourseId = Number(document.getElementById("marks-course").value);
      closeModal("modal-marks");
      await loadDashboard();
      showToast("Marks saved and rules recalculated.");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Course mode tabs
  document.querySelectorAll("[data-course-mode]").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("[data-course-mode]").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      const mode = tab.dataset.courseMode;
      document.getElementById("template-course-form").classList.toggle("hidden", mode !== "template");
      document.getElementById("custom-course-form").classList.toggle("hidden", mode !== "custom");
    });
  });

  document.getElementById("btn-add-custom-comp").addEventListener("click", () => {
    state.customComponents.push({
      name: "Lab Component",
      rule_type: "all_weighted",
      rule_param: 0,
      expected_count: 1,
      total_weight: 10,
    });
    renderCustomComponents();
  });

  document.getElementById("template-course-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("tpl-course-error");
    errEl.classList.add("hidden");
    try {
      const res = state.courseSetupId
        ? await api(`/api/courses/${state.courseSetupId}/components`, {
            method: "POST",
            body: JSON.stringify({ template_slug: state.selectedTemplateSlug }),
          })
        : await api("/api/courses", {
            method: "POST",
            body: JSON.stringify({
              template_slug: state.selectedTemplateSlug,
              name: document.getElementById("tpl-name").value.trim() || undefined,
              target_score: Number(document.getElementById("tpl-target").value),
              semester_no: typeof state.view === "number" ? state.view : undefined,
            }),
          });
      state.selectedCourseId = res.course.id;
      const wasSetup = Boolean(state.courseSetupId);
      closeModal("modal-course");
      await loadDashboard();
      showToast(wasSetup ? `Grading policy added to ${res.course.name}.` : `Added ${res.course.name} from template.`);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("custom-course-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("custom-course-error");
    errEl.classList.add("hidden");
    try {
      const components = state.customComponents.map((c) => ({ ...c, seed_pending: true }));
      const res = state.courseSetupId
        ? await api(`/api/courses/${state.courseSetupId}/components`, {
            method: "POST",
            body: JSON.stringify({ components }),
          })
        : await api("/api/courses", {
            method: "POST",
            body: JSON.stringify({
              code: document.getElementById("custom-code").value.trim(),
              name: document.getElementById("custom-name").value.trim(),
              target_score: Number(document.getElementById("custom-target").value),
              semester_no: typeof state.view === "number" ? state.view : undefined,
              components,
            }),
          });
      state.selectedCourseId = res.course.id;
      const wasSetup = Boolean(state.courseSetupId);
      closeModal("modal-course");
      await loadDashboard();
      showToast(wasSetup ? `Grading policy added to ${res.course.name}.` : `Created custom course ${res.course.name}.`);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
}

function previewLocalTarget(target) {
  const course = selectedCourse();
  if (!course || !target || target <= 0 || target > 100) return;
  const remaining = course.remaining_weight;
  const needed = Math.max(0, target - course.earned_exact);
  document.getElementById("tp-needed-value").textContent = `${needed.toFixed(2)} / ${fmtNum(remaining)}`;
  document.getElementById("tp-needed-caption").textContent = `Needed to reach ${fmtNum(target)} / ${fmtNum(course.configured_weight)}`;
}

async function saveCourseTarget(target) {
  const course = selectedCourse();
  if (!course) return;
  try {
    await api(`/api/courses/${course.id}`, {
      method: "PATCH",
      body: JSON.stringify({ target_score: target }),
    });
    await loadDashboard();
    showToast(`Target updated to ${target} / 100.`);
  } catch (err) {
    showToast(err.message);
  }
}

// ── Profile, onboarding & semesters ──────────────────────────────────────

async function loadInstitutions() {
  const data = await api("/api/institutions");
  state.institutions = data.institutions || [];
}

function currentInstitution() {
  return state.institutions.find((i) => i.id === state.user?.institution_id) || null;
}

function catalogAvailable() {
  return Boolean(currentInstitution()?.catalog_available);
}

function renderStudentMeta() {
  const u = state.user;
  const parts = [u.full_name];
  if (u.institution_name) parts.push(u.institution_name);
  if (u.program) parts.push(u.program);
  if (u.current_semester) parts.push(`Semester ${u.current_semester}`);
  document.getElementById("student-meta").textContent = parts.join(" · ");
  document.getElementById("btn-import-courses").classList.toggle("hidden", !catalogAvailable());
}

function courseSubline(c) {
  const bits = [];
  if (c.acronym) bits.push(escapeHtml(c.acronym));
  if (c.credits) bits.push(`${c.credits} credits`);
  if (state.view === "all" || state.view === "none") bits.push(escapeHtml(c.term));
  return bits.length ? `<p class="course-subline">${bits.join(" · ")}</p>` : "";
}

function semesterLabel(n) {
  return n === null || n === undefined ? "Unassigned courses" : `Semester ${n}`;
}

function renderSemesterSelect(data) {
  const select = document.getElementById("semester-select");
  const current = data.current_semester;
  const known = new Map();
  (data.semesters || []).forEach((s) => known.set(s.semester_no, s));
  if (current && !known.has(current)) known.set(current, { semester_no: current, course_count: 0 });

  const numbered = [...known.keys()].filter((k) => k !== null).sort((a, b) => b - a);
  const options = numbered.map((n) => {
    const info = known.get(n);
    const tags = [];
    if (n === current) tags.push("current");
    if (info.term) tags.push(info.term);
    return { value: String(n), label: `${semesterLabel(n)}${tags.length ? ` (${tags.join(", ")})` : ""}` };
  });
  if (known.has(null)) options.push({ value: "none", label: `Unassigned courses (${known.get(null).course_count})` });
  options.push({ value: "all", label: "All semesters" });

  select.innerHTML = options
    .map((o) => `<option value="${o.value}">${escapeHtml(o.label)}</option>`)
    .join("");
  select.value = String(data.view);

  const title = document.getElementById("semester-title");
  const caption = document.getElementById("semester-caption");
  if (data.view === "all") {
    title.textContent = "All courses";
    caption.textContent = "Every course on your account, across semesters.";
  } else if (data.view === "none") {
    title.textContent = "Unassigned courses";
    caption.textContent = "Courses added before semesters existed. Open one and use Move to assign it a semester.";
  } else {
    title.textContent = semesterLabel(data.view);
    caption.textContent =
      data.view === current
        ? "Your current semester. Select a course to see its grading breakdown and what you need next."
        : "An earlier or later semester. Its courses and marks are kept as they are.";
  }
  document.getElementById("empty-title").textContent =
    data.view === "all" ? "No courses yet" : `No courses in ${data.view === "none" ? "this list" : semesterLabel(data.view).toLowerCase()} yet`;
}

function fillSemesterOptions(select, selected) {
  select.innerHTML = Array.from({ length: 10 }, (_, i) => i + 1)
    .map((n) => `<option value="${n}" ${n === selected ? "selected" : ""}>Semester ${n}</option>`)
    .join("");
}

function syncProfileInstitution() {
  const id = document.getElementById("profile-institution").value;
  const inst = state.institutions.find((i) => i.id === id);
  document.getElementById("profile-other-wrap").classList.toggle("hidden", id !== "other");
  document.getElementById("profile-other-name").required = id === "other";
  document.getElementById("profile-institution-note").textContent = inst?.note || "";
}

function openProfileModal({ onboarding = false } = {}) {
  const u = state.user;
  state.profileOnboarding = onboarding;
  document.getElementById("profile-title").textContent = onboarding ? "Set up your profile" : "Profile & semester";
  document.getElementById("profile-intro").classList.toggle("hidden", !onboarding);
  document.getElementById("profile-close").classList.toggle("hidden", onboarding);
  document.getElementById("profile-cancel").classList.toggle("hidden", onboarding);
  document.getElementById("profile-submit").textContent = onboarding ? "Continue" : "Save";
  document.getElementById("profile-semester-note").classList.toggle("hidden", onboarding);
  document.getElementById("profile-error").classList.add("hidden");

  const instSelect = document.getElementById("profile-institution");
  instSelect.innerHTML =
    `<option value="" disabled ${u.institution_id ? "" : "selected"}>Select your college</option>` +
    state.institutions
      .map((i) => `<option value="${escapeHtml(i.id)}" ${i.id === u.institution_id ? "selected" : ""}>${escapeHtml(i.name)}</option>`)
      .join("");
  document.getElementById("profile-other-name").value = u.institution_id === "other" ? u.institution_name || "" : "";
  fillSemesterOptions(document.getElementById("profile-semester"), u.current_semester || 1);
  document.getElementById("profile-batch").value = u.batch_year || "";
  document.getElementById("profile-roll").value = u.roll_number || "";
  document.getElementById("profile-program").value = u.program || "";
  syncProfileInstitution();
  openModal("modal-profile");
}

async function submitProfile(e) {
  e.preventDefault();
  const errEl = document.getElementById("profile-error");
  errEl.classList.add("hidden");
  const previousSemester = state.user.current_semester;
  const previousInstitution = state.user.institution_id;
  const payload = {
    institution_id: document.getElementById("profile-institution").value,
    institution_name: document.getElementById("profile-other-name").value.trim(),
    current_semester: Number(document.getElementById("profile-semester").value),
    batch_year: document.getElementById("profile-batch").value || null,
    roll_number: document.getElementById("profile-roll").value.trim(),
    program: document.getElementById("profile-program").value.trim(),
    complete_onboarding: true,
  };
  try {
    const res = await api("/api/profile", { method: "PATCH", body: JSON.stringify(payload) });
    const onboarding = state.profileOnboarding;
    state.profileOnboarding = false;
    state.user = res.user;
    renderStudentMeta();
    closeModal("modal-profile");
    const semesterChanged = previousSemester !== res.user.current_semester || previousInstitution !== res.user.institution_id;
    if (semesterChanged) state.view = res.user.current_semester;
    await loadDashboard();
    if (onboarding || semesterChanged) {
      const hasCourses = state.courses.length > 0;
      if (catalogAvailable() && !hasCourses) {
        openImportModal();
      } else if (!catalogAvailable() && onboarding) {
        showToast("Automatic course import isn't available for your college yet. Add your courses manually.");
        openCourseModal();
      } else {
        showToast(`Now viewing semester ${res.user.current_semester}. Earlier semesters are still in the menu.`);
      }
    } else {
      showToast("Profile saved.");
    }
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
}

// ── Course import (course directory) ─────────────────────────────────────

function targetSemester() {
  return typeof state.view === "number" ? state.view : state.user.current_semester;
}

async function openImportModal() {
  const semester = targetSemester();
  if (!semester) {
    openProfileModal();
    return;
  }
  state.importSelected = new Set();
  state.importData = null;
  document.getElementById("import-title").textContent = `Add courses for semester ${semester}`;
  document.getElementById("import-source").innerHTML = "";
  document.getElementById("import-error").classList.add("hidden");
  document.getElementById("import-search").value = "";
  document.getElementById("import-level-only").checked = true;
  document.getElementById("import-list").innerHTML = `<p class="muted-text">Loading the course directory…</p>`;
  updateImportButton();
  openModal("modal-import");
  try {
    state.importData = await api(`/api/catalog/suggestions?semester=${semester}`);
    renderImportSource();
    renderImportList();
  } catch (err) {
    document.getElementById("import-list").innerHTML = `
      <div class="import-empty">
        <p>${escapeHtml(err.message)}</p>
        <p class="muted-text">You can still add courses manually.</p>
      </div>`;
  }
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

function renderImportSource() {
  const d = state.importData;
  const src = d.source;
  document.getElementById("import-title").textContent = `Add courses for semester ${d.semester} · ${d.term_label}`;
  document.getElementById("import-source").innerHTML = `
    <span>Source: <a href="${escapeHtml(src.source_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(src.source_name)}</a></span>
    <span>Checked ${escapeHtml(formatDate(src.fetched_at))}${src.source_last_modified ? ` · directory updated ${escapeHtml(formatDate(src.source_last_modified))}` : ""}</span>
    ${src.stale ? `<span class="badge badge-amber">${escapeHtml(src.warning || "Showing a saved copy")}</span>` : ""}
    <span>Showing ${escapeHtml(d.term)} offerings. Semester ${d.semester} runs in ${escapeHtml(d.term)} (odd semesters run in Monsoon, even ones in Winter).</span>`;
}

function renderImportList() {
  const d = state.importData;
  if (!d) return;
  const q = document.getElementById("import-search").value.trim().toLowerCase();
  const levelOnly = document.getElementById("import-level-only").checked && !q;
  const rows = d.courses.filter((c) => {
    if (levelOnly && !c.level_match) return false;
    if (!q) return true;
    return [c.code_display, c.name, c.acronym || ""].some((v) => v.toLowerCase().includes(q));
  });
  const list = document.getElementById("import-list");
  if (!rows.length) {
    list.innerHTML = `<p class="muted-text import-empty">No ${escapeHtml(d.term)} courses match. Try searching, or untick "Level matches only".</p>`;
    return;
  }
  list.innerHTML = rows
    .map((c) => {
      const checked = state.importSelected.has(c.code);
      const meta = [
        c.acronym,
        c.credits ? `${c.credits} credits` : null,
        c.prerequisites ? `Prereq: ${c.prerequisites}` : null,
        c.antirequisites ? `Anti-req: ${c.antirequisites}` : null,
      ].filter(Boolean).map(escapeHtml).join(" · ");
      return `
        <label class="import-row ${c.already_added ? "is-added" : ""}">
          <input type="checkbox" data-import-code="${escapeHtml(c.code)}" ${checked ? "checked" : ""} ${c.already_added ? "disabled" : ""} />
          <div class="import-row-main">
            <div class="import-row-title">
              <span class="course-code">${escapeHtml(c.code_display)}</span>
              <strong>${escapeHtml(c.name)}</strong>
            </div>
            ${meta ? `<small>${meta}</small>` : ""}
          </div>
          ${c.already_added ? `<span class="badge badge-emerald">Added</span>` : c.level_match ? `<span class="badge badge-level">Level match</span>` : ""}
        </label>`;
    })
    .join("");
  list.querySelectorAll("[data-import-code]").forEach((box) => {
    box.addEventListener("change", () => {
      if (box.checked) state.importSelected.add(box.dataset.importCode);
      else state.importSelected.delete(box.dataset.importCode);
      updateImportButton();
    });
  });
}

function updateImportButton() {
  const btn = document.getElementById("import-submit");
  const n = state.importSelected.size;
  btn.disabled = n === 0;
  btn.textContent = n ? `Add ${n} course${n === 1 ? "" : "s"}` : "Add selected";
}

async function submitImport() {
  const errEl = document.getElementById("import-error");
  errEl.classList.add("hidden");
  const btn = document.getElementById("import-submit");
  btn.disabled = true;
  try {
    const res = await api("/api/catalog/import", {
      method: "POST",
      body: JSON.stringify({ semester: state.importData.semester, codes: [...state.importSelected] }),
    });
    closeModal("modal-import");
    state.view = res.semester;
    state.selectedCourseId = null;
    await loadDashboard();
    const notes = [];
    if (res.added.length) notes.push(`Added ${res.added.join(", ")}`);
    if (res.skipped_existing.length) notes.push(`already had ${res.skipped_existing.join(", ")}`);
    showToast(`${notes.join("; ")}. Next, set up each course's grading.`);
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
    updateImportButton();
  }
}

// ── Historical comparison ────────────────────────────────────────────────

function renderComparison(course) {
  const cmp = course.comparison;
  const body = document.getElementById("cmp-body");
  const btn = document.getElementById("btn-edit-distribution");
  btn.textContent = cmp ? "Edit Grade Slabs" : "Add Grade Slabs";
  document.getElementById("cmp-title").textContent = cmp ? `Against ${cmp.cohort_label}` : "Compare with a past cohort";

  if (!cmp) {
    body.innerHTML = `<p class="muted-text">No historical data yet. If you have a past offering's grade cutoffs (and ideally how many students got each grade), add them to see where your marks would have landed. SemTrack has no class data of its own and doesn't estimate it.</p>`;
    return;
  }

  const provenance = `<p class="cmp-provenance">Historical data you entered${cmp.source_note ? ` · Source: ${escapeHtml(cmp.source_note)}` : ""} · Past cutoffs can differ from this offering's.</p>`;
  if (!cmp.result) {
    body.innerHTML = `<p class="muted-text">Enter some graded marks to compare against ${escapeHtml(cmp.cohort_label)}.</p>${provenance}`;
    return;
  }
  const r = cmp.result;
  const basisText =
    cmp.basis === "final"
      ? `Your final total: <strong>${fmt2(cmp.score_pct)} / 100</strong>`
      : `Your current pace: <strong>${fmt2(cmp.score_pct)}%</strong> of marks graded so far (projection, assumes you keep this pace)`;
  const gradeText = r.below_lowest_cutoff
    ? `Below the lowest cutoff (${escapeHtml(cmp.bands[cmp.bands.length - 1].grade)} at ${fmtNum(cmp.bands[cmp.bands.length - 1].min_score)})`
    : `Grade band <strong>${escapeHtml(r.grade)}</strong> (${fmtNum(r.band_range[0])}${r.band_range[1] !== null ? `–${fmtNum(r.band_range[1])}` : "+"})`;
  let pctText;
  if (r.method === "counts") {
    pctText =
      r.percentile_low === r.percentile_high
        ? `About the ${fmtNum(r.percentile_low)}th percentile of that cohort (n = ${r.sample_size})`
        : `Between the ${fmtNum(r.percentile_low)}th and ${fmtNum(r.percentile_high)}th percentile of that cohort (n = ${r.sample_size}). Slab counts can't place you more precisely within a grade.`;
  } else {
    pctText = "Percentile not available: cutoffs alone don't show how many students were in each grade. Add student counts to see a range.";
  }
  body.innerHTML = `
    <div class="cmp-grid">
      <div><span class="cmp-label">Score used</span><p>${basisText}</p></div>
      <div><span class="cmp-label">Grade under past cutoffs</span><p>${gradeText}</p></div>
      <div><span class="cmp-label">Position in that cohort</span><p>${pctText}</p></div>
    </div>
    <span class="badge ${cmp.basis === "final" ? "badge-emerald" : "badge-amber"}">${cmp.basis === "final" ? "Final marks vs. historical data" : "Estimate from partial marks"}</span>
    ${provenance}`;
}

function openDistributionModal() {
  const course = selectedCourse();
  if (!course) return;
  const cmp = course.comparison;
  document.getElementById("dist-title").textContent = `Past grade slabs · ${course.code}`;
  document.getElementById("dist-label").value = cmp?.cohort_label || "";
  document.getElementById("dist-source").value = cmp?.source_note || "";
  document.getElementById("dist-error").classList.add("hidden");
  document.getElementById("btn-dist-delete").classList.toggle("hidden", !cmp);
  state.distRows = cmp
    ? cmp.bands.map((b) => ({ grade: b.grade, min_score: b.min_score, count: b.count ?? "" }))
    : [
        { grade: "A", min_score: "", count: "" },
        { grade: "B", min_score: "", count: "" },
        { grade: "C", min_score: "", count: "" },
      ];
  renderDistRows();
  openModal("modal-distribution");
}

function renderDistRows() {
  const container = document.getElementById("dist-rows");
  container.innerHTML = state.distRows
    .map(
      (r, idx) => `
      <div class="dist-row" data-dist-idx="${idx}">
        <input type="text" maxlength="10" value="${escapeHtml(r.grade)}" data-field="grade" aria-label="Grade" required />
        <input type="number" min="0" max="100" step="0.01" value="${escapeHtml(r.min_score)}" data-field="min_score" aria-label="Minimum score" required />
        <input type="number" min="0" step="1" value="${escapeHtml(r.count)}" data-field="count" aria-label="Number of students" />
        <button type="button" class="icon-btn icon-btn-del" data-dist-remove="${idx}" aria-label="Remove grade">&times;</button>
      </div>`
    )
    .join("");
  container.querySelectorAll("[data-dist-idx]").forEach((row) => {
    const idx = Number(row.dataset.distIdx);
    row.querySelectorAll("[data-field]").forEach((input) => {
      input.addEventListener("input", () => {
        state.distRows[idx][input.dataset.field] = input.value;
      });
    });
  });
  container.querySelectorAll("[data-dist-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.distRows.length <= 2) return;
      state.distRows.splice(Number(btn.dataset.distRemove), 1);
      renderDistRows();
    });
  });
}

async function submitDistribution(e) {
  e.preventDefault();
  const course = selectedCourse();
  const errEl = document.getElementById("dist-error");
  errEl.classList.add("hidden");
  try {
    await api(`/api/courses/${course.id}/grade-distribution`, {
      method: "PUT",
      body: JSON.stringify({
        cohort_label: document.getElementById("dist-label").value.trim(),
        source_note: document.getElementById("dist-source").value.trim(),
        bands: state.distRows.map((r) => ({ grade: r.grade.trim(), min_score: r.min_score, count: r.count === "" ? null : r.count })),
      }),
    });
    closeModal("modal-distribution");
    await loadDashboard();
    showToast("Grade slabs saved.");
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
}

function closeAllModals() {
  document.querySelectorAll(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
}

function bindPlatformEvents() {
  document.getElementById("btn-profile").addEventListener("click", () => openProfileModal());
  document.getElementById("profile-form").addEventListener("submit", submitProfile);
  document.getElementById("profile-institution").addEventListener("change", syncProfileInstitution);

  document.getElementById("semester-select").addEventListener("change", async (e) => {
    const v = e.target.value;
    state.view = v === "all" || v === "none" ? v : Number(v);
    state.selectedCourseId = null;
    state.simOverrides = {};
    try {
      await loadDashboard();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btn-import-courses").addEventListener("click", openImportModal);
  document.getElementById("btn-empty-import").addEventListener("click", openImportModal);
  document.getElementById("import-search").addEventListener("input", renderImportList);
  document.getElementById("import-level-only").addEventListener("change", renderImportList);
  document.getElementById("import-submit").addEventListener("click", submitImport);
  document.getElementById("import-manual").addEventListener("click", () => {
    closeModal("modal-import");
    openCourseModal();
  });

  document.getElementById("btn-setup-policy").addEventListener("click", () => {
    const course = selectedCourse();
    if (course) openCourseModal(course);
  });
  document.getElementById("btn-setup-delete").addEventListener("click", async () => {
    const course = selectedCourse();
    if (!course || !confirm(`Remove ${course.code} from this semester?`)) return;
    try {
      await api(`/api/courses/${course.id}`, { method: "DELETE" });
      state.selectedCourseId = null;
      await loadDashboard();
      showToast(`Removed ${course.code}.`);
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btn-move-course").addEventListener("click", async () => {
    const course = selectedCourse();
    if (!course) return;
    const answer = prompt(`Move ${course.code} to which semester? (1–10)`, course.semester_no || state.user.current_semester || 1);
    if (answer === null) return;
    try {
      await api(`/api/courses/${course.id}`, { method: "PATCH", body: JSON.stringify({ semester_no: Number(answer) }) });
      await loadDashboard();
      showToast(`Moved ${course.code} to semester ${Number(answer)}.`);
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btn-edit-distribution").addEventListener("click", openDistributionModal);
  document.getElementById("dist-form").addEventListener("submit", submitDistribution);
  document.getElementById("btn-dist-add-row").addEventListener("click", () => {
    if (state.distRows.length >= 15) return;
    state.distRows.push({ grade: "", min_score: "", count: "" });
    renderDistRows();
  });
  document.getElementById("btn-dist-delete").addEventListener("click", async () => {
    const course = selectedCourse();
    if (!course || !confirm("Delete the grade slabs for this course?")) return;
    try {
      await api(`/api/courses/${course.id}/grade-distribution`, { method: "DELETE" });
      closeModal("modal-distribution");
      await loadDashboard();
      showToast("Grade slabs deleted.");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (state.profileOnboarding && !document.getElementById("modal-profile").classList.contains("hidden")) return;
    closeAllModals();
  });
}

document.addEventListener("DOMContentLoaded", boot);
