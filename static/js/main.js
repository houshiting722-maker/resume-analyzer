/**
 * 智能简历分析系统前端交互脚本
 * 负责：拖拽上传体验、岗位模板联动、分步加载动画、SVG 得分环、
 * ECharts 五维渐变雷达图、历史记录筛选/删除/对比及岗位模板管理。
 */

(function () {
  "use strict";

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /**
   * 渲染动态圆形得分进度环
   */
  window.renderScoreRing = function (circleId, score) {
    const circle = document.getElementById(circleId);
    if (!circle) return;
    const val = Math.max(0, Math.min(100, Number(score || 0)));
    const r = Number(circle.getAttribute("r") || 60);
    const circumference = 2 * Math.PI * r;
    circle.style.strokeDasharray = `${circumference}`;
    circle.style.strokeDashoffset = `${circumference * (1 - val / 100)}`;

    if (val >= 80) {
      circle.style.stroke = "#10b981";
    } else if (val >= 65) {
      circle.style.stroke = "#2563eb";
    } else {
      circle.style.stroke = "#f59e0b";
    }
  };

  /**
   * 渲染现代化五维能力雷达图（兼容离线降级展示）
   */
  window.renderRadarChart = function (containerId, dimScores) {
    const el = document.getElementById(containerId);
    if (!el || !dimScores) return;

    const values = [
      Number(dimScores.skill_match || 0),
      Number(dimScores.project_relevance || 0),
      Number(dimScores.education_fit || 0),
      Number(dimScores.resume_expression || 0),
      Number(dimScores.growth_potential || 0),
    ];

    if (typeof window.echarts === "undefined") {
      el.innerHTML =
        `<div class="p-3 bg-light rounded-3 small text-start">` +
        `<div class="d-flex justify-content-between py-1"><span>专业技能匹配</span><b>${values[0]}</b></div>` +
        `<div class="d-flex justify-content-between py-1"><span>项目契合度</span><b>${values[1]}</b></div>` +
        `<div class="d-flex justify-content-between py-1"><span>学历与背景</span><b>${values[2]}</b></div>` +
        `<div class="d-flex justify-content-between py-1"><span>表达规范度</span><b>${values[3]}</b></div>` +
        `<div class="d-flex justify-content-between py-1"><span>成长潜力</span><b>${values[4]}</b></div>` +
        `</div>`;
      return;
    }

    const existing = window.echarts.getInstanceByDom(el);
    if (existing) {
      existing.dispose();
    }
    // 使用 SVG 矢量渲染器，确保中文标签在高分屏与任意缩放下始终锐利清晰
    const chart = window.echarts.init(el, null, { renderer: "svg" });
    const labels = ["技能匹配", "项目契合", "学历背景", "表达规范", "成长潜力"];
    const scoreByLabel = Object.fromEntries(labels.map((name, i) => [name, values[i]]));

    chart.setOption({
      tooltip: {
        trigger: "item",
        backgroundColor: "rgba(15, 23, 42, 0.92)",
        borderWidth: 0,
        textStyle: { color: "#fff", fontSize: 12 },
      },
      radar: {
        center: ["50%", "53%"],
        radius: "58%",
        splitNumber: 4,
        axisNameGap: 10,
        axisName: {
          formatter: (name) => `{title|${name}}\n{score|${scoreByLabel[name] ?? 0}分}`,
          rich: {
            title: {
              color: "#1e293b",
              fontSize: 13,
              fontWeight: 600,
              lineHeight: 18,
              align: "center",
            },
            score: {
              color: "#2563eb",
              fontSize: 12,
              fontWeight: 700,
              lineHeight: 16,
              align: "center",
            },
          },
        },
        splitArea: {
          areaStyle: {
            color: ["rgba(248, 250, 252, 0.92)", "rgba(239, 246, 255, 0.5)"],
          },
        },
        splitLine: { lineStyle: { color: "#dbeafe", width: 1.2 } },
        axisLine: { lineStyle: { color: "#cbd5e1" } },
        indicator: labels.map((name) => ({ name, max: 100 })),
      },
      series: [
        {
          name: "人岗五维评估",
          type: "radar",
          symbol: "circle",
          symbolSize: 7,
          data: [
            {
              value: values,
              name: "匹配得分",
              areaStyle: {
                color: new window.echarts.graphic.RadialGradient(0.5, 0.5, 0.8, [
                  { offset: 0, color: "rgba(79, 70, 229, 0.15)" },
                  { offset: 1, color: "rgba(37, 99, 235, 0.42)" },
                ]),
              },
              lineStyle: { color: "#2563eb", width: 2.5 },
              itemStyle: { color: "#4f46e5", borderColor: "#fff", borderWidth: 2 },
            },
          ],
        },
      ],
    });

    // 确保在容器可见后按真实宽度重绘，避免标签被裁切
    requestAnimationFrame(() => chart.resize());
    if (typeof ResizeObserver !== "undefined") {
      if (el._radarResizeObserver) {
        el._radarResizeObserver.disconnect();
      }
      el._radarResizeObserver = new ResizeObserver(() => chart.resize());
      el._radarResizeObserver.observe(el);
    } else {
      window.addEventListener("resize", () => chart.resize());
    }
  };

  // ==================== 1. 拖拽上传区交互 ====================
  const dropzone = document.getElementById("uploadDropzone");
  const resumeFileInput = document.getElementById("resumeFile");
  const dropzonePrompt = document.getElementById("dropzonePrompt");
  const dropzoneFileInfo = document.getElementById("dropzoneFileInfo");
  const selectedFileName = document.getElementById("selectedFileName");
  const selectedFileMeta = document.getElementById("selectedFileMeta");

  function updateFilePreview(file) {
    if (!dropzone || !dropzonePrompt || !dropzoneFileInfo) return;
    if (file) {
      dropzone.classList.add("has-file");
      dropzonePrompt.classList.add("d-none");
      dropzoneFileInfo.classList.remove("d-none");
      selectedFileName.textContent = file.name;
      const kb = (file.size / 1024).toFixed(1);
      selectedFileMeta.textContent = `${kb} KB · 点击区域可重新选择文件`;
    } else {
      dropzone.classList.remove("has-file");
      dropzonePrompt.classList.remove("d-none");
      dropzoneFileInfo.classList.add("d-none");
    }
  }

  if (dropzone && resumeFileInput) {
    resumeFileInput.addEventListener("change", () => {
      updateFilePreview(resumeFileInput.files && resumeFileInput.files[0]);
    });

    ["dragenter", "dragover"].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.add("drag-over");
      });
    });

    ["dragleave", "drop"].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.remove("drag-over");
      });
    });

    dropzone.addEventListener("drop", (e) => {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        resumeFileInput.files = e.dataTransfer.files;
        updateFilePreview(e.dataTransfer.files[0]);
      }
    });
  }

  // ==================== 2. 预设岗位自动填充 ====================
  const jobSelect = document.getElementById("jobSelect");
  const jobTitleInput = document.getElementById("jobTitle");
  const jdTextInput = document.getElementById("jdText");

  if (jobSelect && jobTitleInput && jdTextInput) {
    jobSelect.addEventListener("change", function () {
      const opt = jobSelect.options[jobSelect.selectedIndex];
      if (!opt || !opt.value) return;
      jobTitleInput.value = opt.dataset.title || "";
      jdTextInput.value = opt.dataset.jd || "";
    });

    // 若从「联网找岗」点击「去深度匹配」跳转而来，自动填充目标岗位与 JD 原文
    try {
      const prefillRaw = sessionStorage.getItem("prefill_job_from_search");
      if (prefillRaw) {
        const prefill = JSON.parse(prefillRaw);
        sessionStorage.removeItem("prefill_job_from_search");
        if (prefill && (prefill.title || prefill.jd)) {
          jobSelect.value = "";
          jobTitleInput.value = prefill.title || "";
          jdTextInput.value = prefill.jd || "";
          const notice = document.createElement("div");
          notice.className = "alert alert-info alert-dismissible fade show py-2 small rounded-3 mb-3";
          notice.innerHTML =
            `已自动带入来自<strong>联网找岗</strong>的岗位要求，上传或粘贴简历即可开始 DeepSeek 深度分析。` +
            `<button type="button" class="btn-close py-2" data-bs-dismiss="alert"></button>`;
          jobSelect.closest("form")?.prepend(notice);
        }
      }
    } catch {
      // sessionStorage 不可用时静默跳过
    }
  }

  // ==================== 3. SSE 流式进度与渐进式预览辅助函数 ====================
  function updateStreamProgress(step, progress, message) {
    const pct = Math.max(0, Math.min(100, Number(progress || 0)));
    const pctEl = document.getElementById("streamProgressPct");
    const barEl = document.getElementById("streamProgressBar");
    const msgEl = document.getElementById("streamStageMsg");
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (barEl) {
      barEl.style.width = `${pct}%`;
      barEl.setAttribute("aria-valuenow", String(pct));
    }
    if (msgEl && message) msgEl.textContent = message;

    document.querySelectorAll("#loadingState .loading-step[data-step]").forEach((el) => {
      const s = Number(el.dataset.step || 0);
      el.classList.remove("active", "done");
      if (pct >= 100 || s < step) {
        el.classList.add("done");
      } else if (s === step) {
        el.classList.add("active");
      }
    });
  }

  function resetStreamPreviews() {
    updateStreamProgress(1, 10, "正在上传简历并执行前置解析与脱敏...");
    document.getElementById("streamRulePreview")?.classList.add("d-none");
    document.getElementById("streamParsedPreview")?.classList.add("d-none");
  }

  function renderParsedResumeHtml(parsed) {
    const data = parsed || {};
    const basic = data.basic_info || {};
    const edus = data.education || [];
    const projs = data.projects || [];
    const skills = data.skills || [];

    return `
      <div class="row g-3">
        <div class="col-md-6">
          <div class="p-3 bg-light rounded-3 border h-100">
            <div class="small fw-bold text-primary mb-2">基础画像</div>
            <div class="small mb-1"><b>姓名：</b>${escapeHtml(basic.name || "未提供")}</div>
            <div class="small mb-1"><b>求职意向：</b>${escapeHtml(basic.target_role || "未明确")}</div>
            <div class="small text-muted"><b>经验/地区：</b>${escapeHtml(basic.years_of_experience || "未提供")} · ${escapeHtml(basic.location || "未提供")}</div>
          </div>
        </div>
        <div class="col-md-6">
          <div class="p-3 bg-light rounded-3 border h-100">
            <div class="small fw-bold text-primary mb-2">教育经历</div>
            ${
              edus.length > 0
                ? edus
                    .map(
                      (e) => `
                  <div class="timeline-item small mb-1">
                    <div class="fw-semibold">${escapeHtml(e.school)} · ${escapeHtml(e.major)}（${escapeHtml(e.degree)}）</div>
                    <div class="text-muted" style="font-size:0.78rem;">${escapeHtml(e.period)} ${escapeHtml(e.highlights || "")}</div>
                  </div>`
                    )
                    .join("")
                : `<div class="text-muted small">未提取到教育经历</div>`
            }
          </div>
        </div>
        <div class="col-12">
          <div class="p-3 bg-light rounded-3 border">
            <div class="small fw-bold text-primary mb-2">提取项目与实践（${projs.length} 项）</div>
            ${
              projs.length > 0
                ? projs
                    .map(
                      (p) => `
                  <div class="timeline-item small">
                    <div class="fw-semibold">${escapeHtml(p.name)} <span class="text-muted fw-normal">${escapeHtml(p.role || "")} ${escapeHtml(p.period || "")}</span></div>
                    <div class="text-muted mb-1">${escapeHtml(p.summary || "")}</div>
                    <div class="d-flex flex-wrap gap-1">${(p.tech_stack || [])
                      .map((t) => `<span class="skill-chip neutral">${escapeHtml(t)}</span>`)
                      .join("")}</div>
                  </div>`
                    )
                    .join("")
                : `<div class="text-muted small">未提取到项目经历</div>`
            }
            ${
              skills.length > 0
                ? `<div class="mt-2 pt-2 border-top"><span class="small fw-semibold text-secondary me-2">全部提取技能：</span>${skills
                    .map((s) => `<span class="skill-chip neutral me-1 mb-1">${escapeHtml(s)}</span>`)
                    .join("")}</div>`
                : ""
            }
          </div>
        </div>
      </div>`;
  }

  function renderStreamRulePreview(payload) {
    const box = document.getElementById("streamRulePreview");
    if (!box) return;
    const rm = payload.rule_match || {};
    const stats = payload.mask_stats || {};
    const badge = document.getElementById("streamPrivacyBadge");
    if (badge) {
      if (payload.privacy_masked) {
        badge.textContent = `已脱敏 ${stats.total || 0} 处隐私信息`;
        badge.className = "status-pill online";
      } else {
        badge.textContent = "未开启隐私脱敏";
        badge.className = "status-pill mock";
      }
    }
    const rateEl = document.getElementById("streamRuleRate");
    if (rateEl) {
      rateEl.textContent = rm.overlap_rate === null || rm.overlap_rate === undefined
        ? "未识别到岗位技能"
        : `${rm.overlap_rate}%`;
    }
    const matchedEl = document.getElementById("streamMatchedSkills");
    if (matchedEl) {
      matchedEl.innerHTML =
        (rm.matched_skills || []).length > 0
          ? rm.matched_skills.map((s) => `<span class="skill-chip matched">✓ ${escapeHtml(s)}</span>`).join("")
          : `<span class="text-muted small">暂无明显命中</span>`;
    }
    const missingEl = document.getElementById("streamMissingSkills");
    if (missingEl) {
      missingEl.innerHTML =
        (rm.missing_skills || []).length > 0
          ? rm.missing_skills.map((s) => `<span class="skill-chip missing">+ ${escapeHtml(s)}</span>`).join("")
          : `<span class="text-muted small">${rm.overlap_rate === null ? "未识别到岗位技能" : "暂无缺失技能"}</span>`;
    }
    box.classList.remove("d-none");
  }

  function renderStreamParsedPreview(parsedResume) {
    const box = document.getElementById("streamParsedPreview");
    const content = document.getElementById("streamParsedContent");
    if (!box || !content) return;
    content.innerHTML = renderParsedResumeHtml(parsedResume);
    box.classList.remove("d-none");
  }

  function parseSseFrame(rawFrame) {
    let eventName = "message";
    const dataLines = [];
    for (const line of rawFrame.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) return null;
    const rawData = dataLines.join("\n");
    try {
      return { event: eventName, data: JSON.parse(rawData) };
    } catch {
      return { event: eventName, data: { raw: rawData } };
    }
  }

  // ==================== 4. 首页：SSE 流式提交简历分析 ====================
  const analyzeForm = document.getElementById("analyzeForm");
  if (analyzeForm) {
    analyzeForm.addEventListener("submit", async function (e) {
      e.preventDefault();

      const errorBox = document.getElementById("formError");
      const emptyState = document.getElementById("emptyState");
      const loadingState = document.getElementById("loadingState");
      const resultPanel = document.getElementById("resultPanel");
      const submitBtn = document.getElementById("submitBtn");

      errorBox.classList.add("d-none");
      emptyState.classList.add("d-none");
      resultPanel.classList.add("d-none");
      resetStreamPreviews();
      loadingState.classList.remove("d-none");
      submitBtn.disabled = true;

      let finishedRecord = null;
      let streamError = null;

      function handleSseEvent(evtName, payload) {
        if (evtName === "stage") {
          updateStreamProgress(payload.step, payload.progress, payload.message);
        } else if (evtName === "rule_match") {
          renderStreamRulePreview(payload);
        } else if (evtName === "parsed_resume") {
          renderStreamParsedPreview(payload.parsed_resume);
        } else if (evtName === "done") {
          finishedRecord = payload.record;
        } else if (evtName === "error") {
          streamError = payload.error || "流式分析失败，请稍后重试。";
        }
      }

      try {
        const formData = new FormData(analyzeForm);
        const privacyCheckbox = document.getElementById("privacyMask");
        formData.set("privacy_mask", privacyCheckbox && privacyCheckbox.checked ? "true" : "false");

        const resp = await fetch("/api/analyze/stream", { method: "POST", body: formData });
        if (!resp.ok) {
          let errMsg = "分析请求失败，请检查输入内容。";
          try {
            const errJson = await resp.json();
            if (errJson && errJson.error) errMsg = errJson.error;
          } catch {
            // 非 JSON 错误体时保留默认文案
          }
          throw new Error(errMsg);
        }

        if (!resp.body || typeof resp.body.getReader !== "function") {
          throw new Error("当前浏览器不支持流式响应读取，请升级浏览器后重试。");
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (value) {
            buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");
            let sepIdx = buffer.indexOf("\n\n");
            while (sepIdx !== -1) {
              const rawFrame = buffer.slice(0, sepIdx).trim();
              buffer = buffer.slice(sepIdx + 2);
              if (rawFrame) {
                const parsedFrame = parseSseFrame(rawFrame);
                if (parsedFrame) {
                  handleSseEvent(parsedFrame.event, parsedFrame.data);
                }
              }
              sepIdx = buffer.indexOf("\n\n");
            }
          }
          if (done) break;
        }

        const tail = (buffer + decoder.decode()).trim();
        if (tail) {
          const parsedFrame = parseSseFrame(tail);
          if (parsedFrame) {
            handleSseEvent(parsedFrame.event, parsedFrame.data);
          }
        }

        if (streamError) {
          throw new Error(streamError);
        }
        if (!finishedRecord) {
          throw new Error("流式连接已结束，但未收到最终分析结果，请重试。");
        }

        // 先显示结果面板再渲染 ECharts，避免隐藏容器宽度为 0 导致雷达图缩小、文字被裁切
        loadingState.classList.add("d-none");
        resultPanel.classList.remove("d-none");
        renderAnalysisResult(finishedRecord);
      } catch (err) {
        loadingState.classList.add("d-none");
        emptyState.classList.remove("d-none");
        errorBox.textContent = err.message || "发生未知错误";
        errorBox.classList.remove("d-none");
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  function renderAnalysisResult(rec) {
    document.getElementById("resJobTitle").textContent = `${rec.job_title} · 智能匹配诊断报告`;
    document.getElementById("resMetaInfo").textContent =
      `模型：${rec.model_name} · 策略：${rec.prompt_strategy} · 耗时：${(rec.latency_ms / 1000).toFixed(2)}s · Token：${rec.prompt_tokens}/${rec.completion_tokens}`;
    document.getElementById("resDetailLink").href = `/records/${rec.id}`;
    document.getElementById("resJobSearchLink").href = `/job-search?record_id=${rec.id}`;
    document.getElementById("resExportLink").href = `/api/records/${rec.id}/export`;
    document.getElementById("resTotalScore").textContent = rec.total_score;
    document.getElementById("resRuleRate").textContent = rec.rule_skill_rate === null ? "未识别到岗位技能" : `${rec.rule_skill_rate}%`;
    document.getElementById("resSummary").textContent = rec.evaluation_summary || "";

    window.renderScoreRing("resScoreCircle", rec.total_score);

    const maskBadge = document.getElementById("resPrivacyBadge");
    const resume = rec.resume || {};
    if (resume.privacy_masked) {
      const cnt = (resume.mask_stats && resume.mask_stats.total) || 0;
      maskBadge.innerHTML = `已脱敏 ${cnt} 处隐私信息`;
      maskBadge.className = "status-pill online";
    } else {
      maskBadge.innerHTML = "未开启隐私脱敏";
      maskBadge.className = "status-pill mock";
    }

    // 五维雷达图
    window.renderRadarChart("radarChart", rec.dim_scores);

    // 技能标签
    const matchedEl = document.getElementById("resMatchedSkills");
    matchedEl.innerHTML =
      (rec.matched_skills || []).length > 0
        ? rec.matched_skills.map((s) => `<span class="skill-chip matched">✓ ${escapeHtml(s)}</span>`).join("")
        : `<span class="text-muted small">暂无明显命中</span>`;

    const missingEl = document.getElementById("resMissingSkills");
    missingEl.innerHTML =
      (rec.missing_skills || []).length > 0
        ? rec.missing_skills.map((s) => `<span class="skill-chip missing">+ ${escapeHtml(s)}</span>`).join("")
        : `<span class="text-muted small">${rec.rule_skill_rate === null ? "未识别到岗位技能" : "暂无缺失技能"}</span>`;

    // 优势与短板
    document.getElementById("resStrengths").innerHTML = (rec.strengths || [])
      .map((item) => `<li class="mb-1">${escapeHtml(item)}</li>`)
      .join("");
    document.getElementById("resWeaknesses").innerHTML = (rec.weaknesses || [])
      .map((item) => `<li class="mb-1">${escapeHtml(item)}</li>`)
      .join("");

    // 优化建议
    document.getElementById("resSuggestions").innerHTML = (rec.suggestions || [])
      .map((sug) => {
        const pri = sug.priority || "中";
        const cls = pri === "高" ? "priority-high" : pri === "中" ? "priority-mid" : "";
        const badgeCls = pri === "高" ? "bg-danger" : pri === "中" ? "bg-warning text-dark" : "bg-secondary";
        return `
          <div class="suggestion-card ${cls}">
            <div class="d-flex justify-content-between align-items-center mb-1">
              <strong class="small text-dark">${escapeHtml(sug.category || "综合建议")}</strong>
              <span class="badge rounded-pill ${badgeCls}">${escapeHtml(pri)}优先级</span>
            </div>
            <div class="small text-muted mb-1"><span class="fw-semibold text-secondary">问题定位：</span>${escapeHtml(sug.issue)}</div>
            <div class="small text-dark"><span class="fw-semibold text-primary">优化行动：</span>${escapeHtml(sug.action)}</div>
          </div>`;
      })
      .join("");

    // 提取出的结构化简历（时间线卡片展示）
    const parsed = resume.parsed_data || {};
    document.getElementById("resParsedResume").innerHTML = renderParsedResumeHtml(parsed);
  }

  // ==================== 5. 历史记录页：删除与横向对比 ====================
  document.querySelectorAll(".delete-record-btn").forEach((btn) => {
    btn.addEventListener("click", async function () {
      const id = this.dataset.id;
      if (!confirm(`确定要删除记录 #${id} 吗？`)) return;
      const resp = await fetch(`/api/records/${id}`, { method: "DELETE" });
      if (resp.ok) {
        const row = document.getElementById(`record-row-${id}`);
        if (row) row.remove();
      }
    });
  });

  const compareChecks = document.querySelectorAll(".compare-check");
  const compareBtn = document.getElementById("compareBtn");
  const comparePanel = document.getElementById("comparePanel");
  const compareTable = document.getElementById("compareTable");
  const closeCompareBtn = document.getElementById("closeCompareBtn");

  if (compareBtn && compareChecks.length > 0) {
    compareChecks.forEach((chk) => {
      chk.addEventListener("change", () => {
        const selected = Array.from(compareChecks).filter((c) => c.checked);
        compareBtn.disabled = selected.length < 2 || selected.length > 3;
        compareBtn.textContent =
          selected.length >= 2 && selected.length <= 3
            ? `对比已选的 ${selected.length} 条记录`
            : "对比所选记录（勾选 2~3 条）";
      });
    });

    compareBtn.addEventListener("click", async () => {
      const ids = Array.from(compareChecks)
        .filter((c) => c.checked)
        .map((c) => c.value)
        .join(",");
      const resp = await fetch(`/api/records/compare?ids=${ids}`);
      const data = await resp.json();
      if (!data.ok || !data.records || data.records.length < 2) return;

      const recs = data.records;
      const maxScore = Math.max(...recs.map((r) => Number(r.total_score || 0)));
      const header = `<thead><tr><th>评估维度</th>${recs
        .map(
          (r) =>
            `<th>#${r.id} ${escapeHtml(r.job_title)}<div class="fw-normal text-muted" style="font-size:0.75rem;">${escapeHtml(
              r.resume ? r.resume.filename : ""
            )}</div></th>`
        )
        .join("")}</tr></thead>`;
      const rows = [
        [
          "综合得分",
          (r) =>
            `<span class="fw-bold ${Number(r.total_score) === maxScore ? "text-success" : "text-primary"}">${r.total_score} 分</span>`,
        ],
        ["规则技能重合率", (r) => r.rule_skill_rate === null ? "未识别到岗位技能" : `${r.rule_skill_rate}%`],
        ["专业技能匹配", (r) => r.dim_scores.skill_match ?? "-"],
        ["项目契合度", (r) => r.dim_scores.project_relevance ?? "-"],
        ["学历背景匹配", (r) => r.dim_scores.education_fit ?? "-"],
        ["简历表达规范", (r) => r.dim_scores.resume_expression ?? "-"],
        ["缺失技能", (r) => (r.missing_skills || []).map(escapeHtml).join(", ") || "无"],
        ["Prompt 策略 / 耗时", (r) => `${escapeHtml(r.prompt_strategy)} / ${(r.latency_ms / 1000).toFixed(2)}s`],
      ]
        .map(([label, fn]) => `<tr><td class="fw-semibold text-secondary">${label}</td>${recs.map((r) => `<td>${fn(r)}</td>`).join("")}</tr>`)
        .join("");

      compareTable.innerHTML = `${header}<tbody>${rows}</tbody>`;
      comparePanel.classList.remove("d-none");
    });

    if (closeCompareBtn) {
      closeCompareBtn.addEventListener("click", () => comparePanel.classList.add("d-none"));
    }
  }

  // ==================== 6. 岗位模板页：新增与删除 ====================
  const createJobForm = document.getElementById("createJobForm");
  if (createJobForm) {
    createJobForm.addEventListener("submit", async function (e) {
      e.preventDefault();
      const msgEl = document.getElementById("jobFormMsg");
      const formData = new FormData(createJobForm);
      const payload = {
        title: formData.get("title"),
        category: formData.get("category"),
        required_skills: formData.get("required_skills"),
        jd_text: formData.get("jd_text"),
      };
      const resp = await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (resp.ok && data.ok) {
        window.location.reload();
      } else {
        msgEl.className = "alert alert-danger py-2 small";
        msgEl.textContent = data.error || "保存失败";
      }
    });
  }

  document.querySelectorAll(".delete-job-btn").forEach((btn) => {
    btn.addEventListener("click", async function () {
      const id = this.dataset.id;
      if (!confirm("确定删除该岗位模板吗？")) return;
      const resp = await fetch(`/api/jobs/${id}`, { method: "DELETE" });
      if (resp.ok) {
        const item = document.getElementById(`job-item-${id}`);
        if (item) item.remove();
      }
    });
  });

  // ==================== 7. 登录页一键填充演示账号 ====================
  const fillDemoBtn = document.getElementById("fillDemoBtn");
  if (fillDemoBtn) {
    fillDemoBtn.addEventListener("click", () => {
      const u = document.querySelector('input[name="username"]');
      const p = document.querySelector('input[name="password"]');
      if (u) u.value = "demo";
      if (p) p.value = "123456";
    });
  }

  // ==================== 8. 详情页：定向面试押题交互 ====================
  window.initInterviewPrep = function (config) {
    if (!config || !config.recordId) return;
    const recordId = config.recordId;
    const btn = document.getElementById("generateInterviewPrepBtn");
    const toggleAllBtn = document.getElementById("toggleAllPrepAnswersBtn");
    const cacheBadge = document.getElementById("interviewPrepCacheBadge");
    const errorBox = document.getElementById("interviewPrepError");
    const loadingBox = document.getElementById("interviewPrepLoading");
    const emptyBox = document.getElementById("interviewPrepEmpty");
    const contentBox = document.getElementById("interviewPrepContent");
    const strategyBox = document.getElementById("interviewPrepStrategy");
    const questionsBox = document.getElementById("interviewPrepQuestions");

    if (!btn || !contentBox || !questionsBox) return;

    let hasData = false;
    let allExpanded = false;

    function categoryBadgeClass(category) {
      if (category === "项目深挖") return "prep-badge-project";
      if (category === "短板防御") return "prep-badge-weakness";
      return "prep-badge-scene";
    }

    function renderInterviewPrep(data, isCached) {
      if (!data || !Array.isArray(data.questions)) return;
      hasData = true;
      allExpanded = false;

      strategyBox.innerHTML =
        `<strong class="d-block mb-1">整体面试应对策略</strong>` +
        `<div>${escapeHtml(data.overall_strategy || "")}</div>`;

      questionsBox.innerHTML = data.questions
        .map((q, idx) => {
          const panelId = `prepAnswerPanel_${idx}`;
          const badgeCls = categoryBadgeClass(q.category);
          return `
            <div class="interview-q-card fade-in-up">
              <div class="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                <div class="d-flex flex-wrap align-items-center gap-2">
                  <span class="prep-category-badge ${badgeCls}">Q${idx + 1} · ${escapeHtml(q.category || "定向押题")}</span>
                  <span class="prep-anchor-chip">锚定：${escapeHtml(q.target_anchor || "")}</span>
                </div>
                <button type="button" class="btn btn-outline-primary btn-sm rounded-pill px-3 prep-toggle-btn" data-target="${panelId}">
                  展开答题思路
                </button>
              </div>
              <div class="fw-semibold text-dark mb-2" style="font-size: 0.94rem; line-height: 1.55;">
                ${escapeHtml(q.question || "")}
              </div>
              <div class="small text-secondary mb-2">
                <span class="fw-semibold text-dark">考察意图：</span>${escapeHtml(q.interviewer_intent || "")}
              </div>
              <div id="${panelId}" class="prep-answer-box d-none">
                <div class="small text-dark mb-2">
                  <div class="fw-semibold text-primary mb-1">参考答题框架</div>
                  <div style="white-space: pre-line;">${escapeHtml(q.answer_framework || "")}</div>
                </div>
                <div class="small text-dark pt-2 border-top">
                  <span class="fw-semibold text-danger">可能的二次追问：</span>${escapeHtml(q.follow_up || "")}
                </div>
              </div>
            </div>`;
        })
        .join("");

      questionsBox.querySelectorAll(".prep-toggle-btn").forEach((toggleBtn) => {
        toggleBtn.addEventListener("click", function () {
          const target = document.getElementById(this.dataset.target);
          if (!target) return;
          const hidden = target.classList.toggle("d-none");
          this.textContent = hidden ? "展开答题思路" : "收起答题思路";
        });
      });

      emptyBox.classList.add("d-none");
      contentBox.classList.remove("d-none");
      btn.textContent = "重新生成";
      if (toggleAllBtn) {
        toggleAllBtn.classList.remove("d-none");
        toggleAllBtn.textContent = "全部展开思路";
      }
      if (cacheBadge) {
        cacheBadge.textContent = isCached ? "已缓存" : "刚刚生成";
        cacheBadge.classList.remove("d-none");
      }
    }

    if (toggleAllBtn) {
      toggleAllBtn.addEventListener("click", () => {
        allExpanded = !allExpanded;
        questionsBox.querySelectorAll(".prep-answer-box").forEach((box) => {
          box.classList.toggle("d-none", !allExpanded);
        });
        questionsBox.querySelectorAll(".prep-toggle-btn").forEach((tBtn) => {
          tBtn.textContent = allExpanded ? "收起答题思路" : "展开答题思路";
        });
        toggleAllBtn.textContent = allExpanded ? "全部收起思路" : "全部展开思路";
      });
    }

    btn.addEventListener("click", async () => {
      const force = hasData;
      errorBox.classList.add("d-none");
      emptyBox.classList.add("d-none");
      loadingBox.classList.remove("d-none");
      btn.disabled = true;

      try {
        const resp = await fetch(`/api/records/${recordId}/interview-prep`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ force }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          throw new Error(data.error || "生成定向面试押题失败，请稍后重试。");
        }
        renderInterviewPrep(data.interview_prep, Boolean(data.cached));
      } catch (err) {
        errorBox.textContent = err.message || "生成失败，请稍后重试。";
        errorBox.classList.remove("d-none");
        if (!hasData) {
          emptyBox.classList.remove("d-none");
        }
      } finally {
        loadingBox.classList.add("d-none");
        btn.disabled = false;
      }
    });

    if (config.initialData) {
      renderInterviewPrep(config.initialData, true);
    }
  };

  // ==================== 9. 详情页：追问式 STAR 交互改写弹窗 ====================
  async function copyTextWithFeedback(text, btn) {
    const orig = btn.textContent;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      btn.textContent = "已复制 ✓";
      btn.classList.remove("btn-outline-primary");
      btn.classList.add("btn-success");
      setTimeout(() => {
        btn.textContent = orig;
        btn.classList.remove("btn-success");
        btn.classList.add("btn-outline-primary");
      }, 1800);
    } catch {
      btn.textContent = "复制失败";
      setTimeout(() => {
        btn.textContent = orig;
      }, 1800);
    }
  }

  window.initStarRewrite = function (config) {
    if (!config || !config.recordId) return;
    const recordId = config.recordId;
    const modalEl = document.getElementById("starRewriteModal");
    if (!modalEl) return;

    const stepBadge = document.getElementById("starStepBadge");
    const subtitleEl = document.getElementById("starModalProjSubtitle");
    const errorBox = document.getElementById("starModalError");
    const loadingBox = document.getElementById("starModalLoading");
    const loadingText = document.getElementById("starModalLoadingText");
    const step1Pane = document.getElementById("starStep1Pane");
    const step2Pane = document.getElementById("starStep2Pane");
    const footerStep1 = document.getElementById("starFooterStep1");
    const footerStep2 = document.getElementById("starFooterStep2");

    const diagnosisBox = document.getElementById("starDiagnosisBox");
    const questionsList = document.getElementById("starQuestionsList");
    const skipBtn = document.getElementById("starSkipPolishBtn");
    const generateBtn = document.getElementById("starGenerateRewriteBtn");
    const backBtn = document.getElementById("starBackToStep1Btn");

    const keywordsBox = document.getElementById("starKeywordsBox");
    const resultModeBadge = document.getElementById("starResultModeBadge");
    const versionsList = document.getElementById("starVersionsList");
    const warningsBox = document.getElementById("starWarningsBox");

    let activeProjIdx = null;
    let currentQuestions = [];
    let modalInstance = null;

    function getModal() {
      if (!modalInstance && window.bootstrap && window.bootstrap.Modal) {
        modalInstance = new window.bootstrap.Modal(modalEl);
      }
      return modalInstance;
    }

    function showError(msg) {
      errorBox.textContent = msg || "请求失败，请稍后重试。";
      errorBox.classList.remove("d-none");
    }

    function clearError() {
      errorBox.classList.add("d-none");
      errorBox.textContent = "";
    }

    function setModalView(view, loadingMsg) {
      loadingBox.classList.toggle("d-none", view !== "loading");
      step1Pane.classList.toggle("d-none", view !== "step1");
      step2Pane.classList.toggle("d-none", view !== "step2");
      footerStep1.classList.toggle("d-none", view !== "step1");
      footerStep2.classList.toggle("d-none", view !== "step2");

      if (view === "loading" && loadingMsg) {
        loadingText.textContent = loadingMsg;
      }
      if (view === "step1") {
        stepBadge.textContent = "Step 1/2 · 导师引导追问";
      } else if (view === "step2") {
        stepBadge.textContent = "Step 2/2 · 多版本改写与防穿帮";
      }
    }

    function renderStep1(data) {
      currentQuestions = Array.isArray(data.questions) ? data.questions : [];
      diagnosisBox.innerHTML =
        `<strong class="d-block mb-1">AI 导师诊断</strong>` +
        `<div>${escapeHtml(data.diagnosis || "")}</div>`;

      questionsList.innerHTML = currentQuestions
        .map(
          (item, idx) => `
          <div class="p-3 rounded-3 border bg-white">
            <div class="d-flex flex-wrap align-items-center justify-content-between gap-2 mb-1">
              <span class="badge rounded-pill bg-primary-subtle text-primary">${escapeHtml(item.dimension || "引导追问")}</span>
              <span class="text-muted" style="font-size: 0.74rem;">（选填）</span>
            </div>
            <label for="starAnswer_${idx}" class="form-label small fw-semibold text-dark mb-2">
              ${idx + 1}. ${escapeHtml(item.question || "")}
            </label>
            <textarea id="starAnswer_${idx}"
                      class="form-control form-control-sm star-answer-input"
                      rows="2"
                      data-question="${escapeHtml(item.question || "")}"
                      placeholder="${escapeHtml(item.placeholder || "用大白话简单补充即可，也可以留空...")}"></textarea>
          </div>`
        )
        .join("");

      const profRadio = document.getElementById("starModeProfessional");
      if (profRadio) profRadio.checked = true;
      setModalView("step1");
    }

    function renderStep2(data) {
      const modeLabel = data.polish_mode === "factual" ? "严谨写实档" : "专业包装档";
      resultModeBadge.textContent = `当前档位：${modeLabel}`;

      const kws = Array.isArray(data.highlighted_keywords) ? data.highlighted_keywords : [];
      keywordsBox.innerHTML =
        `<span class="small fw-semibold text-secondary me-1">融入 JD 关键词：</span>` +
        (kws.length > 0
          ? kws.map((k) => `<span class="skill-chip matched">${escapeHtml(k)}</span>`).join("")
          : `<span class="text-muted small">无</span>`);

      const versions = Array.isArray(data.versions) ? data.versions : [];
      versionsList.innerHTML = versions
        .map(
          (ver, idx) => `
          <div class="star-version-card">
            <div class="d-flex justify-content-between align-items-center gap-2 mb-2">
              <strong class="small text-primary">${escapeHtml(ver.style || `版本 ${idx + 1}`)}</strong>
              <button type="button" class="btn btn-outline-primary btn-sm rounded-pill px-3 js-copy-star-version" data-version-idx="${idx}">
                一键复制
              </button>
            </div>
            <div class="small text-dark" style="line-height: 1.7; white-space: pre-wrap;">${escapeHtml(ver.content || "")}</div>
          </div>`
        )
        .join("");

      versionsList.querySelectorAll(".js-copy-star-version").forEach((cBtn) => {
        cBtn.addEventListener("click", () => {
          const v = versions[Number(cBtn.dataset.versionIdx)];
          if (v && v.content) {
            copyTextWithFeedback(v.content, cBtn);
          }
        });
      });

      const warnings = Array.isArray(data.interview_warnings) ? data.interview_warnings : [];
      warningsBox.innerHTML =
        `<div class="fw-bold small text-danger mb-2">面试防穿帮提示（务必提前核查）</div>` +
        `<ul class="small mb-0 ps-3">${warnings
          .map((w) => `<li class="mb-1 text-dark">${escapeHtml(w)}</li>`)
          .join("")}</ul>`;

      setModalView("step2");
    }

    async function requestStarRewrite(qaPairs, polishMode) {
      if (activeProjIdx === null) return;
      clearError();
      setModalView(
        "loading",
        polishMode === "professional"
          ? "正在按「专业包装档」生成 3 套 STAR 文案与面试防穿帮提示..."
          : "正在按「严谨写实档」梳理 3 套 STAR 表达版本..."
      );
      if (skipBtn) skipBtn.disabled = true;
      if (generateBtn) generateBtn.disabled = true;

      try {
        const resp = await fetch(`/api/records/${recordId}/projects/${activeProjIdx}/star-rewrite`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ qa_pairs: qaPairs, polish_mode: polishMode }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          throw new Error(data.error || "生成改写文案失败，请稍后重试。");
        }
        renderStep2(data.star_rewrite);
      } catch (err) {
        setModalView("step1");
        showError(err.message);
      } finally {
        if (skipBtn) skipBtn.disabled = false;
        if (generateBtn) generateBtn.disabled = false;
      }
    }

    document.querySelectorAll(".js-star-rewrite-btn").forEach((triggerBtn) => {
      triggerBtn.addEventListener("click", async () => {
        activeProjIdx = Number(triggerBtn.dataset.projIdx);
        const projName = triggerBtn.dataset.projName || "未命名项目";
        subtitleEl.textContent = `当前项目：${projName}`;
        clearError();
        setModalView("loading", "AI 导师正在诊断项目经历并生成引导问题...");
        getModal()?.show();

        try {
          const resp = await fetch(`/api/records/${recordId}/projects/${activeProjIdx}/star-questions`, {
            method: "POST",
          });
          const data = await resp.json();
          if (!resp.ok || !data.ok) {
            throw new Error(data.error || "获取引导问题失败，请稍后重试。");
          }
          renderStep1(data.star_questions);
        } catch (err) {
          setModalView("step1");
          showError(err.message);
        }
      });
    });

    if (generateBtn) {
      generateBtn.addEventListener("click", () => {
        const qaPairs = [];
        questionsList.querySelectorAll(".star-answer-input").forEach((ta) => {
          const ans = ta.value.trim();
          if (ans) {
            qaPairs.push({ question: ta.dataset.question || "", answer: ans });
          }
        });
        const selectedMode =
          document.querySelector('input[name="starPolishMode"]:checked')?.value || "professional";
        requestStarRewrite(qaPairs, selectedMode);
      });
    }

    if (skipBtn) {
      skipBtn.addEventListener("click", () => {
        const profRadio = document.getElementById("starModeProfessional");
        if (profRadio) profRadio.checked = true;
        requestStarRewrite([], "professional");
      });
    }

    if (backBtn) {
      backBtn.addEventListener("click", () => {
        clearError();
        setModalView("step1");
      });
    }
  };
})();
