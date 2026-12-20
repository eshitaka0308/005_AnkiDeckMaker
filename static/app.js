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
const CSV_FIELDS = Object.keys(FIELD_LABELS);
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

function renderCsvTable(tableId, rows, editable = false) {
  const table = document.querySelector(`#${tableId}`);
  table.replaceChildren();
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const field of CSV_FIELDS) {
    const header = document.createElement("th");
    header.scope = "col";
    header.textContent = FIELD_LABELS[field];
    headerRow.append(header);
  }
  head.append(headerRow);
  const body = document.createElement("tbody");
  if (!rows.length) {
    const emptyRow = document.createElement("tr");
    const emptyCell = document.createElement("td");
    emptyCell.colSpan = CSV_FIELDS.length;
    emptyCell.textContent = "表示するデータがありません。";
    emptyRow.append(emptyCell);
    body.append(emptyRow);
  } else {
    for (const row of rows) {
      const tableRow = document.createElement("tr");
      for (const field of CSV_FIELDS) {
        const cell = document.createElement("td");
        if (editable) {
          const input = document.createElement("input");
          input.type = "text";
          input.value = row[field] || "";
          input.dataset.field = field;
          input.setAttribute("aria-label", FIELD_LABELS[field]);
          cell.append(input);
        } else {
          cell.textContent = row[field] || "";
        }
        tableRow.append(cell);
      }
      body.append(tableRow);
    }
  }
  table.append(head, body);
}

function resetGeneratedCsv() {
  renderCsvTable("generated-table", []);
  setStatus("gemini-status", "");
}

function serializeRows(rows) {
  const escapeCell = (value) => {
    const text = String(value ?? "");
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  return [
    CSV_FIELDS.map(escapeCell).join(","),
    ...rows.map((row) => CSV_FIELDS.map((field) => escapeCell(row[field])).join(",")),
  ].join("\r\n");
}

function readGeneratedRows() {
  return [...document.querySelectorAll("#generated-table tbody tr")]
    .filter((row) => row.querySelector("input"))
    .map((row) => Object.fromEntries(
      [...row.querySelectorAll("input")].map((input) => [input.dataset.field, input.value]),
    ));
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
  renderCsvTable("csv-table", []);
  document.querySelector("#download-csv").hidden = true;
  resetGeneratedCsv();
});

document.querySelector("#ocr-photo").addEventListener("change", () => {
  document.querySelector("#ocr-content").value = "";
  document.querySelector("#ocr-alternate-content").value = "";
  document.querySelector("#ocr-progress").hidden = true;
  resetGeneratedCsv();
});

document.querySelector("#load-csv").addEventListener("click", async () => {
  const filename = document.querySelector("#csv-file").value;
  if (!filename) return setStatus("csv-file-status", "読み込むCSVを選択してください。", true);
  try {
    const result = await requestJson(`/api/csv?file=${encodeURIComponent(filename)}`);
    loadedCsvFile = result.file;
    renderCsvTable("csv-table", result.rows);
    const download = document.querySelector("#download-csv");
    download.href = `/download/csv?file=${encodeURIComponent(result.file)}`;
    download.download = result.file;
    download.hidden = false;
    resetGeneratedCsv();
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
    document.querySelector("#ocr-alternate-content").value = result.alternate_text || "";
    resetGeneratedCsv();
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

document.querySelector("#create-gemini-csv").addEventListener("click", async () => {
  if (!selectedCsvIsLoaded()) return;
  const photo = document.querySelector("#ocr-photo").value;
  const ocrText = document.querySelector("#ocr-content").value;
  if (!photo) return setStatus("gemini-status", "Geminiに渡す写真を選択してください。", true);
  if (!ocrText.trim()) return setStatus("gemini-status", "先にローカルOCRを実行してください。", true);

  const button = document.querySelector("#create-gemini-csv");
  button.disabled = true;
  setStatus("gemini-status", "画像とOCR結果をGeminiへ送信しています…");
  try {
    const result = await requestJson("/api/gemini/csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedCsvFile,
        photo,
        ocr_text: ocrText,
        alternate_ocr_text: document.querySelector("#ocr-alternate-content").value,
      }),
    });
    renderCsvTable("generated-table", result.rows, true);
    setStatus("gemini-status", `${result.rows.length}件を作成しました。画像と照合して表を確認してください。`);
  } catch (error) {
    setStatus("gemini-status", error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#merge-save-csv").addEventListener("click", async () => {
  if (!selectedCsvIsLoaded()) return;
  const rows = readGeneratedRows();
  if (!rows.length) return setStatus("csv-status", "先にGeminiでCSVを作成してください。", true);
  try {
    const result = await requestJson("/api/csv/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: loadedCsvFile, content: serializeRows(rows) }),
    });
    renderCsvTable("csv-table", result.rows);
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
