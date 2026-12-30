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
  front_fields: ["meaning"],
  back_fields: ["part_of_speech", "meaning", "english_example", "japanese_translation"],
  extra_fields: ["lesson", "word_number", "page_number"],
};

let presets = [];
let loadedCsvFile = "";
let ocrPhotos = [];
let googleLoadedCsvFile = "";
let googlePickerSessionId = "";
let googlePhotosConfigured = false;
let googlePhotosConnected = false;
let loadedApkgFile = "";
let apkgDeckNames = [];
let loadedAddApkgFile = "";
let loadedAddCsvFile = "";
let addApkgDeckNames = [];
let addApkgDeckCounts = {};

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
  if (!element) return;
  element.textContent = message;
  element.classList.toggle("error", isError);
}

async function uploadPhoto(blob, filename) {
  const form = new FormData();
  form.append("photo", blob, filename);
  await requestJson("/api/photos", { method: "POST", body: form });
}

async function refreshPhotos() {
  ocrPhotos = await requestJson("/api/photos");
  renderOcrPhotos();
}

function renderOcrPhotos() {
  const list = document.querySelector("#ocr-photo-list");
  const selectedPhotos = new Set(
    [...list.querySelectorAll("input:checked")].map((input) => input.value),
  );
  const sortOrder = document.querySelector("#ocr-photo-sort").value;
  const photos = [...ocrPhotos].sort((a, b) => {
    if (sortOrder.startsWith("name")) {
      const comparison = a.name.localeCompare(b.name, "ja", { numeric: true, sensitivity: "base" });
      return sortOrder === "name-asc" ? comparison : -comparison;
    }
    const comparison = a.modified - b.modified;
    return sortOrder === "modified-asc" ? comparison : -comparison;
  });
  list.replaceChildren();
  for (const photo of photos) {
    const row = document.createElement("div");
    row.className = "ocr-photo-row";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = photo.name;
    checkbox.id = `ocr-photo-${photo.name}`;
    checkbox.checked = selectedPhotos.has(photo.name);
    const label = document.createElement("label");
    label.htmlFor = checkbox.id;
    label.textContent = "選択";
    const link = document.createElement("a");
    link.href = photo.url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = photo.name;
    row.append(checkbox, label, link);
    list.append(row);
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

async function refreshGoogleCsvFiles() {
  const result = await requestJson("/api/csv-files");
  const select = document.querySelector("#google-csv-file");
  select.replaceChildren(new Option("CSVを選択", ""));
  result.files.forEach((filename) => select.add(new Option(filename, filename)));
  if (result.default) select.value = result.default;
  else if (result.files.length) select.value = result.files[0];
}

async function refreshGooglePhotosStatus() {
  const result = await requestJson("/api/google-photos/status");
  googlePhotosConfigured = result.configured;
  googlePhotosConnected = result.connected;
  document.querySelector("#google-photo-authorize").textContent =
    googlePhotosConnected ? "Google Photosに再接続" : "Google Photosに接続";
  setStatus(
    "google-photo-connection-status",
    result.error || (googlePhotosConnected
      ? "Google Photosに接続済みです。"
      : "Google Photosへ接続してください。"),
    !googlePhotosConfigured,
  );
  updateGooglePhotoControls();
  if (result.notice) setStatus("google-photo-status", result.notice);
}

async function refreshAddCsvFiles() {
  const result = await requestJson("/api/csv-files");
  const select = document.querySelector("#apkg-add-csv-file");
  select.replaceChildren(new Option("CSVを選択", ""));
  result.files.forEach((filename) => select.add(new Option(filename, filename)));
  if (result.default) select.value = result.default;
  else if (result.files.length) select.value = result.files[0];
  loadedAddCsvFile = select.value;
}

function renderCsvTable(tableId, rows, editable = false) {
  const table = document.querySelector(`#${tableId}`);
  if (tableId === "csv-table" || tableId === "google-csv-table") {
    renderLessonGroups(table, rows);
    return;
  }
  renderCsvTableContents(table, rows, editable);
}

function renderLessonGroups(container, rows) {
  container.replaceChildren();
  if (!rows.length) {
    const table = document.createElement("table");
    table.className = "data-table";
    renderCsvTableContents(table, rows);
    container.append(table);
    return;
  }

  const groups = new Map();
  for (const row of rows) {
    const lesson = String(row.lesson || "").trim() || "未設定";
    if (!groups.has(lesson)) groups.set(lesson, []);
    groups.get(lesson).push(row);
  }
  for (const [lesson, lessonRows] of groups) {
    const group = document.createElement("details");
    group.className = "csv-lesson-group";
    const summary = document.createElement("summary");
    summary.textContent = `Lesson: ${lesson}（${lessonRows.length}語）`;
    const table = document.createElement("table");
    table.className = "data-table";
    renderCsvTableContents(table, lessonRows);
    group.append(summary, table);
    container.append(group);
  }
}

function renderCsvTableContents(table, rows, editable = false) {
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

function readGeneratedRows(tableId = "generated-table") {
  return [...document.querySelectorAll(`#${tableId} tbody tr`)]
    .filter((row) => row.querySelector("input"))
    .map((row) => Object.fromEntries(
      [...row.querySelectorAll("input")].map((input) => [input.dataset.field, input.value]),
    ));
}

function resetGoogleGeneratedCsv() {
  renderCsvTable("google-generated-table", []);
  setStatus("google-csv-status", "");
}

function updateGooglePhotoControls() {
  const consentGiven = document.querySelector("#google-photo-consent").checked;
  document.querySelector("#google-photo-authorize").disabled =
    !googlePhotosConfigured || !consentGiven;
  document.querySelector("#google-photo-pick").disabled =
    !googlePhotosConfigured || !googlePhotosConnected || !consentGiven;
  const selectedFile = document.querySelector("#google-csv-file").value;
  const selectedPhotoCount = document.querySelectorAll("#google-picked-photos input:checked").length;
  document.querySelector("#google-photo-clear").disabled = !googlePickerSessionId;
  document.querySelector("#google-generate-csv").disabled =
    !googlePickerSessionId ||
    !selectedPhotoCount ||
    !consentGiven ||
    !googleLoadedCsvFile ||
    selectedFile !== googleLoadedCsvFile;
}

function renderGooglePickedPhotos(photos) {
  const container = document.querySelector("#google-picked-photos");
  container.replaceChildren();
  if (!photos.length) {
    container.textContent = "Google Photosから写真が選択されていません。";
    updateGooglePhotoControls();
    return;
  }
  photos.forEach((photo) => {
    const row = document.createElement("label");
    row.className = "google-picked-photo-row";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = true;
    checkbox.value = photo.id;
    checkbox.addEventListener("change", () => {
      resetGoogleGeneratedCsv();
      updateGooglePhotoControls();
    });
    const filename = document.createElement("span");
    filename.textContent = photo.name;
    row.append(checkbox, filename);
    container.append(row);
  });
  updateGooglePhotoControls();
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

document.querySelector("#ocr-photo-list").addEventListener("change", () => {
  document.querySelector("#ocr-content").value = "";
  document.querySelector("#ocr-alternate-content").value = "";
  document.querySelector("#ocr-progress").hidden = true;
  resetGeneratedCsv();
});

document.querySelector("#ocr-photo-sort").addEventListener("change", renderOcrPhotos);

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

document.querySelector("#run-ocr").addEventListener("click", async () => {
  const filenames = [...document.querySelectorAll("#ocr-photo-list input:checked")].map((input) => input.value);
  if (!filenames.length) return setStatus("csv-status", "OCRする写真を複数選択してください。", true);
  if (!selectedCsvIsLoaded()) return;
  const button = document.querySelector("#run-ocr");
  const progress = document.querySelector("#ocr-progress");
  const progressText = document.querySelector("#ocr-progress-text");
  const progressBar = document.querySelector("#ocr-progress-bar");
  const stages = [
    { after: 0, percent: 5, label: "向き判定・準備" },
    { after: 800, percent: 20, label: "画像前処理" },
    { after: 2000, percent: 45, label: "文字認識" },
    { after: 5000, percent: 70, label: "文字認識" },
    { after: 10000, percent: 85, label: "結果整理" },
    { after: 20000, percent: 90, label: "認識継続" },
  ];
  let currentPhotoIndex = 0;
  let currentPhotoStartedAt = performance.now();
  let currentPercent = 0;
  const updateProgress = () => {
    const elapsed = performance.now() - currentPhotoStartedAt;
    const stage = stages.filter((item) => elapsed >= item.after).at(-1);
    currentPercent = Math.min(
      99,
      ((currentPhotoIndex + stage.percent / 100) / filenames.length) * 100,
    );
    progressBar.value = currentPercent;
    const elapsedSeconds = Math.floor(elapsed / 1000);
    progressText.textContent =
      `写真 ${currentPhotoIndex + 1}/${filenames.length}（${filenames[currentPhotoIndex]}）を処理中です（${stage.label}・この写真の経過 ${elapsedSeconds}秒・全体推定 ${Math.floor(currentPercent)}%）`;
  };
  progress.hidden = false;
  updateProgress();
  const progressTimer = setInterval(updateProgress, 250);
  button.disabled = true;
  setStatus("csv-status", "");
  try {
    const results = [];
    for (const [index, filename] of filenames.entries()) {
      currentPhotoIndex = index;
      currentPhotoStartedAt = performance.now();
      updateProgress();
      results.push(await requestJson(`/api/ocr/${encodeURIComponent(filename)}`, { method: "POST" }));
    }
    document.querySelector("#ocr-content").value = results.map((result) => result.text).filter(Boolean).join("\n\n");
    document.querySelector("#ocr-alternate-content").value = results.map((result) => result.alternate_text || "").filter(Boolean).join("\n\n");
    const warnings = results.flatMap((result, index) =>
      result.warning ? [`${filenames[index]}: ${result.warning}`] : [],
    );
    resetGeneratedCsv();
    currentPercent = 100;
    progressBar.value = currentPercent;
    progressText.textContent = "OCR完了（100%）";
    const combinedText = document.querySelector("#ocr-content").value;
    if (!combinedText.trim()) {
      setStatus(
        "csv-status",
        warnings.join(" ") || "文字を読み取れませんでした。選択した写真を確認してください。",
        true,
      );
    } else {
      const completionMessage = `${filenames.length}件の写真でOCRが完了しました（${combinedText.trim().length}文字）。読み取り結果を確認してください。`;
      setStatus(
        "csv-status",
        warnings.length ? `${completionMessage} 注意: ${warnings.join(" ")}` : completionMessage,
      );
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
  const photos = [...document.querySelectorAll("#ocr-photo-list input:checked")].map((input) => input.value);
  if (!photos.length) return setStatus("gemini-status", "Geminiに渡す写真を選択してください。", true);

  const button = document.querySelector("#create-gemini-csv");
  button.disabled = true;
  setStatus("gemini-status", "前処理した画像をGeminiへ送信しています…");
  try {
    const result = await requestJson("/api/gemini/csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedCsvFile,
        photos,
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

function selectedGoogleCsvIsLoaded() {
  const selectedFile = document.querySelector("#google-csv-file").value;
  if (!selectedFile) {
    setStatus("google-csv-status", "保存済みCSVを選択してください。", true);
    return false;
  }
  if (selectedFile !== googleLoadedCsvFile) {
    setStatus("google-csv-status", "選択したCSVの「読み込む」ボタンを押してください。", true);
    return false;
  }
  return true;
}

function resetGooglePhotoSelection() {
  googlePickerSessionId = "";
  renderGooglePickedPhotos([]);
  resetGoogleGeneratedCsv();
  updateGooglePhotoControls();
}

async function clearGooglePhotoSelection() {
  if (!googlePickerSessionId) return;
  const sessionId = googlePickerSessionId;
  await requestJson(`/api/google-photos/picker-sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  resetGooglePhotoSelection();
}

document.querySelector("#google-photo-consent").addEventListener("change", () => {
  updateGooglePhotoControls();
});

document.querySelector("#google-photo-authorize").addEventListener("click", async () => {
  const button = document.querySelector("#google-photo-authorize");
  button.disabled = true;
  try {
    const result = await requestJson("/api/google-photos/oauth/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ consent: true }),
    });
    window.location.assign(result.authorization_url);
  } catch (error) {
    setStatus("google-photo-connection-status", error.message, true);
    updateGooglePhotoControls();
  }
});

document.querySelector("#google-photo-pick").addEventListener("click", async () => {
  const pickerWindow = window.open("about:blank", "_blank");
  if (!pickerWindow) {
    setStatus("google-photo-status", "Pickerを開けませんでした。ポップアップを許可してください。", true);
    return;
  }

  const button = document.querySelector("#google-photo-pick");
  button.disabled = true;
  let pickerSessionId = "";
  let selectionCompleted = false;
  try {
    if (googlePickerSessionId) await clearGooglePhotoSelection();
    const created = await requestJson("/api/google-photos/picker-sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ consent: true }),
    });
    pickerSessionId = created.session_id;
    googlePickerSessionId = created.session_id;
    pickerWindow.location.href = created.picker_uri;
    setStatus("google-photo-status", "別タブで写真を選択し、Pickerの完了ボタンを押してください。");

    const deadline = Date.now() + 10 * 60 * 1000;
    let pollDelay = 3000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, pollDelay));
      const state = await requestJson(
        `/api/google-photos/picker-sessions/${encodeURIComponent(pickerSessionId)}`,
      );
      pollDelay = state.poll_interval_ms || 3000;
      if (!state.ready) continue;

      const photos = state.photos || [];
      renderGooglePickedPhotos(photos);
      if (!photos.length) {
        await clearGooglePhotoSelection();
        setStatus("google-photo-status", "Pickerで写真が選択されませんでした。", true);
        selectionCompleted = true;
        return;
      }

      selectionCompleted = true;
      const skipped = state.skipped_videos || 0;
      setStatus(
        "google-photo-status",
        `${photos.length}枚の写真を選択しました。${skipped ? ` 動画など${skipped}件は対象外です。` : ""}`,
      );
      return;
    }
    throw new Error("写真選択がタイムアウトしました。Pickerを閉じて、もう一度お試しください。");
  } catch (error) {
    if (!pickerWindow.closed) pickerWindow.close();
    setStatus("google-photo-status", error.message, true);
  } finally {
    if (!selectionCompleted && pickerSessionId) {
      try {
        await clearGooglePhotoSelection();
      } catch (error) {
        console.warn("Google Photos Picker session cleanup failed:", error);
      }
    }
    button.disabled = false;
    updateGooglePhotoControls();
  }
});

document.querySelector("#google-photo-clear").addEventListener("click", async () => {
  const button = document.querySelector("#google-photo-clear");
  button.disabled = true;
  try {
    await clearGooglePhotoSelection();
    setStatus("google-photo-status", "Google Photosの選択を解除しました。");
  } catch (error) {
    setStatus("google-photo-status", error.message, true);
    updateGooglePhotoControls();
  }
});

document.querySelector("#google-csv-file").addEventListener("change", () => {
  googleLoadedCsvFile = "";
  document.querySelector("#google-download-csv").hidden = true;
  renderCsvTable("google-csv-table", []);
  resetGoogleGeneratedCsv();
  updateGooglePhotoControls();
});

document.querySelector("#google-load-csv").addEventListener("click", async () => {
  const filename = document.querySelector("#google-csv-file").value;
  if (!filename) return setStatus("google-csv-status", "読み込むCSVを選択してください。", true);
  try {
    const result = await requestJson(`/api/csv?file=${encodeURIComponent(filename)}`);
    googleLoadedCsvFile = result.file;
    renderCsvTable("google-csv-table", result.rows);
    const download = document.querySelector("#google-download-csv");
    download.href = `/download/csv?file=${encodeURIComponent(result.file)}`;
    download.download = result.file;
    download.hidden = false;
    resetGoogleGeneratedCsv();
    setStatus("google-csv-status", `${result.file} を読み込みました。`);
    updateGooglePhotoControls();
  } catch (error) {
    setStatus("google-csv-status", error.message, true);
  }
});

document.querySelector("#google-generate-csv").addEventListener("click", async () => {
  if (!selectedGoogleCsvIsLoaded()) return;
  const photoIds = [...document.querySelectorAll("#google-picked-photos input:checked")]
    .map((input) => input.value);
  if (!photoIds.length) return setStatus("google-csv-status", "Geminiに渡す写真を選択してください。", true);
  const button = document.querySelector("#google-generate-csv");
  button.disabled = true;
  setStatus("google-csv-status", "Google Photosから画像を取得し、GeminiでCSVを作成しています。");
  try {
    const result = await requestJson("/api/google-photos/generate-csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        consent: true,
        picker_session_id: googlePickerSessionId,
        photo_ids: photoIds,
        file: googleLoadedCsvFile,
      }),
    });
    renderCsvTable("google-generated-table", result.rows, true);
    setStatus("google-csv-status", `CSVを作成しました（${result.rows.length}件）。内容を確認してください。`);
    resetGooglePhotoSelection();
  } catch (error) {
    setStatus("google-csv-status", error.message, true);
  } finally {
    button.disabled = false;
    updateGooglePhotoControls();
  }
});

document.querySelector("#google-merge-save-csv").addEventListener("click", async () => {
  if (!selectedGoogleCsvIsLoaded()) return;
  const rows = readGeneratedRows("google-generated-table");
  if (!rows.length) return setStatus("google-csv-status", "先にGeminiでCSVを作成してください。", true);
  try {
    const result = await requestJson("/api/csv/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: googleLoadedCsvFile, content: serializeRows(rows) }),
    });
    renderCsvTable("google-csv-table", result.rows);
    const { added, updated, unchanged } = result.counts;
    setStatus(
      "google-csv-status",
      `${result.file} を保存しました（新規 ${added} 件・更新 ${updated} 件・変更なし ${unchanged} 件）。`,
    );
  } catch (error) {
    setStatus("google-csv-status", error.message, true);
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

async function refreshApkgFiles() {
  const result = await requestJson("/api/apkg-files");
  const select = document.querySelector("#apkg-file");
  select.replaceChildren(new Option("APKGを選択", ""));
  result.files.forEach((filename) => select.add(new Option(filename, filename)));
  const addSelect = document.querySelector("#apkg-add-file");
  addSelect.replaceChildren(new Option("APKGを選択", ""));
  result.files.forEach((filename) => addSelect.add(new Option(filename, filename)));
}

function appendDeckTree(container, tree) {
  const list = document.createElement("ul");
  for (const [name, children] of Object.entries(tree)) {
    const item = document.createElement("li");
    item.textContent = name;
    if (Object.keys(children).length) appendDeckTree(item, children);
    list.append(item);
  }
  container.replaceChildren(list);
}

function appendDeckNameList(container, deckNames, deckCounts = {}) {
  container.replaceChildren();
  if (!deckNames.length) {
    container.textContent = "表示できるデッキ階層がありません。";
    return;
  }
  container.textContent = deckNames
    .map((deckName) => `${deckName}（${deckCounts[deckName] || 0}語）`)
    .join("\n");
  container.style.whiteSpace = "pre-wrap";
}

function renderAddDeckControls(preserveDestination = false) {
  const destinationSelect = document.querySelector("#existing-deck-add-select");
  const selectedDestination = preserveDestination ? destinationSelect.value : "";
  destinationSelect.replaceChildren(new Option("既存デッキを選択しない", ""));
  addApkgDeckNames.forEach(
    (deckName) => destinationSelect.add(new Option(deckName, deckName)),
  );
  if (addApkgDeckNames.includes(selectedDestination)) {
    destinationSelect.value = selectedDestination;
  }

  const deleteSelect = document.querySelector("#delete-existing-deck-select");
  deleteSelect.replaceChildren(new Option("削除するデッキを選択", ""));
  addApkgDeckNames.forEach((deckName) => deleteSelect.add(new Option(deckName, deckName)));
  document.querySelector("#delete-existing-deck").disabled =
    !loadedAddApkgFile || !deleteSelect.value;

  appendDeckNameList(
    document.querySelector("#deck-add-tree"),
    filteredDeckNames(addApkgDeckNames, destinationSelect.value),
    addApkgDeckCounts,
  );
}

function applyAddApkgData(result, statusMessage) {
  loadedAddApkgFile = result.file;
  addApkgDeckNames = result.deck_names || [];
  addApkgDeckCounts = result.deck_counts || {};
  renderAddDeckControls();
  setStatus("apkg-add-status", statusMessage);
}

function filteredDeckNames(deckNames, selectedDeck) {
  if (!selectedDeck) return deckNames;
  return deckNames.filter(
    (deckName) => deckName === selectedDeck || deckName.startsWith(`${selectedDeck}::`),
  );
}

function renderDeckEditors(deckNames) {
  const container = document.querySelector("#deck-edit-list");
  container.replaceChildren();
  for (const deckName of deckNames) {
    const row = document.createElement("div");
    row.className = "deck-edit-row";
    const oldName = document.createElement("span");
    oldName.textContent = deckName;
    oldName.dataset.deckName = deckName;
    const arrow = document.createElement("span");
    arrow.textContent = "→";
    const input = document.createElement("input");
    input.type = "text";
    input.value = deckName;
    input.dataset.originalName = deckName;
    input.setAttribute("aria-label", `${deckName} の変更後の名前`);
    const deleteLabel = document.createElement("label");
    const deleteInput = document.createElement("input");
    deleteInput.type = "checkbox";
    deleteInput.dataset.deleteDeck = deckName;
    deleteLabel.append(deleteInput, " 削除");
    row.append(oldName, arrow, input, deleteLabel);
    container.append(row);
  }
}

function renderApkgNotes(notes) {
  const table = document.querySelector("#apkg-notes-table");
  table.replaceChildren();
  const columns = ["deck_name", ...CSV_FIELDS, "_delete"];
  const labels = { deck_name: "デッキ", ...FIELD_LABELS, _delete: "削除" };
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const column of columns) {
    const header = document.createElement("th");
    header.textContent = labels[column];
    headRow.append(header);
  }
  head.append(headRow);
  const body = document.createElement("tbody");
  for (const note of notes) {
    const row = document.createElement("tr");
    row.dataset.guid = note.guid;
    for (const column of columns) {
      const cell = document.createElement("td");
      if (column === "_delete") {
        const input = document.createElement("input");
        input.type = "checkbox";
        input.dataset.noteDelete = note.guid;
        cell.append(input);
      } else if (column === "deck_name") {
        cell.textContent = note[column] || "";
      } else {
        const input = document.createElement("input");
        input.type = "text";
        input.value = note[column] || "";
        input.dataset.noteField = column;
        cell.append(input);
      }
      row.append(cell);
    }
    body.append(row);
  }
  table.append(head, body);
}

function applyApkgData(result) {
  loadedApkgFile = result.file;
  apkgDeckNames = result.deck_names || [];
  const tree = document.querySelector("#deck-tree");
  appendDeckNameList(tree, apkgDeckNames, result.deck_counts || {});
  renderDeckEditors(apkgDeckNames);
  renderApkgNotes(result.notes || []);

  const existingSelect = document.querySelector("#existing-deck-select");
  if (existingSelect) {
    existingSelect.replaceChildren(new Option("既存デッキを選択しない", ""));
    apkgDeckNames.forEach((deckName) => existingSelect.add(new Option(deckName, deckName)));
  }
  setStatus("apkg-status", `${result.file} を読み込みました（デッキ ${apkgDeckNames.length}件・ノート ${(result.notes || []).length}件）。`);
}

document.querySelector("#apkg-upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("apkg", file, file.name);
  try {
    const result = await requestJson("/api/apkg", { method: "POST", body: form });
    await refreshApkgFiles();
    document.querySelector("#apkg-file").value = result.file;
    applyApkgData(result);
  } catch (error) {
    setStatus("apkg-status", error.message, true);
  } finally {
    event.target.value = "";
  }
});

document.querySelector("#load-apkg").addEventListener("click", async () => {
  const filename = document.querySelector("#apkg-file").value;
  if (!filename) return setStatus("apkg-status", "読み込むAPKGを選択してください。", true);
  try {
    const result = await requestJson("/api/apkg/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: filename }),
    });
    applyApkgData(result);
  } catch (error) {
    setStatus("apkg-status", error.message, true);
  }
});

function showApkgSubsection(mode) {
  const editSection = document.querySelector("#apkg-edit-section");
  const addSection = document.querySelector("#apkg-add-section");
  const editTab = document.querySelector("#show-apkg-edit");
  const addTab = document.querySelector("#show-apkg-add");
  editSection.hidden = mode !== "edit";
  addSection.hidden = mode !== "add";
  editTab.classList.toggle("active", mode === "edit");
  addTab.classList.toggle("active", mode === "add");
  editTab.setAttribute("aria-selected", mode === "edit" ? "true" : "false");
  addTab.setAttribute("aria-selected", mode === "add" ? "true" : "false");
}

document.querySelector("#show-apkg-edit").addEventListener("click", () => showApkgSubsection("edit"));
document.querySelector("#show-apkg-add").addEventListener("click", () => showApkgSubsection("add"));

document.querySelector("#apkg-add-upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("apkg", file, file.name);
  try {
    const result = await requestJson("/api/apkg", { method: "POST", body: form });
    await refreshApkgFiles();
    document.querySelector("#apkg-add-file").value = result.file;
    applyAddApkgData(result, `${result.file} を読み込みました。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  } finally {
    event.target.value = "";
  }
});

document.querySelector("#load-apkg-add").addEventListener("click", async () => {
  const filename = document.querySelector("#apkg-add-file").value;
  if (!filename) return setStatus("apkg-add-status", "読み込むAPKGを選択してください。", true);
  try {
    const result = await requestJson("/api/apkg/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file: filename }),
    });
    applyAddApkgData(result, `${result.file} を読み込みました。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  }
});

document.querySelector("#existing-deck-add-select").addEventListener("change", (event) => {
  appendDeckNameList(
    document.querySelector("#deck-add-tree"),
    filteredDeckNames(addApkgDeckNames, event.target.value),
    addApkgDeckCounts,
  );
});

document.querySelector("#delete-existing-deck-select").addEventListener("change", (event) => {
  document.querySelector("#delete-existing-deck").disabled =
    !loadedAddApkgFile || !event.target.value;
});

document.querySelector("#delete-existing-deck").addEventListener("click", async () => {
  const deleteSelect = document.querySelector("#delete-existing-deck-select");
  const deckName = deleteSelect.value;
  if (!loadedAddApkgFile) {
    return setStatus("apkg-add-status", "先に追加先のAPKGを読み込んでください。", true);
  }
  if (!deckName) {
    return setStatus("apkg-add-status", "削除するデッキを選択してください。", true);
  }

  const affectedDeckNames = addApkgDeckNames.filter(
    (name) => name === deckName || name.startsWith(`${deckName}::`),
  );
  const affectedWordCount = affectedDeckNames.reduce(
    (total, name) => total + (addApkgDeckCounts[name] || 0),
    0,
  );
  const subdeckCount = affectedDeckNames.filter((name) => name !== deckName).length;
  const scope = subdeckCount
    ? `配下の${subdeckCount}件のサブデッキを含めて`
    : "";
  if (
    !window.confirm(
      `「${deckName}」${scope}削除します。登録単語 ${affectedWordCount}語も削除され、APKGのバックアップが作成されます。続行しますか？`,
    )
  ) {
    return;
  }

  const button = document.querySelector("#delete-existing-deck");
  button.disabled = true;
  try {
    const result = await requestJson("/api/apkg/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedAddApkgFile,
        deck_renames: {},
        deck_deletes: [deckName],
        note_updates: [],
        note_deletes: [],
      }),
    });
    const previousDestination = document.querySelector("#existing-deck-add-select").value;
    loadedAddApkgFile = result.file;
    addApkgDeckNames = result.deck_names || [];
    addApkgDeckCounts = result.deck_counts || {};
    renderAddDeckControls(addApkgDeckNames.includes(previousDestination));
    setStatus(
      "apkg-add-status",
      `「${deckName}」と配下のデッキを削除しました。削除前のAPKGバックアップを作成しました。`,
    );
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  } finally {
    button.disabled = !loadedAddApkgFile || !deleteSelect.value;
  }
});

document.querySelector("#apkg-csv-upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("csv", file, file.name);
  try {
    const result = await requestJson("/api/csv/upload", { method: "POST", body: form });
    await refreshAddCsvFiles();
    document.querySelector("#apkg-add-csv-file").value = result.file;
    loadedAddCsvFile = result.file;
    setStatus("apkg-add-status", `${result.file} を読み込みました（${result.rows.length}行）。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  } finally {
    event.target.value = "";
  }
});

document.querySelector("#apkg-add-csv-file").addEventListener("change", (event) => {
  loadedAddCsvFile = event.target.value;
});

document.querySelector("#load-apkg-add-csv").addEventListener("click", async () => {
  const filename = document.querySelector("#apkg-add-csv-file").value;
  if (!filename) return setStatus("apkg-add-status", "読み込むCSVを選択してください。", true);
  try {
    const result = await requestJson(`/api/csv?file=${encodeURIComponent(filename)}`);
    loadedAddCsvFile = result.file;
    renderCsvTable("apkg-filter-table", result.rows);
    setStatus("apkg-add-status", `${result.file} を読み込みました（${result.rows.length}行）。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  }
});

document.querySelector("#filter-apkg-add-csv").addEventListener("click", async () => {
  if (!loadedAddCsvFile) return setStatus("apkg-add-status", "先に追加するCSVを読み込んでください。", true);
  try {
    const result = await requestJson("/api/csv/filter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedAddCsvFile,
        lesson_filter: document.querySelector("#lesson-add-filter").value,
        page_filter: document.querySelector("#page-add-filter").value,
        word_filter: document.querySelector("#word-add-filter").value,
      }),
    });
    renderCsvTable("apkg-filter-table", result.rows);
    setStatus("apkg-add-status", `${result.rows.length}件に絞り込みました。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  }
});

document.querySelector("#save-apkg-changes").addEventListener("click", async () => {
  if (!loadedApkgFile) return setStatus("apkg-status", "先に既存APKGを読み込んでください。", true);
  const deckRenames = {};
  const deckDeletes = [];
  document.querySelectorAll("#deck-edit-list .deck-edit-row").forEach((row) => {
    const input = row.querySelector("input[type=text]");
    const deleteInput = row.querySelector("input[type=checkbox]");
    const original = input.dataset.originalName;
    const renamed = input.value.trim();
    if (deleteInput.checked) deckDeletes.push(original);
    else if (renamed && renamed !== original) deckRenames[original] = renamed;
  });
  const noteUpdates = [];
  const noteDeletes = [];
  document.querySelectorAll("#apkg-notes-table tbody tr").forEach((row) => {
    if (row.querySelector("[data-note-delete]").checked) {
      noteDeletes.push(row.dataset.guid);
      return;
    }
    const fields = {};
    row.querySelectorAll("[data-note-field]").forEach((input) => {
      fields[input.dataset.noteField] = input.value;
    });
    noteUpdates.push({ guid: row.dataset.guid, fields });
  });
  try {
    const result = await requestJson("/api/apkg/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file: loadedApkgFile,
        deck_renames: deckRenames,
        deck_deletes: deckDeletes,
        note_updates: noteUpdates,
        note_deletes: noteDeletes,
      }),
    });
    applyApkgData(result);
    setStatus("apkg-status", `${result.file} に変更を保存しました。`);
  } catch (error) {
    setStatus("apkg-status", error.message, true);
  }
});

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
    setStatus("apkg-add-status", `プリセット「${preset.name}」を保存しました。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  }
});

document.querySelector("#add-to-apkg").addEventListener("click", async () => {
  const preset = {
    name: document.querySelector("#preset-name").value,
    deck_name: document.querySelector("#deck-name").value,
    front_fields: readFieldChecks("front-fields"),
    back_fields: readFieldChecks("back-fields"),
    extra_fields: readFieldChecks("extra-fields"),
  };
  if (!loadedAddApkgFile) return setStatus("apkg-add-status", "追加先のAPKGを読み込んでください。", true);
  if (!loadedAddCsvFile) return setStatus("apkg-add-status", "追加するCSVを選択してください。", true);
  const existingDeck = document.querySelector("#existing-deck-add-select").value;
  const newDeck = document.querySelector("#new-deck-add-name").value.trim();
  const subdeck = document.querySelector("#new-subdeck-add-name").value.trim();
  const destinationDeck = newDeck || existingDeck;
  if (!destinationDeck) {
    return setStatus("apkg-add-status", "既存デッキを選択するか、新規デッキ名・階層を入力してください。", true);
  }
  try {
    const result = await requestJson("/api/apkg/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        preset,
        file: loadedAddApkgFile,
        csv_file: loadedAddCsvFile,
        destination_deck_name: destinationDeck,
        destination_subdeck_name: subdeck,
        lesson_filter: document.querySelector("#lesson-add-filter").value,
        page_filter: document.querySelector("#page-add-filter").value,
        word_filter: document.querySelector("#word-add-filter").value,
      }),
    });
    loadedAddApkgFile = result.file;
    addApkgDeckNames = result.deck_names || [];
    addApkgDeckCounts = result.deck_counts || {};
    renderAddDeckControls(true);
    setStatus("apkg-add-status", `${result.file} に単語を追加しました。`);
  } catch (error) {
    setStatus("apkg-add-status", error.message, true);
  }
});

async function initialize() {
  await Promise.all([
    refreshPhotos(),
    refreshCsvFiles(),
    refreshGoogleCsvFiles(),
    refreshGooglePhotosStatus(),
    refreshAddCsvFiles(),
    refreshApkgFiles(),
    loadPresets(),
  ]);
}

initialize().catch((error) => {
  setStatus("photo-status", error.message, true);
  setStatus("csv-file-status", error.message, true);
  setStatus("google-csv-file-status", error.message, true);
  setStatus("google-photo-connection-status", error.message, true);
  setStatus("apkg-status", error.message, true);
  setStatus("apkg-add-status", error.message, true);
});
