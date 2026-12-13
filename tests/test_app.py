import csv
import io
import tempfile
import unittest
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
            patch.object(app_module, "PRESET_FILE", self.data_dir / "config" / "anki_presets.json"),
            patch.object(app_module, "CSV_FILE", self.data_dir / "CSV" / "vocabulary.csv"),
        ]
        for patcher in self.path_patches:
            patcher.start()
        app_module.ensure_data_directories()

    def tearDown(self):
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

    def test_ocr_preprocesses_and_upscales_low_resolution_image(self):
        image_path = self.data_dir / "Photo" / "lesson.jpg"
        Image.new("RGB", (100, 80), "white").save(image_path)
        with patch("pytesseract.image_to_string", return_value="recognized words") as ocr:
            response = self.client.post("/api/ocr/lesson.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "recognized words")
        image_argument = ocr.call_args.args[0]
        self.assertEqual(image_argument.size, (1200, 960))
        self.assertEqual(ocr.call_args.kwargs["config"], "--psm 6")

    def test_ocr_splits_a_landscape_spread_and_keeps_page_order(self):
        image_path = self.data_dir / "Photo" / "spread.jpg"
        Image.new("RGB", (400, 300), "white").save(image_path)
        with patch(
            "pytesseract.image_to_string",
            side_effect=["left page", "right page"],
        ) as ocr:
            response = self.client.post("/api/ocr/spread.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "left page\n\nright page")
        self.assertEqual(ocr.call_count, 2)
        self.assertEqual([call.args[0].size for call in ocr.call_args_list], [(800, 1200)] * 2)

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
        Image.new("RGB", (100, 80), "white").save(image_path)
        with patch("pytesseract.image_to_string", return_value=" \n\n") as ocr:
            response = self.client.post("/api/ocr/blank.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["text"], "")
        self.assertIn("文字を読み取れませんでした", response.json["warning"])
        ocr.assert_called_once()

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
                "mapping_report": {"warnings": ["header missing"]},
                "mapped_content": ",".join(app_module.CSV_FIELDS) + "\n",
            },
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("Data/Photo/lesson-1.jpg", response.json["content"])
        self.assertIn("apple 名詞 りんご", response.json["content"])
        self.assertIn("Data/CSV/lesson-1.csv", response.json["content"])

    def test_homepage_and_prompt_are_available(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Anki Deck Maker".encode(), page.data)
        prompt = self.client.get("/api/prompt")
        self.assertEqual(prompt.status_code, 200)
        self.assertIn("Data/Photo/", prompt.json["content"])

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
