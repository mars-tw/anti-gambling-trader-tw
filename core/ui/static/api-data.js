"use strict";

(() => {
  const ui = window.AntiGamblingUI;
  if (!ui) return;

  const SVG_NS = "http://www.w3.org/2000/svg";
  const AUTO_REFRESH_MS = 30000;
  const POLL_MS = 350;
  const MAX_POLL_ATTEMPTS = 150;
  const MAX_VISIBLE_CANDLES = 400;
  const MAX_VISIBLE_ROWS = 500;
  const DAY_MS = 86_400_000;
  const TAIPEI_OFFSET_MS = 8 * 60 * 60 * 1000;
  const KGI_REPORT_MAX_DAYS = 31;
  const KGI_STAGE_LABELS = Object.freeze({
    preparing: "正在準備凱基 SDK。",
    signing_in: "正在向凱基驗證登入，等待券商回覆。",
    discovering_accounts: "凱基已回應，正在確認可查詢的證券帳戶。",
    selecting_account: "凱基登入已通過，正在設定本次查詢的帳戶。",
    reading_realizations: "凱基登入已通過，正在讀取已實現損益。",
    reading_statement: "正在讀取凱基對帳單，接下來會比對金額。",
    reading_executions: "凱基登入已通過，正在讀取會話成交回報。",
    reading_inventory: "凱基登入已通過，正在讀取持倉摘要。",
    reading_candles: "凱基登入已通過，正在讀取歷史日 K。",
  });
  const PROVIDER_LABELS = Object.freeze({
    pionex: "Pionex 現貨",
    binance: "Binance 現貨",
    shioaji: "Shioaji 台股／期貨",
    kgi: "凱基 SuperPy 台股",
  });
  const MARKET_LABELS = Object.freeze({
    spot: "現貨",
    stock: "台股",
    futures: "台灣期貨",
  });
  const KIND_LABELS = Object.freeze({
    candles: "K 線行情",
    fills: "成交明細",
    account: "帳戶摘要",
    realizations: "已實現明細",
    executions: "會話成交回報",
  });
  const INTERVAL_LABELS = Object.freeze({
    "1m": "1 分鐘",
    "5m": "5 分鐘",
    "15m": "15 分鐘",
    "30m": "30 分鐘",
    "1h": "1 小時",
    "4h": "4 小時",
    "1d": "1 日",
  });
  const FIELD_LABELS = Object.freeze({
    id: "成交編號",
    order_id: "委託編號",
    side: "買賣方向",
    time_ms: "時間",
    symbol: "標的",
    market: "市場",
    base_asset: "基礎資產",
    quote_asset: "計價資產",
    quantity: "數量",
    quote_amount: "成交金額",
    price: "成交價",
    fee_amount: "手續費",
    fee_asset: "手續費幣別",
    open: "開盤價",
    high: "最高價",
    low: "最低價",
    close: "收盤價",
    volume: "成交量",
    is_closed: "K 線狀態",
    date: "日期",
    time_precision: "時間精度",
    pnl: "已實現損益",
    cumulative_pnl: "累積已實現損益",
    statement_pnl: "對帳單損益",
    difference: "差額（損益明細減對帳單）",
    currency: "幣別",
    trade_class: "券商交易類別",
    row_grain: "資料粒度",
    custom_pnl: "自設損益",
    cost: "成本金額",
    settlement_amount: "交割應收付",
    cash_shares: "現股（股）",
    odd_lot_shares: "零股（股）",
    margin_shares: "融資（股）",
    short_shares: "融券（股）",
    lending_shares: "借券（股）",
    reported_position_value: "券商回報持倉市值",
    reported_position_pnl: "券商回報持倉損益",
    execution_id: "市場成交序號",
    order_lot: "委託別",
    reported_quantity: "回報成交數量",
    fee: "手續費",
    tax: "交易稅",
    entry_price: "進場價",
    exit_price: "出場價",
    detail_id: "明細編號",
    details: "交易明細",
    asset: "資產",
    free: "可用餘額",
    locked: "凍結餘額",
    unit: "單位",
    cost_known: "成本資料",
    ref: "帳戶參照",
    label: "顯示名稱",
    section: "資料類別",
  });
  const COVERAGE_REASON_LABELS = Object.freeze({
    page_cap: "已達本次讀取的安全頁數上限",
    request_cap: "已達本次讀取的安全請求上限",
    max_pages: "已達本次讀取的安全頁數上限",
    max_requests: "已達本次讀取的安全請求上限",
    time_limit: "讀取時間已達安全期限",
    deadline: "讀取時間已達安全期限",
    truncated: "資料來源只回傳部分資料",
    source_truncated: "資料來源只回傳部分資料",
    boundary_incomplete: "查詢期間的邊界尚未完整確認",
    window_incomplete: "查詢期間尚未完整覆蓋",
    saturated: "資料來源單次回傳已達上限",
    missing_bars: "部分 K 線時間點缺少資料",
    duplicate_conflict: "發現互相衝突的重複資料列",
    detail_cap: "明細讀取已達安全上限",
    provider_limit: "資料來源限制了這次讀取",
    account_selection_required: "請選擇一個遮蔽帳戶，再按讀取資料。",
    broker_coverage_unverified: "券商回傳結果可檢視，區間涵蓋度仍待確認。",
    kgi_daily_closed_dates_only: "日 K 僅顯示查詢當日前的交易日。",
    kgi_execution_session_scope: "成交回報限本次工作階段，沒有歷史區間查詢。",
  });

  const byId = (id) => document.getElementById(id);
  let active = false;
  let closed = false;
  let currentJobId = null;
  let currentJobStatus = null;
  let currentDataset = null;
  let currentQuery = null;
  let refreshTimer = null;
  let pollNonce = 0;
  let requestInFlight = false;
  let queryGeneration = 0;
  let analysisGeneration = 0;
  let activeSync = null;
  let credentialSubmission = null;
  let analysisPending = null;
  const ownedSyncs = new Set();
  let suppressInvalidation = false;
  let dataApiCapabilities = null;
  let credentialPanelAutoOpened = false;
  let selectedProvider = null;
  let recentKgiJob = null;

  function setText(node, value) {
    if (node) node.textContent = value == null ? "" : String(value);
  }

  function clearNode(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function providerLabel(value) {
    const key = String(value || "").toLowerCase();
    return PROVIDER_LABELS[key] || "未辨識資料來源";
  }

  function marketLabel(value) {
    const key = String(value || "").toLowerCase();
    return MARKET_LABELS[key] || "未提供市場";
  }

  function kindLabel(value) {
    const key = String(value || "").toLowerCase();
    return KIND_LABELS[key] || "未辨識資料種類";
  }

  function intervalLabel(value) {
    const key = String(value || "").toLowerCase();
    return INTERVAL_LABELS[key] || "未提供週期";
  }

  function fieldLabel(value) {
    const key = String(value || "");
    return FIELD_LABELS[key] || `其他資料（${key}）`;
  }

  function formatCount(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toLocaleString("zh-TW") : "—";
  }

  function formatTime(value, timezone = "UTC") {
    if (value == null || value === "") return "未提供";
    let date;
    if (typeof value === "number") date = new Date(value);
    else if (/^[0-9]+$/.test(String(value))) date = new Date(Number(value));
    else date = new Date(String(value));
    if (!Number.isFinite(date.getTime())) return "無法辨識";
    try {
      const zone = timezone === "Asia/Taipei" ? "Asia/Taipei" : "UTC";
      const rendered = new Intl.DateTimeFormat("zh-TW", {
        timeZone: zone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }).format(date);
      return `${rendered}（${zone === "Asia/Taipei" ? "台北時間" : "UTC"}）`;
    } catch (_) {
      return date.toISOString();
    }
  }

  function appendDefinition(list, label, value) {
    const wrapper = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    setText(term, label);
    setText(detail, value);
    wrapper.append(term, detail);
    list.appendChild(wrapper);
  }

  function stopTimers() {
    pollNonce += 1;
    if (refreshTimer !== null) window.clearTimeout(refreshTimer);
    refreshTimer = null;
  }

  function stopAllTimers() {
    stopTimers();
    ownedSyncs.forEach((owner) => {
      if (owner.pollTimer !== null) window.clearTimeout(owner.pollTimer);
      owner.pollTimer = null;
    });
  }

  function publicRefreshRequest() {
    if (currentJobStatus !== "completed" || currentQuery?.kind !== "candles" || currentDataset?.kind !== "candles"
        || currentDataset.provider !== currentQuery.provider) return null;
    return currentQuery.provider === "pionex" || currentQuery.provider === "binance" ? currentQuery : null;
  }

  function scheduleRefresh() {
    if (refreshTimer !== null) window.clearTimeout(refreshTimer);
    refreshTimer = null;
    const request = publicRefreshRequest();
    if (!active || closed || !request) return;
    const captured = currentDataset.captured_at
      ? `上次成功：${formatTime(currentDataset.captured_at, currentDataset.timezone)}`
      : "尚無成功讀取時間";
    setText(byId("data-refresh-status"), `${captured}；留在本頁時 30 秒後自動刷新。`);
    refreshTimer = window.setTimeout(() => {
      refreshTimer = null;
      if (active && !closed && !requestInFlight && publicRefreshRequest() === request) {
        startSync(true);
      }
    }, AUTO_REFRESH_MS);
  }

  function setJobBusy(busy) {
    requestInFlight = Boolean(busy);
    const sync = byId("data-sync");
    const cancel = byId("data-cancel");
    const credentialSubmit = byId("credential-submit");
    const controlsBusy = busy || closed || credentialSubmission !== null;
    if (sync) sync.disabled = controlsBusy;
    if (credentialSubmit) credentialSubmit.disabled = controlsBusy;
    if (cancel) {
      cancel.hidden = !busy;
      cancel.disabled = !busy || closed || currentJobStatus === "cancel_requested";
    }
    ["data-export-json", "data-export-csv", "data-analyze"].forEach((id) => {
      const button = byId(id);
      if (button) {
        button.disabled = busy || closed || !currentDataset
          || (id === "data-analyze" && analysisPending !== null);
      }
    });
    updateResultActions();
  }

  function updateResultActions() {
    byId("data-view-result").hidden = closed || requestInFlight || currentDataset?.provider !== "kgi";
    byId("data-kgi-recent").hidden = closed || requestInFlight || credentialSubmission !== null || !recentKgiJob
      || Boolean(currentDataset && recentKgiJob.job_id === currentJobId);
  }

  function forgetRecentKgiJob(jobId) {
    if (jobId && recentKgiJob?.job_id === jobId) {
      recentKgiJob = null;
      updateResultActions();
    }
  }

  function showResult() {
    const result = byId("data-result");
    if (!result.hidden) {
      result.focus({ preventScroll: true });
      result.scrollIntoView({ block: "start" });
    }
  }

  async function restoreKgiResult() {
    const last = recentKgiJob;
    if (!last || closed || requestInFlight || credentialSubmission) return;
    const generation = queryGeneration;
    try {
      const job = await ui.api(`/api/data-job/${last.job_id}`);
      if (closed || generation !== queryGeneration || requestInFlight || credentialSubmission
          || recentKgiJob?.job_id !== last.job_id) return;
      if (job.job_id !== last.job_id || job.provider !== "kgi" || job.status !== "completed" || job.result?.provider !== "kgi") {
        forgetRecentKgiJob(last.job_id);
        setText(byId("data-job-status"), "這筆查詢結果已無法顯示，可能已由新的查詢取代。");
        return;
      }
      const dataset = job.result;
      byId("data-provider").value = "kgi";
      byId("data-kind").value = job.kind;
      byId("credential-profile").value = job.profile;
      updateFormForProvider();
      byId("data-symbol").value = dataset.symbol || "";
      if (job.kind === "fills") {
        const taipeiDay = (ms) => Number.isFinite(ms) ? new Date(ms + TAIPEI_OFFSET_MS).toISOString().slice(0, 10) : "";
        byId("data-kgi-start").value = taipeiDay(dataset.requested?.start_ms);
        byId("data-kgi-end").value = taipeiDay(dataset.requested?.end_ms);
      }
      currentJobId = job.job_id;
      currentJobStatus = job.status;
      currentQuery = null;
      renderDataset(dataset, job);
      const matchingAccounts = (dataset.summary?.accounts || []).filter((account) => account.label === dataset.summary?.selected_account);
      if (matchingAccounts.length === 1) byId("data-account-ref").value = matchingAccounts[0].ref;
      showResult();
    } catch (error) {
      if (closed || generation !== queryGeneration || requestInFlight || credentialSubmission
          || recentKgiJob?.job_id !== last.job_id) return;
      if (error?.status === 404) forgetRecentKgiJob(last.job_id);
      setText(byId("data-job-status"), "無法讀取本機的上一次查詢結果。");
    }
  }

  function setAnalysisPending(pending) {
    analysisPending = pending;
    const button = byId("data-analyze");
    if (button) {
      button.disabled = requestInFlight || closed || !currentDataset || pending !== null;
    }
  }

  function invalidateAnalysisState(reason) {
    analysisGeneration += 1;
    ui.invalidateAnalysis(reason);
  }

  function clearRenderedDataset(reason) {
    currentDataset = null;
    currentJobId = null;
    currentJobStatus = null;
    currentQuery = null;
    if (refreshTimer !== null) window.clearTimeout(refreshTimer);
    refreshTimer = null;
    const result = byId("data-result");
    if (result) result.hidden = true;
    byId("data-progress").hidden = true;
    clearNode(byId("data-candle-chart"));
    clearNode(byId("data-table-head"));
    clearNode(byId("data-table-body"));
    clearNode(byId("data-account-groups"));
    clearNode(byId("data-kgi-pnl-groups"));
    setText(byId("data-analysis-status"), "");
    if (reason) setText(byId("data-job-status"), reason);
    setJobBusy(false);
  }

  function invalidateForInput(reason) {
    if (suppressInvalidation || closed) return;
    queryGeneration += 1;
    const owner = activeSync;
    stopTimers();
    if (owner) cancelOwnedSync(owner);
    activeSync = null;
    if (owner?.request.provider === "kgi" && byId("data-provider").value === "kgi") {
      setText(byId("credential-status"), "查詢設定已變更。下次讀取時會重新驗證凱基登入。");
    }
    clearRenderedDataset(reason || "設定已變更；舊資料集與分析已失效。");
    invalidateAnalysisState("API 設定或輸入已變更；舊分析與匯出綁定已失效。");
  }

  function updateSDKHint() {
    const hint = byId("data-sdk-hint");
    if (!hint) return;
    const provider = byId("data-provider").value;
    if (provider === "kgi") {
      const sdk = dataApiCapabilities && dataApiCapabilities.kgi_sdk;
      hint.hidden = false;
      setText(hint, sdk?.portable
        ? "凱基 SDK 請在 Python 安裝版使用。"
        : (sdk?.available
          ? "已偵測到 kgisuperpy 2.1.4。查詢會登入凱基正式環境。"
          : '請在啟動工作台的 Python 環境安裝選配套件：pip install -e ".[kgi]"'));
      return;
    }
    if (provider !== "shioaji") {
      hint.hidden = true;
      setText(hint, "");
      return;
    }
    hint.hidden = false;
    const sdk = dataApiCapabilities && dataApiCapabilities.shioaji_sdk;
    if (!sdk || typeof sdk.available !== "boolean") {
      setText(hint, "正在確認本機 Shioaji SDK 狀態。Windows 可攜版通常已隨附 1.7.7 SDK；從原始碼執行時會依此安裝環境顯示提示。");
      return;
    }
    if (sdk.available) {
      const version = typeof sdk.version === "string" && sdk.version ? ` ${sdk.version}` : "";
      setText(hint, `此安裝已偵測到 Shioaji SDK${version}；仍須在本機設定唯讀憑證後才能讀取資料。`);
      return;
    }
    setText(hint, "此原始碼執行環境未偵測到 Shioaji SDK；只有這種情況才需要安裝相容版本。公開加密 K 線不受影響。");
  }

  function updateCapabilities(state) {
    const dataApi = state && state.data_api;
    dataApiCapabilities = dataApi && dataApi.capabilities && typeof dataApi.capabilities === "object"
      ? dataApi.capabilities : null;
    updateSDKHint();
    const job = dataApi?.job;
    recentKgiJob = job?.provider === "kgi" && job.status === "completed"
      && typeof job.job_id === "string" && /^[a-f0-9]{32}$/.test(job.job_id) ? job : null;
    updateResultActions();
  }

  function resetAccountChoices() {
    const account = byId("data-account-ref");
    while (account.options.length > 1) account.remove(1);
    account.value = "";
  }

  function updateFormForProvider() {
    const provider = byId("data-provider").value;
    const kindSelect = byId("data-kind");
    if (provider !== "kgi" && kindSelect.value === "executions") kindSelect.value = "fills";
    const kind = kindSelect.value;
    const market = byId("data-market");
    const symbol = byId("data-symbol");
    const interval = byId("data-interval");
    const start = byId("data-start");
    const end = byId("data-end");
    const limit = byId("data-limit");
    const account = byId("data-account-ref");
    const isShioaji = provider === "shioaji";
    const isKgi = provider === "kgi";
    const isCandles = kind === "candles";
    const isAccount = kind === "account";
    const temporal = kind === "fills" || isCandles;
    const isKgiHistory = isKgi && kind === "fills";
    const accountApplicable = (isShioaji || isKgi) && !isCandles;
    const credentialPanel = byId("data-credentials-panel");
    const credentialProvider = byId("credential-provider");
    if (selectedProvider !== null && selectedProvider !== provider) {
      if (credentialSubmission) credentialSubmission.superseded = true;
      byId("credential-key").value = "";
      byId("credential-secret").value = "";
      resetAccountChoices();
      setText(byId("credential-status"), "按「讀取資料」時，工作台會確認目前登入資料。");
    }
    selectedProvider = provider;
    credentialProvider.value = provider;
    credentialProvider.disabled = true;
    const executions = [...(kindSelect.options || [])].find((option) => option.value === "executions");
    if (executions) executions.hidden = executions.disabled = !isKgi;
    setText(byId("data-kind-fills"), isKgi ? "凱基歷史損益／對帳" : "成交／已實現明細");
    const keyLabel = byId("credential-key-label");
    const secretLabel = byId("credential-secret-label");
    if (keyLabel) setText(keyLabel, isKgi ? "凱基登入身分證字號" : "API Key");
    if (secretLabel) setText(secretLabel, isKgi ? "凱基登入密碼" : "API Secret");
    setText(byId("credential-legend"), isKgi ? "凱基正式環境登入資料" : "本機唯讀憑證");
    setText(byId("credential-submit"), isKgi ? "設定本次凱基登入資料" : "設定本次唯讀憑證");
    setText(byId("credential-hint"), isKgi
      ? "身分證字號與密碼只保留在本次程式記憶體。按「讀取資料」時才登入正式環境進行唯讀查詢。CA 憑證依凱基流程管理。"
      : "未勾「記住」時只留在本次程式記憶體。結束工作階段會清除參照。");
    updateSavedCredentialMode();

    suppressInvalidation = true;
    try {
      if (isKgi) {
        market.value = "stock";
        if (isCandles) interval.value = "1d";
        if (!/^\d{4,6}[A-Za-z]?$/.test(symbol.value)) symbol.value = isCandles ? "2330" : "";
      } else if (isShioaji) {
        if (market.value === "spot") market.value = "stock";
        if (!symbol.value || /[_-]/.test(symbol.value)) symbol.value = "2330";
      } else {
        market.value = "spot";
        if (!symbol.value || /^[0-9]{3,6}$/.test(symbol.value)) {
          symbol.value = provider === "binance" ? "BTCUSDT" : "BTC_USDT";
        } else if (provider === "binance") {
          symbol.value = symbol.value.replace(/_/g, "");
        } else if (provider === "pionex" && !symbol.value.includes("_")) {
          symbol.value = symbol.value.replace(/USDT$/i, "_USDT");
        }
      }
      market.disabled = !isShioaji;
      symbol.disabled = !temporal;
      interval.disabled = !isCandles || isKgi;
      start.disabled = end.disabled = !temporal || isKgiHistory;
      byId("data-start-field").hidden = byId("data-end-field").hidden = isKgi && start.disabled;
      byId("data-kgi-start-field").hidden = byId("data-kgi-end-field").hidden = !isKgiHistory;
      byId("data-kgi-start").disabled = byId("data-kgi-end").disabled = !isKgiHistory;
      limit.disabled = !temporal;
      account.disabled = !accountApplicable;
      if (!accountApplicable) account.value = "";
      limit.max = kind === "fills" ? "5000" : "2000";
      setText(byId("data-refresh-status"), isCandles && !isKgi && !isShioaji
        ? "公開 K 線在本頁停留時每 30 秒刷新。" : "");
      if (Number(limit.value) > Number(limit.max)) limit.value = limit.max;
      byId("crypto-analysis-confirmations").hidden = isShioaji;
      byId("shioaji-analysis-confirmations").hidden = !isShioaji;
      if (credentialPanel && (isShioaji || isKgi || !isCandles) && !credentialPanel.open) {
        credentialPanel.open = true;
        credentialPanelAutoOpened = true;
      } else if (credentialPanel && !isShioaji && !isKgi && isCandles && credentialPanelAutoOpened) {
        credentialPanel.open = false;
        credentialPanelAutoOpened = false;
      }
      setText(
        byId("data-query-hint"),
        isKgi
          ? (isKgiHistory
            ? "單次最多查 31 個日曆日（含起訖日）。兩個日期留空時查最近 31 天，標的留空時查所選帳戶的所有標的。"
            : (isCandles ? "查詢凱基還原日 K。行情權限依帳戶而異。"
              : kind === "executions" ? "讀取券商在這次連線提供的成交回報。"
              : "選取凱基證券帳戶後讀取；首次遇到多個帳戶時會列出選項。"))
          : isAccount
          ? "帳戶摘要只列原始幣別餘額或持倉單位，不把現金與持倉猜成總淨值。"
          : (isShioaji
            ? "Shioaji 需要 1.7.7 SDK 與本機唯讀憑證；多個符合帳戶時必須明確選擇。"
            : (kind === "candles" ? "公開 K 線不需要憑證；私有成交與帳戶資料需要本機設定。" : "私有資料需要本機設定；成功只代表本次唯讀查詢可用。"))
      );
    } finally {
      suppressInvalidation = false;
    }
    updateSDKHint();
  }

  function epochFromInput(id, taipeiDate = false) {
    const value = byId(id).value;
    if (!value) return null;
    const timestamp = Date.parse(taipeiDate ? value + "T00:00:00+08:00" : value);
    if (!Number.isFinite(timestamp)) throw new Error("開始或結束時間格式不正確。");
    return Math.trunc(timestamp);
  }

  function validateKgiReportDates(start, end) {
    const today = Math.floor((Date.now() + TAIPEI_OFFSET_MS) / DAY_MS) * DAY_MS - TAIPEI_OFFSET_MS;
    const lastDay = end ?? today;
    if (lastDay > today || (start !== null && start > today)) throw new Error("凱基帳務日期不能晚於台北今天。");
    if (start === null) return;
    if (start > lastDay) throw new Error("起始日必須早於或等於結束日。");
    const days = (lastDay - start) / DAY_MS + 1;
    if (days > KGI_REPORT_MAX_DAYS) {
      throw new Error(`這次選了 ${days} 天。凱基歷史損益／對帳單次最多查 ${KGI_REPORT_MAX_DAYS} 天（含起訖日）。請縮短日期區間。`);
    }
  }

  function buildRequest() {
    const provider = byId("data-provider").value;
    const kind = byId("data-kind").value;
    const profile = String(byId("credential-profile").value || "default").trim().toLowerCase();
    const query = { market: byId("data-market").value };
    if (kind === "fills" || kind === "candles") {
      const symbol = String(byId("data-symbol").value || "").trim().toUpperCase();
      const isKgiHistory = provider === "kgi" && kind === "fills";
      if (!symbol && !isKgiHistory) throw new Error("請填標的代號。");
      if (symbol) query.symbol = symbol;
      const startMs = isKgiHistory ? epochFromInput("data-kgi-start", true) : epochFromInput("data-start");
      const endMs = isKgiHistory ? epochFromInput("data-kgi-end", true) : epochFromInput("data-end");
      if (isKgiHistory) validateKgiReportDates(startMs, endMs);
      if (startMs !== null) query.start_ms = startMs;
      if (endMs !== null) query.end_ms = endMs;
      const limit = Number(byId("data-limit").value);
      if (!Number.isInteger(limit) || limit < 1) throw new Error("筆數上限必須是正整數。");
      query.limit = limit;
      if (kind === "candles") query.interval = byId("data-interval").value;
    }
    const accountRef = byId("data-account-ref").value;
    if ((provider === "shioaji" || provider === "kgi") && kind !== "candles" && accountRef) {
      query.account_ref = accountRef;
    }
    return { provider, kind, profile, query };
  }

  function renderCoverageReasons(coverage) {
    const list = byId("data-coverage-reasons");
    clearNode(list);
    const reasons = coverage && Array.isArray(coverage.reasons) ? coverage.reasons : [];
    if (!reasons.length && coverage && coverage.complete === true) {
      const item = document.createElement("li");
      setText(item, "供應者回報此有界視窗已完成；空視窗只代表沒有回傳紀錄，不代表帳戶沒有其他交易。");
      list.appendChild(item);
      return;
    }
    reasons.forEach((reason) => {
      const item = document.createElement("li");
      const raw = typeof reason === "string"
        ? reason
        : (reason && typeof reason === "object" && typeof reason.code === "string" ? reason.code : "");
      const code = raw.trim().toLowerCase();
      const suppliedHumanText = /[\u3400-\u9fff]/.test(raw);
      const label = COVERAGE_REASON_LABELS[code]
        || (suppliedHumanText ? raw : "資料涵蓋有限，請查看技術細節");
      const labelNode = document.createElement("span");
      setText(labelNode, label);
      item.appendChild(labelNode);
      if (raw && label !== raw) {
        const details = document.createElement("details");
        const summary = document.createElement("summary");
        const detail = document.createElement("code");
        setText(summary, "技術細節");
        setText(detail, raw);
        details.append(summary, detail);
        item.appendChild(details);
      }
      list.appendChild(item);
    });
  }

  function renderFacts(dataset) {
    const list = byId("data-facts");
    clearNode(list);
    const requested = dataset.requested || {};
    const coverage = dataset.coverage || {};
    const rows = Array.isArray(dataset.rows) ? dataset.rows : [];
    appendDefinition(list, "資料來源", providerLabel(dataset.provider));
    if (dataset.provider === "kgi") {
      appendDefinition(list, "環境", "凱基正式環境（唯讀查詢）");
      const summary = dataset.summary || {};
      if (summary.selected_account) appendDefinition(list, "查詢帳戶", summary.selected_account);
      if (dataset.kind === "candles") {
        appendDefinition(list, "價格與量", "還原日 K · 成交量沿用凱基資料口徑");
      }
    }
    appendDefinition(list, "範圍", `${marketLabel(dataset.market)} · ${dataset.symbol || "未指定標的"} · ${kindLabel(dataset.kind)}${requested.interval ? ` · ${intervalLabel(requested.interval)}` : ""}`);
    appendDefinition(list, "要求期間", `${formatTime(requested.start_ms, dataset.timezone)} ～ ${formatTime(requested.end_ms, dataset.timezone)}`);
    appendDefinition(list, "實際期間", `${formatTime(coverage.actual_start_ms, dataset.timezone)} ～ ${formatTime(coverage.actual_end_ms, dataset.timezone)}`);
    appendDefinition(list, "回傳筆數", `${formatCount(rows.length)}（原始 ${formatCount(coverage.raw_count)}）`);
    appendDefinition(list, "涵蓋狀態", coverage.complete === true ? "有界視窗完成" : "不完整／需看原因");
    appendDefinition(list, "截斷", coverage.truncated === true ? "是；不可當成完整紀錄" : "否");
    appendDefinition(list, "重複／拒絕", `${formatCount(coverage.duplicate_rows)}／${formatCount(coverage.rejected_rows)}`);
    appendDefinition(list, "最新資料時間", rows.length ? formatTime(rows[rows.length - 1].time_ms || rows[rows.length - 1].date, dataset.timezone) : "沒有回傳紀錄");
    appendDefinition(list, "最後成功同步", formatTime(dataset.captured_at, dataset.timezone));
    const completion = byId("data-completion");
    setText(completion, coverage.complete === true ? "視窗完成" : "涵蓋不完整");
    completion.className = `status-pill ${coverage.complete === true ? "ok" : "warn"}`;
    renderCoverageReasons(coverage);
  }

  function numberValue(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  }

  function svgElement(name, attributes = {}) {
    const node = document.createElementNS(SVG_NS, name);
    Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, String(value)));
    return node;
  }

  function movingAverage(rows, period) {
    const output = [];
    let sum = 0;
    const values = rows.map((row) => numberValue(row.close));
    values.forEach((value, index) => {
      if (value === null) {
        output.push(null);
        return;
      }
      sum += value;
      if (index >= period) {
        const old = values[index - period];
        if (old !== null) sum -= old;
      }
      output.push(index >= period - 1 ? sum / period : null);
    });
    return output;
  }

  function renderCandles(dataset) {
    const card = byId("data-chart-card");
    const container = byId("data-candle-chart");
    clearNode(container);
    const allRows = Array.isArray(dataset.rows) ? dataset.rows : [];
    const isCandles = dataset.kind === "candles";
    const isFills = dataset.kind === "fills";
    const valid = isCandles
      ? allRows.filter((row) => [row.open, row.high, row.low, row.close, row.volume].every((value) => numberValue(value) !== null))
      : (isFills ? allRows.filter((row) => numberValue(row.time_ms) !== null && numberValue(row.price) !== null && ["BUY", "SELL"].includes(String(row.side || "").toUpperCase())) : []);
    if ((!isCandles && !isFills) || !valid.length) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    const maxRows = isFills ? 400 : MAX_VISIBLE_CANDLES;
    const rows = valid.slice(-maxRows);
    const width = Math.max(280, Math.round(container.clientWidth || 860));
    const height = Math.max(320, Math.round(width * 0.52));
    const left = 62;
    const right = 18;
    const top = 26;
    const priceBottom = isCandles ? Math.round(height * 0.73) : height - 52;
    const volumeTop = Math.round(height * 0.79);
    const volumeBottom = height - 18;
    const plotWidth = width - left - right;
    const prices = isCandles ? rows.flatMap((row) => [Number(row.high), Number(row.low)]) : rows.map((row) => Number(row.price));
    const times = rows.map((row) => Number(row.time_ms));
    const firstTime = Math.min(...times);
    const lastTime = Math.max(...times);
    const timeSpan = Math.max(1, lastTime - firstTime);
    let priceMax = Math.max(...prices);
    let priceMin = Math.min(...prices);
    if (priceMax === priceMin) {
      priceMax += 1;
      priceMin -= 1;
    }
    const volumeMax = Math.max(1, ...rows.map((row) => Math.max(0, Number(row.volume || 0))));
    const x = (index) => isFills ? left + (times[index] - firstTime) * plotWidth / timeSpan : left + (index + 0.5) * plotWidth / rows.length;
    const y = (price) => top + (priceMax - price) / (priceMax - priceMin) * (priceBottom - top);
    const svg = svgElement("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-labelledby": "api-chart-title api-chart-desc" });
    const title = svgElement("title", { id: "api-chart-title" });
    setText(title, isFills ? `${dataset.symbol || "標的"} 成交價格與方向` : `${dataset.symbol || "標的"} K 線圖`);
    const desc = svgElement("desc", { id: "api-chart-desc" });
    setText(desc, isFills ? `顯示最新 ${rows.length} 筆實際成交價格與 BUY／SELL 方向；完整資料請下載。` : `顯示最新 ${rows.length} 根 K 線、成交量、SMA 10 與 SMA 20；完整資料請下載。`);
    svg.append(title, desc);

    for (let tick = 0; tick <= 4; tick += 1) {
      const tickY = top + (priceBottom - top) * tick / 4;
      svg.appendChild(svgElement("line", { x1: left, y1: tickY, x2: width - right, y2: tickY, class: "api-grid-line" }));
      const label = svgElement("text", { x: left - 8, y: tickY + 4, class: "api-axis-label", "text-anchor": "end" });
      setText(label, (priceMax - (priceMax - priceMin) * tick / 4).toPrecision(6));
      svg.appendChild(label);
    }
    const timeTicks = isFills ? 3 : 0;
    for (let tick = 0; tick < timeTicks; tick += 1) {
      const fraction = tick / (timeTicks - 1);
      const timeValue = firstTime + timeSpan * fraction;
      const tickX = left + plotWidth * fraction;
      svg.appendChild(svgElement("line", { x1: tickX, y1: priceBottom, x2: tickX, y2: priceBottom + 5, class: "api-grid-line" }));
      const label = svgElement("text", { x: tickX, y: priceBottom + 22, class: "api-axis-label", "text-anchor": tick === 0 ? "start" : (tick === timeTicks - 1 ? "end" : "middle") });
      const zone = dataset.timezone === "Asia/Taipei" ? "Asia/Taipei" : "UTC";
      setText(label, new Intl.DateTimeFormat("zh-TW", { timeZone: zone, hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(timeValue)));
      svg.appendChild(label);
    }

    const candleWidth = Math.max(1.2, Math.min(8, plotWidth / rows.length * 0.68));
    rows.forEach((row, index) => {
      if (isFills) {
        const side = String(row.side).toUpperCase();
        const markerClass = side === "BUY" ? "api-marker-buy" : "api-marker-sell";
        if (side === "BUY") {
          svg.appendChild(svgElement("circle", { cx: x(index), cy: y(Number(row.price)), r: 5, class: markerClass }));
        } else {
          const cx = x(index);
          const cy = y(Number(row.price));
          svg.appendChild(svgElement("polygon", { points: `${cx},${cy - 6} ${cx - 6},${cy + 5} ${cx + 6},${cy + 5}`, class: markerClass }));
        }
        const labelStep = Math.max(1, Math.ceil(rows.length / (width < 420 ? 8 : 12)));
        if (index % labelStep === 0 || index === rows.length - 1) {
          const label = svgElement("text", { x: x(index), y: y(Number(row.price)) + (side === "BUY" ? 18 : -10), class: markerClass, "text-anchor": "middle" });
          setText(label, side);
          svg.appendChild(label);
        }
        return;
      }
      const open = Number(row.open);
      const close = Number(row.close);
      const high = Number(row.high);
      const low = Number(row.low);
      const up = close >= open;
      const className = up ? "api-candle-up" : "api-candle-down";
      const center = x(index);
      svg.appendChild(svgElement("line", { x1: center, y1: y(high), x2: center, y2: y(low), class: className }));
      const bodyTop = Math.min(y(open), y(close));
      const bodyHeight = Math.max(1.5, Math.abs(y(open) - y(close)));
      svg.appendChild(svgElement("rect", { x: center - candleWidth / 2, y: bodyTop, width: candleWidth, height: bodyHeight, class: className }));
      const volumeHeight = Number(row.volume) / volumeMax * (volumeBottom - volumeTop);
      svg.appendChild(svgElement("rect", { x: center - candleWidth / 2, y: volumeBottom - volumeHeight, width: candleWidth, height: volumeHeight, class: up ? "api-volume-up" : "api-volume-down" }));
    });

    if (isCandles) [[10, "api-sma10"], [20, "api-sma20"]].forEach(([period, className]) => {
      const averages = movingAverage(rows, period);
      const points = averages.map((value, index) => value === null ? null : `${x(index)},${y(value)}`).filter(Boolean);
      if (points.length > 1) svg.appendChild(svgElement("polyline", { points: points.join(" "), class: className }));
    });

    const markers = isCandles && dataset.summary && Array.isArray(dataset.summary.trade_markers)
      ? dataset.summary.trade_markers : [];
    markers.slice(-100).forEach((marker) => {
      const time = Number(marker.time_ms);
      const price = numberValue(marker.price);
      if (!Number.isFinite(time) || price === null) return;
      let nearest = 0;
      let distance = Infinity;
      rows.forEach((row, index) => {
        const candidate = Math.abs(Number(row.time_ms) - time);
        if (candidate < distance) { distance = candidate; nearest = index; }
      });
      const side = String(marker.side || "").toUpperCase();
      if (side !== "BUY" && side !== "SELL") return;
      const label = svgElement("text", { x: x(nearest), y: y(price) + (side === "BUY" ? 18 : -10), class: side === "BUY" ? "api-marker-buy" : "api-marker-sell", "text-anchor": "middle" });
      setText(label, side);
      svg.appendChild(label);
    });

    container.appendChild(svg);
    const legend = card.querySelector(".api-chart-legend");
    if (legend) {
      legend.querySelectorAll(".legend-up, .legend-down, .legend-sma10, .legend-sma20").forEach((node) => { node.hidden = !isCandles; });
      const hasMarkers = isFills || markers.length > 0;
      legend.querySelectorAll(".legend-buy, .legend-sell").forEach((node) => { node.hidden = !hasMarkers; });
    }
    setText(byId("data-chart-unit"), `${dataset.timezone || "UTC"} · ${dataset.requested && dataset.requested.interval || ""}`);
    setText(
      byId("data-chart-note"),
      allRows.length > maxRows
        ? `為保持畫面流暢，只顯示最新 ${maxRows} ${isFills ? "筆成交" : "根 K 線"}；下載包含全部 ${allRows.length} 列受限資料。`
        : (isFills ? `依成交時間排列，顯示 ${allRows.length} 筆實際成交價格與方向；密集標示已省略，完整方向請查看表格。` : `顯示 ${allRows.length} 根受限資料；未收盤 K 線不視為最終值。`)
    );
  }

  function displayCell(value, column, timezone) {
    if (value == null) return "";
    if (column === "time_ms") return formatTime(value, timezone);
    if (column === "is_closed" && typeof value === "boolean") return value ? "已收盤" : "未收盤";
    if (column === "cost_known" && typeof value === "boolean") return value ? "已提供" : "未提供";
    if (column === "side") {
      const side = String(value).toUpperCase();
      if (side === "BUY" || side === "B") return "買入（" + side + "）";
      if (side === "SELL" || side === "S") return "賣出（" + side + "）";
    }
    if (column === "market") return marketLabel(value);
    if (column === "time_precision" && String(value) === "date") return "僅日期";
    if (column === "row_grain" && value === "day_trade_summary") return "當沖彙總";
    if (column === "row_grain" && value === "broker_report_row") return "券商損益列";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  function renderTable(dataset) {
    const head = byId("data-table-head");
    const body = byId("data-table-body");
    clearNode(head);
    clearNode(body);
    const source = Array.isArray(dataset.rows) ? dataset.rows : [];
    const filter = byId("data-kgi-class-filter");
    const tradeClass = dataset.provider === "kgi" && dataset.kind === "realizations" && filter?.value;
    const rows = tradeClass ? source.filter((row) => row.trade_class === tradeClass) : source;
    const visible = rows.slice(0, MAX_VISIBLE_ROWS);
    const columns = [];
    visible.forEach((row) => {
      if (!row || typeof row !== "object") return;
      Object.keys(row).forEach((key) => {
        if (key === "time_ms" && dataset.provider === "kgi" && row.time_precision === "date") return;
        if (!columns.includes(key)) columns.push(key);
      });
    });
    if (!columns.length) {
      setText(byId("data-table-note"), "這個有界視窗沒有回傳資料列；不代表帳戶沒有其他期間的交易。");
      return;
    }
    const headerRow = document.createElement("tr");
    columns.forEach((column) => {
      const cell = document.createElement("th");
      setText(cell, fieldLabel(column));
      headerRow.appendChild(cell);
    });
    head.appendChild(headerRow);
    visible.forEach((row) => {
      const tableRow = document.createElement("tr");
      columns.forEach((column) => {
        const cell = document.createElement("td");
        setText(cell, displayCell(row[column], column, dataset.timezone));
        tableRow.appendChild(cell);
      });
      body.appendChild(tableRow);
    });
    setText(
      byId("data-table-note"),
      rows.length > MAX_VISIBLE_ROWS
        ? `畫面顯示前 ${MAX_VISIBLE_ROWS} 列；下載包含全部 ${rows.length} 列。先保留原始成交資料，再決定是否做 FIFO／已平倉分析。`
        : `畫面顯示全部 ${rows.length} 列。先保留原始成交資料，再決定是否做 FIFO／已平倉分析。`
    );
  }

  function updateKgiClassFilter(dataset) {
    const field = byId("data-kgi-class-field");
    const select = byId("data-kgi-class-filter");
    if (!field || !select) return;
    while (select.options.length > 1) select.remove(1);
    select.value = "";
    const isReport = dataset.provider === "kgi" && dataset.kind === "realizations";
    field.hidden = !isReport || !dataset.rows?.length;
    if (field.hidden) return;
    const classes = new Set(dataset.rows.map((row) => row.trade_class).filter(Boolean));
    [...classes].sort().forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      setText(option, ({ "0": "現股", "3": "融資", "4": "融券", W: "現股當沖彙總", X: "資券當沖彙總" })[value] || value);
      select.appendChild(option);
    });
  }

  function appendSummaryTable(container, titleText, rows, timezone) {
    if (!Array.isArray(rows) || !rows.length) return;
    const section = document.createElement("section");
    const title = document.createElement("h5");
    setText(title, titleText);
    section.appendChild(title);
    const scroll = document.createElement("div");
    scroll.className = "table-scroll compact-table";
    scroll.tabIndex = 0;
    const table = document.createElement("table");
    const columns = [];
    rows.forEach((row) => Object.keys(row || {}).forEach((key) => { if (!columns.includes(key)) columns.push(key); }));
    const thead = document.createElement("thead");
    const trh = document.createElement("tr");
    columns.forEach((column) => { const th = document.createElement("th"); setText(th, fieldLabel(column)); trh.appendChild(th); });
    thead.appendChild(trh);
    const tbody = document.createElement("tbody");
    rows.forEach((row) => {
      const tr = document.createElement("tr");
      columns.forEach((column) => { const td = document.createElement("td"); setText(td, displayCell(row[column], column, timezone)); tr.appendChild(td); });
      tbody.appendChild(tr);
    });
    table.append(thead, tbody);
    scroll.appendChild(table);
    section.appendChild(scroll);
    container.appendChild(section);
  }

  function renderAccount(dataset) {
    const card = byId("data-account-card");
    const groups = byId("data-account-groups");
    clearNode(groups);
    const summary = dataset.summary || {};
    card.hidden = dataset.kind !== "account";
    if (!card.hidden) {
      appendSummaryTable(groups, "幣別餘額", summary.balances || [], dataset.timezone);
      if (dataset.provider !== "kgi") {
        appendSummaryTable(groups, "持倉與原始單位", summary.positions || [], dataset.timezone);
      }
      appendSummaryTable(groups, "可選帳戶（遮蔽標示）", summary.accounts || [], dataset.timezone);
    }
    if (!Array.isArray(summary.accounts) || (card.hidden && dataset.provider !== "kgi")) return;
    const select = byId("data-account-ref");
    const previous = select.value;
    while (select.options.length > 1) select.remove(1);
    (Array.isArray(summary.accounts) ? summary.accounts : []).forEach((account) => {
      if (!account || typeof account.ref !== "string") return;
      const option = document.createElement("option");
      option.value = account.ref;
      setText(option, `${account.label || "已遮蔽帳戶"} · ${account.market || ""}`);
      select.appendChild(option);
    });
    if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  }

  function renderKgiPnl(dataset) {
    const card = byId("data-kgi-pnl-card");
    const groups = byId("data-kgi-pnl-groups");
    if (!card || !groups) return;
    clearNode(groups);
    card.hidden = dataset.provider !== "kgi" || dataset.kind !== "realizations";
    if (card.hidden) return;
    const summary = dataset.summary || {};
    const reconciliation = summary.reconciliation || {};
    const daily = Array.isArray(summary.daily_pnl) ? summary.daily_pnl : [];
    const statementRows = reconciliation.statement_row_count;
    const unmatchedGroups = reconciliation.unmatched_group_count || 0;
    const statusLabels = {
      totals_match: "對帳單與已實現損益的可比金額一致。回傳涵蓋度與逐筆配對仍待確認。",
      differences_found: "對帳差額共 " + formatCount(reconciliation.difference_count) + " 組，最多列出 100 組。",
      no_realizations: statementRows > 0
        ? `已實現損益沒有回傳明細。對帳單有 ${formatCount(statementRows)} 筆，請見下方。`
        : "這個條件下兩份報表都沒有回傳明細。可再確認帳戶、日期與標的。",
      statement_empty: "已實現損益有回傳明細。對帳單沒有回傳這個條件的明細。",
      unmatched_groups: "兩份報表的資料組別有落差。",
      statement_unavailable: "對帳單讀取失敗或內容無法核對。",
      partial_realizations: "本次明細有截斷或無法辨識的資料列，暫不比較總額。",
    };
    const unmatchedNote = unmatchedGroups
      ? ` 有 ${formatCount(unmatchedGroups)} 組只出現在一份報表，缺列以「—」顯示，最多列出 100 組。`
      : "";
    setText(byId("data-kgi-pnl-note"),
      (statusLabels[reconciliation.status] || "選擇帳戶後可查看損益和差額。") + unmatchedNote);
    const currencyGroups = new Map();
    daily.forEach((row) => {
      if (!currencyGroups.has(row.currency)) currencyGroups.set(row.currency, []);
      currencyGroups.get(row.currency).push(row);
    });
    currencyGroups.forEach((rows, currency) => {
      const points = rows.map((row) => Number(row.cumulative_pnl));
      if (points.every(Number.isFinite) && points.length) {
        const min = Math.min(0, ...points);
        const max = Math.max(0, ...points);
        const span = max - min || 1;
        const chart = svgElement("svg", { viewBox: "0 0 640 112", width: "100%", role: "img",
          "aria-label": currency + " 已回傳資料的累積損益走勢，數值見下方表格" });
        const y = (value) => 92 - (value - min) * 74 / span;
        chart.appendChild(svgElement("line", { x1: 12, x2: 628, y1: y(0), y2: y(0),
          stroke: "currentColor", opacity: 0.35 }));
        const coords = points.map((point, index) => [12 + 616 * index / Math.max(1, points.length - 1), y(point)]);
        chart.appendChild(svgElement("polyline", { points: coords.map((point) => point.join(",")).join(" "),
          fill: "none", stroke: "currentColor", "stroke-width": 2 }));
        chart.appendChild(svgElement("circle", { cx: coords.at(-1)[0], cy: coords.at(-1)[1], r: 3, fill: "currentColor" }));
        groups.appendChild(chart);
      }
      appendSummaryTable(groups, currency + " 每日與累積損益（已回傳資料）", rows, dataset.timezone);
    });
    appendSummaryTable(groups, "對帳差額（日期、標的與幣別）", reconciliation.differences, dataset.timezone);
    appendSummaryTable(groups, "僅單一報表回傳的金額（日期、標的與幣別）", reconciliation.unmatched_groups, dataset.timezone);
  }

  function renderDataset(dataset, job) {
    currentDataset = dataset;
    byId("data-result").hidden = false;
    renderFacts(dataset);
    const chart = byId("data-candle-chart");
    if (chart) chart.setAttribute("aria-label", dataset.kind === "fills" ? "實際成交價格與方向圖" : "唯讀 K 線與成交量圖");
    renderCandles(dataset);
    updateKgiClassFilter(dataset);
    renderTable(dataset);
    renderAccount(dataset);
    renderKgiPnl(dataset);
    const isKgi = dataset.provider === "kgi";
    byId("data-kgi-replay-hint").hidden = !isKgi || dataset.kind !== "candles" || !dataset.rows?.length;
    const analyzable = dataset.kind === "fills" || dataset.kind === "realizations";
    byId("data-analysis-card").hidden = !analyzable;
    byId("crypto-analysis-confirmations").hidden = isKgi || dataset.provider === "shioaji";
    byId("shioaji-analysis-confirmations").hidden = dataset.provider !== "shioaji";
    byId("data-analyze").hidden = isKgi;
    setText(byId("data-analysis-status"), isKgi
      ? "歷史沖銷逐筆配對尚未核實。可在上方核對損益，或用「匯入交易紀錄」分析已有的完整平倉資料。"
      : (analyzable ? "尚未建立已平倉交易；原始表格與下載仍可使用。" : ""));
    const privateRead = isKgi || dataset.provider === "shioaji" || dataset.kind !== "candles";
    const chooseAccount = isKgi && dataset.coverage?.reasons?.includes("account_selection_required");
    if (isKgi && job.authentication_verified) {
      setText(byId("credential-status"), "最近一次查詢已通過凱基登入。下一次讀取會重新連線。");
    }
    const reconciliation = dataset.summary?.reconciliation;
    const rowCount = formatCount(dataset.rows?.length || 0);
    const statementCount = reconciliation?.statement_row_count;
    const statementStatus = Number.isInteger(statementCount) ? `，對帳單 ${formatCount(statementCount)} 筆` : "";
    const diffCount = reconciliation?.difference_count || 0;
    const differences = diffCount > 0 ? `，有 ${formatCount(diffCount)} 組損益差額` : "";
    setText(
      byId("data-job-status"),
      chooseAccount ? "凱基登入已通過。請選證券帳戶，再按讀取資料。"
        : isKgi && dataset.kind === "realizations"
        ? `查詢完成。已實現損益 ${rowCount} 筆${statementStatus}${differences}。`
        : isKgi ? `查詢完成。券商回傳 ${rowCount} 筆。`
        : privateRead && job.authentication_verified
        ? "讀取可用；只證明這次唯讀查詢成功，不證明帳戶已授予所有唯讀權限。"
        : "公開資料讀取完成；未使用私有憑證驗證。"
    );
    scheduleRefresh();
    setJobBusy(false);
  }

  function isPendingJobStatus(status) {
    return status === "running" || status === "cancel_requested";
  }

  function ownerStillOwnsScreen(owner) {
    return activeSync === owner
      && !owner.abandoned
      && !closed
      && owner.generation === queryGeneration;
  }

  function cancelOwnedSync(owner) {
    if (!owner || owner.settled) return;
    owner.abandoned = true;
    if (!owner.jobId || owner.cancelSent) return;
    owner.cancelSent = true;
    Promise.resolve(ui.post("/api/data-cancel", { job_id: owner.jobId }))
      .catch(() => {})
      .finally(() => {
        if (!closed) pollOwnedSync(owner);
      });
  }

  function settleOwnedSync(owner, job) {
    if (!owner || owner.settled) return;
    owner.settled = true;
    if (owner.pollTimer !== null) window.clearTimeout(owner.pollTimer);
    owner.pollTimer = null;
    ownedSyncs.delete(owner);
    if (closed) return;
    const cleanupMessage = job?.error?.code === "worker_cleanup_failed" ? job.error.message : null;
    if (owner.abandoned && cleanupMessage) ui.showError(cleanupMessage);
    if (activeSync !== owner) return;
    activeSync = null;

    const status = job && job.status ? job.status : "failed";
    currentJobStatus = status;
    const hasResult = status === "completed" && job.result && !owner.abandoned;
    if (!hasResult) {
      currentQuery = null;
      if (owner.request.provider === "kgi") {
        const outcome = status === "cancelled" || owner.abandoned ? "查詢已取消" : "查詢未完成";
        const login = job?.authentication_verified ? "凱基登入已通過" : "本次凱基登入尚未確認";
        setText(byId("credential-status"), job?.error?.code === "auth"
          ? "凱基登入或帳戶驗證未通過。請確認登入資料與 API 權限。"
          : `${outcome}。${login}。`);
      }
    }
    const progressNode = byId("data-progress");
    if (progressNode) progressNode.hidden = true;
    if (owner.abandoned) {
      currentJobId = null;
      currentJobStatus = null;
      setJobBusy(false);
      setText(
        byId("data-job-status"),
        cleanupMessage || (status === "cancelled"
          ? "唯讀資料工作已取消，沒有採用部分結果。"
          : "唯讀資料工作已失去目前查詢的所有權；沒有採用回傳資料。")
      );
      return;
    }

    setJobBusy(false);
    if (hasResult) {
      if (job.provider === "kgi") recentKgiJob = job;
      renderDataset(job.result, job);
      return;
    }
    if (status === "cancelled") {
      setText(byId("data-job-status"), "唯讀資料工作已取消，沒有採用部分結果。");
      return;
    }
    const message = job && job.error && job.error.message
      ? job.error.message
      : "唯讀資料工作失敗；沒有採用部分結果。";
    setText(byId("data-job-status"), message);
    ui.showError(message);
  }

  function pollOwnedSync(owner) {
    if (closed || !owner || owner.settled || !owner.jobId || owner.pollTimer !== null) return;
    if (owner.pollAttempts >= MAX_POLL_ATTEMPTS) {
      settleOwnedSync(owner, {
        status: "failed",
        error: { message: "唯讀 API 工作未在安全期限內回報終態。" },
      });
      return;
    }
    owner.pollTimer = window.setTimeout(async () => {
      owner.pollTimer = null;
      if (closed || owner.settled) return;
      try {
        const job = await ui.api(`/api/data-job/${owner.jobId}`);
        if (closed || owner.settled) return;
        owner.pollAttempts += 1;
        if (ownerStillOwnsScreen(owner)) {
          currentJobId = owner.jobId;
          currentJobStatus = job.status;
          const progress = job.progress || {};
          const pages = Number(progress.pages) || 0;
          const records = Number(progress.records) || 0;
          const progressNode = byId("data-progress");
          if (owner.request.provider === "kgi") {
            if (progressNode) progressNode.removeAttribute("value");
            setText(byId("data-job-status"), KGI_STAGE_LABELS[progress.stage] || "正在等待凱基登入與查詢回覆。");
            if (job.authentication_verified) {
              setText(byId("credential-status"), "凱基登入已通過，正在處理這次查詢。");
            }
          } else {
            if (progressNode) progressNode.value = Math.min(95, Math.max(2, pages * 5));
            setText(byId("data-job-status"), `已讀取 ${formatCount(pages)} 頁、${formatCount(records)} 列；仍可查看其他唯讀狀態。`);
          }
        }
        if (isPendingJobStatus(job.status)) {
          pollOwnedSync(owner);
          return;
        }
        settleOwnedSync(owner, job);
      } catch (error) {
        settleOwnedSync(owner, {
          status: "failed",
          error: { message: error && error.message ? error.message : "無法讀取唯讀資料工作狀態。" },
        });
      }
    }, POLL_MS);
  }

  async function startSync(automatic = false) {
    if (closed || requestInFlight || credentialSubmission || (activeSync && !activeSync.settled)) return;
    if (automatic && !active) return;
    if (refreshTimer !== null) window.clearTimeout(refreshTimer);
    refreshTimer = null;
    let request;
    try {
      request = automatic ? publicRefreshRequest() : buildRequest();
    } catch (error) {
      if (!automatic) setText(byId("data-job-status"), error.message);
      return;
    }
    if (!request) return;
    const previousRecentJobId = recentKgiJob?.job_id;
    const immutableRequest = Object.freeze({
      ...request,
      query: Object.freeze({ ...request.query }),
    });
    const owner = {
      generation: queryGeneration + 1,
      request: immutableRequest,
      jobId: null,
      pollTimer: null,
      pollAttempts: 0,
      abandoned: false,
      cancelSent: false,
      settled: false,
    };
    queryGeneration = owner.generation;
    activeSync = owner;
    ownedSyncs.add(owner);
    currentQuery = immutableRequest;
    currentJobId = null;
    currentDataset = null;
    byId("data-result").hidden = true;
    invalidateAnalysisState("新的 API 讀取已開始；舊分析、資金情境與匯出綁定已失效。");
    currentJobStatus = "running";
    setJobBusy(true);
    byId("data-progress").hidden = false;
    if (request.provider === "kgi") {
      byId("data-progress").removeAttribute("value");
      setText(byId("data-job-status"), KGI_STAGE_LABELS.preparing);
      setText(byId("credential-status"), "正在驗證本次凱基登入。");
    } else {
      byId("data-progress").value = 2;
      setText(byId("data-job-status"), automatic ? "正在刷新公開 K 線……" : "正在建立唯讀資料工作……");
    }
    try {
      const job = await ui.post("/api/data-sync", immutableRequest);
      owner.jobId = job && job.job_id ? job.job_id : null;
      if (!owner.jobId) {
        settleOwnedSync(owner, {
          status: "failed",
          error: { message: "唯讀資料工作沒有回傳可追蹤的 job_id。" },
        });
        return;
      }
      if (owner.jobId !== previousRecentJobId) forgetRecentKgiJob(previousRecentJobId);
      if (closed || owner.abandoned || activeSync !== owner || owner.generation !== queryGeneration) {
        cancelOwnedSync(owner);
        if (!closed) pollOwnedSync(owner);
        return;
      }
      currentJobId = owner.jobId;
      currentJobStatus = job.status;
      // The sync acknowledgement intentionally carries only lifecycle state;
      // even an already-completed acknowledgement must fetch its result from
      // the owned status endpoint before anything can be rendered.
      if (isPendingJobStatus(job.status) || job.status === "completed") {
        pollOwnedSync(owner);
      } else {
        settleOwnedSync(owner, job);
      }
    } catch (error) {
      settleOwnedSync(owner, {
        status: "failed",
        error: { message: error && error.message ? error.message : "無法啟動唯讀資料工作。" },
      });
    }
  }

  async function configureCredentials(event) {
    event.preventDefault();
    if (closed || requestInFlight || credentialSubmission) return;
    const form = event.currentTarget;
    if (!form.reportValidity()) return;
    const keyInput = byId("credential-key");
    const secretInput = byId("credential-secret");
    const payload = {
      provider: byId("data-provider").value,
      profile: String(byId("credential-profile").value || "default").trim().toLowerCase(),
      api_key: keyInput.value,
      api_secret: secretInput.value,
      remember: byId("credential-remember").checked,
      use_saved: byId("credential-use-saved").checked,
    };
    const submission = { superseded: false };
    credentialSubmission = submission;
    keyInput.value = "";
    secretInput.value = "";
    setJobBusy(false);
    setText(byId("credential-status"), "正在設定本機憑證參照……");
    try {
      const configured = await ui.post("/api/data-credentials", payload);
      if (closed) return;
      recentKgiJob = null;
      if (submission.superseded) return;
      invalidateForInput("登入資料已更新，請再次讀取資料。");
      resetAccountChoices();
      const location = configured.remembered ? "Windows Credential Manager" : "本次程式記憶體";
      setText(byId("credential-status"), configured.provider === "kgi"
        ? "已設定本次凱基登入資料。按「讀取資料」驗證登入。"
        : `已設定到${location}；尚未驗證遠端登入。`);
      byId("credential-profile").value = configured.profile;
    } catch (error) {
      if (closed || submission.superseded) return;
      const message = error && error.message ? error.message : "無法設定本機憑證。";
      setText(byId("credential-status"), message);
      ui.showError(message);
    } finally {
      credentialSubmission = null;
      setJobBusy(false);
      scheduleRefresh();
    }
  }

  function updateSavedCredentialMode() {
    const isKgi = byId("data-provider").value === "kgi";
    const useSaved = byId("credential-use-saved");
    const remember = byId("credential-remember");
    if (isKgi) useSaved.checked = false;
    useSaved.disabled = isKgi;
    const saved = useSaved.checked;
    remember.disabled = isKgi || saved;
    if (remember.disabled) remember.checked = false;
    byId("credential-key").disabled = saved;
    byId("credential-secret").disabled = saved;
    if (saved) {
      byId("credential-key").value = "";
      byId("credential-secret").value = "";
    }
  }

  async function exportDataset(format) {
    if (!currentJobId || !currentDataset || requestInFlight) return;
    try {
      const artifact = await ui.post("/api/data-export", { job_id: currentJobId, format });
      await ui.downloadArtifact(artifact);
      ui.showNotice(`已要求下載目前資料集的完整 ${format.toUpperCase()}。`);
    } catch (error) {
      ui.showError(error && error.message ? error.message : "資料下載失敗。");
    }
  }

  function analysisStillCurrent(token) {
    if (
      closed
      || analysisPending !== token
      || analysisGeneration !== token.generation
      || queryGeneration !== token.queryGeneration
      || currentJobId !== token.jobId
      || currentDataset !== token.dataset
    ) return false;
    return byId("data-opening-zero").checked === token.opening
      && byId("data-transfers-reconciled").checked === token.transfers
      && byId("data-pnl-basis").value === token.pnlBasis
      && byId("data-total-costs").checked === token.totalCosts;
  }

  async function analyzeClosed() {
    if (!currentJobId || !currentDataset || requestInFlight || analysisPending !== null) return;
    const shioaji = currentDataset.provider === "shioaji";
    const opening = byId("data-opening-zero").checked;
    const transfers = byId("data-transfers-reconciled").checked;
    const pnlBasis = byId("data-pnl-basis").value;
    const totalCosts = byId("data-total-costs").checked;
    if (!shioaji && (!opening || !transfers)) {
      setText(byId("data-analysis-status"), "需先明確確認期初庫存為 0，並完成轉入／轉出對帳；原始資料仍可下載。");
      return;
    }
    if (shioaji && (pnlBasis === "unknown" || !totalCosts)) {
      setText(byId("data-analysis-status"), "需先確認損益是 gross 或 net，並確認費用／交易稅總額完整；原始資料仍可下載。");
      return;
    }
    const token = {
      generation: analysisGeneration + 1,
      queryGeneration,
      jobId: currentJobId,
      dataset: currentDataset,
      opening,
      transfers,
      pnlBasis,
      totalCosts,
    };
    analysisGeneration = token.generation;
    setAnalysisPending(token);
    setText(byId("data-analysis-status"), "正在將可閉合週期交給既有統計核心……");
    try {
      const result = await ui.post("/api/data-analyze", {
        job_id: currentJobId,
        opening_zero_confirmed: opening,
        transfers_reconciled: transfers,
        pnl_basis: pnlBasis,
        total_costs_confirmed: totalCosts,
      });
      if (!analysisStillCurrent(token)) return;
      if (!result.available || !result.analysis) {
        const normalization = result.normalization || {};
        const warnings = Array.isArray(normalization.warnings) ? normalization.warnings.join("；") : "";
        setText(byId("data-analysis-status"), `${normalization.reason || "資料仍有未解週期，不能建立推論式交易紀錄。"}${warnings ? `｜${warnings}` : ""}`);
        return;
      }
      setText(byId("data-analysis-status"), "已建立來源綁定分析；正在切換到分析結果。");
      ui.applyAnalysis(result.analysis);
      ui.showNotice("已用可閉合且費用口徑已確認的交易建立分析；原始 API 列仍未被改寫。");
    } catch (error) {
      if (!analysisStillCurrent(token)) return;
      const message = error && error.message ? error.message : "無法建立已平倉分析。";
      setText(byId("data-analysis-status"), message);
      ui.showError(message);
    } finally {
      if (analysisPending === token) setAnalysisPending(null);
    }
  }

  function bind() {
    const credentialsForm = byId("data-credentials-form");
    const syncForm = byId("data-sync-form");
    if (!credentialsForm || !syncForm) return;
    credentialsForm.addEventListener("submit", configureCredentials);
    byId("data-kgi-class-filter")?.addEventListener("change", () => {
      if (currentDataset) renderTable(currentDataset);
    });
    credentialsForm.addEventListener("input", (event) => {
      if (event.target.id === "credential-use-saved") updateSavedCredentialMode();
      if (event.target.id === "credential-profile") {
        resetAccountChoices();
        if (credentialSubmission) {
          credentialSubmission.superseded = true;
          setText(byId("credential-status"), "連線名稱已變更。請確認這個連線的登入資料。");
        }
      }
      invalidateForInput("憑證設定已變更；舊資料集與分析已失效。");
    });
    document.addEventListener("ui:state", (event) => {
      const state = event.detail && event.detail.state;
      if (state) updateCapabilities(state);
    });
    syncForm.addEventListener("input", () => invalidateForInput("API 查詢輸入已變更；舊資料集與分析已失效。"));
    byId("data-provider").addEventListener("change", () => {
      invalidateForInput("資料來源已變更；舊資料集與分析已失效。");
      updateFormForProvider();
    });
    byId("data-kind").addEventListener("change", () => {
      invalidateForInput("資料種類已變更；舊資料集與分析已失效。");
      updateFormForProvider();
    });
    byId("data-kgi-history").addEventListener("click", () => {
      const provider = byId("data-provider");
      const kind = byId("data-kind");
      if (provider.value !== "kgi" || kind.value !== "fills") {
        invalidateForInput("資料種類已變更；舊資料集與分析已失效。");
        provider.value = "kgi";
        kind.value = "fills";
        byId("data-symbol").value = "";
        updateFormForProvider();
      }
      byId("data-kgi-start").focus();
    });
    syncForm.addEventListener("submit", (event) => { event.preventDefault(); startSync(false); });
    byId("data-cancel").addEventListener("click", async () => {
      const owner = activeSync;
      if (!owner || currentJobStatus !== "running") return;
      currentJobStatus = "cancel_requested";
      setJobBusy(true);
      setText(byId("data-job-status"), "正在取消唯讀資料工作……");
      if (owner.request.provider === "kgi") {
        setText(byId("credential-status"), "正在取消這次凱基查詢。");
      }
      cancelOwnedSync(owner);
    });
    byId("data-export-json").addEventListener("click", () => exportDataset("json"));
    byId("data-kgi-recent").addEventListener("click", restoreKgiResult);
    byId("data-view-result").addEventListener("click", showResult);
    byId("data-export-csv").addEventListener("click", () => exportDataset("csv"));
    byId("data-analyze").addEventListener("click", analyzeClosed);
    ["data-opening-zero", "data-transfers-reconciled", "data-pnl-basis", "data-total-costs"].forEach((id) => {
      byId(id).addEventListener("change", () => {
        setText(byId("data-analysis-status"), "確認條件已變更；尚未建立新的已平倉分析。");
        invalidateAnalysisState("分析確認條件已變更；舊分析與風險情境已失效，可保留原始資料重新分析。");
      });
    });
    document.addEventListener("ui:section-change", (event) => {
      const nextActive = Boolean(event.detail && event.detail.section === "api-data");
      if (!nextActive && active) {
        stopTimers();
        if (activeSync && !activeSync.settled) {
          currentJobStatus = "cancel_requested";
          setJobBusy(true);
          byId("data-progress").hidden = true;
          cancelOwnedSync(activeSync);
        }
      }
      active = nextActive;
      if (active) scheduleRefresh();
    });
    document.addEventListener("ui:session-close", () => {
      closed = true;
      queryGeneration += 1;
      invalidateAnalysisState("工作階段已關閉；舊分析與風險情境已失效。");
      if (activeSync) cancelOwnedSync(activeSync);
      stopAllTimers();
      byId("credential-key").value = "";
      byId("credential-secret").value = "";
      currentDataset = null;
      recentKgiJob = null;
      currentJobId = null;
      currentJobStatus = null;
      currentQuery = null;
      activeSync = null;
      byId("data-progress").hidden = true;
      setJobBusy(false);
    });
    updateSavedCredentialMode();
    updateFormForProvider();
    setJobBusy(false);
  }

  let chartResizeTimer = null;
  window.addEventListener("resize", () => {
    if (chartResizeTimer !== null) window.clearTimeout(chartResizeTimer);
    chartResizeTimer = window.setTimeout(() => {
      chartResizeTimer = null;
      if (currentDataset && (currentDataset.kind === "candles" || currentDataset.kind === "fills")) {
        renderCandles(currentDataset);
      }
    }, 100);
  });
  bind();
  if (typeof ui.getState === "function") updateCapabilities(ui.getState());
})();
