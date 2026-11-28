"use strict";

const token = document.querySelector('meta[name="review-token"]').content;
const ids = [
  "progressText", "progressBar", "progressDetail", "videoFilter", "statusFilter", "queue", "emptyState", "editor",
  "sampleReason", "segmentTitle", "segmentMeta", "statusBadge", "waveform", "clipCurrent", "clipDuration", "audio",
  "sourceDetails", "sourceVideo", "suggestionPanel", "suggestedText", "suggestionCoverage", "useSuggestion",
  "decision", "speakerRole", "languageType", "overlap", "startTime", "endTime",
  "transcript", "terms", "notes", "saveStatus", "previousButton", "saveButton", "saveNextButton"
];
const el = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
const state = { samples: [], progress: null, current: null, dirty: false, saving: false };
const decisionText = { unsure: "存疑", keep: "已保留", edit: "改边界", drop: "已弃用" };
const splitText = { train: "训练", dev: "验证", test: "测试", unassigned: "未分配" };

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "X-Review-Token": token, "Content-Type": "application/json", ...(options.headers || {}) }
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || `请求失败（${response.status}）`);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function mediaUrl(kind, id) {
  return `/media/${kind}?id=${encodeURIComponent(id)}&token=${encodeURIComponent(token)}`;
}

function formatTime(milliseconds) {
  const seconds = Math.max(0, milliseconds / 1000);
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${(seconds - minutes * 60).toFixed(1).padStart(4, "0")}`;
}

function shortId(videoId) {
  return videoId.replace(/^video_/, "视频 ");
}

function isReviewed(sample) {
  return Boolean(sample.annotation_record);
}

function visibleSamples() {
  const video = el.videoFilter.value;
  const status = el.statusFilter.value;
  return state.samples.filter(sample => {
    if (video !== "all" && sample.video_id !== video) return false;
    if (status === "all") return true;
    if (status === "unreviewed") return !isReviewed(sample);
    return isReviewed(sample) && sample.annotation_record.annotation.decision === status;
  });
}

function setMessage(text, kind = "") {
  el.saveStatus.textContent = text;
  el.saveStatus.className = kind;
}

function renderProgress() {
  if (!state.progress) return;
  const progress = state.progress;
  el.progressText.textContent = `${progress.reviewed} / ${progress.total}`;
  el.progressBar.max = Math.max(1, progress.total);
  el.progressBar.value = progress.reviewed;
  el.progressDetail.textContent = `还剩 ${progress.remaining} 条；保留 ${progress.decisions.keep}，改边界 ${progress.decisions.edit}，弃用 ${progress.decisions.drop}，存疑 ${progress.decisions.unsure}`;
}

function renderQueue() {
  el.queue.replaceChildren();
  const samples = visibleSamples();
  if (!samples.length) {
    const empty = document.createElement("p");
    empty.className = "empty-queue";
    empty.textContent = "当前筛选下没有片段。可以切换视频或状态继续校对。";
    el.queue.append(empty);
    return;
  }
  for (const sample of samples) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "queue-item";
    button.setAttribute("role", "listitem");
    button.dataset.segmentId = sample.segment_id;
    if (state.current?.segment_id === sample.segment_id) button.classList.add("active");
    const annotation = sample.annotation_record?.annotation;
    if (annotation) button.classList.add("reviewed", annotation.decision);

    const top = document.createElement("div");
    top.className = "queue-top";
    const reason = document.createElement("span");
    reason.textContent = annotation ? decisionText[annotation.decision] : sample.sample_reason;
    const time = document.createElement("span");
    time.className = "queue-time";
    time.textContent = formatTime(sample.start_ms);
    top.append(reason, time);

    const meta = document.createElement("div");
    meta.className = "queue-meta";
    meta.textContent = `${shortId(sample.video_id)} · ${splitText[sample.split] || sample.split} · ${((sample.end_ms - sample.start_ms) / 1000).toFixed(1)} 秒`;
    button.append(top, meta);
    button.addEventListener("click", () => selectSegment(sample.segment_id));
    el.queue.append(button);
  }
}

function currentAnnotation() {
  return state.current?.annotation_record?.annotation || null;
}

function selectSegment(segmentId, force = false) {
  const sample = state.samples.find(item => item.segment_id === segmentId);
  if (!sample) return;
  if (!force && state.dirty && !window.confirm("当前片段有未保存修改。切换后将丢失这些修改，是否继续？")) return;
  state.current = sample;
  const annotation = currentAnnotation();
  el.emptyState.hidden = true;
  el.editor.hidden = false;
  el.sampleReason.textContent = `${sample.sample_reason} · ${splitText[sample.split] || sample.split}`;
  el.segmentTitle.textContent = shortId(sample.video_id);
  el.segmentMeta.textContent = `${sample.segment_id} · ${formatTime(sample.start_ms)} — ${formatTime(sample.end_ms)}`;
  el.statusBadge.textContent = annotation ? decisionText[annotation.decision] : "未校对";
  el.statusBadge.className = `status-badge ${annotation?.decision || ""}`;
  el.decision.value = annotation?.decision || "unsure";
  el.speakerRole.value = annotation?.speaker_role || "unknown";
  el.languageType.value = annotation?.language_type || "unknown";
  el.overlap.value = annotation?.overlap === true ? "true" : annotation?.overlap === false ? "false" : "";
  el.startTime.value = (annotation?.start_ms ?? sample.start_ms) / 1000;
  el.endTime.value = (annotation?.end_ms ?? sample.end_ms) / 1000;
  el.startTime.max = sample.source_wav_duration_s;
  el.endTime.max = sample.source_wav_duration_s;
  el.transcript.value = annotation?.transcript || "";
  el.terms.value = annotation?.terms?.join(", ") || "";
  el.notes.value = annotation?.notes || "";
  el.clipDuration.textContent = formatTime(sample.clip_duration_s * 1000);
  el.audio.src = mediaUrl("segment", sample.segment_id);
  el.audio.load();
  el.sourceDetails.open = false;
  el.sourceVideo.removeAttribute("src");
  el.sourceVideo.load();
  const suggestion = sample.suggested_transcript || "";
  el.suggestionPanel.hidden = !suggestion;
  el.suggestedText.value = suggestion;
  el.suggestionCoverage.textContent = suggestion
    ? `文稿时间覆盖约 ${Math.round((sample.suggestion_overlap_ratio || 0) * 100)}%；${sample.suggestion_status === "partial" ? "只匹配到部分文字，请重点检查边界。" : "仍需逐句核对。"}`
    : "";
  state.dirty = false;
  setMessage(annotation ? `已保存版本 ${sample.annotation_record.revision}` : "尚未校对");
  renderQueue();
  drawWaveform();
}

function markDirty() {
  state.dirty = true;
  setMessage("有未保存修改");
}

function drawWaveform() {
  const sample = state.current;
  if (!sample) return;
  const canvas = el.waveform;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  const context = canvas.getContext("2d");
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  const peaks = sample.waveform || [];
  if (!peaks.length) return;
  const slot = width / peaks.length;
  const played = el.audio.duration ? el.audio.currentTime / el.audio.duration : 0;
  context.strokeStyle = "#315760";
  context.beginPath();
  context.moveTo(0, height / 2);
  context.lineTo(width, height / 2);
  context.stroke();
  peaks.forEach((peak, index) => {
    const fraction = index / peaks.length;
    context.fillStyle = fraction <= played ? "#e1a44d" : "#70cec8";
    const barHeight = Math.max(2, peak * (height - 18));
    context.fillRect(index * slot + slot * 0.18, (height - barHeight) / 2, Math.max(1, slot * 0.64), barHeight);
  });
}

function moveSelection(offset) {
  const samples = visibleSamples();
  if (!samples.length) return;
  const index = samples.findIndex(sample => sample.segment_id === state.current?.segment_id);
  const nextIndex = index < 0 ? 0 : Math.max(0, Math.min(samples.length - 1, index + offset));
  selectSegment(samples[nextIndex].segment_id);
}

async function saveCurrent(goNext) {
  if (!state.current || state.saving) return;
  const startSeconds = Number(el.startTime.value);
  const endSeconds = Number(el.endTime.value);
  if (!Number.isFinite(startSeconds) || !Number.isFinite(endSeconds) || startSeconds < 0 || endSeconds <= startSeconds) {
    setMessage("结束时间必须大于开始时间，且开始时间不能为负数。", "error");
    return;
  }
  if (["keep", "edit"].includes(el.decision.value) && !el.transcript.value.trim()) {
    setMessage("保留或修改边界时，需要填写逐字稿；无法判断可改为“存疑”或“弃用”。", "error");
    el.transcript.focus();
    return;
  }
  const payload = {
    segment_id: state.current.segment_id,
    expected_revision: state.current.annotation_record?.revision || 0,
    decision: el.decision.value,
    start_ms: Math.round(startSeconds * 1000),
    end_ms: Math.round(endSeconds * 1000),
    speaker_role: el.speakerRole.value,
    language_type: el.languageType.value,
    transcript: el.transcript.value,
    overlap: el.overlap.value === "" ? null : el.overlap.value === "true",
    terms: el.terms.value.split(/[,，]/).map(term => term.trim()).filter(Boolean),
    notes: el.notes.value
  };
  state.saving = true;
  el.saveButton.disabled = true;
  el.saveNextButton.disabled = true;
  setMessage("正在写入本机校对记录…");
  try {
    const result = await api("/api/annotation", { method: "POST", body: JSON.stringify(payload) });
    state.current.annotation_record = result.record;
    state.progress = result.progress;
    state.dirty = false;
    el.statusBadge.textContent = decisionText[result.record.annotation.decision];
    el.statusBadge.className = `status-badge ${result.record.annotation.decision}`;
    renderProgress();
    renderQueue();
    setMessage(`已保存版本 ${result.record.revision}`, "saved");
    if (goNext) {
      const samples = visibleSamples();
      if (samples.length) {
        const index = samples.findIndex(sample => sample.segment_id === state.current.segment_id);
        const next = index >= 0 && index + 1 < samples.length ? samples[index + 1] : samples[0];
        if (next.segment_id !== state.current.segment_id) selectSegment(next.segment_id, true);
        else setMessage("当前筛选下已没有下一条。", "saved");
      } else {
        setMessage("当前筛选下的片段已全部处理。", "saved");
      }
    }
  } catch (error) {
    if (error.status === 409) {
      setMessage("这条记录在另一窗口已更新。请重新载入该片段，再基于最新版本修改。", "error");
      if (error.data?.current) state.current.annotation_record = error.data.current;
    } else {
      setMessage(error.message || "保存失败，请检查输入。", "error");
    }
  } finally {
    state.saving = false;
    el.saveButton.disabled = false;
    el.saveNextButton.disabled = false;
  }
}

async function loadState() {
  const data = await api("/api/state");
  state.samples = data.samples;
  state.progress = data.progress;
  const videos = [...new Set(state.samples.map(sample => sample.video_id))].sort();
  for (const video of videos) {
    const option = document.createElement("option");
    option.value = video;
    option.textContent = shortId(video);
    el.videoFilter.append(option);
  }
  renderProgress();
  const first = state.samples.find(sample => !isReviewed(sample)) || state.samples[0];
  if (first) selectSegment(first.segment_id, true);
  else {
    el.emptyState.hidden = false;
    el.editor.hidden = true;
    renderQueue();
  }
}

for (const id of ["decision", "speakerRole", "languageType", "overlap", "transcript", "terms", "notes"]) {
  el[id].addEventListener("input", markDirty);
}
for (const id of ["startTime", "endTime"]) {
  el[id].addEventListener("input", () => {
    if (!state.current) return;
    const start = Math.round(Number(el.startTime.value) * 1000);
    const end = Math.round(Number(el.endTime.value) * 1000);
    if ((start !== state.current.start_ms || end !== state.current.end_ms) && el.decision.value === "keep") {
      el.decision.value = "edit";
    }
    markDirty();
  });
}

el.useSuggestion.addEventListener("click", () => {
  if (!state.current?.suggested_transcript) return;
  if (el.transcript.value.trim() && !window.confirm("用软件文稿替换当前逐字稿？已有修改将被覆盖。")) return;
  el.transcript.value = state.current.suggested_transcript;
  markDirty();
  el.transcript.focus();
});
el.videoFilter.addEventListener("change", () => {
  renderQueue();
  const first = visibleSamples()[0];
  if (first) selectSegment(first.segment_id);
});
el.statusFilter.addEventListener("change", () => {
  renderQueue();
  const first = visibleSamples()[0];
  if (first) selectSegment(first.segment_id);
});
el.previousButton.addEventListener("click", () => moveSelection(-1));
el.saveButton.addEventListener("click", () => saveCurrent(false));
el.saveNextButton.addEventListener("click", () => saveCurrent(true));
el.audio.addEventListener("timeupdate", () => {
  el.clipCurrent.textContent = formatTime(el.audio.currentTime * 1000);
  drawWaveform();
});
el.audio.addEventListener("loadedmetadata", drawWaveform);
el.audio.addEventListener("seeked", drawWaveform);
el.waveform.addEventListener("click", event => {
  if (!el.audio.duration) return;
  const bounds = el.waveform.getBoundingClientRect();
  el.audio.currentTime = Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)) * el.audio.duration;
});
el.waveform.addEventListener("keydown", event => {
  if (event.key === " " || event.key === "Enter") {
    event.preventDefault();
    if (el.audio.paused) el.audio.play(); else el.audio.pause();
  }
});
el.sourceDetails.addEventListener("toggle", () => {
  if (!el.sourceDetails.open || !state.current) return;
  if (!el.sourceVideo.src) {
    el.sourceVideo.src = mediaUrl("video", state.current.video_id);
  }
  el.sourceVideo.onloadedmetadata = () => {
    const offset = state.current.source_audio_start_time_s || 0;
    el.sourceVideo.currentTime = offset + Number(el.startTime.value);
  };
});
window.addEventListener("resize", drawWaveform);
window.addEventListener("beforeunload", event => {
  if (!state.dirty) return;
  event.preventDefault();
  event.returnValue = "";
});
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    saveCurrent(true);
    return;
  }
  const tag = event.target.tagName;
  const editing = ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(tag);
  if (!editing && event.key === " ") {
    event.preventDefault();
    if (el.audio.paused) el.audio.play(); else el.audio.pause();
  }
  if (event.altKey && event.key === "ArrowLeft") { event.preventDefault(); moveSelection(-1); }
  if (event.altKey && event.key === "ArrowRight") { event.preventDefault(); moveSelection(1); }
});

loadState().catch(error => {
  el.progressDetail.textContent = "无法读取抽检批次";
  setMessage(error.message, "error");
  const message = document.createElement("p");
  message.textContent = `加载失败：${error.message}`;
  el.queue.replaceChildren(message);
});
