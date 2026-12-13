# Anki Deck Maker

ローカルWebアプリで単語帳の写真を保存し、語彙CSVを整えてAnki用 `.apkg` を作成します。外部AI APIへの送信は行いません。

## 起動方法

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

ブラウザーで <http://127.0.0.1:5000> を開きます。サーバーはターミナルを閉じると停止するため、利用中は起動したままにしてください。カメラ撮影はブラウザーのカメラ許可が必要です。アプリはlocalhostだけで待ち受けます。

## ワークフロー

1. **写真**: カメラ解像度（VGA / HD / Full HD / カメラ標準）を選んで撮影するか、JPG / PNG / WebP画像を選びます。カメラが選択値をサポートしない場合は別の解像度で起動し、実際に取得した解像度を表示します。写真は `Data/Photo/` に保存されます。
2. **CSV**: 保存済みCSVを選んで読み込み、写真を選択してローカルOCRを実行します。実行中はOCRボタンの下に処理時間からの概算進捗を表示します。OCR前に画像の向きを補正し、横長の写真は見開きとして左右ページに分割します。ページ輪郭を検出できる場合は台形歪みを補正し、ページが特定できる画像では文字行から傾きを推定して水平化します。照明ムラや反射のコントラストを抑え、解像度は最大2400pxに制限しつつ、低解像度画像だけ適度に拡大します。白飛びして失われた文字情報は復元できません。OCR結果にCSV形式の見出しが含まれる場合は列を自動マッピングします。それ以外は対応できない列を表示し、Copilotで補正します。
   - Copilot用プロンプトには選択した画像のワークスペースパス、OCR結果、マッピング結果が含まれます。VS Code Copilot Chatが画像を確認して修正済みCSVを返したら、アプリの編集欄に貼り付けて必要な修正を行い、マージして保存します。画像をチャットに貼り付けず、AI APIも使いません。
   - Lesson・単語番号・英単語が一致する行は、入力側で空欄でない項目のみ更新します。一致行がないデータは追加します。CSVがまだない場合は空の `vocabulary.csv` を作成します。
   - CSV列: `lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number`
3. **Anki**: CSVを保存し、カード表・裏・裏面の追加項目を選んで `.apkg` を作成します。設定はプリセット名を付けて `Data/config/anki_presets.json` に保存できます。生成物は `Data/Anki/` に保存されます。

## OCRの追加設定（任意）

Tesseract OCR本体と `eng` / `jpn` 言語データをインストールしてください。Ubuntu/Debian系では次のパッケージが利用できます。

```bash
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn
```

Tesseractを使わない場合も、CSVを手動編集するかVS Code Copilot Promptで語彙を整理できます。

## テスト

```bash
python -m unittest discover -s tests
```

## データの扱い

`Data/` 全体はGit管理対象外です。写真、CSV、Ankiパッケージ、プリセットはこのPC上にのみ保存されます。
