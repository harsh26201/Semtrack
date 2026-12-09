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
};

// ── Utilities ────────────────────────────────────────────────────────────

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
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
  const me = await api("/api/auth/me");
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

  const metaEl = document.getElementById("student-meta");
  metaEl.textContent = `${state.user.full_name} · Roll ${state.user.roll_number} · ${state.user.program}`;

  const resetBtn = document.getElementById("btn-reset-demo");
  if (state.user.is_demo) {
    resetBtn.classList.remove("hidden");
  } else {
    resetBtn.classList.add("hidden");
  }

  await Promise.all([loadDashboard(), loadTemplates()]);
}

async function loadDashboard() {
  const data = await api("/api/dashboard");
  state.courses = data.courses || [];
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
  const container = document.getElementById("demo-accounts-list");
  container.innerHTML = state.demoAccounts
    .map(
      (acc) => `
      <button type="button" class="demo-account-btn" data-demo-email="${escapeHtml(acc.email)}">
        <div>
          <strong>${escapeHtml(acc.full_name)}</strong>
          <span>${escapeHtml(acc.program)} · ${escapeHtml(acc.email)}</span>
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
    <div class="kpi-item">
      <span>Avg Pace</span>
      <strong>${summary.overall_pace_pct !== null ? `${summary.overall_pace_pct}%` : "—"}</strong>
    </div>
  `;

  const grid = document.getElementById("courses-grid");
  const emptyState = document.getElementById("empty-courses-state");
  const workspace = document.getElementById("course-workspace");

  if (!state.courses.length) {
    grid.innerHTML = "";
    emptyState.classList.remove("hidden");
    workspace.classList.add("hidden");
    return;
  }

  emptyState.classList.add("hidden");
  workspace.classList.remove("hidden");

  grid.innerHTML = state.courses
    .map((c) => {
      const isSelected = c.id === state.selectedCourseId;
      const pct = c.completed_weight > 0 ? Math.min(100, (c.earned_display / c.completed_weight) * 100) : 0;
      const statusLabel = c.next_due_label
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
          <div class="course-score-big">${fmt2(c.earned_display)} <span class="course-score-denom">/ ${fmtNum(c.completed_weight)}</span></div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${pct.toFixed(1)}%"></div>
          </div>
          <div class="course-meta-row">
            <span>Target: ${fmtNum(c.target_score)} / ${fmtNum(c.configured_weight)}</span>
            <span>${c.current_pace_pct !== null ? `${c.current_pace_pct}% pace` : "No marks yet"}</span>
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
  const courseSelect = document.getElementById("marks-course");
  courseSelect.innerHTML = state.courses
    .map((c) => `<option value="${c.id}">${escapeHtml(c.code)} — ${escapeHtml(c.name)}</option>`)
    .join("");

  const activeCourseId = courseId || selectedCourse()?.id;
  if (activeCourseId) courseSelect.value = String(activeCourseId);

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

function openCourseModal() {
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
      showToast("Account created! Add a course template to begin.");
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
    showAuthView();
  });

  document.getElementById("btn-reset-demo").addEventListener("click", async () => {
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
  document.getElementById("btn-add-course").addEventListener("click", openCourseModal);
  document.getElementById("btn-empty-add-course").addEventListener("click", openCourseModal);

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
      const res = await api("/api/courses", {
        method: "POST",
        body: JSON.stringify({
          template_slug: state.selectedTemplateSlug,
          name: document.getElementById("tpl-name").value.trim() || undefined,
          target_score: Number(document.getElementById("tpl-target").value),
        }),
      });
      state.selectedCourseId = res.course.id;
      closeModal("modal-course");
      await loadDashboard();
      showToast(`Added ${res.course.name} from template.`);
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
      const res = await api("/api/courses", {
        method: "POST",
        body: JSON.stringify({
          code: document.getElementById("custom-code").value.trim(),
          name: document.getElementById("custom-name").value.trim(),
          target_score: Number(document.getElementById("custom-target").value),
          components: state.customComponents.map((c) => ({ ...c, seed_pending: true })),
        }),
      });
      state.selectedCourseId = res.course.id;
      closeModal("modal-course");
      await loadDashboard();
      showToast(`Created custom course ${res.course.name}.`);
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

document.addEventListener("DOMContentLoaded", boot);
