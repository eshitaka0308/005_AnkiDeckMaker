import csv
import datetime
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import app as app_module
from PIL import Image


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temporary_directory.name)
        self.client = app_module.app.test_client()
        self.path_patches = [
            patch.object(app_module, "DATA_DIR", self.data_dir),
            patch.object(app_module, "PHOTO_DIR", self.data_dir / "Photo"),
            patch.object(app_module, "CSV_DIR", self.data_dir / "CSV"),
            patch.object(app_module, "ANKI_DIR", self.data_dir / "Anki"),
            patch.object(app_module, "CONFIG_DIR", self.data_dir / "config"),
            patch.object(
                app_module,
                "GOOGLE_PHOTOS_OAUTH_CLIENT_FILE",
                self.data_dir / "config" / "google_photos_oauth_client.json",
            ),
            patch.object(app_module, "PRESET_FILE", self.data_dir / "config" / "anki_presets.json"),
            patch.object(
                app_module,
                "GEMINI_API_KEY_FILE",
                self.data_dir / "config" / "gemini_api_key.txt",
            ),
            patch.object(app_module, "CSV_FILE", self.data_dir / "CSV" / "vocabulary.csv"),
        ]
        for patcher in self.path_patches:
            patcher.start()
        app_module.GOOGLE_PHOTOS_OAUTH_STATES.clear()
        app_module.GOOGLE_PHOTOS_TOKENS.clear()
        app_module.GOOGLE_PHOTOS_PICKER_SESSIONS.clear()
        self.orientation_patch = patch(
            "pytesseract.image_to_osd",
            return_value={"rotate": "0"},
        )
        self.orientation_patch.start()
        app_module.ensure_data_directories()

    def tearDown(self):
        self.orientation_patch.stop()
        for patcher in reversed(self.path_patches):
            patcher.stop()
        self.temporary_directory.cleanup()

    def test_upload_photo_and_reject_unsupported_type(self):
        response = self.client.post(
            "/api/photos",
            data={"photo": (io.BytesIO(b"image-bytes"), "lesson.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue((self.data_dir / "Photo" / response.json["name"]).exists())

        rejected = self.client.post(
            "/api/photos",
            data={"photo": (io.BytesIO(b"not an image"), "lesson.gif")},
            content_type="multipart/form-data",
        )
        self.assertEqual(rejected.status_code, 400)

    def test_photo_list_includes_file_modification_times_for_sorting(self):
        photo_dir = self.data_dir / "Photo"
        older_photo = photo_dir / "lesson-2.jpg"
        newer_photo = photo_dir / "lesson-10.jpg"
        Image.new("RGB", (10, 10), "white").save(older_photo)
        Image.new("RGB", (10, 10), "white").save(newer_photo)
        older_photo_time = 1_700_000_000
        newer_photo_time = 1_700_000_100
        os.utime(older_photo, (older_photo_time, older_photo_time))
        os.utime(newer_photo, (newer_photo_time, newer_photo_time))

        response = self.client.get("/api/photos")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([photo["name"] for photo in response.json], ["lesson-10.jpg", "lesson-2.jpg"])
        self.assertEqual(
            [photo["modified"] for photo in response.json],
            [newer_photo_time, older_photo_time],
        )

    def test_ocr_preprocesses_and_upscales_low_resolution_image(self):
        image_path = self.data_dir / "Photo" / "lesson.jpg"
        Image.new("RGB", (80, 100), "white").save(image_path)
        with patch(
            "pytesseract.image_to_string",
            side_effect=["recognized words", "alternate words"],
        ) as ocr:
            response = self.client.post("/api/ocr/lesson.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "recognized words")
        self.assertEqual(response.json["alternate_text"], "alternate words")
        image_argument = ocr.call_args.args[0]
        self.assertEqual(image_argument.size, (960, 1200))
        self.assertEqual(ocr.call_args_list[0].kwargs["config"], "--psm 6")
        self.assertEqual(ocr.call_args_list[1].kwargs["config"], "--psm 11")

    def test_ocr_corrects_quarter_turn_before_splitting_pages(self):
        image_path = self.data_dir / "Photo" / "sideways.jpg"
        Image.new("RGB", (400, 300), "white").save(image_path)
        with (
            patch("pytesseract.image_to_osd", return_value={"rotate": "90"}) as osd,
            patch(
                "pytesseract.image_to_string",
                side_effect=["recognized words", "alternate words"],
            ) as ocr,
        ):
            response = self.client.post("/api/ocr/sideways.jpg")

        self.assertEqual(response.status_code, 200)
        osd.assert_called_once()
        self.assertEqual(ocr.call_count, 2)
        self.assertEqual(ocr.call_args_list[0].args[0].size, (900, 1200))

    def test_orientation_correction_uses_tesseract_rotation_direction(self):
        import pytesseract

        image = Image.new("RGB", (2, 3))
        image.putdata(
            [
                (255, 0, 0),
                (0, 255, 0),
                (0, 0, 255),
                (255, 255, 0),
                (0, 0, 0),
                (255, 255, 255),
            ]
        )
        expected_top_left = {
            0: (0, 0),
            90: (0, 2),
            180: (1, 2),
            270: (1, 0),
        }

        for rotation, source_pixel in expected_top_left.items():
            with self.subTest(rotation=rotation):
                with patch(
                    "pytesseract.image_to_osd",
                    return_value={"rotate": str(rotation)},
                ):
                    corrected, warning = app_module._correct_image_orientation(
                        image, pytesseract
                    )

                self.assertIsNone(warning)
                expected_size = (2, 3) if rotation in (0, 180) else (3, 2)
                self.assertEqual(corrected.size, expected_size)
                self.assertEqual(
                    corrected.getpixel((0, 0)),
                    image.getpixel(source_pixel),
                )

    def test_ocr_applies_exif_orientation_before_osd(self):
        image_path = self.data_dir / "Photo" / "exif-sideways.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (400, 300), "white").save(image_path, exif=exif)
        with (
            patch("pytesseract.image_to_osd", return_value={"rotate": "0"}) as osd,
            patch(
                "pytesseract.image_to_string",
                side_effect=["recognized words", "alternate words"],
            ),
        ):
            response = self.client.post("/api/ocr/exif-sideways.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(osd.call_args.args[0].size, (300, 400))

    def test_ocr_continues_with_warning_when_orientation_detection_fails(self):
        import pytesseract

        image_path = self.data_dir / "Photo" / "orientation-error.jpg"
        Image.new("RGB", (80, 100), "white").save(image_path)
        with (
            patch(
                "pytesseract.image_to_osd",
                side_effect=pytesseract.TesseractError(1, "osd data unavailable"),
            ),
            patch(
                "pytesseract.image_to_string",
                side_effect=["recognized words", "alternate words"],
            ),
        ):
            response = self.client.post("/api/ocr/orientation-error.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "recognized words")
        self.assertIn("向きを自動判定できませんでした", response.json["warning"])

    def test_ocr_splits_a_landscape_spread_and_keeps_page_order(self):
        image_path = self.data_dir / "Photo" / "spread.jpg"
        Image.new("RGB", (360, 300), "white").save(image_path)
        with patch(
            "pytesseract.image_to_string",
            side_effect=["left page", "left alternate", "right page", "right alternate"],
        ) as ocr:
            response = self.client.post("/api/ocr/spread.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "left page\n\nright page")
        self.assertEqual(response.json["alternate_text"], "left alternate\n\nright alternate")
        self.assertEqual(ocr.call_count, 4)
        self.assertEqual([call.args[0].size for call in ocr.call_args_list], [(720, 1200)] * 4)

    def test_spread_split_avoids_a_dark_center_gutter(self):
        import numpy as np
        image = Image.new("RGB", (800, 500), "white")
        from PIL import ImageDraw

        ImageDraw.Draw(image).rectangle((392, 0, 407, 499), fill=(70, 70, 70))
        split = app_module._find_gutter_split(np.asarray(image))

        self.assertGreater(split, 360)
        self.assertLess(split, 440)
        self.assertFalse(392 <= split <= 407)

    def test_preprocessing_keeps_red_ink_dark_and_suppresses_light_grid(self):
        import numpy as np
        from PIL import ImageDraw

        image = Image.new("RGB", (300, 400), (248, 246, 246))
        draw = ImageDraw.Draw(image)
        for y in range(20, 400, 16):
            draw.line((0, y, 299, y), fill=(235, 231, 231), width=1)
        draw.line((45, 120, 255, 120), fill=(255, 0, 0), width=10)
        draw.line((45, 190, 255, 190), fill=(0, 0, 0), width=10)

        processed = np.asarray(app_module.preprocess_ocr_images(image)[0])

        self.assertLess(int(np.median(processed[360, 200:700])), 80)
        self.assertLess(int(np.median(processed[570, 200:700])), 80)
        self.assertGreater(int(np.median(processed[450, 200:700])), 220)

    def test_ocr_uses_alternate_layout_when_main_layout_finds_no_text(self):
        image_path = self.data_dir / "Photo" / "alternate.jpg"
        Image.new("RGB", (80, 100), "white").save(image_path)
        with patch(
            "pytesseract.image_to_string",
            side_effect=[" \n", "alternate words"],
        ):
            response = self.client.post("/api/ocr/alternate.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "alternate words")
        self.assertEqual(response.json["alternate_text"], "")

    def test_ocr_does_not_upscale_an_already_detailed_page(self):
        with Image.new("RGB", (1600, 2400), "white") as image:
            processed = app_module.preprocess_ocr_images(image)
        self.assertEqual(len(processed), 1)
        self.assertEqual(processed[0].size, (1600, 2400))

    def test_skew_estimator_detects_rotated_text_rows(self):
        from PIL import ImageDraw
        import numpy as np

        image = Image.new("RGB", (800, 1000), "white")
        draw = ImageDraw.Draw(image)
        for y in range(100, 900, 60):
            draw.line((100, y, 700, y), fill="black", width=4)
        rotated = image.rotate(4, fillcolor="white")
        gray = np.asarray(rotated.convert("L"))

        self.assertAlmostEqual(app_module.estimate_skew_angle(gray), -4, delta=0.5)

    def test_ocr_rectifies_a_perspective_skewed_page(self):
        from PIL import ImageDraw

        image = Image.new("RGB", (500, 700), "white")
        ImageDraw.Draw(image).polygon(
            [(120, 50), (360, 110), (450, 630), (20, 530)],
            fill=(235, 235, 235),
            outline=(20, 20, 20),
            width=5,
        )
        processed = app_module.preprocess_ocr_images(image)

        self.assertEqual(len(processed), 1)
        self.assertGreater(processed[0].width, 950)
        self.assertEqual(processed[0].height, 1200)

    def test_ocr_returns_warning_when_no_text_is_recognized(self):
        image_path = self.data_dir / "Photo" / "blank.jpg"
        Image.new("RGB", (80, 100), "white").save(image_path)
        with patch("pytesseract.image_to_string", return_value=" \n\n") as ocr:
            response = self.client.post("/api/ocr/blank.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "")
        self.assertIn("文字を読み取れませんでした", response.json["warning"])
        self.assertEqual(ocr.call_count, 2)

    def test_csv_requires_expected_headers_and_saves_valid_csv(self):
        invalid = self.client.put("/api/csv", json={"content": "word,meaning\nhello,こんにちは\n"})
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(app_module.CSV_FILE.exists())
        download = self.client.get("/download/csv")
        self.assertEqual(download.mimetype, "text/csv")
        self.assertIn(b"lesson,word_number,english_word", download.data)
        download.close()

        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "1", "hello", "名詞", "こんにちは", "Hello, world.", "こんにちは。", "10"])
        valid = self.client.put("/api/csv", json={"content": output.getvalue()})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(app_module.read_vocabulary_csv(app_module.CSV_FILE.read_text()), [{
            "lesson": "1",
            "word_number": "1",
            "english_word": "hello",
            "part_of_speech": "名詞",
            "meaning": "こんにちは",
            "english_example": "Hello, world.",
            "japanese_translation": "こんにちは。",
            "page_number": "10",
        }])
        downloaded = self.client.get("/download/csv")
        self.assertIn(b"Hello, world.", downloaded.data)
        downloaded.close()

    def test_csv_is_sorted_by_lesson_and_word_number_when_loaded_and_saved(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["Lesson 10", "1039", "pop", "", "", "", "", "212"])
        writer.writerow(["Lesson 2", "10", "ten", "", "", "", "", "20"])
        writer.writerow(["Lesson 9", "1038", "photo", "", "", "", "", "212"])
        writer.writerow(["Lesson 2", "3", "three", "", "", "", "", "20"])

        saved = self.client.put("/api/csv", json={"content": output.getvalue()})
        self.assertEqual(saved.status_code, 200)

        loaded = self.client.get("/api/csv")
        self.assertEqual(
            [(row["lesson"], row["word_number"]) for row in loaded.json["rows"]],
            [
                ("Lesson 2", "3"),
                ("Lesson 2", "10"),
                ("Lesson 9", "1038"),
                ("Lesson 10", "1039"),
            ],
        )
        saved_rows = app_module.read_vocabulary_csv(app_module.CSV_FILE.read_text())
        self.assertEqual(
            [(row["lesson"], row["word_number"]) for row in saved_rows],
            [
                ("Lesson 2", "3"),
                ("Lesson 2", "10"),
                ("Lesson 9", "1038"),
                ("Lesson 10", "1039"),
            ],
        )

        downloaded = self.client.get("/download/csv")
        downloaded_rows = app_module.read_vocabulary_csv(downloaded.data.decode("utf-8-sig"))
        self.assertEqual(
            [(row["lesson"], row["word_number"]) for row in downloaded_rows],
            [
                ("Lesson 2", "3"),
                ("Lesson 2", "10"),
                ("Lesson 9", "1038"),
                ("Lesson 10", "1039"),
            ],
        )

    def test_select_and_map_saved_csv_using_recognized_headers(self):
        target = self.data_dir / "CSV" / "lesson-1.csv"
        target.write_text(",".join(app_module.CSV_FIELDS) + "\n", encoding="utf-8")
        files = self.client.get("/api/csv-files")
        self.assertIn("lesson-1.csv", files.json["files"])
        loaded = self.client.get("/api/csv?file=lesson-1.csv")
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json["file"], "lesson-1.csv")

        mapped = self.client.post(
            "/api/csv/map",
            json={
                "file": "lesson-1.csv",
                "ocr_text": "Lesson,単語番号,英単語,品詞,意味,英語例文,例文和訳,ページ番号\n"
                "1,2,apple,名詞,りんご,An apple.,りんご。,10\n",
            },
        )
        self.assertEqual(mapped.status_code, 200, mapped.json)
        self.assertEqual(mapped.json["report"]["mergeable_rows"], 1)
        self.assertEqual(mapped.json["report"]["field_map"]["english_word"], "英単語")
        self.assertEqual(
            app_module.read_vocabulary_csv(mapped.json["content"])[0]["english_word"],
            "apple",
        )

    def test_gemini_creates_csv_from_selected_photo_without_local_ocr(self):
        photo_path = self.data_dir / "Photo" / "lesson-1.jpg"
        Image.new("RGB", (20, 20), "white").save(photo_path)
        csv_path = self.data_dir / "CSV" / "lesson-1.csv"
        csv_path.write_text(",".join(app_module.CSV_FIELDS) + "\n", encoding="utf-8")
        app_module.GEMINI_API_KEY_FILE.write_text("test-api-key\n", encoding="utf-8")
        generated = json.dumps([{
            "lesson": "1",
            "word_number": "2",
            "english_word": "apple",
            "part_of_speech": "noun",
            "meaning": "りんご",
            "english_example": "An apple.",
            "japanese_translation": "りんご。",
            "page_number": "10",
        }])
        with patch("app.generate_gemini_csv", return_value=generated) as generate:
            response = self.client.post(
                "/api/gemini/csv",
                json={
                    "file": "lesson-1.csv",
                    "photo": "lesson-1.jpg",
                },
            )

        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["rows"][0]["english_word"], "apple")
        self.assertEqual(response.json["fields"], app_module.CSV_FIELDS)
        self.assertEqual(response.json["file"], "lesson-1.csv")
        generate.assert_called_once_with(
            "test-api-key",
            photo_path,
            None,
        )

    def test_gemini_reports_the_local_api_key_path_when_missing(self):
        Image.new("RGB", (20, 20), "white").save(self.data_dir / "Photo" / "lesson.jpg")
        (self.data_dir / "CSV" / "lesson.csv").write_text(
            ",".join(app_module.CSV_FIELDS) + "\n",
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/gemini/csv",
            json={
                "file": "lesson.csv",
                "photo": "lesson.jpg",
                "ocr_text": "apple",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Data/config/gemini_api_key.txt", response.json["error"])

    def test_gemini_sdk_receives_preprocessed_photo_with_structured_output_only(self):
        photo_path = self.data_dir / "Photo" / "lesson.jpg"
        Image.new("RGB", (100, 80), "white").save(photo_path)
        with patch("google.genai.Client") as client_factory:
            client = client_factory.return_value
            client.models.generate_content.return_value.text = "[]"
            result = app_module.generate_gemini_csv(
                "test-api-key",
                photo_path,
            )

        self.assertEqual(result, "[]")
        request = client.models.generate_content.call_args.kwargs
        self.assertEqual(request["model"], app_module.GEMINI_MODEL)
        self.assertEqual(request["config"].temperature, 0)
        self.assertEqual(request["config"].response_mime_type, "application/json")
        self.assertEqual(
            request["config"].response_json_schema["items"]["required"],
            app_module.CSV_FIELDS,
        )
        self.assertEqual(
            request["config"].thinking_config.thinking_level.value.lower(),
            "low",
        )
        self.assertNotIn("OCR", request["contents"][0])
        self.assertEqual(request["contents"][1].inline_data.mime_type, "image/jpeg")

    def test_gemini_retries_503_then_uses_fallback_model(self):
        from google.genai import errors

        response = type("Response", (), {"text": "[]"})()
        overloaded = errors.APIError(503, {"error": {"message": "busy"}})
        with (
            patch("google.genai.Client") as client_factory,
            patch("app.time.sleep") as sleep,
        ):
            client = client_factory.return_value
            client.models.generate_content.side_effect = [overloaded] * 3 + [response]
            result = app_module._send_gemini_csv_request("test-api-key", "prompt", [])

        self.assertEqual(result, "[]")
        self.assertEqual(
            [call.kwargs["model"] for call in client.models.generate_content.call_args_list],
            [app_module.GEMINI_MODEL] * 3 + [app_module.GEMINI_FALLBACK_MODEL],
        )
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    def test_gemini_json_rows_require_exact_string_fields(self):
        valid_row = {field: "" for field in app_module.CSV_FIELDS}
        valid_row["english_word"] = "apple"

        rows = app_module.parse_gemini_vocabulary_json(json.dumps([valid_row]))
        self.assertEqual(rows[0]["english_word"], "apple")
        with self.assertRaisesRegex(ValueError, "必要なCSV列"):
            app_module.parse_gemini_vocabulary_json(json.dumps([{"english_word": "apple"}]))
        valid_row["word_number"] = 1
        with self.assertRaisesRegex(ValueError, "文字列以外"):
            app_module.parse_gemini_vocabulary_json(json.dumps([valid_row]))

    def test_gemini_lesson_names_discard_printed_subtitles(self):
        rows = []
        for lesson in (
            "Lesson 10 Read",
            "Lesson 10 Word Square",
            "12-2",
            "12-3",
        ):
            entry = {field: "" for field in app_module.CSV_FIELDS}
            entry["lesson"] = lesson
            entry["english_word"] = "apple"
            rows.extend(app_module.parse_gemini_vocabulary_json(json.dumps([entry])))

        self.assertEqual(
            [row["lesson"] for row in rows],
            ["Lesson 10", "Lesson 10", "Lesson 12", "Lesson 12"],
        )

    def test_csv_list_creates_a_selectable_starter_when_directory_is_empty(self):
        response = self.client.get("/api/csv-files")
        self.assertEqual(response.json["files"], ["vocabulary.csv"])
        self.assertEqual(response.json["default"], "vocabulary.csv")
        self.assertTrue(app_module.CSV_FILE.is_file())

    def test_unrecognized_ocr_headers_return_actionable_mapping_warning(self):
        mapped_content, report = app_module.map_ocr_to_vocabulary_csv(
            "apple 名詞 りんご\nAn apple a day.\n"
        )
        self.assertEqual(report["mapped_fields"], [])
        self.assertEqual(report["mergeable_rows"], 0)
        self.assertTrue(report["warnings"])
        self.assertEqual(app_module.read_vocabulary_csv(mapped_content), [])

    def test_merge_updates_nonempty_fields_and_appends_new_rows(self):
        existing = [{
            "lesson": "1",
            "word_number": "2",
            "english_word": "apple",
            "part_of_speech": "名詞",
            "meaning": "リンゴ",
            "english_example": "An apple a day.",
            "japanese_translation": "一日一個のリンゴ。",
            "page_number": "10",
        }]
        corrected = [
            {
                **existing[0],
                "meaning": "りんご",
                "english_example": "",
                "japanese_translation": "",
            },
            {
                "lesson": "1",
                "word_number": "3",
                "english_word": "book",
                "part_of_speech": "名詞",
                "meaning": "本",
                "english_example": "I read a book.",
                "japanese_translation": "本を読みます。",
                "page_number": "10",
            },
        ]
        merged, counts = app_module.merge_vocabulary_rows(existing, corrected)
        self.assertEqual(counts, {"added": 1, "updated": 1, "unchanged": 0})
        self.assertEqual(merged[0]["meaning"], "りんご")
        self.assertEqual(merged[0]["english_example"], "An apple a day.")
        self.assertEqual(merged[1]["english_word"], "book")

    def test_merge_endpoint_rejects_rows_without_identity_and_keeps_file(self):
        filename = "vocabulary.csv"
        before = ",".join(app_module.CSV_FIELDS) + "\n"
        app_module.CSV_FILE.write_text(before, encoding="utf-8")
        invalid_content = before + ",,,,meaning,,,\n"
        response = self.client.post(
            "/api/csv/merge",
            json={"file": filename, "content": invalid_content},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Lesson", response.json["error"])
        self.assertEqual(app_module.CSV_FILE.read_text(encoding="utf-8"), before)

    def test_merge_accepts_copilot_csv_with_markdown_fence(self):
        app_module.CSV_FILE.write_text(
            ",".join(app_module.CSV_FIELDS) + "\n",
            encoding="utf-8",
        )
        content = (
            "```csv\n"
            + ",".join(app_module.CSV_FIELDS)
            + "\n1,2,apple,noun,りんご,An apple.,りんご。,10\n```"
        )
        response = self.client.post(
            "/api/csv/merge",
            json={"file": "vocabulary.csv", "content": content},
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["counts"]["added"], 1)

    def test_prompt_includes_selected_photo_ocr_and_mapping_context(self):
        photo_name = "lesson-1.jpg"
        (self.data_dir / "Photo" / photo_name).write_bytes(b"photo")
        (self.data_dir / "CSV" / "lesson-1.csv").write_text(
            ",".join(app_module.CSV_FIELDS) + "\n",
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/prompt",
            json={
                "file": "lesson-1.csv",
                "photo": photo_name,
                "ocr_text": "apple 名詞 りんご",
                "alternate_ocr_text": "alternate apple entry",
                "mapping_report": {"warnings": ["header missing"]},
                "mapped_content": ",".join(app_module.CSV_FIELDS) + "\n",
            },
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("Data/Photo/lesson-1.jpg", response.json["content"])
        self.assertIn("apple 名詞 りんご", response.json["content"])
        self.assertIn("alternate apple entry", response.json["content"])
        self.assertIn("Data/CSV/lesson-1.csv", response.json["content"])

    def test_homepage_and_prompt_are_available(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Anki Deck Maker".encode(), page.data)
        self.assertIn("GeminiでCSVを作成".encode(), page.data)
        self.assertIn("GitHubへ登録・コミットしない".encode(), page.data)
        self.assertIn('id="csv-table"'.encode(), page.data)
        self.assertIn('class="csv-table-scroll"'.encode(), page.data)
        self.assertIn('href="#photo-to-csv"'.encode(), page.data)
        self.assertIn('href="#csv-to-anki"'.encode(), page.data)
        self.assertIn("Anki Packageの編集".encode(), page.data)
        self.assertIn("Anki Packageへの単語追加".encode(), page.data)
        self.assertNotIn("OCR結果を保存済みCSVの列へマッピング".encode(), page.data)
        prompt = self.client.get("/api/prompt")
        self.assertEqual(prompt.status_code, 200)
        self.assertIn("Data/Photo/", prompt.json["content"])
        self.assertIn('id="ocr-photo-list"'.encode(), page.data)
        self.assertNotIn("写真を選択して読み込む".encode(), page.data)
        self.assertNotIn("01 / PHOTO".encode(), page.data)
        self.assertIn('id="ocr-photo-sort"'.encode(), page.data)
        self.assertIn("CSVを読み込む".encode(), page.data)
        self.assertIn("絞り込みを実行".encode(), page.data)
        self.assertIn('id="apkg-filter-table"'.encode(), page.data)
        self.assertIn("Google Photo to CSV".encode(), page.data)
        self.assertIn('id="google-photo-consent"'.encode(), page.data)

    def test_google_photos_oauth_requires_consent_and_uses_pkce(self):
        app_module.GOOGLE_PHOTOS_OAUTH_CLIENT_FILE.write_text(
            json.dumps({
                "web": {
                    "client_id": "test-client",
                    "client_secret": "test-secret",
                    "redirect_uris": [app_module.GOOGLE_PHOTOS_REDIRECT_URI],
                }
            }),
            encoding="utf-8",
        )
        rejected = self.client.post("/api/google-photos/oauth/start", json={"consent": False})
        self.assertEqual(rejected.status_code, 400)

        response = self.client.post("/api/google-photos/oauth/start", json={"consent": True})
        self.assertEqual(response.status_code, 200, response.json)
        from urllib.parse import parse_qs, urlsplit

        query = parse_qs(urlsplit(response.json["authorization_url"]).query)
        self.assertEqual(query["client_id"], ["test-client"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["redirect_uri"], [app_module.GOOGLE_PHOTOS_REDIRECT_URI])
        self.assertIn(query["state"][0], app_module.GOOGLE_PHOTOS_OAUTH_STATES)
        self.assertTrue(app_module.GOOGLE_PHOTOS_OAUTH_STATES[query["state"][0]]["code_verifier"])

    def test_google_photos_picker_returns_selected_images_and_checks_session_owner(self):
        google_session_id = "google-session"
        app_module.GOOGLE_PHOTOS_TOKENS[google_session_id] = {
            "access_token": "access-token",
            "expires_at": time.time() + 3600,
        }
        with self.client.session_transaction() as browser_session:
            browser_session["google_photos_session_id"] = google_session_id

        with patch.object(
            app_module,
            "_google_http_json",
            return_value={
                "id": "picker-session",
                "pickerUri": "https://photos.google.com/picker/test",
                "expireTime": "2099-01-01T00:00:00Z",
            },
        ):
            created = self.client.post(
                "/api/google-photos/picker-sessions",
                json={"consent": True},
            )
        self.assertEqual(created.status_code, 200, created.json)
        self.assertEqual(created.json["session_id"], "picker-session")
        self.assertTrue(created.json["picker_uri"].endswith("/autoclose"))

        with self.client.session_transaction() as browser_session:
            browser_session["google_photos_session_id"] = "different-owner"
        denied = self.client.get("/api/google-photos/picker-sessions/picker-session")
        self.assertEqual(denied.status_code, 404)

        with self.client.session_transaction() as browser_session:
            browser_session["google_photos_session_id"] = google_session_id
        with (
            patch.object(app_module, "_google_http_json", return_value={"mediaItemsSet": True}),
            patch.object(
                app_module,
                "_google_picker_items",
                return_value=(
                    {"photo-1": {"filename": "lesson.jpg", "mime_type": "image/jpeg"}},
                    2,
                ),
            ),
        ):
            polled = self.client.get("/api/google-photos/picker-sessions/picker-session")
        self.assertEqual(polled.status_code, 200, polled.json)
        self.assertEqual(polled.json["photos"], [{"id": "photo-1", "name": "lesson.jpg"}])
        self.assertEqual(polled.json["skipped_videos"], 2)

    def test_google_photos_generation_sends_image_bytes_and_requires_consent(self):
        google_session_id = "google-session"
        picker_session_id = "picker-session"
        app_module.GOOGLE_PHOTOS_TOKENS[google_session_id] = {
            "access_token": "access-token",
            "expires_at": time.time() + 3600,
        }
        app_module.GOOGLE_PHOTOS_PICKER_SESSIONS[picker_session_id] = {
            "owner": google_session_id,
            "items": {
                "photo-1": {
                    "base_url": "https://lh3.googleusercontent.com/photo",
                    "mime_type": "image/jpeg",
                    "filename": "lesson.jpg",
                }
            },
        }
        app_module.CSV_FILE.write_text(
            app_module.serialize_vocabulary([]),
            encoding="utf-8",
        )
        app_module.GEMINI_API_KEY_FILE.write_text("test-api-key", encoding="utf-8")
        with self.client.session_transaction() as browser_session:
            browser_session["google_photos_session_id"] = google_session_id

        denied = self.client.post(
            "/api/google-photos/generate-csv",
            json={
                "picker_session_id": picker_session_id,
                "photo_ids": ["photo-1"],
                "file": app_module.CSV_FILE.name,
            },
        )
        self.assertEqual(denied.status_code, 400)

        generated_json = json.dumps([{
            "lesson": "1",
            "word_number": "1",
            "english_word": "apple",
            "part_of_speech": "名詞",
            "meaning": "りんご",
            "english_example": "An apple.",
            "japanese_translation": "りんご。",
            "page_number": "10",
        }])
        with (
            patch.object(app_module, "_google_photos_token_for_session", return_value="access-token"),
            patch.object(app_module, "_download_google_photo", return_value=b"image-bytes"),
            patch.object(app_module, "_delete_google_picker_session") as delete_picker,
            patch.object(
                app_module,
                "generate_gemini_csv_from_images",
                return_value=generated_json,
            ) as generate,
        ):
            response = self.client.post(
                "/api/google-photos/generate-csv",
                json={
                    "consent": True,
                    "picker_session_id": picker_session_id,
                    "photo_ids": ["photo-1"],
                    "file": app_module.CSV_FILE.name,
                },
            )

        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["rows"][0]["english_word"], "apple")
        generate.assert_called_once_with("test-api-key", [(b"image-bytes", "image/jpeg")])
        delete_picker.assert_called_once_with(picker_session_id, "access-token")
        self.assertFalse(any((self.data_dir / "Photo").iterdir()))
        self.assertNotIn(picker_session_id, app_module.GOOGLE_PHOTOS_PICKER_SESSIONS)

    def test_csv_filter_endpoint_returns_table_rows(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "2", "apple", "名詞", "りんご", "An apple.", "りんご。", "10"])
        writer.writerow(["2", "3", "book", "名詞", "本", "A book.", "本。", "20"])
        app_module.CSV_FILE.write_text(output.getvalue(), encoding="utf-8")
        response = self.client.post(
            "/api/csv/filter",
            json={
                "file": "vocabulary.csv",
                "lesson_filter": "1",
                "page_filter": "",
                "word_filter": "2",
            },
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["rows"]), 1)
        self.assertEqual(response.json["rows"][0]["english_word"], "apple")

    def test_numeric_filter_supports_fullwidth_whitespace_lists_and_ranges(self):
        rows = [
            {"lesson": "１", "page_number": "１０", "word_number": " 2 "},
            {"lesson": "3", "page_number": "12", "word_number": "５"},
            {"lesson": "5", "page_number": "20", "word_number": "10"},
        ]
        filtered = app_module.filter_vocabulary_rows(rows, "１,3-5", "10, 12-20", "2, 5,10")
        self.assertEqual([row["lesson"] for row in filtered], ["１", "3", "5"])

    def test_numeric_filter_matches_lesson_label_and_page_label(self):
        rows = [
            {"lesson": "Lesson 9", "page_number": "212", "word_number": "1038"},
            {"lesson": "Lesson 10", "page_number": "213", "word_number": "1039"},
        ]
        lesson_9 = app_module.filter_vocabulary_rows(rows, "9", "", "")
        self.assertEqual([row["lesson"] for row in lesson_9], ["Lesson 9"])
        page_212 = app_module.filter_vocabulary_rows(rows, "", "212", "")
        self.assertEqual([row["lesson"] for row in page_212], ["Lesson 9"])

    def test_apkg_edit_keeps_original_name_and_creates_timestamp_backup(self):
        preset = {
            "name": "単語テスト",
            "deck_name": "AAA",
            "front_fields": ["meaning"],
            "back_fields": ["english_word"],
            "extra_fields": ["lesson"],
        }
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "1", "hello", "名詞", "こんにちは", "Hello.", "こんにちは。", "10"])
        apkg_path = self.data_dir / "Anki" / "deck.apkg"
        app_module.build_apkg(app_module.read_vocabulary_csv(output.getvalue()), preset, apkg_path)
        original_mtime = apkg_path.stat().st_mtime

        saved = self.client.post(
            "/api/apkg/save",
            json={
                "file": "deck.apkg",
                "deck_renames": {},
                "deck_deletes": [],
                "note_updates": [],
                "note_deletes": [],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertTrue(apkg_path.is_file())
        timestamp = datetime.datetime.fromtimestamp(original_mtime).strftime("%Y%m%d_%H%M")
        backups = list((self.data_dir / "Anki").glob(f"deck_{timestamp}*.apkg"))
        self.assertEqual(len(backups), 1)
        listed = self.client.get("/api/apkg-files").json["files"]
        self.assertIn("deck.apkg", listed)
        self.assertNotIn(backups[0].name, listed)

    def test_apkg_load_save_preserves_guid_and_supports_deck_changes(self):
        preset = {
            "name": "単語テスト",
            "deck_name": "AAA::BBB",
            "front_fields": ["meaning"],
            "back_fields": ["english_word"],
            "extra_fields": ["lesson"],
        }
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "1", "hello", "名詞", "こんにちは", "Hello.", "こんにちは。", "10"])
        app_module.CSV_FILE.write_text(output.getvalue(), encoding="utf-8")
        apkg_path = self.data_dir / "Anki" / "test.apkg"
        app_module.build_apkg(app_module.read_vocabulary_csv(output.getvalue()), preset, apkg_path)

        loaded = self.client.post("/api/apkg/load", json={"file": "test.apkg"})
        self.assertEqual(loaded.status_code, 200, loaded.json)
        self.assertIn("AAA", loaded.json["deck_names"][0])
        self.assertEqual(len(loaded.json["notes"]), 1)
        guid = loaded.json["notes"][0]["guid"]

        saved = self.client.post(
            "/api/apkg/save",
            json={
                "file": "test.apkg",
                "deck_renames": {"AAA::BBB": "AAA::CCC"},
                "deck_deletes": [],
                "note_updates": [{
                    "guid": guid,
                    "fields": {**loaded.json["notes"][0], "meaning": "挨拶"},
                }],
                "note_deletes": [],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertIn("AAA::CCC", saved.json["deck_names"])
        self.assertEqual(saved.json["notes"][0]["guid"], guid)
        self.assertEqual(saved.json["notes"][0]["meaning"], "挨拶")

    def test_apkg_deck_counts_and_cascade_delete_refresh_package_contents(self):
        root_preset = {
            "name": "単語テスト",
            "deck_name": "Root::Child",
            "front_fields": ["meaning"],
            "back_fields": ["english_word"],
            "extra_fields": ["lesson"],
        }
        keep_preset = {**root_preset, "deck_name": "Keep"}
        root_row = {
            "lesson": "1",
            "word_number": "1",
            "english_word": "apple",
            "part_of_speech": "名詞",
            "meaning": "りんご",
            "english_example": "An apple.",
            "japanese_translation": "りんご。",
            "page_number": "10",
        }
        keep_row = {
            **root_row,
            "word_number": "2",
            "english_word": "book",
            "meaning": "本",
        }
        apkg_path = self.data_dir / "Anki" / "decks.apkg"
        app_module.build_apkg([root_row], root_preset, apkg_path)
        app_module.add_vocabulary_to_apkg(apkg_path, keep_preset, [keep_row])

        loaded = self.client.post("/api/apkg/load", json={"file": "decks.apkg"})
        self.assertEqual(loaded.status_code, 200, loaded.json)
        self.assertEqual(loaded.json["deck_counts"]["Root::Child"], 1)
        self.assertEqual(loaded.json["deck_counts"]["Keep"], 1)

        saved = self.client.post(
            "/api/apkg/save",
            json={
                "file": "decks.apkg",
                "deck_renames": {},
                "deck_deletes": ["Root"],
                "note_updates": [],
                "note_deletes": [],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertFalse(any(name == "Root" or name.startswith("Root::") for name in saved.json["deck_names"]))
        self.assertIn("Keep", saved.json["deck_names"])
        self.assertEqual(saved.json["deck_counts"]["Keep"], 1)
        self.assertEqual(len(saved.json["notes"]), 1)
        self.assertTrue(list((self.data_dir / "Anki").glob("decks_*.apkg")))

    def test_apkg_add_uploads_csv_and_adds_filtered_notes_to_existing_package(self):
        preset = {
            "name": "単語テスト",
            "deck_name": "Existing",
            "front_fields": ["meaning"],
            "back_fields": ["english_word"],
            "extra_fields": ["lesson"],
        }
        apkg_path = self.data_dir / "Anki" / "existing.apkg"
        app_module.build_apkg([], preset, apkg_path) if False else None
        existing_rows = [{
            "lesson": "1",
            "word_number": "1",
            "english_word": "hello",
            "part_of_speech": "名詞",
            "meaning": "こんにちは",
            "english_example": "Hello.",
            "japanese_translation": "こんにちは。",
            "page_number": "10",
        }]
        app_module.build_apkg(existing_rows, preset, apkg_path)

        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "2", "apple", "名詞", "りんご", "An apple.", "りんご。", "11"])
        writer.writerow(["2", "3", "book", "名詞", "本", "A book.", "本。", "20"])
        csv_path = self.data_dir / "CSV" / "add.csv"
        csv_path.write_text(output.getvalue(), encoding="utf-8")

        response = self.client.post(
            "/api/apkg/add",
            json={
                "file": "existing.apkg",
                "csv_file": "add.csv",
                "preset": preset,
                "destination_deck_name": "Existing",
                "lesson_filter": "1",
                "page_filter": "",
                "word_filter": "2",
            },
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["notes"]), 2)

    def test_apkg_add_keeps_duplicate_word_in_different_deck_hierarchy(self):
        row = {
            "lesson": "10",
            "word_number": "1038",
            "english_word": "photograph",
            "part_of_speech": "名詞",
            "meaning": "写真",
            "english_example": "Look at this photograph.",
            "japanese_translation": "この写真を見て。",
            "page_number": "212",
        }
        original_deck = (
            "芝_中1_英語_New_Treasure_Vocabulary_Stage1"
            "::和英_単語::Lesson_10"
        )
        new_deck = (
            "芝_中1_英語_New_Treasure_Vocabulary_Stage1"
            "::和英_単語::小テスト::13月32日"
        )
        preset = {
            "name": "単語テスト",
            "deck_name": original_deck,
            "front_fields": ["english_word"],
            "back_fields": ["meaning"],
            "extra_fields": ["lesson"],
        }
        apkg_path = self.data_dir / "Anki" / "hierarchy.apkg"
        app_module.build_apkg([row], preset, apkg_path)

        new_preset = {**preset, "deck_name": new_deck}
        app_module.add_vocabulary_to_apkg(apkg_path, new_preset, [row])
        app_module.add_vocabulary_to_apkg(apkg_path, new_preset, [row])

        loaded = app_module.read_apkg_data(apkg_path)
        self.assertIn(original_deck, loaded["deck_names"])
        self.assertIn(new_deck, loaded["deck_names"])
        self.assertEqual(loaded["deck_counts"][original_deck], 1)
        self.assertEqual(loaded["deck_counts"][new_deck], 1)
        with zipfile.ZipFile(apkg_path) as archive:
            database_name = (
                "collection.anki21"
                if "collection.anki21" in archive.namelist()
                else "collection.anki2"
            )
            with tempfile.TemporaryDirectory() as temporary_directory:
                database_path = Path(temporary_directory) / database_name
                database_path.write_bytes(archive.read(database_name))
                with sqlite3.connect(database_path) as connection:
                    deck_map = json.loads(
                        connection.execute("SELECT decks FROM col").fetchone()[0]
                    )
        self.assertTrue(
            all(int(deck_id) == deck["id"] for deck_id, deck in deck_map.items())
        )

        notes_by_deck = [
            note for note in loaded["notes"]
            if note["english_word"] == "photograph"
        ]
        self.assertEqual(len(notes_by_deck), 2)
        self.assertEqual(
            len({note["guid"] for note in notes_by_deck}),
            2,
        )

    def test_apkg_add_does_not_reuse_existing_deck_id(self):
        row = {
            "lesson": "10",
            "word_number": "1038",
            "english_word": "photograph",
            "part_of_speech": "名詞",
            "meaning": "写真",
            "english_example": "Look at this photograph.",
            "japanese_translation": "この写真を見て。",
            "page_number": "212",
        }
        original_deck = (
            "芝_中1_英語_New_Treasure_Vocabulary_Stage1"
            "::和英_単語::Lesson_10"
        )
        new_deck = (
            "芝_中1_英語_New_Treasure_Vocabulary_Stage1"
            "::和英_単語::小テスト::13月32日"
        )
        preset = {
            "name": "単語テスト",
            "deck_name": original_deck,
            "front_fields": ["english_word"],
            "back_fields": ["meaning"],
            "extra_fields": ["lesson"],
        }
        apkg_path = self.data_dir / "Anki" / "deck-id-collision.apkg"
        app_module.build_apkg([row], preset, apkg_path)

        incoming_path = self.data_dir / "Anki" / "incoming.apkg"
        app_module.build_apkg([row], {**preset, "deck_name": new_deck}, incoming_path)

        work = self.data_dir / "deck-id-collision-work"
        work.mkdir()
        incoming_work = work / "incoming"
        incoming_work.mkdir()
        with zipfile.ZipFile(incoming_path) as archive:
            archive.extractall(incoming_work)
        incoming_db_name = "collection.anki21"
        if not (incoming_work / incoming_db_name).is_file():
            incoming_db_name = "collection.anki2"
        with sqlite3.connect(incoming_work / incoming_db_name) as incoming_db:
            incoming_decks = json.loads(
                incoming_db.execute("SELECT decks FROM col").fetchone()[0]
            )
        incoming_deck_id = next(iter(incoming_decks))

        target_work = work / "target"
        target_work.mkdir()
        with zipfile.ZipFile(apkg_path) as archive:
            archive.extractall(target_work)
        target_db_name = "collection.anki21"
        if not (target_work / target_db_name).is_file():
            target_db_name = "collection.anki2"
        target_db_path = target_work / target_db_name
        with sqlite3.connect(target_db_path) as target_db:
            col_row = target_db.execute("SELECT decks FROM col").fetchone()
            target_decks = json.loads(col_row[0])
            original_deck_id = next(
                deck_id
                for deck_id, deck in target_decks.items()
                if isinstance(deck, dict)
                and deck.get("name") == original_deck
            )
            original_deck_data = target_decks.pop(original_deck_id)
            target_decks[incoming_deck_id] = original_deck_data
            target_db.execute(
                "UPDATE col SET decks = ?",
                (json.dumps(target_decks, ensure_ascii=False),),
            )
            target_db.execute(
                "UPDATE cards SET did = ?",
                (int(incoming_deck_id),),
            )

        temporary_output = apkg_path.with_name("deck-id-collision.repacked.apkg")
        with zipfile.ZipFile(temporary_output, "w", zipfile.ZIP_DEFLATED) as archive:
            for source_path in sorted(target_work.rglob("*")):
                if source_path.is_file():
                    archive.write(
                        source_path,
                        source_path.relative_to(target_work).as_posix(),
                    )
        apkg_path.unlink()
        temporary_output.rename(apkg_path)

        app_module.add_vocabulary_to_apkg(
            apkg_path,
            {**preset, "deck_name": new_deck},
            [row],
        )

        loaded = app_module.read_apkg_data(apkg_path)
        self.assertIn(original_deck, loaded["deck_names"])
        self.assertIn(new_deck, loaded["deck_names"])
        self.assertEqual(loaded["deck_counts"][original_deck], 1)
        self.assertEqual(loaded["deck_counts"][new_deck], 1)

    def test_preset_is_saved_and_package_created(self):
        preset = {
            "name": "単語テスト",
            "deck_name": "Test Deck",
            "front_fields": ["english_word"],
            "back_fields": ["meaning"],
            "extra_fields": ["lesson"],
        }
        saved = self.client.post("/api/presets", json=preset)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json["presets"][-1], preset)

        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(app_module.CSV_FIELDS)
        writer.writerow(["1", "1", "hello", "noun", "こんにちは", "Hello.", "こんにちは。", "10"])
        self.client.put("/api/csv", json={"content": output.getvalue()})
        generated = self.client.post("/api/anki", json={"preset": preset})
        self.assertEqual(generated.status_code, 200, generated.json)
        self.assertTrue((self.data_dir / "Anki" / generated.json["filename"]).is_file())


if __name__ == "__main__":
    unittest.main()
