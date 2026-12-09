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
  policyMode: "create", // "create" | "setup" | "edit"
  policyCourseId: null,
  policyRows: [],
  policyConfirmRemove: [],
  chartSelection: {}, // courseId -> "all" | component id
  chartView: null,
  benchmark: null,
  simOverrides: {},
  csrf: "",
  institutions: [],
  view: null, // null = server default (current semester); number | "none" | "all"
  semesters: [],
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
  state.benchmark = data.benchmark || null;
  renderSemesterSelect(data);
  if (!state.courses.some((c) => c.id === state.selectedCourseId)) {
    state.selectedCourseId = state.courses[0]?.id ?? null;
  }
  renderDashboard(data.summary);
}

async function loadTemplates() {
  const data = await api("/api/templates");
  state.templates = data.templates || [];
  state.templateDisclaimer = data.disclaimer || "";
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

  renderBenchmark();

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
      const statusLabel = c.policy_error
        ? `<span class="badge badge-danger">Fix grading policy</span>`
        : !c.components.length
        ? `<span class="badge badge-amber">Set up grading</span>`
        : c.next_due_label
        ? `<span class="badge badge-amber">${escapeHtml(c.next_due_label)}</span>`
        : c.pending_count > 0
        ? `<span class="badge badge-amber">${c.pending_count} pending</span>`
        : `<span class="badge badge-emerald">Complete</span>`;

      return `
        <div class="course-card-wrap">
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
        <button type="button" class="course-drop-btn" data-drop-course="${c.id}" aria-label="Drop ${escapeHtml(c.code)} ${escapeHtml(c.name)}" title="Drop this course">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>
          <span>Drop</span>
        </button>
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-drop-course]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const course = state.courses.find((c) => c.id === Number(btn.dataset.dropCourse));
      if (course) openDropCourseModal(course);
    });
  });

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
    const broken = Boolean(course.policy_error);
    document.getElementById("setup-eyebrow").textContent = broken ? "Grading policy needs fixing" : "Grading policy needed";
    document.getElementById("setup-course-text").classList.toggle("hidden", broken);
    const errEl = document.getElementById("setup-policy-error");
    errEl.textContent = broken ? `${course.policy_error} Your marks are kept; fix the policy to see results again.` : "";
    errEl.classList.toggle("hidden", !broken);
    document.getElementById("btn-setup-policy").textContent = broken ? "Fix Grading Policy" : "Set Up Grading";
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

const CHART_COLORS = {
  keep: "#1E3A8A",
  drop: "#D97706",
  pending: "#CBD5E1",
  missed: "#F59E0B",
};

function legendHtml(items) {
  return items
    .map((i) => `<span class="legend-item"><span class="legend-dot" style="background:${i.color}"></span> ${escapeHtml(i.label)}</span>`)
    .join("");
}

function chartSelectionFor(course) {
  const sel = state.chartSelection[course.id];
  if (sel && sel !== "all" && course.components.some((c) => String(c.id) === String(sel))) return String(sel);
  return "all";
}

function overviewChartView(course) {
  const comps = course.components;
  const earned = comps.map((c) => Number(c.earned_display));
  const missed = comps.map((c) => Math.max(0, Number((c.completed_weight - c.earned_display).toFixed(2))));
  const notGraded = comps.map((c) => Number(c.remaining_weight));
  return {
    title: "All components overview",
    labels: comps.map((c) => c.name),
    stacked: true,
    suggestedMax: Math.max(...comps.map((c) => c.total_weight), 1),
    datasets: [
      { label: "Earned", data: earned, backgroundColor: CHART_COLORS.keep },
      { label: "Missed on graded work", data: missed, backgroundColor: CHART_COLORS.missed },
      { label: "Not graded yet", data: notGraded, backgroundColor: CHART_COLORS.pending },
    ],
    legend: [
      { label: "Earned", color: CHART_COLORS.keep },
      { label: "Missed on graded work", color: CHART_COLORS.missed },
      { label: "Not graded yet", color: CHART_COLORS.pending },
    ],
    caption: `Each bar is one component's weight: what you earned, what you lost on graded work, and what isn't graded yet.`,
    summary: `Earned ${fmt2(course.earned_display)} of ${fmtNum(course.completed_weight)} graded points · ${fmtNum(course.remaining_weight)} of ${fmtNum(course.configured_weight)} points not graded yet`,
    tooltip: (ctx) => {
      const comp = comps[ctx.dataIndex];
      return `${ctx.dataset.label}: ${fmt2(ctx.raw)} pts (of ${fmtNum(comp.total_weight)})`;
    },
    empty: !comps.length,
  };
}

function componentChartView(comp) {
  const evs = comp.evaluations;
  return {
    title: `${comp.name}: weighted items`,
    labels: evs.map((e) => e.title),
    stacked: false,
    suggestedMax: comp.item_weight,
    datasets: [
      {
        label: "Weighted contribution",
        data: evs.map((e) => (e.status === "graded" ? e.weighted_display : 0)),
        backgroundColor: evs.map((e) => (e.decision === "DROP" ? CHART_COLORS.drop : e.decision === "PENDING" ? CHART_COLORS.pending : CHART_COLORS.keep)),
      },
    ],
    legend: [
      { label: "Kept", color: CHART_COLORS.keep },
      { label: "Dropped", color: CHART_COLORS.drop },
      { label: "Pending", color: CHART_COLORS.pending },
    ],
    caption: evs.length
      ? `${comp.rule_summary}. Bars show each item's weighted marks (max ${fmtNum(comp.item_weight)} pts each).`
      : "No items in this component yet. Use Add Item in the grading breakdown.",
    summary: `Earned ${fmt2(comp.earned_display)} / ${fmtNum(comp.completed_weight)} graded pts · component weight ${fmtNum(comp.total_weight)} pts · ${comp.kept_count} kept, ${comp.dropped_count} dropped, ${comp.pending_count} pending${comp.structure_message ? ` · ${comp.structure_message}` : ""}`,
    tooltip: (ctx) => {
      const ev = evs[ctx.dataIndex];
      if (!ev) return "";
      if (ev.status === "pending") return `Pending (worth up to ${ev.weight_possible} pts)`;
      return `${ev.weighted_display.toFixed(2)} / ${ev.weight_possible} pts (raw ${ev.score}/${ev.maximum}) · ${ev.decision}`;
    },
    empty: !evs.length,
  };
}

function renderChart(course) {
  const select = document.getElementById("chart-component-select");
  const selection = chartSelectionFor(course);
  select.innerHTML =
    `<option value="all">All components overview</option>` +
    course.components.map((c) => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join("");
  select.value = selection;

  const comp = selection === "all" ? null : course.components.find((c) => String(c.id) === selection);
  const view = comp ? componentChartView(comp) : overviewChartView(course);
  state.chartView = view;

  document.getElementById("chart-title").textContent = view.title;
  document.getElementById("chart-legend").innerHTML = legendHtml(view.legend);
  document.getElementById("chart-caption").textContent = view.caption;
  document.getElementById("chart-summary").textContent = view.summary;

  if (typeof Chart === "undefined") {
    document.getElementById("chart-caption").textContent += " (Chart library unavailable.)";
    return;
  }
  const datasets = view.datasets.map((d) => ({ ...d, borderRadius: 6, maxBarThickness: 48 }));
  const chart = state.chartInstance;
  if (chart) {
    // Reuse the one chart instance: swap data and the options that differ.
    chart.data.labels = view.labels;
    chart.data.datasets = datasets;
    chart.options.scales.x.stacked = view.stacked;
    chart.options.scales.y.stacked = view.stacked;
    chart.options.scales.y.suggestedMax = view.suggestedMax;
    chart.update();
    return;
  }
  state.chartInstance = new Chart(document.getElementById("trend-chart"), {
    type: "bar",
    data: { labels: view.labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (ctx) => (state.chartView ? state.chartView.tooltip(ctx) : "") } },
      },
      scales: {
        y: {
          beginAtZero: true,
          stacked: view.stacked,
          suggestedMax: view.suggestedMax,
          grid: { color: "#E2E8F0" },
          ticks: { font: { family: "JetBrains Mono", size: 11 } },
        },
        x: {
          stacked: view.stacked,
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
              ${comp.structure_message ? `<span class="structure-note structure-${escapeHtml(comp.structure_status)}">${escapeHtml(comp.structure_message)}</span>` : ""}
            </div>
            <div class="component-score-box">
              <span class="comp-earned">${fmt2(comp.earned_display)} / ${fmtNum(comp.total_weight)}</span>
              ${comp.created_count >= comp.expected_count
                ? `<button type="button" class="btn btn-sm btn-outline" data-full-comp="${comp.id}" title="Every item this policy expects is added. Edit Policy to raise Total Items (N).">${comp.expected_count === 1 ? "Item added" : `All ${comp.expected_count} added`}</button>`
                : `<button type="button" class="btn btn-sm btn-outline" data-add-to-comp="${comp.id}">Add Item</button>`}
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

  container.querySelectorAll("[data-full-comp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      showToast("This component already has every item its policy expects. Raise Total Items (N) here to add more.");
      openCourseModal(course, { mode: "edit" });
    });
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
      if (!confirm("Delete this item and its marks? The component is recalculated without it.")) return;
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
  // Opened from a specific component: keep the item in that course/component.
  courseSelect.disabled = Boolean(componentId);
  document.getElementById("marks-component").disabled = Boolean(componentId);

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

// ── Grading policy builder (new course, set up, or edit) ──────────────────

const RULE_OPTIONS = [
  { value: "all_weighted", label: "All items count" },
  { value: "best_n", label: "Best K of N" },
  { value: "drop_lowest", label: "Drop lowest K" },
];

function blankPolicyRow() {
  return { id: null, name: "", rule_type: "all_weighted", rule_param: 0, expected_count: 1, total_weight: "", item_count: 0, graded_count: 0 };
}

function trimNum(n) {
  return Number.isFinite(n) ? String(Number(n.toFixed(4))) : "—";
}

function policyRowCheck(row) {
  // Mirrors rules_engine.validate_component_config so problems show while typing.
  const name = String(row.name || "").trim() || "This component";
  const n = Number(row.expected_count);
  const k = Number(row.rule_param);
  const w = Number(row.total_weight);
  if (!String(row.name || "").trim()) return { error: "Give this component a name." };
  if (row.total_weight === "" || !(w > 0) || w > 100) return { error: `${name}: weight must be more than 0 and at most 100.` };
  if (!Number.isInteger(n) || n < 1 || n > 50) return { error: `${name}: Total Items (N) must be a whole number from 1 to 50.` };
  if (row.item_count && n < row.item_count) return { error: `${name}: ${row.item_count} items are already recorded, so N must be at least ${row.item_count}.` };
  if (row.rule_type === "best_n") {
    if (!Number.isInteger(k) || k < 1 || k > n) return { error: `${name}: Keep Best (K) must be between 1 and ${n}.` };
    return { help: `Best ${k} of ${n} count · each kept item is worth ${trimNum(w / k)} pts` };
  }
  if (row.rule_type === "drop_lowest") {
    if (!Number.isInteger(k) || k < 0 || k >= n) return { error: `${name}: Drop Lowest (K) must be 0 to ${n - 1}, so at least one item counts.` };
    return { help: `Keeps ${n - k} of ${n} items (N − K) · each kept item is worth ${trimNum(w / (n - k))} pts` };
  }
  return { help: `All ${n} item${n === 1 ? "" : "s"} count · each is worth ${trimNum(w / n)} pts` };
}

function policyTotal() {
  return state.policyRows.reduce((acc, r) => acc + (Number(r.total_weight) || 0), 0);
}

function updatePolicySummary() {
  const total = Number(policyTotal().toFixed(4));
  const badge = document.getElementById("policy-weight-sum");
  let cls = "badge-emerald";
  let text = `Total: ${trimNum(total)} / 100 pts`;
  if (total > 100 + 1e-9) {
    cls = "badge-danger";
    text += ` (${trimNum(total - 100)} over)`;
  } else if (Math.abs(total - 100) > 1e-9) {
    cls = "badge-amber";
    text += ` (${trimNum(100 - total)} unassigned)`;
  }
  badge.textContent = text;
  badge.className = `badge ${cls}`;
}

function updatePolicyRowHelp(rowEl, idx) {
  const check = policyRowCheck(state.policyRows[idx]);
  const help = rowEl.querySelector("[data-help]");
  help.textContent = check.error || check.help;
  help.classList.toggle("is-error", Boolean(check.error));
}

function renderPolicyRows() {
  const list = document.getElementById("policy-rows");
  list.innerHTML = state.policyRows
    .map((row, idx) => {
      const kLabel = row.rule_type === "best_n" ? "Keep Best (K)" : row.rule_type === "drop_lowest" ? "Drop Lowest (K)" : "K (not used)";
      const kMin = row.rule_type === "best_n" ? 1 : 0;
      return `
      <div class="policy-row" data-policy-idx="${idx}">
        <label class="pf pf-name"><span>Component name</span>
          <input type="text" maxlength="80" value="${escapeHtml(row.name)}" placeholder="e.g. Quizzes" data-field="name" />
        </label>
        <label class="pf"><span>Rule</span>
          <select data-field="rule_type">
            ${RULE_OPTIONS.map((o) => `<option value="${o.value}" ${row.rule_type === o.value ? "selected" : ""}>${o.label}</option>`).join("")}
          </select>
        </label>
        <label class="pf"><span>Total Items (N)</span>
          <input type="number" min="${Math.max(1, row.item_count || 0)}" max="50" step="1" value="${escapeHtml(row.expected_count)}" data-field="expected_count" />
        </label>
        <label class="pf ${row.rule_type === "all_weighted" ? "pf-disabled" : ""}"><span>${kLabel}</span>
          <input type="number" min="${kMin}" step="1" value="${row.rule_type === "all_weighted" ? "" : escapeHtml(row.rule_param)}" data-field="rule_param" ${row.rule_type === "all_weighted" ? "disabled" : ""} />
        </label>
        <label class="pf"><span>Weight (pts)</span>
          <input type="number" min="0" max="100" step="0.5" value="${escapeHtml(row.total_weight)}" placeholder="20" data-field="total_weight" />
        </label>
        <button type="button" class="icon-btn icon-btn-del policy-remove" data-remove-policy="${idx}" aria-label="Remove ${escapeHtml(row.name || "component")}">&times;</button>
        <p class="policy-row-help" data-help aria-live="polite"></p>
        ${row.item_count ? `<p class="policy-row-items">${row.item_count} item${row.item_count === 1 ? "" : "s"} recorded (${row.graded_count} graded). They are kept when you save.</p>` : ""}
      </div>`;
    })
    .join("");

  list.querySelectorAll("[data-policy-idx]").forEach((rowEl) => {
    const idx = Number(rowEl.dataset.policyIdx);
    updatePolicyRowHelp(rowEl, idx);
    rowEl.querySelectorAll("[data-field]").forEach((input) => {
      const field = input.dataset.field;
      const handler = () => {
        const row = state.policyRows[idx];
        if (field === "name") row.name = input.value;
        else if (field === "rule_type") {
          row.rule_type = input.value;
          if (row.rule_type === "best_n") row.rule_param = Math.max(1, Math.min(Number(row.rule_param) || Number(row.expected_count) || 1, Number(row.expected_count) || 1));
          if (row.rule_type === "drop_lowest") row.rule_param = Math.min(Number(row.rule_param) || 1, Math.max(0, (Number(row.expected_count) || 1) - 1));
          if (row.rule_type === "all_weighted") row.rule_param = 0;
          renderPolicyRows();
          return;
        } else row[field] = input.value === "" ? "" : Number(input.value);
        updatePolicyRowHelp(rowEl, idx);
        updatePolicySummary();
      };
      input.addEventListener(field === "rule_type" ? "change" : "input", handler);
    });
  });

  list.querySelectorAll("[data-remove-policy]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.removePolicy);
      const row = state.policyRows[idx];
      if (state.policyRows.length <= 1) {
        showToast("A course needs at least one component.");
        return;
      }
      if (row.id && row.item_count) {
        const ok = confirm(
          `Remove ${row.name}? Its ${row.item_count} recorded item${row.item_count === 1 ? "" : "s"} (${row.graded_count} graded) will be deleted when you save. This can't be undone.`
        );
        if (!ok) return;
        state.policyConfirmRemove.push(row.id);
      }
      state.policyRows.splice(idx, 1);
      renderPolicyRows();
    });
  });
  updatePolicySummary();
}

function renderPolicyTemplateSelect() {
  const select = document.getElementById("policy-template");
  select.innerHTML =
    `<option value="">Blank: build your own policy</option>` +
    state.templates
      .map((t) => `<option value="${escapeHtml(t.slug)}">Suggested: ${escapeHtml(t.code)} ${escapeHtml(t.name)}</option>`)
      .join("");
  select.value = "";
  document.getElementById("policy-template-note").textContent =
    state.templateDisclaimer || "Templates are suggested starting points, not official grading policies.";
}

function applyPolicyTemplate(slug) {
  const tpl = state.templates.find((t) => t.slug === slug);
  if (!tpl) {
    state.policyRows = [blankPolicyRow()];
  } else {
    state.policyRows = tpl.components.map((c) => ({ ...blankPolicyRow(), ...c, id: null }));
    if (state.policyMode === "create") {
      const code = document.getElementById("course-code");
      const name = document.getElementById("course-name");
      if (!code.value.trim()) code.value = tpl.code;
      if (!name.value.trim()) name.value = tpl.name;
      document.getElementById("course-target").value = tpl.target_score;
    }
  }
  renderPolicyRows();
}

function openCourseModal(course = null, { mode } = {}) {
  const m = mode || (course ? (course.policy && course.policy.length ? "edit" : "setup") : "create");
  state.policyMode = m;
  state.policyCourseId = course ? course.id : null;
  state.policyConfirmRemove = [];
  const titles = {
    create: "Add Course",
    setup: `Set up grading · ${course?.code || ""}`,
    edit: `Edit Policy / Weights · ${course?.code || ""}`,
  };
  document.getElementById("modal-course-title").textContent = titles[m];
  document.getElementById("course-fields").classList.toggle("hidden", m !== "create");
  document.getElementById("policy-template-wrap").classList.toggle("hidden", m === "edit");
  document.getElementById("policy-edit-note").classList.toggle("hidden", m !== "edit");
  document.getElementById("policy-submit").textContent = m === "create" ? "Create Course" : "Save Policy";
  document.getElementById("policy-error").classList.add("hidden");
  if (m === "create") {
    document.getElementById("course-code").value = "";
    document.getElementById("course-name").value = "";
    document.getElementById("course-target").value = 80;
  }
  renderPolicyTemplateSelect();
  state.policyRows = m === "edit" ? course.policy.map((p) => ({ ...p })) : [blankPolicyRow()];
  renderPolicyRows();
  openModal("modal-course");
}

async function submitPolicy(e) {
  e.preventDefault();
  const errEl = document.getElementById("policy-error");
  errEl.classList.add("hidden");
  const showError = (msg) => {
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  };
  const mode = state.policyMode;
  const code = document.getElementById("course-code").value.trim();
  const name = document.getElementById("course-name").value.trim();
  const target = Number(document.getElementById("course-target").value);
  if (mode === "create") {
    if (!code || !name) return showError("Enter the course code and name.");
    if (!(target >= 1 && target <= 100)) return showError("Target must be between 1 and 100.");
  }
  for (const row of state.policyRows) {
    const check = policyRowCheck(row);
    if (check.error) return showError(check.error);
  }
  const names = state.policyRows.map((r) => r.name.trim().toLowerCase());
  if (new Set(names).size !== names.length) return showError("Two components have the same name. Give each a different name.");
  const total = policyTotal();
  if (total > 100 + 1e-9) return showError(`Weights add up to ${trimNum(total)} points. A course can total at most 100.`);
  if (Math.abs(total - 100) > 1e-9 && !confirm(`Weights add up to ${trimNum(total)}, not 100. Save anyway? Your target is still out of 100.`)) return;

  const components = state.policyRows.map((r) => ({
    id: r.id || null,
    name: r.name.trim(),
    rule_type: r.rule_type,
    rule_param: r.rule_type === "all_weighted" ? 0 : Number(r.rule_param),
    expected_count: Number(r.expected_count),
    total_weight: Number(r.total_weight),
    seed_pending: !r.id, // new components start with pending placeholder items
  }));

  try {
    let res;
    if (mode === "create") {
      res = await api("/api/courses", {
        method: "POST",
        body: JSON.stringify({
          code,
          name,
          target_score: target,
          semester_no: typeof state.view === "number" ? state.view : undefined,
          components,
        }),
      });
    } else {
      res = await api(`/api/courses/${state.policyCourseId}/policy`, {
        method: "PUT",
        body: JSON.stringify({ components, confirm_remove: state.policyConfirmRemove }),
      });
    }
    state.selectedCourseId = res.course.id;
    closeModal("modal-course");
    await loadDashboard();
    if (mode === "create") {
      showToast(`Created ${res.course.name}.`);
    } else if (res.before && res.after) {
      const pace = (p) => (p === null || p === undefined ? "—" : `${p}%`);
      showToast(
        `Policy saved and recalculated: ${fmt2(res.before.earned_display)} / ${fmtNum(res.before.completed_weight)} → ${fmt2(res.after.earned_display)} / ${fmtNum(res.after.completed_weight)} graded pts · pace ${pace(res.before.current_pace_pct)} → ${pace(res.after.current_pace_pct)}`
      );
    } else {
      showToast(`Grading policy saved for ${res.course.code}.`);
    }
  } catch (err) {
    showError(err.message);
  }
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
    if (!document.getElementById("register-terms").checked) {
      errEl.textContent = "Please agree to the Terms & Conditions to create an account.";
      errEl.classList.remove("hidden");
      return;
    }
    try {
      const res = await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({
          full_name: fd.get("full_name"),
          email: fd.get("email"),
          password: fd.get("password"),
          accept_terms: true,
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

  document.getElementById("btn-delete-course").addEventListener("click", () => {
    const course = selectedCourse();
    if (course) openDropCourseModal(course);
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

  // Course / grading policy modal
  document.getElementById("course-form").addEventListener("submit", submitPolicy);
  document.getElementById("btn-add-policy-row").addEventListener("click", () => {
    if (state.policyRows.length >= 20) return;
    state.policyRows.push(blankPolicyRow());
    renderPolicyRows();
  });
  document.getElementById("policy-template").addEventListener("change", (e) => applyPolicyTemplate(e.target.value));
  document.getElementById("btn-edit-policy").addEventListener("click", () => {
    const course = selectedCourse();
    if (course) openCourseModal(course, { mode: "edit" });
  });
  document.getElementById("chart-component-select").addEventListener("change", (e) => {
    const course = selectedCourse();
    if (!course) return;
    state.chartSelection[course.id] = e.target.value;
    renderChart(course);
  });
  document.getElementById("btn-open-terms").addEventListener("click", () => openModal("modal-terms"));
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

  const provenance = cmp.is_synthetic
    ? `<p class="synthetic-banner">Synthetic demo data — not actual student results</p>`
    : `<p class="cmp-provenance">Historical data you entered${cmp.source_note ? ` · Source: ${escapeHtml(cmp.source_note)}` : ""} · Past cutoffs can differ from this offering's.</p>`;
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
    : `Grade band <strong>${escapeHtml(r.grade)}</strong> (${fmtNum(r.band_range[0])}${r.band_range[1] !== null ? `–${fmtNum(r.band_range[1])}` : "+"})${r.grade_points !== null && r.grade_points !== undefined ? ` · ${fmtNum(r.grade_points)} grade points (estimate)` : ""}`;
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

// ── Historical Benchmark (semester level) ────────────────────────────────

function renderBenchmark() {
  const card = document.getElementById("benchmark-card");
  const b = state.benchmark;
  if (!b || !state.courses.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  document.getElementById("benchmark-synthetic").classList.toggle("hidden", !b.contains_synthetic);
  const body = document.getElementById("benchmark-body");

  if (!b.rows.length) {
    const waiting = b.awaiting_marks.length
      ? `<p class="muted-text">Historical cutoffs saved for ${b.awaiting_marks.map(escapeHtml).join(", ")}; enter some graded marks to compare.</p>`
      : "";
    body.innerHTML = `
      <div class="benchmark-empty">
        <p><strong>No historical data for these courses yet.</strong> SemTrack has no class records of its own and doesn't estimate them.</p>
        <p class="muted-text">If you have a previous offering's grade cutoffs (and ideally how many students got each grade), open a course and use <em>Add Grade Slabs</em>. Your current pace will then be placed against that cohort here.</p>
        ${waiting}
      </div>`;
    return;
  }

  const rowsHtml = b.rows
    .map((r) => {
      const score =
        r.basis === "final"
          ? `${fmt2(r.score_pct)} / 100 <span class="badge badge-emerald">Final</span>`
          : `${fmt2(r.score_pct)}% <span class="badge badge-amber">Current pace</span>`;
      const grade = r.below_lowest_cutoff
        ? "Below lowest cutoff"
        : `${escapeHtml(r.grade)} (${fmtNum(r.band_range[0])}${r.band_range[1] !== null ? `–${fmtNum(r.band_range[1])}` : "+"})`;
      const position =
        r.method === "counts"
          ? r.percentile_low === r.percentile_high
            ? `~${fmtNum(r.percentile_low)}th pct (n = ${r.sample_size})`
            : `${fmtNum(r.percentile_low)}–${fmtNum(r.percentile_high)}th pct (n = ${r.sample_size})`
          : `<span class="muted-text">Needs student counts</span>`;
      return `
        <tr>
          <td><strong>${escapeHtml(r.code)}</strong><small>${escapeHtml(r.cohort_label)}${r.is_synthetic ? " · synthetic" : ""}</small></td>
          <td class="mono-cell">${score}</td>
          <td>${grade}</td>
          <td class="mono-cell">${r.grade_points !== null && r.grade_points !== undefined ? fmtNum(r.grade_points) : "—"}</td>
          <td>${position}</td>
          <td>${r.cohort_median_grade ? escapeHtml(r.cohort_median_grade) : "—"}</td>
        </tr>`;
    })
    .join("");

  const est = b.estimated_grade_points;
  const estHtml = est
    ? `<p class="benchmark-estimate"><strong>Estimated grade-point average: ${fmtNum(est.value)}</strong> across ${est.courses.map(escapeHtml).join(", ")} (${est.weighting === "credits" ? `weighted by ${est.credits} credits` : "equal weight per course, because credits are missing"}). ${est.uses_projection ? "Uses current pace, assuming you keep it. " : ""}This is an estimate from past cutoffs, not an official SGPA or CGPA.</p>`
    : `<p class="muted-text">Add grade points to a course's slabs (from your institution's published scheme) to see an estimated grade-point average.</p>`;

  const refHtml = b.rows
    .map(
      (r) => `
      <details class="benchmark-ref">
        <summary>${escapeHtml(r.code)} reference: past score ranges and grade points</summary>
        <table class="rules-table">
          <thead><tr><th>Grade</th><th>Weighted total (/100)</th><th>Grade points</th><th>Students</th></tr></thead>
          <tbody>
            ${r.bands
              .map((band, i) => {
                const upper = i === 0 ? "100" : fmtNum(r.bands[i - 1].min_score);
                return `<tr${band.grade === r.grade ? ' class="row-current"' : ""}><td>${escapeHtml(band.grade)}</td><td class="mono-cell">${fmtNum(band.min_score)}–${upper}</td><td class="mono-cell">${band.points ?? "—"}</td><td class="mono-cell">${band.count ?? "—"}</td></tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </details>`
    )
    .join("");

  const missing = [...b.awaiting_marks, ...b.without_data];
  body.innerHTML = `
    <div class="table-scroll">
      <table class="rules-table benchmark-table">
        <thead><tr><th>Course · past cohort</th><th>Your score</th><th>Band under past cutoffs</th><th>Grade pts</th><th>Position in past cohort</th><th>Past cohort median</th></tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    ${estHtml}
    ${refHtml}
    ${missing.length ? `<p class="muted-text">No comparison yet for ${missing.map(escapeHtml).join(", ")}.</p>` : ""}
    <p class="cmp-provenance">${escapeHtml(b.notice)} "Current pace" is marks earned ÷ marks graded so far; final marks may differ.</p>`;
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
    ? cmp.bands.map((b) => ({ grade: b.grade, min_score: b.min_score, count: b.count ?? "", points: b.points ?? "" }))
    : [
        { grade: "A", min_score: "", count: "", points: "" },
        { grade: "B", min_score: "", count: "", points: "" },
        { grade: "C", min_score: "", count: "", points: "" },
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
        <input type="number" min="0" max="10" step="0.5" value="${escapeHtml(r.points ?? "")}" data-field="points" aria-label="Grade points" />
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
        bands: state.distRows.map((r) => ({
          grade: r.grade.trim(),
          min_score: r.min_score,
          count: r.count === "" ? null : r.count,
          points: r.points === "" || r.points === undefined ? null : r.points,
        })),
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

// ── Drop a course ────────────────────────────────────────────────────────

function openDropCourseModal(course) {
  state.dropCourseId = course.id;
  const policy = course.policy || [];
  const items = policy.reduce((n, p) => n + (p.item_count || 0), 0);
  const graded = policy.reduce((n, p) => n + (p.graded_count || 0), 0);
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  document.getElementById("drop-title").textContent = `Drop ${course.code}?`;
  document.getElementById("drop-course-code").textContent = course.code;
  document.getElementById("drop-course-name").textContent = course.name;
  document.getElementById("drop-course-meta").textContent = [
    course.semester_no ? `Semester ${course.semester_no}` : null,
    course.term,
    course.credits ? `${course.credits} credits` : null,
  ].filter(Boolean).join(" · ");
  const impact = [];
  if (graded) impact.push(`<li><strong>${plural(graded, "graded mark")}</strong> you've entered</li>`);
  if (items - graded) impact.push(`<li>${plural(items - graded, "pending item")}</li>`);
  if (policy.length) impact.push(`<li>Its grading policy (${plural(policy.length, "component")})</li>`);
  if (course.comparison) impact.push(`<li>Saved historical grade slabs</li>`);
  document.getElementById("drop-impact").innerHTML = impact.length
    ? `<li class="drop-impact-head">This permanently deletes:</li>${impact.join("")}`
    : `<li class="drop-impact-head">No marks or grading policy recorded yet, so nothing else is lost.</li>`;
  document.getElementById("drop-error").classList.add("hidden");
  const confirmBtn = document.getElementById("drop-confirm");
  confirmBtn.disabled = false;
  confirmBtn.textContent = `Drop ${course.code}`;
  openModal("modal-drop-course");
  document.getElementById("drop-cancel").focus(); // safe default for Enter
}

async function confirmDropCourse() {
  const course = state.courses.find((c) => c.id === state.dropCourseId);
  if (!course) return closeModal("modal-drop-course");
  const btn = document.getElementById("drop-confirm");
  const errEl = document.getElementById("drop-error");
  btn.disabled = true;
  btn.textContent = "Dropping…";
  try {
    await api(`/api/courses/${course.id}`, { method: "DELETE" });
    closeModal("modal-drop-course");
    if (state.selectedCourseId === course.id) state.selectedCourseId = null;
    delete state.chartSelection[course.id];
    state.simOverrides = {};
    await loadDashboard();
    showToast(`Dropped ${course.code}. Your other courses are unchanged.`);
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
    btn.disabled = false;
    btn.textContent = `Drop ${course.code}`;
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
    if (course) openCourseModal(course, { mode: course.policy && course.policy.length ? "edit" : "setup" });
  });
  document.getElementById("btn-setup-delete").addEventListener("click", () => {
    const course = selectedCourse();
    if (course) openDropCourseModal(course);
  });
  document.getElementById("drop-confirm").addEventListener("click", confirmDropCourse);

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
    state.distRows.push({ grade: "", min_score: "", count: "", points: "" });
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
