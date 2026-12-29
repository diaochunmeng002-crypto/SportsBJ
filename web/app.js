const DEFAULT_STATE = {
  page: 1,
  page_size: 50,
  keyword: "",
  level: "",
  status: "",
  sport: "",
  sort: "date_desc",
  include_ignored: false,
};

const SORT_VALUES = new Set(["date_desc", "date_asc", "name_asc", "scale_desc"]);
const PAGE_SIZES = new Set([20, 50, 100]);
const state = { ...DEFAULT_STATE };
let requestSequence = 0;
let keywordTimer = 0;
let columnsInitialized = false;
let activeResize = null;
let currentDetailId = null;
let currentDetailIgnored = false;
const columnWidthsKey = "sportsbj.columnWidths.v1";

const elements = {
  summary: document.querySelector("#summary"),
  keyword: document.querySelector("#keyword"),
  level: document.querySelector("#level"),
  status: document.querySelector("#status"),
  sport: document.querySelector("#sport"),
  showIgnored: document.querySelector("#show-ignored"),
  sort: document.querySelector("#sort"),
  reset: document.querySelector("#reset"),
  body: document.querySelector("#events-body"),
  prev: document.querySelector("#prev-page"),
  next: document.querySelector("#next-page"),
  pageInfo: document.querySelector("#page-info"),
  pageSize: document.querySelector("#page-size"),
  dialog: document.querySelector("#detail-dialog"),
  detailTitle: document.querySelector("#detail-title"),
  detailMeta: document.querySelector("#detail-meta"),
  detailIntro: document.querySelector("#detail-intro"),
  detailRules: document.querySelector("#detail-rules"),
  detailSource: document.querySelector("#detail-source"),
  ignoreButton: document.querySelector("#ignore-event"),
  table: document.querySelector(".table-wrap table"),
};
const tableHeaders = [...elements.table.querySelectorAll("thead th")];
const minimumWidths = [160, 105, 105, 95, 105, 115, 95, 65];
const columnElements = [];

function readStateFromUrl() {
  const params = new URLSearchParams(location.search);
  const page = Number.parseInt(params.get("page") || "", 10);
  const pageSize = Number.parseInt(params.get("page_size") || "", 10);

  state.page = Number.isInteger(page) && page > 0 ? page : DEFAULT_STATE.page;
  state.page_size = PAGE_SIZES.has(pageSize) ? pageSize : DEFAULT_STATE.page_size;
  state.keyword = params.get("keyword") || "";
  state.level = params.get("level") || "";
  state.status = params.get("status") || "";
  state.sport = params.get("sport") || "";
  state.sort = SORT_VALUES.has(params.get("sort")) ? params.get("sort") : DEFAULT_STATE.sort;
  state.include_ignored = params.get("ignored") === "1";

  elements.keyword.value = state.keyword;
  elements.sort.value = state.sort;
  elements.pageSize.value = String(state.page_size);
  elements.showIgnored.checked = state.include_ignored;
}

function writeStateToUrl() {
  const params = new URLSearchParams();

  if (state.page !== DEFAULT_STATE.page) params.set("page", state.page);
  if (state.page_size !== DEFAULT_STATE.page_size) params.set("page_size", state.page_size);
  if (state.keyword) params.set("keyword", state.keyword);
  if (state.level) params.set("level", state.level);
  if (state.status) params.set("status", state.status);
  if (state.sport) params.set("sport", state.sport);
  if (state.sort !== DEFAULT_STATE.sort) params.set("sort", state.sort);
  if (state.include_ignored) params.set("ignored", "1");

  const query = params.toString();
  history.replaceState(null, "", query ? `${location.pathname}?${query}` : location.pathname);
}

function populateSelect(select, items, labelWithCount = true) {
  const current = select.value;
  select.replaceChildren(new Option(select.options[0].text, ""));

  for (const item of items) {
    const label = labelWithCount ? `${item.label || item.value} (${item.count})` : item.label || item.value;
    select.add(new Option(label, item.value));
  }

  select.value = [...select.options].some((option) => option.value === current) ? current : "";
}

async function loadFilters() {
  const response = await fetch("/api/filters");
  if (!response.ok) throw new Error("筛选项加载失败");
  const data = await response.json();

  populateSelect(elements.level, data.levels);
  populateSelect(elements.status, data.statuses);
  populateSelect(elements.sport, data.sports);

  elements.level.value = state.level;
  elements.status.value = state.status;
  elements.sport.value = state.sport;
}

function addCell(row, value, className = "ellipsis") {
  const cell = document.createElement("td");
  const wrapper = document.createElement("div");
  const text = value === null || value === undefined ? "" : String(value);
  wrapper.className = className;
  wrapper.textContent = text;
  wrapper.title = text;
  cell.append(wrapper);
  row.append(cell);
}

function formatLocalDate(date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function getDateHighlight(startDate, endDate) {
  if (!startDate) return null;

  const todayDate = new Date();
  todayDate.setHours(0, 0, 0, 0);
  const horizonDate = new Date(todayDate);
  horizonDate.setDate(horizonDate.getDate() + 30);

  const today = formatLocalDate(todayDate);
  const horizon = formatLocalDate(horizonDate);
  const actualEnd = endDate || startDate;

  if (startDate <= today && actualEnd >= today) {
    return { className: "is-today", label: "今天正在举办" };
  }

  if (startDate > today && startDate <= horizon) {
    return { className: "is-upcoming", label: "未来 30 天内开始" };
  }

  return null;
}

function renderRecords(records) {
  const fragment = document.createDocumentFragment();

  if (records.length === 0) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 8;
    cell.textContent = "没有符合条件的赛事";
    row.append(cell);
    fragment.append(row);
  }

  for (const record of records) {
    const row = document.createElement("tr");
    const highlight = getDateHighlight(record.match_date_start, record.match_date_end);
    if (highlight) {
      row.className = highlight.className;
      row.title = highlight.label;
    }
    if (record.is_ignored) {
      row.classList.add("is-ignored");
    }

    addCell(row, record.match_name, "name-cell");
    addCell(row, record.match_date_start);
    addCell(row, record.match_date_end);
    addCell(row, record.match_sport_name);
    addCell(row, record.match_category_name);
    addCell(row, record.match_level_name);
    addCell(row, record.match_scale);

    const detailCell = document.createElement("td");
    const detailButton = document.createElement("button");
    detailButton.type = "button";
    detailButton.className = "link-button";
    detailButton.textContent = "查看";
    detailButton.addEventListener("click", () => showDetail(record.id));
    detailCell.append(detailButton);
    row.append(detailCell);

    fragment.append(row);
  }

  elements.body.replaceChildren(fragment);
  initializeColumnWidths();
}

function loadSavedColumnWidths() {
  try {
    const saved = JSON.parse(localStorage.getItem(columnWidthsKey) || "null");
    if (
      Array.isArray(saved) &&
      saved.length === tableHeaders.length &&
      saved.every((width) => Number.isFinite(width) && width >= 40)
    ) {
      return saved;
    }
  } catch {
    return null;
  }
  return null;
}

function applyColumnWidths(widths) {
  columnElements.forEach((column, index) => {
    column.style.width = `${Math.round(widths[index])}px`;
  });
  elements.table.style.tableLayout = "fixed";
  elements.table.style.minWidth = "0";
  elements.table.style.width = `${Math.round(widths.reduce((sum, width) => sum + width, 0))}px`;
  document.body.classList.add("columns-ready");
  columnsInitialized = true;
}

function initializeColumnWidths() {
  if (columnsInitialized) return;

  const widths =
    loadSavedColumnWidths() ||
    tableHeaders.map((header) => Math.round(header.getBoundingClientRect().width));
  applyColumnWidths(widths);
}

function saveColumnWidths() {
  const widths = columnElements.map((column) => Math.round(Number.parseFloat(column.style.width)));
  localStorage.setItem(columnWidthsKey, JSON.stringify(widths));
}

function finishColumnResize(event) {
  if (!activeResize) return;

  if (event && activeResize.handle.hasPointerCapture(event.pointerId)) {
    activeResize.handle.releasePointerCapture(event.pointerId);
  }
  activeResize = null;
  document.body.classList.remove("column-resizing");
  saveColumnWidths();
}

function bindColumnResizing() {
  const colgroup = document.createElement("colgroup");
  for (let index = 0; index < tableHeaders.length; index += 1) {
    const column = document.createElement("col");
    columnElements.push(column);
    colgroup.append(column);
  }
  elements.table.prepend(colgroup);

  tableHeaders.forEach((header, index) => {
    const handle = document.createElement("span");
    handle.className = "col-resizer";
    handle.setAttribute("aria-hidden", "true");
    header.append(handle);

    handle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      initializeColumnWidths();
      activeResize = {
        index,
        handle,
        pointerId: event.pointerId,
        startX: event.clientX,
        startWidth: Number.parseFloat(columnElements[index].style.width),
      };
      handle.setPointerCapture(event.pointerId);
      document.body.classList.add("column-resizing");
      event.preventDefault();
    });

    handle.addEventListener("pointermove", (event) => {
      if (!activeResize || activeResize.handle !== handle) return;
      const nextWidth = Math.max(
        minimumWidths[index],
        activeResize.startWidth + event.clientX - activeResize.startX,
      );
      columnElements[index].style.width = `${Math.round(nextWidth)}px`;
      const totalWidth = columnElements.reduce(
        (sum, column) => sum + Number.parseFloat(column.style.width),
        0,
      );
      elements.table.style.width = `${Math.round(totalWidth)}px`;
    });

    handle.addEventListener("pointerup", finishColumnResize);
    handle.addEventListener("pointercancel", finishColumnResize);
    handle.addEventListener("dblclick", () => {
      localStorage.removeItem(columnWidthsKey);
      location.reload();
    });
  });
}

function renderPagination(data) {
  const shownPage = data.total === 0 ? 0 : data.page;
  elements.pageInfo.textContent = `第 ${shownPage} / ${data.total_pages} 页 · 共 ${data.total} 条`;
  elements.prev.disabled = data.total === 0 || data.page <= 1;
  elements.next.disabled = data.total === 0 || data.page >= data.total_pages;
  elements.summary.textContent = data.total === 0 ? "没有赛事" : `共 ${data.total} 条赛事`;
}

async function loadEvents() {
  const sequence = ++requestSequence;
  writeStateToUrl();
  elements.summary.textContent = "加载中…";

  const params = new URLSearchParams({
    page: String(state.page),
    page_size: String(state.page_size),
    sort: state.sort,
  });

  if (state.keyword) params.set("keyword", state.keyword);
  if (state.level) params.set("level", state.level);
  if (state.status) params.set("status", state.status);
  if (state.sport) params.set("sport", state.sport);
  if (state.include_ignored) params.set("include_ignored", "true");

  try {
    const response = await fetch(`/api/events?${params}`);
    if (!response.ok) throw new Error(`请求失败：HTTP ${response.status}`);
    const data = await response.json();
    if (sequence !== requestSequence) return;

    if (data.total > 0 && state.page > data.total_pages) {
      state.page = data.total_pages;
      loadEvents();
      return;
    }
    if (data.total === 0 && state.page > 1) {
      state.page = 1;
      loadEvents();
      return;
    }

    renderRecords(data.records);
    renderPagination(data);
  } catch (error) {
    if (sequence !== requestSequence) return;
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 8;
    cell.className = "error";
    cell.textContent = error.message || "加载失败";
    row.append(cell);
    elements.body.replaceChildren(row);
    elements.summary.textContent = "加载失败";
  }
}

async function showDetail(id) {
  currentDetailId = id;
  currentDetailIgnored = false;
  elements.ignoreButton.disabled = true;
  elements.ignoreButton.textContent = "忽略此条";
  elements.detailTitle.textContent = "正在加载…";
  elements.detailMeta.replaceChildren();
  elements.detailIntro.textContent = "";
  elements.detailRules.textContent = "";
  elements.detailSource.removeAttribute("href");
  elements.dialog.showModal();

  try {
    const response = await fetch(`/api/events/${encodeURIComponent(id)}`);
    if (!response.ok) throw new Error(`详情加载失败：HTTP ${response.status}`);
    const item = await response.json();

    elements.detailTitle.textContent = item.match_name || "赛事详情";

    const fields = [
      ["赛事时间", [item.match_date_start, item.match_date_end].filter(Boolean).join(" 至 ")],
      ["赛事状态", item.match_run_status],
      ["运动项目", item.match_sport_name],
      ["赛事种类", item.match_category_name],
      ["赛事级别", item.match_level_name],
      ["赛事规模", item.match_scale],
      ["场馆", item.stadium],
      ["主办单位", item.host_unit],
      ["承办单位", item.match_organizer],
      ["协办单位", item.match_co_organizer],
      ["报名时间", [item.register_date_start, item.register_date_end].filter(Boolean).join(" 至 ")],
    ];

    const fragment = document.createDocumentFragment();
    for (const [label, value] of fields) {
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value || "—";
      fragment.append(term, description);
    }
    elements.detailMeta.append(fragment);
    elements.detailIntro.textContent = item.brief_introduction?.trim() || "暂无赛事简介";
    elements.detailRules.textContent = item.match_rules?.trim() || "暂无竞赛规程";
    elements.detailSource.href = item.source_url;
    currentDetailIgnored = Boolean(item.is_ignored);
    elements.ignoreButton.textContent = currentDetailIgnored ? "取消忽略" : "忽略此条";
    elements.ignoreButton.disabled = false;
  } catch (error) {
    elements.detailTitle.textContent = error.message || "加载失败";
    elements.ignoreButton.disabled = true;
  }
}

async function toggleIgnored() {
  if (!currentDetailId) return;

  const eventId = currentDetailId;
  const shouldIgnore = !currentDetailIgnored;
  elements.ignoreButton.disabled = true;

  try {
    const response = await fetch(`/api/events/${encodeURIComponent(eventId)}/ignore`, {
      method: shouldIgnore ? "POST" : "DELETE",
    });
    if (!response.ok) throw new Error(`操作失败：HTTP ${response.status}`);

    elements.dialog.close();
    currentDetailId = null;
    await loadFilters();
    await loadEvents();
  } catch (error) {
    elements.ignoreButton.textContent = error.message || "操作失败";
    setTimeout(() => {
      elements.ignoreButton.textContent = currentDetailIgnored ? "取消忽略" : "忽略此条";
      elements.ignoreButton.disabled = false;
    }, 1500);
  }
}

function resetFilters() {
  Object.assign(state, DEFAULT_STATE);
  elements.keyword.value = "";
  elements.level.value = "";
  elements.status.value = "";
  elements.sport.value = "";
  elements.showIgnored.checked = false;
  elements.sort.value = DEFAULT_STATE.sort;
  elements.pageSize.value = String(DEFAULT_STATE.page_size);
  loadEvents();
}

function bindEvents() {
  elements.keyword.addEventListener("input", () => {
    clearTimeout(keywordTimer);
    keywordTimer = setTimeout(() => {
      state.keyword = elements.keyword.value.trim();
      state.page = 1;
      loadEvents();
    }, 300);
  });

  for (const [key, element] of [
    ["level", elements.level],
    ["status", elements.status],
    ["sport", elements.sport],
    ["sort", elements.sort],
  ]) {
    element.addEventListener("change", () => {
      state[key] = element.value;
      state.page = 1;
      loadEvents();
    });
  }

  elements.showIgnored.addEventListener("change", () => {
    state.include_ignored = elements.showIgnored.checked;
    state.page = 1;
    loadEvents();
  });

  elements.ignoreButton.addEventListener("click", toggleIgnored);

  elements.pageSize.addEventListener("change", () => {
    state.page_size = Number(elements.pageSize.value);
    state.page = 1;
    loadEvents();
  });

  elements.prev.addEventListener("click", () => {
    if (state.page > 1) {
      state.page -= 1;
      loadEvents();
    }
  });

  elements.next.addEventListener("click", () => {
    state.page += 1;
    loadEvents();
  });

  elements.reset.addEventListener("click", resetFilters);
}

async function start() {
  readStateFromUrl();
  bindColumnResizing();
  bindEvents();
  try {
    await loadFilters();
  } catch (error) {
    elements.summary.textContent = error.message || "筛选项加载失败";
  }
  await loadEvents();
}

start();
