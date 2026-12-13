----
name: Extract vocabulary from photos
description: Reconcile one workbook photo with local OCR and CSV column mapping.
agent: agent
---

Use the run-specific context included after these instructions. Inspect only the named image directly from the workspace under `Data/Photo/`; do not ask the user to paste or re-upload it. Compare the printed page with the provided local OCR text and mapping report. Correct OCR errors, optimize the mapping into the target vocabulary columns, and do not invent unreadable content.

Return only the corrected entries as raw CSV text (no markdown code fences), using exactly this header and column order:

```csv
lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number
```

Preserve printed spelling and punctuation. Keep entries separate, quote CSV values correctly, and leave unreadable fields empty. Do not write to or overwrite any workspace file. The user will review and manually edit your CSV before merging it into the selected saved CSV.
