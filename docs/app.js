const PERIOD_LABELS = {
  daily: "今日",
  weekly: "近7天",
  monthly: "近30天",
};

const state = {
  report: null,
  period: "daily",
  language: "ALL",
  query: "",
  onlyRising: false,
};

const el = {
  title: document.getElementById("site-title"),
  subtitle: document.getElementById("site-subtitle"),
  dateSelect: document.getElementById("date-select"),
  reportDate: document.getElementById("report-date"),
  visibleCount: document.getElementById("visible-count"),
  aiProviderPill: document.getElementById("ai-provider-pill"),
  aiProviders: document.getElementById("ai-providers"),
  countDaily: document.getElementById("count-daily"),
  countWeekly: document.getElementById("count-weekly"),
  countMonthly: document.getElementById("count-monthly"),
  searchInput: document.getElementById("search-input"),
  onlyRising: document.getElementById("only-rising"),
  langChips: document.getElementById("lang-chips"),
  repoGrid: document.getElementById("repo-grid"),
  themeToggle: document.getElementById("theme-toggle"),
  tabButtons: Array.from(document.querySelectorAll(".tab-btn")),
};

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString("en-US");
}

function initTheme() {
  const saved = localStorage.getItem("radar-theme");
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const theme = saved || (prefersDark ? "dark" : "light");
  document.documentElement.setAttribute("data-theme", theme);

  el.themeToggle.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("radar-theme", next);
  });
}

async function fetchJson(url) {
  const resp = await fetch(url, { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return resp.json();
}

async function loadDatesIndex() {
  try {
    const data = await fetchJson("data/dates.json");
    const dates = Array.isArray(data.dates) ? data.dates : [];
    el.dateSelect.innerHTML = "";
    if (!dates.length) {
      el.dateSelect.innerHTML = `<option value="latest">最新</option>`;
      return;
    }
    dates.forEach((d, idx) => {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = idx === 0 ? `${d}（最新）` : d;
      el.dateSelect.appendChild(opt);
    });
  } catch {
    el.dateSelect.innerHTML = `<option value="latest">最新</option>`;
  }
}

async function loadReport(dateKey = "latest") {
  el.repoGrid.innerHTML = `<div class="state-box">正在加载雷达数据...</div>`;
  const url = dateKey === "latest" ? "data/latest.json" : `data/history/${dateKey}.json`;
  try {
    const report = await fetchJson(url);
    state.report = report;
    state.language = "ALL";
    renderMeta();
    renderLangChips();
    renderGrid();
  } catch (err) {
    const isFileProtocol = window.location.protocol === "file:";
    const hint = isFileProtocol
      ? "检测到你直接用 file:// 双击打开网页，浏览器会拦截本地 JSON 读取。请在项目目录执行 <code>python -m http.server -d docs 8080</code> 后访问 http://localhost:8080 。"
      : `加载数据失败（${escapeHtml(err.message)}），请先运行 <code>python src/main.py</code> 生成数据。`;
    el.repoGrid.innerHTML = `<div class="state-box">${hint}</div>`;
  }
}

function renderMeta() {
  const r = state.report;
  if (!r) return;
  if (r.site?.title) {
    el.title.textContent = r.site.title;
    document.title = r.site.title;
  }
  if (r.site?.subtitle) {
    el.subtitle.textContent = r.site.subtitle;
  }
  el.reportDate.textContent = r.date || "--";
  el.countDaily.textContent = (r.periods?.daily || []).length;
  el.countWeekly.textContent = (r.periods?.weekly || []).length;
  el.countMonthly.textContent = (r.periods?.monthly || []).length;

  const providers = r.meta?.ai_providers_used || [];
  if (providers.length > 0) {
    el.aiProviderPill.hidden = false;
    el.aiProviders.textContent = providers.join(" / ");
  } else {
    el.aiProviderPill.hidden = true;
  }
}

function getCurrentList() {
  return state.report?.periods?.[state.period] || [];
}

function renderLangChips() {
  const list = getCurrentList();
  const counts = new Map();
  for (const repo of list) {
    const lang = repo.language || "Unknown";
    counts.set(lang, (counts.get(lang) || 0) + 1);
  }
  const sortedLangs = Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1])
    .slice(0, 12);

  const buttons = [
    `<button class="chip ${state.language === "ALL" ? "active" : ""}" data-lang="ALL">全部 (${list.length})</button>`,
    ...sortedLangs.map(
      ([lang, cnt]) =>
        `<button class="chip ${state.language === lang ? "active" : ""}" data-lang="${escapeHtml(lang)}">${escapeHtml(lang)} (${cnt})</button>`
    ),
  ];
  el.langChips.innerHTML = buttons.join("");

  el.langChips.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.language = btn.dataset.lang;
      renderLangChips();
      renderGrid();
    });
  });
}

function renderGrid() {
  const list = getCurrentList();
  const q = state.query.trim().toLowerCase();

  const filtered = list.filter((repo) => {
    if (state.language !== "ALL" && (repo.language || "Unknown") !== state.language) {
      return false;
    }
    if (state.onlyRising && !repo.is_new_rising) {
      return false;
    }
    if (!q) return true;
    const s = repo.summary || {};
    const haystack = [
      repo.full_name,
      repo.description,
      repo.language,
      s.one_liner,
      s.what_it_does,
      ...(s.highlights || []),
      ...(s.tags || []),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });

  el.visibleCount.textContent = filtered.length;

  if (!filtered.length) {
    el.repoGrid.innerHTML = `<div class="state-box">当前筛选条件下没有匹配的项目，试试切换周期或清空搜索词。</div>`;
    return;
  }

  const periodLabel = PERIOD_LABELS[state.period] || "";
  el.repoGrid.innerHTML = filtered
    .map((repo) => {
      const s = repo.summary || {};
      const oneLiner = s.one_liner || repo.description || "暂无简介";
      const whatItDoes = s.what_it_does && s.what_it_does !== oneLiner ? s.what_it_does : "";
      const highlights = Array.isArray(s.highlights) ? s.highlights : [];
      const tags = Array.isArray(s.tags) ? s.tags : [];
      const rankClass = repo.rank <= 3 ? "rank-badge top3" : "rank-badge";
      const risingHtml = repo.is_new_rising ? `<span class="rising-badge">🆕 新建黑马</span>` : "";
      const highlightsHtml = highlights.length
        ? `<ul class="highlights">${highlights.map((h) => `<li>${escapeHtml(h)}</li>`).join("")}</ul>`
        : "";
      const tagsHtml = tags.length
        ? `<div class="tag-row">${tags.map((t) => `<span class="tag"># ${escapeHtml(t)}</span>`).join("")}</div>`
        : "";

      return `
        <article class="repo-card">
          <div class="card-header">
            <div class="repo-title-wrap">
              <span class="${rankClass}">#${repo.rank}</span>
              <a class="repo-link" href="${escapeHtml(repo.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(repo.full_name)}</a>
              ${risingHtml}
            </div>
            <span class="growth-pill">${periodLabel} +${fmtNum(repo.period_stars)}</span>
          </div>

          <p class="one-liner">${escapeHtml(oneLiner)}</p>
          ${whatItDoes ? `<p class="what-it-does">${escapeHtml(whatItDoes)}</p>` : ""}
          ${highlightsHtml}
          ${tagsHtml}

          <div class="card-footer">
            <div class="metrics">
              <span>⭐ ${fmtNum(repo.stars)}</span>
              <span>🍴 ${fmtNum(repo.forks)}</span>
              <span>💻 ${escapeHtml(repo.language || "Unknown")}</span>
            </div>
            <a class="open-btn" href="${escapeHtml(repo.url)}" target="_blank" rel="noopener noreferrer">查看仓库 →</a>
          </div>
        </article>
      `;
    })
    .join("");
}

function bindEvents() {
  el.tabButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.period = btn.dataset.period;
      state.language = "ALL";
      el.tabButtons.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      renderLangChips();
      renderGrid();
    });
  });

  el.searchInput.addEventListener("input", (e) => {
    state.query = e.target.value;
    renderGrid();
  });

  el.onlyRising.addEventListener("change", (e) => {
    state.onlyRising = e.target.checked;
    renderGrid();
  });

  el.dateSelect.addEventListener("change", (e) => {
    loadReport(e.target.value);
  });
}

(async function bootstrap() {
  initTheme();
  bindEvents();
  await loadDatesIndex();
  await loadReport("latest");
})();
