----
name: Extract vocabulary from photos
description: Reconcile one workbook photo with local OCR and CSV column mapping.
agent: agent
---

Use the run-specific context included after these instructions. Inspect only the named image directly from the workspace under `Data/Photo/`; do not ask the user to paste or re-upload it. Compare the printed page with both local OCR readings and the mapping report. The main and alternate readings use different page-layout modes, so use them as cross-checks, not as authoritative text. Correct OCR errors, optimize the mapping into the target vocabulary columns, and do not invent unreadable content.

Extract every vocabulary entry visible on the selected page, in printed order. For each entry, read its word number from the dark numbered strip immediately above it; do not confuse it with the lesson heading or printed page number. Read the small part-of-speech mark beside the Japanese meaning (for example 名 = 名詞, 形 = 形容詞, 動 = 動詞, 副 = 副詞). Omit pronunciation guides enclosed in square brackets; they are not vocabulary fields. Preserve English spelling and example-sentence punctuation. Write Japanese naturally without OCR-inserted spaces between words or characters. Keep the headword meaning separate from the example-sentence translation. Use the printed page number when legible, and leave genuinely unreadable fields empty rather than guessing.

Return only the corrected entries as raw CSV text (no markdown code fences), using exactly this header and column order:

```csv
lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number
```

Preserve printed spelling and punctuation. Keep entries separate, quote CSV values correctly, and leave unreadable fields empty. Do not write to or overwrite any workspace file. The user will review and manually edit your CSV before merging it into the selected saved CSV.
