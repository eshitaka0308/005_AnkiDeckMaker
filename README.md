# Anki Deck Maker

ローカルWebアプリで単語帳の写真を保存し、Gemini APIで語彙CSVを作成・確認してAnki用 `.apkg` を作成します。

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
2. **CSV**: 保存済みCSVを選んで読み込み、内容を表形式で確認します。写真を選択してローカルOCRを実行すると、通常・疎なレイアウトの2方式の結果を表示します。OCR前に画像の向きを補正し、横長の写真は見開きとして左右ページに分割します。ページ輪郭を検出できる場合は台形歪みを補正し、ページが特定できる画像では文字行から傾きを推定して水平化します。照明ムラや反射のコントラストを抑え、解像度は最大2400pxに制限しつつ、低解像度画像だけ適度に拡大します。白飛びして失われた文字情報は復元できません。
   - 「GeminiでCSVを作成」を押すと、選択画像とOCR結果をGemini APIに一度送信し、画像を優先してOCRの誤りを確認しながら、保存済みCSVと同じ列・順序のCSVを作成します。出力は編集可能な表で表示されます。読み取り品質や画像状態によって誤認識は起こり得るため、保存前に画像と照合してください。読み取れない情報は推測せず空欄にします。
   - Gemini APIキーは `Data/config/gemini_api_key.txt` に1行で貼り付けます。ファイルがない場合は `Data/config/` 内に作成してください。`Data/` はGit管理対象外で、このキーも `.gitignore` 対象です。**APIキーをGitHubへ登録・コミットしないでください。**画像とOCR結果はGeminiへ送信されるため、外部送信してよい画像のみ使用してください。
   - Lesson・単語番号・英単語が一致する行は、入力側で空欄でない項目のみ更新します。一致行がないデータは追加します。CSVがまだない場合は空の `vocabulary.csv` を作成します。
   - CSV列: `lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number`
3. **Anki**: CSVを保存し、カード表・裏・裏面の追加項目を選んで `.apkg` を作成します。設定はプリセット名を付けて `Data/config/anki_presets.json` に保存できます。生成物は `Data/Anki/` に保存されます。

## OCRの追加設定（任意）

Tesseract OCR本体と `eng` / `jpn` 言語データをインストールしてください。Ubuntu/Debian系では次のパッケージが利用できます。

```bash
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn
```

Tesseractを使わない場合も、写真を選択してGeminiでCSVを作成できます。

## テスト

```bash
python -m unittest discover -s tests
```

## データの扱い

`Data/` 全体はGit管理対象外です。写真、CSV、Ankiパッケージ、プリセットはこのPC上にのみ保存されます。
