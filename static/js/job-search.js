/**
 * 联网找岗页面交互脚本
 * 功能：
 * 1. 上传/粘贴模式切换与文件拖拽高亮
 * 2. 快捷岗位方向 / 城市一键填充
 * 3. AJAX 检索公开岗位并局部替换结果区
 * 4. 结果即时关键词筛选（覆盖公司/岗位/城市/技能）与排序切换
 * 5. 一键「去深度匹配」（联动首页 DeepSeek 五维分析）与「存为模板」（调用 POST /api/jobs）
 */

(() => {
  const workspace = document.getElementById("jobSearch");
  const form = document.getElementById("jobSearchForm");
  if (!workspace || !form) return;

  const status = document.getElementById("jobSearchStatus");
  const submitButton = form.querySelector('button[type="submit"]');
  const submitText = document.getElementById("jobSearchSubmitText");
  const spinner = submitButton.querySelector(".job-search-spinner");
  const modes = document.getElementById("jobSearchModes");
  const roleInput = document.getElementById("jobSearchRole");
  const cityInput = document.getElementById("jobSearchCity");
  const keywordsInput = document.getElementById("jobSearchKeywords");
  const bossBtn = document.getElementById("bossZhipinBtn");
  const bossPreview = document.getElementById("bossQueryPreview");

  const BOSS_CITY_CODES = {
    "全国": "100010000",
    "北京": "101010100",
    "上海": "101020100",
    "广州": "101280100",
    "深圳": "101280600",
    "杭州": "101210100",
    "成都": "101270100",
    "南京": "101190100",
    "武汉": "101200100",
    "西安": "101110100",
    "苏州": "101190400",
    "天津": "101030100",
    "重庆": "101040100",
    "长沙": "101250100",
    "厦门": "101230200",
    "佛山": "101280800",
    "东莞": "101281600",
    "珠海": "101280700",
    "肇庆": "101280900",
  };

  function updateBossLink() {
    if (!bossBtn) return;
    const role = (roleInput?.value || "").trim();
    const city = (cityInput?.value || "").trim().replace(/市$/, "");
    const rawSkills = (keywordsInput?.value || "")
      .split(/[,，、;；\r\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);

    const tokens = [];
    if (role) tokens.push(role);
    const roleLower = role.toLocaleLowerCase();
    const maxSkills = role ? 2 : 3;
    let added = 0;
    for (const sk of rawSkills) {
      const skLower = sk.toLocaleLowerCase();
      if (roleLower.includes(skLower) || tokens.some((t) => t.toLocaleLowerCase() === skLower)) {
        continue;
      }
      tokens.push(sk);
      added += 1;
      if (added >= maxSkills) break;
    }

    let query = tokens.join(" ") || "人工智能 实习";
    const params = new URLSearchParams();
    const cityCode = BOSS_CITY_CODES[city];
    if (cityCode) {
      params.set("query", query);
      params.set("city", cityCode);
    } else if (city) {
      query = `${city} ${query}`;
      params.set("query", query);
    } else {
      params.set("query", query);
    }

    bossBtn.href = `https://www.zhipin.com/web/geek/job?${params.toString()}`;
    if (bossPreview) {
      bossPreview.textContent = cityCode ? `${query}（${city}）` : query;
    }
  }

  roleInput?.addEventListener("input", updateBossLink);
  cityInput?.addEventListener("input", updateBossLink);
  keywordsInput?.addEventListener("input", updateBossLink);
  updateBossLink();

  // 1. 简历来源切换 + 拖拽高亮
  if (modes) {
    const upload = document.getElementById("jobSearchUpload");
    const paste = document.getElementById("jobSearchPaste");
    const file = document.getElementById("jobSearchFile");
    const text = document.getElementById("jobSearchText");

    function updateInputMode() {
      const useUpload = modes.querySelector("input:checked").value === "upload";
      upload.hidden = file.disabled = !useUpload;
      paste.hidden = text.disabled = useUpload;
      file.required = useUpload;
      text.required = !useUpload;
    }

    modes.addEventListener("change", updateInputMode);
    modes.hidden = false;
    updateInputMode();

    if (upload && file) {
      ["dragenter", "dragover"].forEach((evt) => {
        upload.addEventListener(evt, (e) => {
          e.preventDefault();
          upload.classList.add("drag-over");
        });
      });
      ["dragleave", "drop"].forEach((evt) => {
        upload.addEventListener(evt, (e) => {
          e.preventDefault();
          upload.classList.remove("drag-over");
        });
      });
      upload.addEventListener("drop", (e) => {
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          file.files = e.dataTransfer.files;
        }
      });
    }
  }

  // 2. 快捷岗位 / 城市芯片填充
  form.addEventListener("click", (event) => {
    const roleBtn = event.target.closest("[data-fill-role]");
    if (roleBtn && roleInput) {
      roleInput.value = roleBtn.dataset.fillRole || "";
      updateBossLink();
      roleInput.focus();
      return;
    }
    const cityBtn = event.target.closest("[data-fill-city]");
    if (cityBtn && cityInput) {
      cityInput.value = cityBtn.dataset.fillCity || "";
      updateBossLink();
      cityInput.focus();
    }
  });

  // 3. 结果筛选（匹配公司/岗位/城市/技能）与排序
  function enableResultControls() {
    const filter = document.getElementById("jobSearchFilter");
    const sortSelect = document.getElementById("jobSearchSort");
    const list = document.getElementById("jobSearchList");
    const cards = Array.from(workspace.querySelectorAll(".job-search-card"));
    const count = document.getElementById("jobSearchCount");
    const emptyMessage = document.getElementById("jobSearchFilterEmpty");

    if (filter) {
      filter.hidden = false;
      filter.addEventListener("input", () => {
        const words = filter.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
        let visibleCount = 0;
        for (const card of cards) {
          const nameText = card.querySelector(".job-search-card-name")?.textContent || "";
          const tagsText = Array.from(card.querySelectorAll(".job-search-tags li"))
            .map((li) => li.textContent)
            .join(" ");
          const haystack = `${nameText} ${tagsText}`.toLocaleLowerCase();
          card.hidden = !words.every((word) => haystack.includes(word));
          if (!card.hidden) visibleCount += 1;
        }
        if (count) count.textContent = String(visibleCount);
        if (emptyMessage) emptyMessage.hidden = visibleCount > 0;
      });
    }

    if (sortSelect && list) {
      sortSelect.hidden = false;
      sortSelect.addEventListener("change", () => {
        const mode = sortSelect.value;
        const sorted = [...cards].sort((a, b) => {
          const byStatus = Number(b.dataset.open) - Number(a.dataset.open);
          const sa = Number(a.dataset.score ?? -1);
          const sb = Number(b.dataset.score ?? -1);
          const ma = Number(a.dataset.matchedCount ?? 0);
          const mb = Number(b.dataset.matchedCount ?? 0);
          if (mode === "matched") {
            return byStatus || mb - ma || sb - sa;
          }
          return byStatus || sb - sa || mb - ma;
        });
        sorted.forEach((card) => list.appendChild(card));
      });
    }
  }

  // 4. 事件委托：一键「去深度匹配」与「存为模板」
  workspace.addEventListener("click", async (event) => {
    const analyzeBtn = event.target.closest(".js-analyze-job");
    if (analyzeBtn) {
      const title = analyzeBtn.dataset.title || "";
      const company = analyzeBtn.dataset.company || "";
      const jd = analyzeBtn.dataset.jd || "";
      const displayTitle = company ? `${title}（${company}）` : title;
      try {
        sessionStorage.setItem(
          "prefill_job_from_search",
          JSON.stringify({ title: displayTitle, jd })
        );
      } catch {
        // sessionStorage 不可用时忽略
      }
      window.location.href = "/";
      return;
    }

    const saveBtn = event.target.closest(".js-save-job");
    if (saveBtn && !saveBtn.disabled) {
      const title = saveBtn.dataset.title || "";
      const company = saveBtn.dataset.company || "";
      const jd = saveBtn.dataset.jd || "";
      const skills = saveBtn.dataset.skills || "";
      saveBtn.disabled = true;
      const origText = saveBtn.textContent;
      saveBtn.textContent = "保存中…";
      try {
        const resp = await fetch("/api/jobs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: company ? `${title}（${company}）` : title,
            category: "联网找岗收藏",
            required_skills: skills,
            jd_text: jd,
          }),
        });
        const data = await resp.json();
        if (resp.ok && data.ok) {
          saveBtn.textContent = "已存入模板库 ✓";
          saveBtn.className = "btn btn-sm btn-success rounded-pill px-2.5 py-0.5";
        } else {
          saveBtn.disabled = false;
          saveBtn.textContent = origText;
          showError(data.error || "保存岗位模板失败，请稍后重试。");
        }
      } catch {
        saveBtn.disabled = false;
        saveBtn.textContent = origText;
        showError("网络异常，保存岗位模板失败。");
      }
    }
  });

  function showError(message) {
    status.dataset.state = "error";
    status.textContent = message;
    status.tabIndex = -1;
    status.focus();
  }

  enableResultControls();

  // 5. AJAX 提交搜索
  form.addEventListener("submit", async (event) => {
    if (!keywordsInput) return;
    event.preventDefault();
    if (submitButton.disabled) return;

    const data = new FormData(form);
    const results = document.getElementById("jobSearchResults");
    submitButton.disabled = true;
    spinner.hidden = false;
    submitText.textContent = "正在搜索…";
    results.setAttribute("aria-busy", "true");
    delete status.dataset.state;
    status.textContent = "正在检索公开招聘页面并核对岗位状态，请稍候…";

    try {
      const response = await fetch(form.action, { method: "POST", body: data });
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      if (!response.ok) {
        const message = page.querySelector("#appMessages .alert")?.textContent.trim();
        showError(
          message ||
            (response.status === 413
              ? "简历文件超过上传大小限制。"
              : "搜索暂时无法完成，请稍后重试。")
        );
        return;
      }

      const updated = page.getElementById("jobSearchResults");
      if (!updated) {
        showError("未收到岗位结果，请刷新页面后重试。");
        return;
      }
      results.replaceWith(updated);
      enableResultControls();
      status.textContent = "";
      updated.focus();
    } catch {
      showError("网络连接中断，请检查网络后重试。");
    } finally {
      results.removeAttribute("aria-busy");
      submitButton.disabled = false;
      spinner.hidden = true;
      submitText.textContent = "搜索公开岗位";
    }
  });
})();
