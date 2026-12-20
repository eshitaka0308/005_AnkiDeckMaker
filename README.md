# Anki Deck Maker

ローカルWebアプリで単語帳の写真を保存し、Gemini APIで語彙CSVを作成・確認してAnki用 `.apkg` を作成します。

## 起動方法

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

ブラウザーで <http://127.0.0.1:5000> を開きます。サーバーはターミナルを閉じると停止するため、利用中は起動したままにしてください。アプリはlocalhostだけで待ち受けます。

## ワークフロー

1. **CSV（Photo to CSV）**: 保存済みCSVを選んでから「選択したCSVを読み込む」ボタンで読み込み、内容を表形式で確認します。OCRする写真は保存済み写真のリストから左のチェックボックスで選択し、ファイル名を別タブで開いて画像と照合できます。通常・疎なレイアウトの2方式でOCRし、OCR前に画像の向きを補正、横長の写真は左右ページに分割します。照明ムラや反射のコントラストを抑え、解像度は最大2400pxに制限しつつ、低解像度画像だけ適度に拡大します。白飛びして失われた文字情報は復元できません。
   - 「GeminiでCSVを作成」を押すと、選択画像とOCR結果をGemini APIに一度送信し、画像を優先してOCRの誤りを確認しながら、保存済みCSVと同じ列・順序のCSVを作成します。出力は編集可能な表で表示されます。読み取り品質や画像状態によって誤認識は起こり得るため、保存前に画像と照合してください。読み取れない情報は推測せず空欄にします。
   - Gemini APIキーは `Data/config/gemini_api_key.txt` に1行で貼り付けます。ファイルがない場合は `Data/config/` 内に作成してください。`Data/` はGit管理対象外で、このキーも `.gitignore` 対象です。**APIキーをGitHubへ登録・コミットしないでください。**画像とOCR結果はGeminiへ送信されるため、外部送信してよい画像のみ使用してください。
   - Lesson・単語番号・英単語が一致する行は、入力側で空欄でない項目のみ更新します。一致行がないデータは追加します。CSVがまだない場合は空の `vocabulary.csv` を作成します。
   - CSV列: `lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number`
3. **CSV to Anki**: 画面を「Anki Packageの編集」と「Anki Packageへの単語追加」に分けます。
   - 編集では既存 `.apkg` を読み込み、デッキ・サブデッキ階層とノートを表形式で変更できます。保存時は元ファイル名を変更せず、編集前ファイルを元のタイムスタンプから `元ファイル名_YYYYMMDD_hhmm.apkg` としてバックアップします。バックアップは通常のAPKGリストから除外します。ノートID（GUID）は変更しません。
   - 単語追加では追加先APKGと追加するCSVを改めて選択します。カード表の標準プリセットは和訳です。
   - 保存済みCSVを選択した後は「CSVを読み込む」を押します。Lesson／ページ／単語番号を絞り込んで「絞り込みを実行」を押すと、一致した行を表形式で表示します。
   - 新規デッキやサブデッキは、既存デッキ選択または `AAA::BBB::CCC` 形式で指定できます。
   - 追加対象はLesson番号・ページ番号・単語番号で絞り込めます。カンマ区切りの複数指定とハイフン区切りの範囲指定に対応し、全角数字・空白文字は無視します。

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
