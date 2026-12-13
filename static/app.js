const FIELD_LABELS = {
  lesson: "Lesson",
  word_number: "単語番号",
  english_word: "英単語",
  part_of_speech: "品詞",
  meaning: "和訳",
  english_example: "英語例文",
  japanese_translation: "英語例文の和訳",
  page_number: "ページ番号",
};
const DEFAULT_PRESET = {
  name: "標準",
  deck_name: "New Treasure Vocabulary",
  front_fields: ["english_word"],
  back_fields: ["part_of_speech", "meaning", "english_example", "japanese_translation"],
  extra_fields: ["lesson", "word_number", "page_number"],
};

const camera = document.querySelector("#camera");
const canvas = document.querySelector("#capture-canvas");
let cameraStream = null;
let presets = [];
let loadedCsvFile = "";
let mappingReport = null;
let mappedContent = "";

async function requestJson(url, options = {}) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    if (error instanceof TypeError && error.message === "Failed to fetch") {
      throw new Error("アプリのサーバーに接続できません。ターミナルで「python app.py」を実行し、起動したままにしてください。");
    }
    throw error;
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function setStatus(id, message, isError = false) {
  const element = document.querySelector(`#${id}`);
  element.textContent = message;
  element.classList.toggle("error", isError);
}

async function uploadPhoto(blob, filename) {
  const form = new FormData();
  form.append("photo", blob, filename);
  await requestJson("/api/photos", { method: "POST", body: form });
}

async function refreshPhotos() {
  const photos = await requestJson("/api/photos");
  const list = document.querySelector("#photo-list");
  const select = document.querySelector("#ocr-photo");
  list.replaceChildren();
  select.replaceChildren(new Option("写真を選択", ""));
  for (const photo of photos) {
    const card = document.createElement("div");
    card.className = "photo-card";
    const image = document.createElement("img");
    image.src = photo.url;
    image.alt = photo.name;
    const name = document.createElement("span");
    name.textContent = photo.name;
    card.append(image, name);
    list.append(card);
    select.add(new Option(photo.name, photo.name));
  }
  if (!photos.length) list.textContent = "まだ写真がありません。";
}

async function refreshCsvFiles() {
  const result = await requestJson("/api/csv-files");
  const select = document.querySelector("#csv-file");
  select.replaceChildren(new Option("CSVを選択", ""));
  result.files.forEach((filename) => select.add(new Option(filename, filename)));
  if (result.default) select.value = result.default;
  else if (result.files.length) select.value = result.files[0];
  if (!result.files.length) {
    setStatus("csv-file-status", "保存済みCSVがありません。Data/CSV にCSVを用意してください。", true);
  }
}

function resetMapping() {
  mappingReport = null;
  mappedContent = "";
  document.querySelector("#mapping-report").hidden = true;
  document.querySelector("#prompt-details").hidden = true;
  document.querySelector("#corrected-content").value = "";
  setStatus("mapping-status", "");
}

function selectedCsvIsLoaded() {
  const selectedFile = document.querySelector("#csv-file").value;
  if (!selectedFile) {
    setStatus("csv-status", "先に保存済みCSVを選択してください。", true);
    return false;
  }
  if (selectedFile !== loadedCsvFile) {
    setStatus("csv-status", "選択したCSVの「読み込む」ボタンを押してください。", true);
    return false;
  }
  return true;
}

document.querySelector("#csv-file").addEventListener("change", () => {
  loadedCsvFile = "";
  document.querySelector("#csv-content").value = "";
  document.querySelector("#download-csv").hidden = true;
  resetMapping();
});

document.querySelector("#ocr-photo").addEventListener("change", () => {
  document.querySelector("#ocr-content").value = "";
  document.querySelector("#ocr-progress").hidden = true;
  resetMapping();
});

document.querySelector("#load-csv").addEventListener("click", async () => {
  const filename = document.querySelector("#csv-file").value;
  if (!filename) return setStatus("csv-file-status", "読み込むCSVを選択してください。", true);
  try {
    const result = await requestJson(`/api/csv?file=${encodeURIComponent(filename)}`);
    loadedCsvFile = result.file;
    document.querySelector("#csv-content").value = result.content;
    const download = document.querySelector("#download-csv");
    download.href = `/download/csv?file=${encodeURIComponent(result.file)}`;
    download.download = result.file;
    download.hidden = false;
    resetMapping();
    setStatus("csv-file-status", `${result.file} を読み込みました。`);
    setStatus("csv-status", "");
  } catch (error) {
    setStatus("csv-file-status", error.message, true);
  }
});

async function startCamera() {
  cameraStream?.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  camera.srcObject = null;
  document.querySelector("#take-photo").disabled = true;
  document.querySelector("#stop-camera").disabled = true;
  setStatus("photo-status", "カメラを起動しています…");

  const resolution = document.querySelector("#camera-resolution").value;
  const videoConstraints = { facingMode: { ideal: "environment" } };
  if (resolution !== "auto") {
    const [width, height] = resolution.split("x").map(Number);
    videoConstraints.width = { ideal: width };
    videoConstraints.height = { ideal: height };
  }

  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({
      video: videoConstraints,
      audio: false,
    });
    camera.srcObject = cameraStream;
    const settings = cameraStream.getVideoTracks()[0]?.getSettings();
    const actualResolution = settings?.width && settings?.height
      ? `${settings.width} × ${settings.height}`
      : "不明";
    document.querySelector("#take-photo").disabled = false;
    document.querySelector("#stop-camera").disabled = false;
    setStatus("photo-status", `カメラを起動しました（実際の解像度: ${actualResolution}）。`);
  } catch (error) {
    setStatus("photo-status", `カメラを起動できません: ${error.message}`, true);
  }
}

document.querySelector("#start-camera").addEventListener("click", startCamera);

document.querySelector("#camera-resolution").addEventListener("change", () => {
  if (cameraStream) startCamera();
});

document.querySelector("#stop-camera").addEventListener("click", () => {
  cameraStream?.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  camera.srcObject = null;
  document.querySelector("#take-photo").disabled = true;
  document.querySelector("#stop-camera").disabled = true;
});

document.querySelector("#take-photo").addEventListener("click", async () => {
  if (!camera.videoWidth) return;
  canvas.width = camera.videoWidth;
  canvas.height = camera.videoHeight;
  canvas.getContext("2d").drawImage(camera, 0, 0);
  canvas.toBlob(async (blob) => {
    try {
      await uploadPhoto(blob, "capture.jpg");
      await refreshPhotos();
      setStatus("photo-status", "Data/Photo に写真を保存しました。");
    } catch (error) {
      setStatus("photo-status", error.message, true);
    }
  }, "image/jpeg", 0.94);
});

document.querySelector("#photo-upload").addEventListener("change", async (event) => {
  try {
    for (const file of event.target.files) await uploadPhoto(file, file.name);
    await refreshPhotos();
    setStatus("photo-status", `${event.target.files.length} 件の画像を保存しました。`);
    event.target.value = "";
  } catch (error) {
    setStatus("photo-status", error.message, true);
  }
});

document.querySelector("#refresh-photos").addEventListener("click", () => {
  refreshPhotos().catch((error) => setStatus("photo-status", error.message, true));
});

document.querySelector("#run-ocr").addEventListener("click", async () => {
  const filename = document.querySelector("#ocr-photo").value;
  if (!filename) return setStatus("csv-status", "OCRする写真を選択してください。", true);
  if (!selectedCsvIsLoaded()) return;
  const button = document.querySelector("#run-ocr");
  const progress = document.querySelector("#ocr-progress");
  const progressText = document.querySelector("#ocr-progress-text");
  const progressBar = document.querySelector("#ocr-progress-bar");
  const stages = [
    { after: 0, percent: 5, label: "準備" },
    { after: 800, percent: 20, label: "画像前処理" },
    { after: 2000, percent: 45, label: "文字認識" },
    { after: 5000, percent: 70, label: "文字認識" },
    { after: 10000, percent: 85, label: "結果整理" },
    { after: 20000, percent: 90, label: "認識継続" },
  ];
  const startedAt = performance.now();
  let currentPercent = 0;
  const updateProgress = () => {
    const elapsed = performance.now() - startedAt;
    const stage = stages.filter((item) => elapsed >= item.after).at(-1);
    currentPercent = stage.percent;
    progressBar.value = currentPercent;
    progressText.textContent = `OCRを実行中です（${stage.label}・推定 ${currentPercent}%）`;
  };
  progress.hidden = false;
  updateProgress();
  const progressTimer = setInterval(updateProgress, 250);
  button.disabled = true;
  setStatus("csv-status", "");
  try {
    const result = await requestJson(`/api/ocr/${encodeURIComponent(filename)}`, { method: "POST" });
    document.querySelector("#ocr-content").value = result.text;
    resetMapping();
    currentPercent = 100;
    progressBar.value = currentPercent;
    progressText.textContent = "OCR完了（100%）";
    if (!result.text.trim()) {
      setStatus("csv-status", result.warning || "文字を読み取れませんでした。写真を確認してください。", true);
    } else {
      setStatus("csv-status", `OCRが完了しました（${result.text.trim().length}文字）。読み取り結果を確認してください。`);
    }
  } catch (error) {
    progressText.textContent = `OCRを中断しました（推定 ${currentPercent}%）`;
    setStatus("csv-status", error.message, true);
  } finally {
    clearInterval(progressTimer);
    button.disabled = false;
  }
});

document.querySelector("#map-ocr").addEventListener("click", async () => {
  if (!selectedCsvIsLoaded()) return;
  const ocrText = document.querySelector("#ocr-content").value;
  if (!ocrText.trim()) return setStatus("mapping-status", "先にOCRを実行してください。", true);
  try {
    const result = await requestJson("/api/csv/map", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: loadedCsvFile, ocr_text: ocrText }),
    });
    mappingReport = result.report;
    mappedContent = result.content;
    document.querySelector("#corrected-content").value = result.content;
    const details = [];
    if (Object.keys(result.report.field_map).length) {
      details.push("列対応: " + Object.entries(result.report.field_map)
        .map(([field, source]) => `${source} → ${FIELD_LABELS[field]}`).join("、"));
    }
    details.push(`読み取り行: ${result.report.row_count} / マージ可能: ${result.report.mergeable_rows}`);
    if (result.report.unmapped_headers.length) {
      details.push(`未対応列: ${result.report.unmapped_headers.join("、")}`);
    }
    if (result.report.warnings.length) details.push(...result.report.warnings);
    const reportElement = document.querySelector("#mapping-report");
    reportElement.textContent = details.join("\n");
    reportElement.hidden = false;
    setStatus(
      "mapping-status",
      result.report.warnings.length
        ? "自動マッピングに不足があります。プロンプトで補正してください。"
        : "マッピングしました。内容を確認してください。",
      result.report.warnings.length > 0,
    );
  } catch (error) {
    setStatus("mapping-status", error.message, true);
  }
});

document.querySelector("#show-prompt").addEventListener("click", async () => {
  if (!selectedCsvIsLoaded()) return;
  if (!mappingReport) return setStatus("mapping-status", "先にOCR結果をCSVへマッピングしてください。", true);
  const photo = document.querySelector("#ocr-photo").value;
  if (!photo) return setStatus("mapping-status", "プロンプトに含める写真を選択してください。", true);
  try {
    const result = await requestJson("/api/prompt", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedCsvFile,
        photo,
        ocr_text: document.querySelector("#ocr-content").value,
        mapping_report: mappingReport,
        mapped_content: mappedContent,
      }),
    });
    document.querySelector("#prompt-content").textContent = result.content;
    document.querySelector("#prompt-details").hidden = false;
    document.querySelector("#prompt-details").open = true;
  } catch (error) {
    setStatus("mapping-status", error.message, true);
  }
});

document.querySelector("#merge-save-csv").addEventListener("click", async () => {
  if (!selectedCsvIsLoaded()) return;
  const content = document.querySelector("#corrected-content").value;
  try {
    const result = await requestJson("/api/csv/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: loadedCsvFile, content }),
    });
    document.querySelector("#csv-content").value = result.content;
    const { added, updated, unchanged } = result.counts;
    setStatus(
      "csv-status",
      `${result.file} を保存しました（新規 ${added} 件・更新 ${updated} 件・変更なし ${unchanged} 件）。`,
    );
  } catch (error) {
    setStatus("csv-status", error.message, true);
  }
});

function renderFieldChecks(containerId, selectedFields) {
  const container = document.querySelector(`#${containerId}`);
  container.replaceChildren();
  for (const [field, label] of Object.entries(FIELD_LABELS)) {
    const wrapper = document.createElement("label");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = field;
    checkbox.checked = selectedFields.includes(field);
    const text = document.createElement("span");
    text.textContent = label;
    wrapper.append(checkbox, text);
    container.append(wrapper);
  }
}

function readFieldChecks(containerId) {
  return [...document.querySelectorAll(`#${containerId} input:checked`)].map((input) => input.value);
}

function applyPreset(preset) {
  document.querySelector("#preset-name").value = preset.name;
  document.querySelector("#deck-name").value = preset.deck_name;
  renderFieldChecks("front-fields", preset.front_fields);
  renderFieldChecks("back-fields", preset.back_fields);
  renderFieldChecks("extra-fields", preset.extra_fields);
}

async function loadPresets(selectedName) {
  const result = await requestJson("/api/presets");
  presets = result.presets;
  if (!presets.length) presets = [DEFAULT_PRESET];
  const select = document.querySelector("#preset-select");
  select.replaceChildren();
  presets.forEach((preset) => select.add(new Option(preset.name, preset.name)));
  const selected = presets.find((preset) => preset.name === selectedName) || presets[0];
  select.value = selected.name;
  applyPreset(selected);
}

document.querySelector("#preset-select").addEventListener("change", (event) => {
  const preset = presets.find((item) => item.name === event.target.value);
  if (preset) applyPreset(preset);
});

document.querySelector("#save-preset").addEventListener("click", async () => {
  const preset = {
    name: document.querySelector("#preset-name").value,
    deck_name: document.querySelector("#deck-name").value,
    front_fields: readFieldChecks("front-fields"),
    back_fields: readFieldChecks("back-fields"),
    extra_fields: readFieldChecks("extra-fields"),
  };
  try {
    const result = await requestJson("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(preset),
    });
    presets = result.presets;
    await loadPresets(preset.name);
    setStatus("anki-status", `プリセット「${preset.name}」を保存しました。`);
  } catch (error) {
    setStatus("anki-status", error.message, true);
  }
});

document.querySelector("#create-anki").addEventListener("click", async () => {
  const preset = {
    name: document.querySelector("#preset-name").value,
    deck_name: document.querySelector("#deck-name").value,
    front_fields: readFieldChecks("front-fields"),
    back_fields: readFieldChecks("back-fields"),
    extra_fields: readFieldChecks("extra-fields"),
  };
  try {
    const result = await requestJson("/api/anki", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset, csv_file: document.querySelector("#csv-file").value || undefined }),
    });
    const link = document.querySelector("#anki-download");
    link.href = result.url;
    link.download = result.filename;
    link.hidden = false;
    setStatus("anki-status", `Data/Anki/${result.filename} を作成しました。`);
  } catch (error) {
    setStatus("anki-status", error.message, true);
  }
});

async function initialize() {
  await Promise.all([refreshPhotos(), refreshCsvFiles(), loadPresets()]);
}

initialize().catch((error) => {
  setStatus("photo-status", error.message, true);
  setStatus("csv-file-status", error.message, true);
  setStatus("anki-status", error.message, true);
});
