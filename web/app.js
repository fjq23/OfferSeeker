const state = {
  view: "today",
  q: "",
  teacher: "",
  platform: "",
  school: "",
  page: 1,
  pageSize: 20,
  lastRefreshing: false,
};

const dom = {
  refreshButton: document.querySelector("#refresh-button"),
  refreshState: document.querySelector("#refresh-state"),
  refreshMeta: document.querySelector("#refresh-meta"),
  nextRun: document.querySelector("#next-run"),
  searchInput: document.querySelector("#search-input"),
  teacherInput: document.querySelector("#teacher-input"),
  platformSelect: document.querySelector("#platform-select"),
  schoolSelect: document.querySelector("#school-select"),
  summaryTotal: document.querySelector("#summary-total"),
  summaryToday: document.querySelector("#summary-today"),
  summaryHistory: document.querySelector("#summary-history"),
  summarySchools: document.querySelector("#summary-schools"),
  schoolChips: document.querySelector("#school-chips"),
  platformChips: document.querySelector("#platform-chips"),
  results: document.querySelector("#results"),
  emptyState: document.querySelector("#empty-state"),
  resultsTitle: document.querySelector("#results-title"),
  pageMeta: document.querySelector("#page-meta"),
  prevPage: document.querySelector("#prev-page"),
  nextPage: document.querySelector("#next-page"),
  tabs: Array.from(document.querySelectorAll("#view-tabs .tab")),
  clearSchool: document.querySelector("#clear-school"),
};

let searchTimer = null;

function escapeHtml(value) {
  return String(value || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function labelForView(view) {
  if (view === "history") return "历史消息";
  if (view === "all") return "全部消息";
  return "今日新增";
}

function formatList(values, empty = "-") {
  if (!values || !values.length) return empty;
  return values.map((value) => `<span class="mini-chip">${escapeHtml(value)}</span>`).join("");
}

function formatText(value) {
  return escapeHtml(value || "-");
}

function updateTabs() {
  for (const tab of dom.tabs) {
    tab.classList.toggle("active", tab.dataset.view === state.view);
  }
  dom.resultsTitle.textContent = labelForView(state.view);
}

function setLoadingStatus(refreshing) {
  dom.refreshState.textContent = refreshing ? "刷新中" : "空闲";
  dom.refreshState.classList.toggle("busy", refreshing);
  dom.refreshButton.disabled = refreshing;
}

function fillSelect(select, values, current) {
  const firstOption = select.querySelector("option");
  select.innerHTML = "";
  if (firstOption) {
    select.append(firstOption);
  }
  for (const item of values) {
    const option = document.createElement("option");
    option.value = item.name;
    option.textContent = `${item.name} (${item.count})`;
    select.append(option);
  }
  select.value = current;
}

function renderCategoryChips(container, rows, activeValue, onClick) {
  container.innerHTML = "";
  for (const row of rows) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chip-button";
    button.textContent = `${row.name} ${row.count}`;
    if (row.name === activeValue) {
      button.classList.add("active");
    }
    button.addEventListener("click", () => onClick(row.name));
    container.append(button);
  }
}

function renderStatus(payload) {
  setLoadingStatus(payload.refreshing);
  dom.summaryTotal.textContent = payload.summary.total;
  dom.summaryToday.textContent = payload.summary.today_count;
  dom.summaryHistory.textContent = payload.summary.history_count;
  dom.summarySchools.textContent = payload.summary.school_count;

  const lastCompleted = payload.last_refresh_completed_at
    ? `最近完成：${payload.last_refresh_completed_at}`
    : "还没有执行过刷新任务";
  const lastSource = payload.last_refresh_source ? `来源：${payload.last_refresh_source}` : "";
  dom.refreshMeta.textContent = [lastCompleted, lastSource].filter(Boolean).join(" | ") || "等待刷新";
  dom.nextRun.textContent = payload.scheduler_enabled && payload.next_run_at
    ? `下一次定时任务：${payload.next_run_at}`
    : "定时任务：已关闭";

  if (payload.last_refresh_error) {
    dom.refreshMeta.textContent = `最近刷新失败：${payload.last_refresh_error.split("\n")[0]}`;
  }

  fillSelect(dom.platformSelect, payload.categories.platforms, state.platform);
  fillSelect(dom.schoolSelect, payload.categories.schools, state.school);
  renderCategoryChips(dom.schoolChips, payload.categories.schools, state.school, (name) => {
    state.school = state.school === name ? "" : name;
    state.page = 1;
    dom.schoolSelect.value = state.school;
    fetchItems();
    renderStatus(payload);
  });
  renderCategoryChips(dom.platformChips, payload.categories.platforms, state.platform, (name) => {
    state.platform = state.platform === name ? "" : name;
    state.page = 1;
    dom.platformSelect.value = state.platform;
    fetchItems();
    renderStatus(payload);
  });

  if (state.lastRefreshing && !payload.refreshing) {
    fetchItems();
  }
  state.lastRefreshing = payload.refreshing;
}

function renderItems(payload) {
  updateTabs();
  dom.results.innerHTML = "";
  const items = payload.items || [];
  dom.emptyState.hidden = items.length > 0;
  if (!items.length) {
    dom.pageMeta.textContent = "0 / 0";
    return;
  }

  for (const item of items) {
    const article = document.createElement("article");
    article.className = "card";
    article.innerHTML = `
      <div class="card-top">
        <div class="meta-line">
          <span class="platform-tag">${escapeHtml(item.platform)}</span>
          <span>分数 ${escapeHtml(item.score)}</span>
          <span>首次发现 ${escapeHtml(item.first_seen_label)}</span>
          <span>最近确认 ${escapeHtml(item.last_seen_label)}</span>
        </div>
        <a class="card-link" href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">${escapeHtml(item.title)}</a>
      </div>
      <p class="snippet">${escapeHtml(item.snippet || item.details || "")}</p>
      <div class="detail-grid">
        <div><strong>老师</strong><div class="detail-value">${formatList(item.teacher_list)}</div></div>
        <div><strong>学校</strong><div class="detail-value">${formatText(item.school)}</div></div>
        <div><strong>联系方式</strong><div class="detail-value">${formatList(item.contact_list)}</div></div>
        <div><strong>研究方向</strong><div class="detail-value">${formatList(item.research_direction_list)}</div></div>
      </div>
      <div class="detail-block">
        <strong>其他说明</strong>
        <p>${formatText(item.details)}</p>
      </div>
      <div class="footer-row">
        <div class="tag-line">${formatList(item.matched_terms)}</div>
        <div class="muted">查询词：${escapeHtml((item.queries || []).join(" | "))}</div>
      </div>
    `;
    dom.results.append(article);
  }

  dom.pageMeta.textContent = `${payload.pagination.page} / ${payload.pagination.total_pages}`;
  dom.prevPage.disabled = payload.pagination.page <= 1;
  dom.nextPage.disabled = payload.pagination.page >= payload.pagination.total_pages;
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json();
}

async function fetchStatus() {
  try {
    const payload = await fetchJson("/api/status");
    renderStatus(payload);
  } catch (error) {
    dom.refreshMeta.textContent = `状态加载失败：${error.message}`;
  }
}

async function fetchItems() {
  const params = new URLSearchParams({
    view: state.view,
    q: state.q,
    teacher: state.teacher,
    platform: state.platform,
    school: state.school,
    page: String(state.page),
    page_size: String(state.pageSize),
  });

  try {
    const payload = await fetchJson(`/api/items?${params.toString()}`);
    renderItems(payload);
  } catch (error) {
    dom.emptyState.hidden = false;
    dom.emptyState.textContent = `列表加载失败：${error.message}`;
  }
}

function scheduleSearch() {
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => {
    state.page = 1;
    fetchItems();
  }, 250);
}

async function triggerRefresh() {
  try {
    const payload = await fetchJson("/api/refresh", { method: "POST" });
    if (payload.started) {
      setLoadingStatus(true);
      dom.refreshMeta.textContent = "刷新任务已经启动，正在后台执行…";
      fetchStatus();
    } else {
      dom.refreshMeta.textContent = "刷新任务已经在后台执行，无需重复触发。";
    }
  } catch (error) {
    dom.refreshMeta.textContent = `启动刷新失败：${error.message}`;
  }
}

dom.refreshButton.addEventListener("click", triggerRefresh);
dom.searchInput.addEventListener("input", (event) => {
  state.q = event.target.value.trim();
  scheduleSearch();
});
dom.teacherInput.addEventListener("input", (event) => {
  state.teacher = event.target.value.trim();
  scheduleSearch();
});
dom.platformSelect.addEventListener("change", (event) => {
  state.platform = event.target.value;
  state.page = 1;
  fetchItems();
  fetchStatus();
});
dom.schoolSelect.addEventListener("change", (event) => {
  state.school = event.target.value;
  state.page = 1;
  fetchItems();
  fetchStatus();
});
dom.clearSchool.addEventListener("click", () => {
  state.school = "";
  state.page = 1;
  dom.schoolSelect.value = "";
  fetchItems();
  fetchStatus();
});
dom.prevPage.addEventListener("click", () => {
  if (state.page > 1) {
    state.page -= 1;
    fetchItems();
  }
});
dom.nextPage.addEventListener("click", () => {
  state.page += 1;
  fetchItems();
});

for (const tab of dom.tabs) {
  tab.addEventListener("click", () => {
    state.view = tab.dataset.view;
    state.page = 1;
    updateTabs();
    fetchItems();
  });
}

updateTabs();
fetchStatus();
fetchItems();
window.setInterval(fetchStatus, 20000);
