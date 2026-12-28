import csv
from datetime import datetime
import html
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path
from typing import Any

import genanki
from flask import Flask, Response, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.utils import secure_filename


ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "Data"
PHOTO_DIR = DATA_DIR / "Photo"
CSV_DIR = DATA_DIR / "CSV"
ANKI_DIR = DATA_DIR / "Anki"
CONFIG_DIR = DATA_DIR / "config"
PRESET_FILE = CONFIG_DIR / "anki_presets.json"
GEMINI_API_KEY_FILE = CONFIG_DIR / "gemini_api_key.txt"
CSV_FILE = CSV_DIR / "vocabulary.csv"
PROMPT_FILE = ROOT_DIR / ".github" / "prompts" / "extract-vocabulary.prompt.md"
GEMINI_MODEL = "gemini-helium"

CSV_FIELDS = [
    "lesson",
    "word_number",
    "english_word",
    "part_of_speech",
    "meaning",
    "english_example",
    "japanese_translation",
    "page_number",
]
FIELD_ALIASES = {
    "lesson": ("lesson", "lesson no", "lesson number", "lesson番号", "レッスン", "レッスン番号"),
    "word_number": ("word_number", "word number", "number", "no", "単語番号", "番号"),
    "english_word": ("english_word", "english word", "word", "vocabulary", "英単語", "単語"),
    "part_of_speech": ("part_of_speech", "part of speech", "pos", "品詞"),
    "meaning": ("meaning", "translation", "日本語訳", "和訳", "意味"),
    "english_example": ("english_example", "english example", "example sentence", "example", "英語例文", "例文"),
    "japanese_translation": (
        "japanese_translation",
        "japanese translation",
        "example translation",
        "英語例文の和訳",
        "例文和訳",
        "例文の和訳",
    ),
    "page_number": ("page_number", "page number", "page", "ページ番号", "ページ"),
}
FIELD_LABELS = {
    "lesson": "Lesson",
    "word_number": "単語番号",
    "english_word": "英単語",
    "part_of_speech": "品詞",
    "meaning": "和訳",
    "english_example": "英語例文",
    "japanese_translation": "英語例文の和訳",
    "page_number": "ページ番号",
}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
DEFAULT_PRESET = {
    "name": "標準",
    "deck_name": "New Treasure Vocabulary",
    "front_fields": ["english_word"],
    "back_fields": [
        "part_of_speech",
        "meaning",
        "english_example",
        "japanese_translation",
    ],
    "extra_fields": ["lesson", "word_number", "page_number"],
}


def estimate_skew_angle(gray_image):
    import cv2
    import numpy as np

    scale = min(1.0, 1200 / max(gray_image.shape))
    if scale < 1:
        gray_image = cv2.resize(
            gray_image,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_AREA,
        )
    height, width = gray_image.shape
    thresholded = cv2.threshold(
        gray_image, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU
    )[1]
    margin_y, margin_x = int(height * 0.05), int(width * 0.05)
    thresholded = thresholded[margin_y : height - margin_y, margin_x : width - margin_x]
    if cv2.countNonZero(thresholded) < thresholded.size * 0.002:
        return 0.0

    best_angle, best_score = 0.0, -1.0
    center = (thresholded.shape[1] / 2, thresholded.shape[0] / 2)
    for angle in np.arange(-7.0, 7.01, 0.25):
        matrix = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        rotated = cv2.warpAffine(
            thresholded,
            matrix,
            (thresholded.shape[1], thresholded.shape[0]),
            flags=cv2.INTER_NEAREST,
            borderValue=0,
        )
        row_ink = np.count_nonzero(rotated, axis=1).astype(np.float64)
        score = float(np.dot(row_ink, row_ink) / max(row_ink.sum(), 1))
        if score > best_score:
            best_angle, best_score = float(angle), score
    return best_angle


def _find_page_corners(image):
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    scale = min(1.0, 1200 / max(height, width))
    small = (
        cv2.resize(
            image,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_AREA,
        )
        if scale < 1
        else image
    )
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), dtype=np.uint8), iterations=1)
    contours = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[-2]
    minimum_area = small.shape[0] * small.shape[1] * 0.45
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if cv2.contourArea(contour) < minimum_area:
            break
        perimeter = cv2.arcLength(contour, True)
        corners = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(corners) != 4 or not cv2.isContourConvex(corners):
            continue
        points = corners.reshape(4, 2).astype(np.float32) / scale
        if np.any(points[:, 0] < width * 0.015) or np.any(
            points[:, 0] > width * 0.985
        ):
            continue
        if np.any(points[:, 1] < height * 0.015) or np.any(
            points[:, 1] > height * 0.985
        ):
            continue
        return points
    return None


def _rectify_page(image, corners):
    import cv2
    import numpy as np

    sums = corners.sum(axis=1)
    differences = corners[:, 1] - corners[:, 0]
    ordered = np.array(
        [
            corners[np.argmin(sums)],
            corners[np.argmin(differences)],
            corners[np.argmax(sums)],
            corners[np.argmax(differences)],
        ],
        dtype=np.float32,
    )
    top_left, top_right, bottom_right, bottom_left = ordered
    width = int(
        max(
            np.linalg.norm(bottom_right - bottom_left),
            np.linalg.norm(top_right - top_left),
        )
    )
    height = int(
        max(
            np.linalg.norm(top_right - bottom_right),
            np.linalg.norm(top_left - bottom_left),
        )
    )
    if width < 100 or height < 100:
        return image
    destination = np.array(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]],
        dtype=np.float32,
    )
    transform = cv2.getPerspectiveTransform(ordered, destination)
    return cv2.warpPerspective(
        image,
        transform,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _rotate_page(image, angle):
    import cv2
    import numpy as np

    if abs(angle) < 0.25:
        return image
    height, width = image.shape[:2]
    radians = np.deg2rad(angle)
    rotated_width = int(
        np.ceil(height * abs(np.sin(radians)) + width * abs(np.cos(radians)))
    )
    rotated_height = int(
        np.ceil(height * abs(np.cos(radians)) + width * abs(np.sin(radians)))
    )
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    matrix[0, 2] += rotated_width / 2 - width / 2
    matrix[1, 2] += rotated_height / 2 - height / 2
    return cv2.warpAffine(
        image,
        matrix,
        (rotated_width, rotated_height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )


def _correct_image_orientation(image, pytesseract):
    try:
        orientation = pytesseract.image_to_osd(
            image,
            lang="osd",
            output_type=pytesseract.Output.DICT,
        )
        rotation = int(orientation["rotate"])
        if rotation not in (0, 90, 180, 270):
            raise ValueError(f"unsupported rotation: {rotation}")
    except (
        pytesseract.pytesseract.TesseractError,
        KeyError,
        TypeError,
        ValueError,
    ):
        return image, (
            "画像の向きを自動判定できませんでした。文字が十分写っているか、"
            "Tesseractのosd言語データを確認してください。元の向きでOCRを続行しました。"
        )

    return (image.rotate(-rotation, expand=True) if rotation else image), None


def preprocess_ocr_images(image):
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image).convert("RGB")
    rgb_image = np.asarray(image)
    height, width = rgb_image.shape[:2]
    is_spread = width / height >= 1.28
    pages = (
        [rgb_image[:, : width // 2], rgb_image[:, width // 2 :]]
        if is_spread
        else [rgb_image]
    )
    processed_pages = []
    for page in pages:
        page_corners = _find_page_corners(page)
        if page_corners is not None:
            page = _rectify_page(page, page_corners)
        largest_dimension = max(page.shape[:2])
        target_dimension = min(2400, max(1200, largest_dimension))
        if largest_dimension != target_dimension:
            scale = target_dimension / largest_dimension
            page = cv2.resize(
                page,
                (
                    int(round(page.shape[1] * scale)),
                    int(round(page.shape[0] * scale)),
                ),
                interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC,
            )
        gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
        # A curved gutter makes global deskew unreliable unless the page was rectified first.
        if not is_spread or page_corners is not None:
            page = _rotate_page(page, estimate_skew_angle(gray))
            gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)

        # Flatten uneven lighting and reduce glare contrast; clipped highlights cannot be recovered.
        background = cv2.GaussianBlur(
            gray,
            (0, 0),
            sigmaX=max(15.0, min(gray.shape) * 0.035),
        )
        enhanced = cv2.divide(gray, background, scale=190)

        if max(enhanced.shape) > 2400:
            scale = 2400 / max(enhanced.shape)
            enhanced = cv2.resize(
                enhanced,
                (
                    int(round(enhanced.shape[1] * scale)),
                    int(round(enhanced.shape[0] * scale)),
                ),
                interpolation=cv2.INTER_AREA,
            )
        processed_pages.append(Image.fromarray(enhanced))
    return processed_pages


def ensure_data_directories() -> None:
    for directory in (PHOTO_DIR, CSV_DIR, ANKI_DIR, CONFIG_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as temporary_file:
            temporary_file.write(content)
            temporary_path = Path(temporary_file.name)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def read_presets() -> list[dict[str, Any]]:
    if not PRESET_FILE.exists():
        return [DEFAULT_PRESET.copy()]
    try:
        presets = json.loads(PRESET_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"プリセットを読み込めません: {error}") from error
    if not isinstance(presets, list) or not all(isinstance(item, dict) for item in presets):
        raise ValueError("プリセットファイルの形式が正しくありません。")
    return presets


def validate_preset(preset: Any) -> dict[str, Any]:
    if not isinstance(preset, dict):
        raise ValueError("プリセットの形式が正しくありません。")
    name = preset.get("name")
    deck_name = preset.get("deck_name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("プリセット名を入力してください。")
    if not isinstance(deck_name, str) or not deck_name.strip():
        raise ValueError("デッキ名を入力してください。")

    validated = {"name": name.strip(), "deck_name": deck_name.strip()}
    for key in ("front_fields", "back_fields", "extra_fields"):
        values = preset.get(key)
        if not isinstance(values, list) or any(
            not isinstance(value, str) or value not in CSV_FIELDS for value in values
        ):
            raise ValueError(f"{key} の項目が正しくありません。")
        validated[key] = list(dict.fromkeys(values))
    if not validated["front_fields"]:
        raise ValueError("カード表には少なくとも1項目を選んでください。")
    if not validated["back_fields"] and not validated["extra_fields"]:
        raise ValueError("カード裏には少なくとも1項目を選んでください。")
    return validated


def read_vocabulary_csv(content: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(content))
    if reader.fieldnames is None:
        raise ValueError("CSVにヘッダー行がありません。")
    missing_fields = [field for field in CSV_FIELDS if field not in reader.fieldnames]
    if missing_fields:
        raise ValueError(f"CSVに必要な列がありません: {', '.join(missing_fields)}")
    return [
        {field: (row.get(field) or "").strip() for field in CSV_FIELDS}
        for row in reader
        if any((value or "").strip() for value in row.values())
    ]


def csv_path_for(filename: str | None = None) -> Path:
    if filename is None or filename == "":
        return CSV_FILE
    if not isinstance(filename, str) or Path(filename).name != filename:
        raise ValueError("CSVファイル名が正しくありません。")
    if Path(filename).suffix.lower() != ".csv":
        raise ValueError("CSVファイルを指定してください。")
    path = CSV_DIR / filename
    if path.resolve().parent != CSV_DIR.resolve():
        raise ValueError("CSVファイルはData/CSV内で指定してください。")
    return path


def serialize_vocabulary(rows: list[dict[str, str]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def remove_csv_code_fence(content: str) -> str:
    lines = content.strip().splitlines()
    if len(lines) >= 3 and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip() + "\n"
    return content


def normalize_header(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def map_ocr_to_vocabulary_csv(content: str) -> tuple[str, dict[str, Any]]:
    aliases = {
        normalize_header(alias): field
        for field, names in FIELD_ALIASES.items()
        for alias in names
    }
    try:
        dialect = csv.Sniffer().sniff(content[:4096], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(content), dialect=dialect)
    field_map: dict[str, str] = {}
    if reader.fieldnames:
        for source_name in reader.fieldnames:
            target_field = aliases.get(normalize_header(source_name or ""))
            if target_field and target_field not in field_map:
                field_map[target_field] = source_name

    mapped_rows = []
    for source_row in reader:
        row = {
            field: (source_row.get(source_name) or "").strip()
            for field, source_name in field_map.items()
        }
        mapped_rows.append({field: row.get(field, "") for field in CSV_FIELDS})
    mapped_rows = [row for row in mapped_rows if any(row.values())]
    valid_rows = [row for row in mapped_rows if row["english_word"]]

    warnings = []
    if not field_map:
        warnings.append("OCR結果にCSV列として認識できる見出しがありません。")
    elif "english_word" not in field_map:
        warnings.append("英単語列を特定できないため、マージ可能な行がありません。")
    if field_map and not valid_rows:
        warnings.append("英単語が入ったデータ行を認識できませんでした。")
    unmapped_headers = [
        name for name in (reader.fieldnames or []) if name not in field_map.values()
    ]
    report = {
        "field_map": field_map,
        "mapped_fields": list(field_map),
        "unmapped_headers": unmapped_headers,
        "row_count": len(mapped_rows),
        "mergeable_rows": len(valid_rows),
        "warnings": warnings,
    }
    return serialize_vocabulary(mapped_rows), report


def generate_gemini_csv(
    api_key: str,
    photo_path: Path,
    ocr_text: str,
    alternate_ocr_text: str,
    additional_photo_paths: list[Path] | None = None,
) -> str:
    from google import genai
    from google.genai import errors, types
    from PIL import Image, UnidentifiedImageError

    photo_paths = [photo_path, *(additional_photo_paths or [])]
    pages = []
    for current_photo_path in photo_paths:
        try:
            with Image.open(current_photo_path) as image:
                pages.extend(preprocess_ocr_images(image))
        except UnidentifiedImageError as error:
            raise ValueError(
                f"画像ファイルを開けません: {current_photo_path.name}: {error}"
            ) from error

    prompt = (
        "写真に写っている単語帳の語彙を、画像を最優先にして読み取ってください。"
        "下の2種類のローカルOCR結果は照合用で、誤認識があれば画像に合わせて修正します。"
        "見える語彙を印刷順にすべて出力し、読めない値は推測せず空欄にしてください。"
        "word_numberは各見出し語に対応する番号を読み、Lesson見出しやページ番号と混同しないでください。"
        "part_of_speechは日本語の品詞名にし、名/形/動/副はそれぞれ名詞/形容詞/動詞/副詞です。"
        "meaningは見出し語の意味、english_exampleとjapanese_translationは例文とその和訳、"
        "lessonとpage_numberは印刷された値です。英語の綴りと句読点を保ち、日本語の不要な空白と発音記号は除いてください。"
        "意味と例文訳を混ぜないでください。"
        "CSV以外の説明やMarkdown囲みは一切出力しないでください。"
        f"ヘッダーと列順は必ず次の通りです: {','.join(CSV_FIELDS)}\n"
        f"ローカルOCR:\n{ocr_text}\n"
        f"補助OCR:\n{alternate_ocr_text}"
    )
    image_parts = []
    for page in pages:
        if max(page.size) > 1600:
            scale = 1600 / max(page.size)
            page = page.resize(
                (round(page.width * scale), round(page.height * scale)),
                Image.Resampling.LANCZOS,
            )
        image_buffer = io.BytesIO()
        page.convert("RGB").save(image_buffer, format="JPEG", quality=82, optimize=True)
        image_parts.append(
            types.Part.from_bytes(data=image_buffer.getvalue(), mime_type="image/jpeg")
        )

    client = genai.Client(api_key=api_key)
    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[prompt, *image_parts],
            config=types.GenerateContentConfig(
                temperature=0,
                max_output_tokens=8192,
                thinking_config=types.ThinkingConfig(thinking_level="low"),
            ),
        )
    except errors.APIError as error:
        safe_error = str(error).replace(api_key, "[redacted]")
        raise ValueError(f"Gemini APIの呼び出しに失敗しました: {safe_error}") from error
    if not response.text or not response.text.strip():
        raise ValueError("GeminiからCSVが返されませんでした。")
    return response.text.strip()


def merge_vocabulary_rows(
    existing_rows: list[dict[str, str]], incoming_rows: list[dict[str, str]]
) -> tuple[list[dict[str, str]], dict[str, int]]:
    indices_by_key = {}
    for index, row in enumerate(existing_rows):
        key = tuple(row[field].strip().casefold() for field in ("lesson", "word_number", "english_word"))
        if all(key):
            indices_by_key.setdefault(key, index)

    counts = {"added": 0, "updated": 0, "unchanged": 0}
    for row_number, incoming in enumerate(incoming_rows, start=2):
        key = tuple(incoming[field].strip().casefold() for field in ("lesson", "word_number", "english_word"))
        if not all(key):
            raise ValueError(
                f"修正結果の{row_number}行目はLesson・単語番号・英単語が揃っていないため、"
                "安全にマージできません。"
            )
        existing_index = indices_by_key.get(key)
        if existing_index is None:
            existing_rows.append(incoming.copy())
            indices_by_key[key] = len(existing_rows) - 1
            counts["added"] += 1
            continue

        existing = existing_rows[existing_index]
        changed = False
        for field in CSV_FIELDS:
            value = incoming[field].strip()
            if value and existing[field] != value:
                existing[field] = value
                changed = True
        counts["updated" if changed else "unchanged"] += 1
    return existing_rows, counts


def anki_field_html(fields: list[str], show_labels: bool = True) -> str:
    return "".join(
        (
            f'<div class="answer-field"><strong>{FIELD_LABELS[field]}</strong><br>'
            f'{{{{{field}}}}}</div>'
            if show_labels
            else f'<div class="answer-field">{{{{{field}}}}}</div>'
        )
        for field in fields
    )


def build_apkg(rows: list[dict[str, str]], preset: dict[str, Any], output: Path) -> None:
    model_id = 1607392319
    deck_id = int(hashlib.sha256(preset["deck_name"].encode("utf-8")).hexdigest()[:8], 16)
    front = anki_field_html(preset["front_fields"], show_labels=False)
    back = (
        "{{FrontSide}}<hr id=answer>"
        + anki_field_html(preset["back_fields"] + preset["extra_fields"])
    )
    model = genanki.Model(
        model_id,
        preset["name"],
        fields=[{"name": field} for field in CSV_FIELDS],
        templates=[{"name": "Card 1", "qfmt": front, "afmt": back}],
        css=(
            ".card { font-family: sans-serif; font-size: 20px; text-align: center; "
            "color: #222; background-color: white; } "
            ".answer-field { margin: 0.8em 0; }"
        ),
    )
    deck = genanki.Deck(deck_id, preset["deck_name"])
    notes_added = 0
    for row in rows:
        if not row["english_word"]:
            continue
        fields = [
            html.escape(row[field], quote=False).replace("\n", "<br>")
            for field in CSV_FIELDS
        ]
        note_guid = genanki.guid_for(
            row["lesson"], row["word_number"], row["english_word"], row["page_number"]
        )
        deck.add_note(genanki.Note(model=model, fields=fields, guid=note_guid))
        notes_added += 1
    if notes_added == 0:
        raise ValueError("Ankiに出力できる英単語がCSVにありません。")
    output.parent.mkdir(parents=True, exist_ok=True)
    genanki.Package(deck).write_to_file(str(output))


def read_apkg_decks(apkg_path: Path) -> dict[str, Any]:
    if not apkg_path.is_file():
        raise ValueError("指定されたAPKGファイルが見つかりません。")
    if apkg_path.suffix.lower() != ".apkg":
        raise ValueError("Ankiデッキは .apkg ファイルを指定してください。")

    temporary_directory = tempfile.TemporaryDirectory()
    try:
        with zipfile.ZipFile(apkg_path) as archive:
            database_name = "collection.anki21"
            if database_name not in archive.namelist():
                database_name = "collection.anki2"
            if database_name not in archive.namelist():
                raise ValueError("APKG内にAnkiコレクションデータがありません。")
            database_path = Path(temporary_directory.name) / database_name
            database_path.write_bytes(archive.read(database_name))

        connection = sqlite3.connect(database_path)
        try:
            row = connection.execute("SELECT decks FROM col").fetchone()
        finally:
            connection.close()
        if not row or not row[0]:
            raise ValueError("APKGからデッキ情報を読み取れませんでした。")
        deck_map = json.loads(row[0])
    except zipfile.BadZipFile as error:
        raise ValueError("有効なAPKGファイルではありません。") from error
    except json.JSONDecodeError as error:
        raise ValueError("APKG内のデッキ情報が壊れています。") from error
    except sqlite3.Error as error:
        raise ValueError(f"APKGのデータベースを読み込めませんでした: {error}") from error
    finally:
        temporary_directory.cleanup()

    deck_names = sorted(
        {
            str(deck["name"]).strip()
            for deck in deck_map.values()
            if isinstance(deck, dict) and str(deck.get("name", "")).strip()
        },
        key=lambda name: (name.casefold(), name),
    )
    tree: dict[str, Any] = {}
    for deck_name in deck_names:
        parts = deck_name.split("::")
        node = tree
        for part in parts:
            node = node.setdefault(part, {})
    return {"file": apkg_path.name, "deck_names": deck_names, "tree": tree}


def read_apkg_data(apkg_path: Path) -> dict[str, Any]:
    metadata = read_apkg_decks(apkg_path)
    temporary_directory = tempfile.TemporaryDirectory()
    try:
        with zipfile.ZipFile(apkg_path) as archive:
            database_name = "collection.anki21"
            if database_name not in archive.namelist():
                database_name = "collection.anki2"
            if database_name not in archive.namelist():
                raise ValueError("APKG内にAnkiコレクションデータがありません。")
            database_path = Path(temporary_directory.name) / database_name
            database_path.write_bytes(archive.read(database_name))

        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        try:
            col_row = connection.execute("SELECT decks, models FROM col").fetchone()
            deck_map = json.loads(col_row["decks"]) if col_row else {}
            model_map = json.loads(col_row["models"]) if col_row else {}
            deck_names_by_id = {
                str(deck_id): str(deck.get("name", "")).strip()
                for deck_id, deck in deck_map.items()
                if isinstance(deck, dict)
            }
            note_counts_by_deck_id = {
                str(deck_id): int(note_count)
                for deck_id, note_count in connection.execute(
                    "SELECT did, COUNT(DISTINCT nid) FROM cards GROUP BY did"
                )
            }
            deck_counts = {
                deck_name: note_counts_by_deck_id.get(deck_id, 0)
                for deck_id, deck_name in deck_names_by_id.items()
                if deck_name
            }

            model_fields: dict[str, list[str]] = {}
            for model_id, model in model_map.items():
                if isinstance(model, dict):
                    model_fields[str(model_id)] = [
                        str(field.get("name", "")).strip()
                        for field in model.get("flds", [])
                        if isinstance(field, dict)
                    ]

            note_rows = connection.execute(
                "SELECT n.id, n.guid, n.mid, n.flds, c.did "
                "FROM notes n LEFT JOIN cards c ON c.nid = n.id "
                "GROUP BY n.id"
            ).fetchall()
            notes = []
            for note_row in note_rows:
                values = str(note_row["flds"]).split("\x1f")
                fields = model_fields.get(str(note_row["mid"]), [])
                note = {
                    "id": note_row["id"],
                    "guid": note_row["guid"],
                    "deck_name": deck_names_by_id.get(str(note_row["did"]), ""),
                }
                for index, field_name in enumerate(fields):
                    note[field_name] = values[index] if index < len(values) else ""
                for csv_field in CSV_FIELDS:
                    note.setdefault(csv_field, "")
                notes.append(note)
        finally:
            connection.close()
    except (zipfile.BadZipFile, sqlite3.Error, json.JSONDecodeError) as error:
        raise ValueError(f"APKGを読み込めませんでした: {error}") from error
    finally:
        temporary_directory.cleanup()

    metadata["notes"] = notes
    metadata["deck_counts"] = deck_counts
    return metadata


def parse_numeric_filter(expression: str) -> set[int] | None:
    if not isinstance(expression, str):
        raise ValueError("数字絞り込み指定が正しくありません。")
    normalized = unicodedata.normalize("NFKC", expression)
    normalized = "".join(normalized.split())
    if not normalized:
        return None
    values: set[int] = set()
    for item in normalized.split(","):
        if not item:
            raise ValueError("数字絞り込み指定に空の項目があります。")
        if "-" in item:
            parts = item.split("-")
            if len(parts) != 2 or not all(part.isdigit() for part in parts):
                raise ValueError(f"数字範囲の指定が正しくありません: {item}")
            start, end = (int(part) for part in parts)
            if start > end:
                raise ValueError(f"数字範囲の開始値が終了値より大きいです: {item}")
            values.update(range(start, end + 1))
        elif item.isdigit():
            values.add(int(item))
        else:
            raise ValueError(f"数字の指定が正しくありません: {item}")
    return values


def numeric_csv_value(value: str) -> int | None:
    normalized = unicodedata.normalize("NFKC", str(value or "")).strip()
    normalized = "".join(normalized.split())
    if normalized.isdigit():
        return int(normalized)
    trailing_number = re.search(r"(\d+)\s*$", normalized)
    if trailing_number:
        return int(trailing_number.group(1))
    return None


def filter_vocabulary_rows(
    rows: list[dict[str, str]],
    lesson_expression: str,
    page_expression: str,
    word_expression: str,
) -> list[dict[str, str]]:
    lesson_values = parse_numeric_filter(lesson_expression)
    page_values = parse_numeric_filter(page_expression)
    word_values = parse_numeric_filter(word_expression)
    if all(values is None for values in (lesson_values, page_values, word_values)):
        return rows
    return [
        row
        for row in rows
        if (
            lesson_values is None
            or numeric_csv_value(row["lesson"]) in lesson_values
        )
        and (
            page_values is None
            or numeric_csv_value(row["page_number"]) in page_values
        )
        and (
            word_values is None
            or numeric_csv_value(row["word_number"]) in word_values
        )
    ]


def save_apkg_data(
    apkg_path: Path,
    deck_renames: dict[str, str],
    deck_deletes: list[str],
    note_updates: list[dict[str, Any]],
    note_deletes: list[str],
) -> dict[str, Any]:
    if not apkg_path.is_file():
        raise ValueError("指定されたAPKGファイルが見つかりません。")

    original_timestamp = datetime.fromtimestamp(
        apkg_path.stat().st_mtime
    ).strftime("%Y%m%d_%H%M")
    backup_name = f"{apkg_path.stem}_{original_timestamp}.apkg"
    backup_path = apkg_path.with_name(backup_name)
    counter = 1
    while backup_path.exists():
        backup_name = f"{apkg_path.stem}_{original_timestamp}_{counter}.apkg"
        backup_path = apkg_path.with_name(backup_name)
        counter += 1
    shutil.copy2(apkg_path, backup_path)

    base_directory = tempfile.TemporaryDirectory()
    working_directory = Path(base_directory.name)
    try:
        with zipfile.ZipFile(apkg_path, "r") as archive:
            archive.extractall(working_directory)
            database_name = "collection.anki21"
            if not (working_directory / database_name).is_file():
                database_name = "collection.anki2"
            if not (working_directory / database_name).is_file():
                raise ValueError("APKG内にAnkiコレクションデータがありません。")

        database_path = working_directory / database_name
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        try:
            col_row = connection.execute("SELECT decks, models FROM col").fetchone()
            deck_map = json.loads(col_row["decks"]) if col_row else {}
            model_map = json.loads(col_row["models"]) if col_row else {}

            deleted_names = set()
            for old_name in deck_deletes:
                deleted_names.update(
                    name for name in {
                        str(deck.get("name", "")).strip()
                        for deck in deck_map.values()
                        if isinstance(deck, dict)
                    }
                    if name == old_name or name.startswith(old_name + "::")
                )
            deck_ids_to_remove = [
                deck_id
                for deck_id, deck in deck_map.items()
                if isinstance(deck, dict)
                and str(deck.get("name", "")).strip() in deleted_names
            ]

            for deck_id, deck in deck_map.items():
                if not isinstance(deck, dict):
                    continue
                old_name = str(deck.get("name", "")).strip()
                if old_name in deck_renames:
                    deck["name"] = deck_renames[old_name]
                else:
                    for old_prefix, new_prefix in deck_renames.items():
                        if old_name.startswith(old_prefix + "::"):
                            deck["name"] = new_prefix + old_name[len(old_prefix):]
                            break
            for deck_id in deck_ids_to_remove:
                deck_map.pop(deck_id, None)

            # Capture IDs from the original deck map before deletions for card cleanup.
            original_deck_ids = {
                str(deck_id)
                for deck_id, deck in json.loads(col_row["decks"]).items()
                if isinstance(deck, dict)
                and (
                    str(deck.get("name", "")).strip() in deleted_names
                )
            }
            for deck_id in original_deck_ids:
                connection.execute("DELETE FROM cards WHERE did = ?", (int(deck_id),))
            connection.execute(
                "UPDATE col SET decks = ?",
                (json.dumps(deck_map, ensure_ascii=False, separators=(",", ":")),),
            )

            model_fields_by_id = {
                str(model_id): [
                    str(field.get("name", "")).strip()
                    for field in model.get("flds", [])
                    if isinstance(field, dict)
                ]
                for model_id, model in model_map.items()
                if isinstance(model, dict)
            }

            for update in note_updates:
                guid = update.get("guid")
                fields = update.get("fields")
                if not isinstance(guid, str) or not isinstance(fields, dict):
                    continue
                note_row = connection.execute(
                    "SELECT mid, flds FROM notes WHERE guid = ?", (guid,)
                ).fetchone()
                if not note_row:
                    continue
                field_names = model_fields_by_id.get(str(note_row["mid"]), [])
                existing_values = str(note_row["flds"]).split("\x1f")
                values = list(existing_values)
                for index, field_name in enumerate(field_names):
                    if field_name in fields:
                        value = fields[field_name]
                        if not isinstance(value, str):
                            continue
                        while len(values) <= index:
                            values.append("")
                        values[index] = value
                joined_fields = "\x1f".join(values)
                sort_field = values[0] if values else ""
                csum = hashlib.sha1(sort_field.encode("utf-8")).hexdigest()[:8]
                connection.execute(
                    "UPDATE notes SET flds = ?, sfld = ?, csum = ?, mod = ? WHERE guid = ?",
                    (
                        joined_fields,
                        sort_field,
                        int(csum, 16),
                        int(time.time()),
                        guid,
                    ),
                )

            for guid in note_deletes:
                if not isinstance(guid, str):
                    continue
                note_id_row = connection.execute(
                    "SELECT id FROM notes WHERE guid = ?", (guid,)
                ).fetchone()
                if note_id_row:
                    connection.execute("DELETE FROM cards WHERE nid = ?", (note_id_row["id"],))
                    connection.execute("DELETE FROM notes WHERE id = ?", (note_id_row["id"],))

            orphan_note_ids = connection.execute(
                "SELECT n.id FROM notes n LEFT JOIN cards c ON c.nid = n.id "
                "WHERE c.id IS NULL"
            ).fetchall()
            for orphan in orphan_note_ids:
                connection.execute("DELETE FROM notes WHERE id = ?", (orphan["id"],))

            connection.commit()
        finally:
            connection.close()

        temporary_output = apkg_path.with_name(apkg_path.name + ".tmp")
        with zipfile.ZipFile(temporary_output, "w", zipfile.ZIP_DEFLATED) as archive:
            for source_path in sorted(working_directory.rglob("*")):
                if source_path.is_file():
                    archive.write(source_path, source_path.relative_to(working_directory).as_posix())
        os.replace(temporary_output, apkg_path)
    finally:
        base_directory.cleanup()
    return read_apkg_data(apkg_path)


def add_vocabulary_to_apkg(
    apkg_path: Path,
    preset: dict[str, Any],
    rows: list[dict[str, str]],
) -> dict[str, Any]:
    if not apkg_path.is_file():
        raise ValueError("追加先のAPKGが見つかりません。")
    if not rows:
        raise ValueError("追加できる語彙行がありません。")

    base_directory = tempfile.TemporaryDirectory()
    work = Path(base_directory.name)
    target_work = work / "target"
    temp_work = work / "incoming"
    target_work.mkdir()
    temp_work.mkdir()

    try:
        with zipfile.ZipFile(apkg_path, "r") as target_archive:
            target_archive.extractall(target_work)
        target_db_name = "collection.anki21"
        if not (target_work / target_db_name).is_file():
            target_db_name = "collection.anki2"
        if not (target_work / target_db_name).is_file():
            raise ValueError("追加先APKG内にAnkiコレクションデータがありません。")

        incoming_apkg = work / "incoming.apkg"
        build_apkg(rows, preset, incoming_apkg)
        with zipfile.ZipFile(incoming_apkg, "r") as incoming_archive:
            incoming_archive.extractall(temp_work)
        incoming_db_name = "collection.anki21"
        if not (temp_work / incoming_db_name).is_file():
            incoming_db_name = "collection.anki2"
        if not (temp_work / incoming_db_name).is_file():
            raise ValueError("追加用APKGを作成できませんでした。")

        target_db = target_work / target_db_name
        incoming_db = temp_work / incoming_db_name
        target_connection = sqlite3.connect(target_db)
        incoming_connection = sqlite3.connect(incoming_db)
        target_connection.row_factory = sqlite3.Row
        incoming_connection.row_factory = sqlite3.Row

        try:
            target_col = target_connection.execute("SELECT decks, models FROM col").fetchone()
            incoming_col = incoming_connection.execute("SELECT decks, models FROM col").fetchone()
            if not target_col or not incoming_col:
                raise ValueError("APKGのコレクション情報を読み込めませんでした。")

            target_decks = json.loads(target_col["decks"])
            target_models = json.loads(target_col["models"])
            incoming_decks = json.loads(incoming_col["decks"])
            incoming_models = json.loads(incoming_col["models"])

            deck_name = preset["deck_name"]
            existing_deck_id = next(
                (
                    int(deck_id)
                    for deck_id, deck in target_decks.items()
                    if isinstance(deck, dict) and str(deck.get("name", "")).strip() == deck_name
                ),
                None,
            )
            incoming_deck_id = next(iter(incoming_decks), None)
            target_deck_id = existing_deck_id
            if target_deck_id is None:
                target_deck_id = int(incoming_deck_id) if incoming_deck_id is not None else int(
                    hashlib.sha256(deck_name.encode("utf-8")).hexdigest()[:8], 16
                )
                target_deck = next(iter(incoming_decks.values()), None)
                if not isinstance(target_deck, dict):
                    target_deck = {"name": deck_name}
                target_deck = target_deck.copy()
                target_deck["name"] = deck_name
                target_decks[str(target_deck_id)] = target_deck

            for model_id, model in incoming_models.items():
                target_models[str(model_id)] = model

            target_connection.execute(
                "UPDATE col SET decks = ?, models = ?",
                (
                    json.dumps(target_decks, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(target_models, ensure_ascii=False, separators=(",", ":")),
                ),
            )

            def table_columns(connection: sqlite3.Connection, table_name: str) -> list[str]:
                return [
                    str(column["name"])
                    for column in connection.execute(f"PRAGMA table_info({table_name})").fetchall()
                ]

            target_note_columns = table_columns(target_connection, "notes")
            incoming_note_columns = table_columns(incoming_connection, "notes")
            target_card_columns = table_columns(target_connection, "cards")
            incoming_card_columns = table_columns(incoming_connection, "cards")

            target_note_ids = target_connection.execute("SELECT COALESCE(MAX(id), 0) FROM notes").fetchone()[0]
            next_note_id = int(target_note_ids) + 1
            target_card_ids = target_connection.execute("SELECT COALESCE(MAX(id), 0) FROM cards").fetchone()[0]
            next_card_id = int(target_card_ids) + 1

            existing_guids = {
                str(row[0])
                for row in target_connection.execute("SELECT guid FROM notes").fetchall()
            }
            note_id_map: dict[int, int] = {}

            incoming_notes = incoming_connection.execute("SELECT * FROM notes").fetchall()
            for incoming_note in incoming_notes:
                guid = str(incoming_note["guid"])
                if guid in existing_guids:
                    continue
                old_note_id = int(incoming_note["id"])
                new_note_id = next_note_id
                next_note_id += 1
                note_id_map[old_note_id] = new_note_id

                values = []
                columns = []
                for column in incoming_note_columns:
                    if column not in target_note_columns:
                        continue
                    columns.append(column)
                    value = incoming_note[column]
                    if column == "id":
                        value = new_note_id
                    values.append(value)
                placeholders = ",".join("?" for _ in columns)
                target_connection.execute(
                    f"INSERT INTO notes ({','.join(columns)}) VALUES ({placeholders})",
                    values,
                )

            incoming_cards = incoming_connection.execute("SELECT * FROM cards").fetchall()
            for incoming_card in incoming_cards:
                old_note_id = int(incoming_card["nid"])
                new_note_id = note_id_map.get(old_note_id)
                if new_note_id is None:
                    continue
                values = []
                columns = []
                for column in incoming_card_columns:
                    if column not in target_card_columns:
                        continue
                    columns.append(column)
                    value = incoming_card[column]
                    if column == "id":
                        value = next_card_id
                    elif column == "nid":
                        value = new_note_id
                    elif column == "did":
                        value = target_deck_id
                    elif column == "odid":
                        value = 0
                    values.append(value)
                next_card_id += 1
                placeholders = ",".join("?" for _ in columns)
                target_connection.execute(
                    f"INSERT INTO cards ({','.join(columns)}) VALUES ({placeholders})",
                    values,
                )

            target_connection.commit()
        finally:
            incoming_connection.close()
            target_connection.close()

        temporary_output = apkg_path.with_name(apkg_path.name + ".tmp")
        with zipfile.ZipFile(temporary_output, "w", zipfile.ZIP_DEFLATED) as target_archive:
            for source_path in sorted(target_work.rglob("*")):
                if source_path.is_file():
                    target_archive.write(
                        source_path,
                        source_path.relative_to(target_work).as_posix(),
                    )
        os.replace(temporary_output, apkg_path)
    finally:
        base_directory.cleanup()
    return read_apkg_data(apkg_path)


def create_app() -> Flask:
    ensure_data_directories()
    app = Flask(__name__)
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

    @app.get("/")
    def index():
        return render_template("index.html", csv_fields=CSV_FIELDS, field_labels=FIELD_LABELS)

    @app.get("/api/photos")
    def list_photos():
        photos = sorted(
            (
                {
                    "name": path.name,
                    "url": f"/photos/{path.name}",
                    "modified": path.stat().st_mtime,
                }
                for path in PHOTO_DIR.iterdir()
                if path.is_file() and path.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS
            ),
            key=lambda photo: photo["modified"],
            reverse=True,
        )
        return jsonify(photos)

    @app.get("/api/csv-files")
    def list_csv_files():
        files = sorted(path.name for path in CSV_DIR.glob("*.csv") if path.is_file())
        if not files:
            atomic_write(CSV_FILE, serialize_vocabulary([]))
            files = [CSV_FILE.name]
        return jsonify(files=files, default=CSV_FILE.name if CSV_FILE.name in files else "")

    @app.post("/api/photos")
    def save_photo():
        uploaded = request.files.get("photo")
        if uploaded is None or not uploaded.filename:
            return jsonify(error="画像ファイルを選択してください。"), 400
        extension = Path(secure_filename(uploaded.filename)).suffix.lower()
        if extension not in ALLOWED_IMAGE_EXTENSIONS:
            return jsonify(error="対応形式は JPG、PNG、WebP です。"), 400
        filename = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}{extension}"
        uploaded.save(PHOTO_DIR / filename)
        return jsonify(name=filename, url=f"/photos/{filename}"), 201

    @app.get("/api/apkg-files")
    def list_apkg_files():
        files = sorted(
            path.name
            for path in ANKI_DIR.glob("*.apkg")
            if path.is_file()
            and not re.search(r"_\d{8}_\d{4}(?:_\d+)?\.apkg$", path.name, re.I)
        )
        return jsonify(files=files)

    @app.post("/api/apkg")
    def upload_apkg():
        uploaded = request.files.get("apkg")
        if uploaded is None or not uploaded.filename:
            return jsonify(error="読み込むAPKGファイルを選択してください。"), 400
        safe_name = secure_filename(uploaded.filename)
        if not safe_name.lower().endswith(".apkg"):
            return jsonify(error="Ankiデッキは .apkg ファイルを指定してください。"), 400
        filename = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_name}"
        uploaded.save(ANKI_DIR / filename)
        try:
            result = read_apkg_data(ANKI_DIR / filename)
        except (ValueError, OSError) as error:
            (ANKI_DIR / filename).unlink(missing_ok=True)
            return jsonify(error=str(error)), 400
        return jsonify(**result)

    @app.post("/api/apkg/load")
    def load_apkg():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="APKGファイル名をJSONオブジェクトで送信してください。"), 400
        filename = payload.get("file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            return jsonify(error="APKGファイル名が正しくありません。"), 400
        try:
            result = read_apkg_data(ANKI_DIR / filename)
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400
        return jsonify(**result)

    @app.post("/api/csv/filter")
    def filter_csv_rows():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="CSV絞り込み内容をJSONオブジェクトで送信してください。"), 400
        try:
            csv_path = csv_path_for(payload.get("file"))
            rows = read_vocabulary_csv(csv_path.read_text(encoding="utf-8-sig"))
            filtered_rows = filter_vocabulary_rows(
                rows,
                payload.get("lesson_filter", ""),
                payload.get("page_filter", ""),
                payload.get("word_filter", ""),
            )
        except (OSError, ValueError, UnicodeDecodeError) as error:
            return jsonify(error=str(error)), 400
        return jsonify(file=csv_path.name, rows=filtered_rows, fields=CSV_FIELDS)

    @app.post("/api/csv/upload")
    def upload_csv():
        uploaded = request.files.get("csv")
        if uploaded is None or not uploaded.filename:
            return jsonify(error="追加に使うCSVを選択してください。"), 400
        safe_name = secure_filename(uploaded.filename)
        if not safe_name.lower().endswith(".csv"):
            return jsonify(error="CSVファイルを指定してください。"), 400
        filename = f"{time.strftime('%Y%m%d-%H%M%S')}-{safe_name}"
        uploaded.save(CSV_DIR / filename)
        try:
            content = (CSV_DIR / filename).read_text(encoding="utf-8-sig")
            rows = read_vocabulary_csv(content)
        except (OSError, UnicodeDecodeError, ValueError) as error:
            (CSV_DIR / filename).unlink(missing_ok=True)
            return jsonify(error=f"CSVを読み込めません: {error}"), 400
        return jsonify(file=filename, content=content, rows=rows)

    @app.post("/api/apkg/save")
    def save_apkg():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="APKG変更内容をJSONオブジェクトで送信してください。"), 400
        filename = payload.get("file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            return jsonify(error="APKGファイル名が正しくありません。"), 400
        deck_renames = payload.get("deck_renames", {})
        deck_deletes = payload.get("deck_deletes", [])
        note_updates = payload.get("note_updates", [])
        note_deletes = payload.get("note_deletes", [])
        if not isinstance(deck_renames, dict) or not isinstance(deck_deletes, list):
            return jsonify(error="デッキ変更内容の形式が正しくありません。"), 400
        if not isinstance(note_updates, list) or not isinstance(note_deletes, list):
            return jsonify(error="ノート変更内容の形式が正しくありません。"), 400
        try:
            result = save_apkg_data(
                ANKI_DIR / filename,
                deck_renames,
                deck_deletes,
                note_updates,
                note_deletes,
            )
        except (ValueError, OSError, zipfile.BadZipFile) as error:
            return jsonify(error=str(error)), 400
        return jsonify(**result)

    @app.post("/api/apkg/add")
    def add_to_apkg():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="APKG追加内容をJSONオブジェクトで送信してください。"), 400
        filename = payload.get("file")
        csv_filename = payload.get("csv_file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            return jsonify(error="APKGファイル名が正しくありません。"), 400
        if not isinstance(csv_filename, str) or Path(csv_filename).name != csv_filename:
            return jsonify(error="CSVファイル名が正しくありません。"), 400
        try:
            preset = validate_preset(payload.get("preset"))
            destination_deck_name = payload.get("destination_deck_name")
            destination_subdeck_name = payload.get("destination_subdeck_name", "")
            if not isinstance(destination_deck_name, str) or not destination_deck_name.strip():
                raise ValueError("追加先のデッキ名・階層を入力してください。")
            deck_name = destination_deck_name.strip().strip("::")
            if isinstance(destination_subdeck_name, str) and destination_subdeck_name.strip():
                deck_name = f"{deck_name}::{destination_subdeck_name.strip().strip('::')}"
            preset["deck_name"] = deck_name

            csv_path = csv_path_for(csv_filename)
            rows = read_vocabulary_csv(csv_path.read_text(encoding="utf-8-sig"))
            rows = filter_vocabulary_rows(
                rows,
                payload.get("lesson_filter", ""),
                payload.get("page_filter", ""),
                payload.get("word_filter", ""),
            )
            if not rows:
                raise ValueError("指定した絞り込み条件に一致するCSV行がありません。")
            result = add_vocabulary_to_apkg(ANKI_DIR / filename, preset, rows)
            return jsonify(**result)
        except (FileNotFoundError, ValueError, OSError, zipfile.BadZipFile) as error:
            return jsonify(error=str(error)), 400

    @app.get("/photos/<path:filename>")
    def photo_file(filename: str):
        return send_from_directory(PHOTO_DIR, filename)

    @app.post("/api/ocr/<path:filename>")
    def run_ocr(filename: str):
        photo_path = PHOTO_DIR / Path(filename).name
        if not photo_path.is_file() or photo_path.suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS:
            return jsonify(error="指定された写真が見つかりません。"), 404
        try:
            from PIL import Image, ImageOps
            from PIL import UnidentifiedImageError
            import pytesseract

            with Image.open(photo_path) as image:
                image = ImageOps.exif_transpose(image)
                image, orientation_warning = _correct_image_orientation(
                    image, pytesseract
                )
                pages = preprocess_ocr_images(image)
            recognized_pages = []
            alternate_pages = []
            for page in pages:
                recognized_pages.append(
                    pytesseract.image_to_string(
                        page, lang="eng+jpn", config="--psm 6"
                    ).strip()
                )
                alternate_pages.append(
                    pytesseract.image_to_string(
                        page, lang="eng+jpn", config="--psm 11"
                    ).strip()
                )
            text = "\n\n".join(page for page in recognized_pages if page)
            alternate_text = "\n\n".join(page for page in alternate_pages if page)
            if not text:
                text, alternate_text = alternate_text, ""
        except ImportError as error:
            return jsonify(error=f"OCR依存パッケージを読み込めません: {error}"), 503
        except (
            pytesseract.pytesseract.TesseractNotFoundError,
            pytesseract.TesseractError,
        ) as error:
            return jsonify(
                error=(
                    "Tesseract OCRを実行できません。Tesseract本体と eng / jpn "
                    f"言語データを確認してください。詳細: {error}"
                )
            ), 503
        except UnidentifiedImageError as error:
            return jsonify(error=f"画像ファイルを開けません: {error}"), 400
        except OSError as error:
            return jsonify(error=f"OCR対象の画像を読み込めません: {error}"), 500
        warnings = [orientation_warning] if orientation_warning else []
        if not text.strip():
            warnings.append(
                "文字を読み取れませんでした。明るくして、ページに近づき、正面から撮影してください。"
            )
            return jsonify(
                text="",
                alternate_text="",
                warning=" ".join(warnings),
            )
        return jsonify(
            text=text,
            alternate_text=alternate_text,
            warning=" ".join(warnings) if warnings else None,
        )

    @app.post("/api/gemini/csv")
    def create_gemini_csv():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Geminiへの依頼内容をJSONオブジェクトで送信してください。"), 400
        photo_names = payload.get("photos")
        if photo_names is None:
            photo_names = [payload.get("photo")] if payload.get("photo") else []
        if not isinstance(photo_names, list) or not photo_names:
            return jsonify(error="Geminiに渡す写真を選択してください。"), 400
        ocr_text = payload.get("ocr_text")
        alternate_ocr_text = payload.get("alternate_ocr_text", "")
        try:
            target = csv_path_for(payload.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not target.is_file():
            return jsonify(error=f"先に保存済みCSVを読み込んでください: {target.name}"), 404
        photo_paths = []
        for photo_name in photo_names:
            if (
                not isinstance(photo_name, str)
                or Path(photo_name).name != photo_name
                or Path(photo_name).suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS
                or not (PHOTO_DIR / photo_name).is_file()
            ):
                return jsonify(error=f"指定された写真が見つかりません: {photo_name}"), 400
            photo_paths.append(PHOTO_DIR / photo_name)
        if not isinstance(ocr_text, str) or not ocr_text.strip() or len(ocr_text) > 100_000:
            return jsonify(error="OCR結果がありません、またはサイズ上限を超えています。"), 400
        if not isinstance(alternate_ocr_text, str) or len(alternate_ocr_text) > 100_000:
            return jsonify(error="補助OCR結果の形式が正しくありません。"), 400
        try:
            read_vocabulary_csv(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            return jsonify(error=f"選択したCSVを読み込めません: {error}"), 400
        try:
            api_key = GEMINI_API_KEY_FILE.read_text(encoding="utf-8").strip()
        except OSError as error:
            return jsonify(
                error=(
                    "Gemini APIキーを読み込めません。"
                    "Data/config/gemini_api_key.txt にAPIキーを貼り付けてください。"
                    f" 詳細: {error}"
                )
            ), 400
        if not api_key:
            return jsonify(
                error=(
                    "Gemini APIキーが空です。"
                    "Data/config/gemini_api_key.txt にAPIキーを貼り付けてください。"
                )
            ), 400
        try:
            generated_content = generate_gemini_csv(
                api_key,
                photo_paths[0],
                ocr_text,
                alternate_ocr_text,
                photo_paths[1:] or None,
            )
            rows = read_vocabulary_csv(remove_csv_code_fence(generated_content))
            if not rows:
                raise ValueError("Geminiが語彙データを返しませんでした。")
            if any(not row["english_word"] for row in rows):
                raise ValueError("Geminiの出力に英単語が空の行があります。画像と出力を確認してください。")
        except ImportError as error:
            return jsonify(error=f"Gemini SDKを読み込めません。依存関係をインストールしてください: {error}"), 503
        except (OSError, ValueError) as error:
            return jsonify(error=str(error)), 502
        content = serialize_vocabulary(rows)
        return jsonify(content=content, rows=rows, fields=CSV_FIELDS, file=target.name)

    @app.get("/api/csv")
    def get_csv():
        try:
            path = csv_path_for(request.args.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if path.exists():
            content = path.read_text(encoding="utf-8-sig")
        elif request.args.get("file"):
            return jsonify(error=f"保存済みCSVが見つかりません: {path.name}"), 404
        else:
            output = io.StringIO(newline="")
            csv.writer(output).writerow(CSV_FIELDS)
            content = output.getvalue()
        try:
            rows = read_vocabulary_csv(content)
        except ValueError as error:
            return jsonify(error=f"保存済みCSVを読み込めません: {error}"), 400
        return jsonify(content=content, rows=rows, fields=CSV_FIELDS, file=path.name)

    @app.put("/api/csv")
    def put_csv():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="CSVデータをJSONオブジェクトで送信してください。"), 400
        content = payload.get("content")
        try:
            path = csv_path_for(payload.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not isinstance(content, str) or len(content) > 2_000_000:
            return jsonify(error="CSVデータがありません、またはサイズ上限を超えています。"), 400
        try:
            read_vocabulary_csv(content)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        atomic_write(path, content)
        return jsonify(saved=True, file=path.name)

    @app.post("/api/csv/map")
    def map_csv_content():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="マッピング内容をJSONオブジェクトで送信してください。"), 400
        content = payload.get("ocr_text")
        if not isinstance(content, str) or not content.strip():
            return jsonify(error="先にOCRを実行し、結果を確認してください。"), 400
        if len(content) > 2_000_000:
            return jsonify(error="OCR結果のサイズ上限を超えています。"), 400
        try:
            target = csv_path_for(payload.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not target.is_file():
            return jsonify(error=f"先に保存済みCSVを読み込んでください: {target.name}"), 404
        mapped_content, report = map_ocr_to_vocabulary_csv(content)
        return jsonify(content=mapped_content, report=report, file=target.name)

    @app.post("/api/csv/merge")
    def merge_csv_content():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="マージ内容をJSONオブジェクトで送信してください。"), 400
        content = payload.get("content")
        if not isinstance(content, str) or len(content) > 2_000_000:
            return jsonify(error="修正済みCSVがありません、またはサイズ上限を超えています。"), 400
        try:
            path = csv_path_for(payload.get("file"))
            incoming_rows = read_vocabulary_csv(remove_csv_code_fence(content))
            if not incoming_rows:
                raise ValueError("マージできるデータ行がありません。")
            if not path.exists():
                existing_rows = []
            else:
                existing_rows = read_vocabulary_csv(path.read_text(encoding="utf-8-sig"))
            merged_rows, counts = merge_vocabulary_rows(existing_rows, incoming_rows)
        except (OSError, ValueError) as error:
            return jsonify(error=str(error)), 400
        merged_content = serialize_vocabulary(merged_rows)
        atomic_write(path, merged_content)
        return jsonify(
            saved=True,
            file=path.name,
            content=merged_content,
            rows=merged_rows,
            counts=counts,
        )

    @app.get("/download/csv")
    def download_csv():
        try:
            path = csv_path_for(request.args.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if path.is_file():
            return send_file(
                path,
                as_attachment=True,
                download_name=path.name,
                mimetype="text/csv",
            )
        if request.args.get("file"):
            return jsonify(error=f"保存済みCSVが見つかりません: {path.name}"), 404
        output = io.StringIO(newline="")
        csv.writer(output).writerow(CSV_FIELDS)
        content = output.getvalue()
        return Response(
            content,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{secure_filename(path.name)}"'},
        )

    @app.get("/api/prompt")
    def get_prompt():
        try:
            content = PROMPT_FILE.read_text(encoding="utf-8")
        except OSError as error:
            return jsonify(error=f"Copilot用プロンプトを読み込めません: {error}"), 500
        return jsonify(content=content, path=str(PROMPT_FILE.relative_to(ROOT_DIR)))

    @app.post("/api/prompt")
    def build_prompt():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="プロンプトの情報をJSONオブジェクトで送信してください。"), 400
        photo_name = payload.get("photo")
        ocr_text = payload.get("ocr_text")
        alternate_ocr_text = payload.get("alternate_ocr_text", "")
        mapping_report = payload.get("mapping_report")
        mapped_content = payload.get("mapped_content")
        try:
            target = csv_path_for(payload.get("file"))
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if (
            not isinstance(photo_name, str)
            or Path(photo_name).name != photo_name
            or Path(photo_name).suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS
            or not (PHOTO_DIR / photo_name).is_file()
        ):
            return jsonify(error="指定された写真が見つかりません。"), 400
        if not isinstance(ocr_text, str) or len(ocr_text) > 1_000_000:
            return jsonify(error="OCR結果がありません、またはサイズ上限を超えています。"), 400
        if not isinstance(alternate_ocr_text, str) or len(alternate_ocr_text) > 1_000_000:
            return jsonify(error="補助OCR結果の形式が正しくありません。"), 400
        if not isinstance(mapping_report, dict) or not isinstance(mapped_content, str):
            return jsonify(error="先にOCR結果をCSVへマッピングしてください。"), 400
        try:
            template = PROMPT_FILE.read_text(encoding="utf-8")
        except OSError as error:
            return jsonify(error=f"Copilot用プロンプトを読み込めません: {error}"), 500
        context = (
            "\n\n## 今回の対象\n"
            f"- 対象画像: `Data/Photo/{photo_name}`\n"
            f"- 反映先CSV: `Data/CSV/{target.name}`\n"
            "\n## ローカルOCR結果\n"
            "```text\n"
            f"{ocr_text}\n"
            "```\n"
            + (
                "\n## 補助OCR結果（別レイアウト）\n"
                "```text\n"
                f"{alternate_ocr_text}\n"
                "```\n"
                if alternate_ocr_text.strip()
                else ""
            )
            + "\n## ローカル列マッピング結果\n"
            f"```json\n{json.dumps(mapping_report, ensure_ascii=False, indent=2)}\n```\n"
            "\n## マッピング済みCSV\n"
            "```csv\n"
            f"{mapped_content}\n"
            "```\n"
        )
        return jsonify(
            content=f"{template.rstrip()}\n{context}",
            path=str(PROMPT_FILE.relative_to(ROOT_DIR)),
            file=target.name,
        )

    @app.get("/api/presets")
    def get_presets():
        try:
            return jsonify(presets=read_presets(), fields=FIELD_LABELS)
        except ValueError as error:
            return jsonify(error=str(error)), 500

    @app.post("/api/presets")
    def save_preset():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="プリセットをJSONオブジェクトで送信してください。"), 400
        try:
            preset = validate_preset(payload)
            presets = read_presets()
        except ValueError as error:
            return jsonify(error=str(error)), 400
        presets = [item for item in presets if item.get("name") != preset["name"]]
        presets.append(preset)
        atomic_write(PRESET_FILE, json.dumps(presets, ensure_ascii=False, indent=2) + "\n")
        return jsonify(presets=presets)

    @app.post("/api/anki")
    def create_anki_package():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Anki設定をJSONオブジェクトで送信してください。"), 400
        try:
            preset = validate_preset(payload.get("preset"))
            destination_deck_name = payload.get("destination_deck_name")
            destination_subdeck_name = payload.get("destination_subdeck_name", "")
            if destination_deck_name is not None:
                if not isinstance(destination_deck_name, str) or not destination_deck_name.strip():
                    raise ValueError("追加先のデッキ名を入力するか、既存デッキを選択してください。")
                deck_name = destination_deck_name.strip().strip("::")
                if isinstance(destination_subdeck_name, str) and destination_subdeck_name.strip():
                    subdeck = destination_subdeck_name.strip().strip("::")
                    deck_name = f"{deck_name}::{subdeck}"
                preset["deck_name"] = deck_name
            csv_path = csv_path_for(payload.get("csv_file"))
            rows = read_vocabulary_csv(csv_path.read_text(encoding="utf-8-sig"))
            rows = filter_vocabulary_rows(
                rows,
                payload.get("lesson_filter", ""),
                payload.get("page_filter", ""),
                payload.get("word_filter", ""),
            )
            if not rows:
                raise ValueError("指定した絞り込み条件に一致するCSV行がありません。")
            timestamp = time.strftime("%Y%m%d-%H%M%S")
            safe_name = secure_filename(preset["name"]) or "anki-deck"
            output = ANKI_DIR / f"{safe_name}-{timestamp}.apkg"
            build_apkg(rows, preset, output)
        except FileNotFoundError:
            return jsonify(error="先にAnki作成に使うCSVを選択し、保存してください。"), 400
        except (ValueError, OSError) as error:
            return jsonify(error=str(error)), 400
        return jsonify(filename=output.name, url=f"/anki/{output.name}")

    @app.get("/anki/<path:filename>")
    def anki_file(filename: str):
        return send_from_directory(ANKI_DIR, filename, as_attachment=True)

    @app.errorhandler(413)
    def request_too_large(_error):
        return jsonify(error="画像サイズの上限（25 MB）を超えています。"), 413

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
