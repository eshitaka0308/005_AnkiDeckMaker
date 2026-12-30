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

1. **CSV（Photo to CSV）**: 保存済みCSVを選んでから「選択したCSVを読み込む」ボタンで読み込み、Lesson単位の折りたたみ表示で内容を確認します。展開した内容はスクロールできます。写真は保存済み写真のリストから左のチェックボックスで選択し、「並び順」で更新日時またはファイル名の昇順・降順を切り替えられます。ファイル名を別タブで開いて画像と照合できます。ローカルOCRは任意の確認用で、Geminiには送信しません。画像はEXIF向き・ページの傾き・遠近を補正し、横長画像は中央の綴じ目を考慮して左右に分割します。赤文字を色検出して強調し、照明ムラ・薄い網掛けを抑えます。Geminiには前処理画像を最大2400pxで送り、JSON Schemaで指定した語彙データをCSVに変換します。読み取り品質や画像状態によって誤認識は起こり得るため、保存前に画像と照合してください。読み取れない情報は推測せず空欄にします。Gemini APIキーは `Data/config/gemini_api_key.txt` に1行で貼り付けます。`Data/` はGit管理対象外です。**APIキーをGitHubへ登録・コミットしないでください。**画像はGeminiへ送信されるため、外部送信してよい画像のみ使用してください。
   - Lesson・単語番号・英単語が一致する行は、入力側で空欄でない項目のみ更新します。一致行がないデータは追加します。CSVがまだない場合は空の `vocabulary.csv` を作成します。
   - CSV列: `lesson,word_number,english_word,part_of_speech,meaning,english_example,japanese_translation,page_number`
2. **Google Photo to CSV**: 「Google Photosに接続」からOAuth認証し、Pickerを別タブで開いてアルバム内の写真を選択します。選択画像はローカルサーバーがメモリ上で一時中継してGemini APIへ送信します。ローカルOCR・画像加工・画像ファイルの保存は行いません。作成結果は編集して、Photo to CSVと同様に保存済みCSVへマージできます。利用内容の確認と同意が必要です。Google Photosから選べる写真は最大50枚、Geminiへ送る画像の合計サイズは15 MiBまでです。
3. **CSV to Anki**: 画面を「Anki Packageの編集」と「Anki Packageへの単語追加」に分けます。
   - 編集では既存 `.apkg` を読み込み、デッキ・サブデッキ階層とノートを表形式で変更できます。保存時は元ファイル名を変更せず、編集前ファイルを元のタイムスタンプから `元ファイル名_YYYYMMDD_hhmm.apkg` としてバックアップします。バックアップは通常のAPKGリストから除外します。ノートID（GUID）は変更しません。
   - 単語追加では追加先APKGと追加するCSVを改めて選択します。カード表の標準プリセットは和訳です。
   - 保存済みCSVを選択した後は「CSVを読み込む」を押します。Lesson／ページ／単語番号を絞り込んで「絞り込みを実行」を押すと、一致した行を表形式で表示します。
   - 既存デッキの選択後、デッキ階層と各デッキの登録単語数を確認できます。選択したデッキを削除すると配下のサブデッキと単語も削除され、変更前のAPKGバックアップが作成されます。新規デッキやサブデッキは、既存デッキ選択または `AAA::BBB::CCC` 形式で指定できます。
   - 追加対象はLesson番号・ページ番号・単語番号で絞り込めます。カンマ区切りの複数指定とハイフン区切りの範囲指定に対応し、全角数字・空白文字は無視します。

## Google Photos連携の設定

1. Google Cloud Consoleでプロジェクトを作成し、**Google Photos Picker API**を有効にします。
2. Google Auth Platformの同意画面を設定します。External（外部）を選んだ場合は、公開前のテスト中にアプリを利用するGoogleアカウントをテストユーザーへ追加してください。
3. OAuthクライアントIDを作成し、アプリケーションの種類に**ウェブアプリケーション**を指定します。承認済みのJavaScript生成元に `http://localhost:5000`、承認済みのリダイレクトURIに `http://localhost:5000/google-photos/oauth/callback` を登録します。
4. ダウンロードしたOAuthクライアントJSONを `Data/config/google_photos_oauth_client.json` に配置します。ファイルにはクライアントシークレットが含まれるため、GitHubへ登録・コミットしないでください（`Data/` はGit管理対象外です）。
5. `python app.py` でアプリを再起動し、画面のGoogle Photo to CSVで利用内容を確認して同意した後、Google Photosへ接続します。

Google Photosの認証情報とPickerセッションはアプリ稼働中のみメモリに保持されます。サーバーを再起動した場合はGoogle Photosへ再接続し、写真を選び直してください。選択した画像はGoogle Photos APIから取得した後、ディスクへ保存せずGemini APIへ送信します。

## OCRの追加設定（任意）

Tesseract OCR本体と `eng` / `jpn` / `osd` 言語データをインストールしてください。`osd` は画像の向き判定に使います。Ubuntu/Debian系では次のパッケージが利用できます。

```bash
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn tesseract-ocr-osd
```

Tesseractを使わない場合も、写真を選択してGeminiでCSVを作成できます。Gemini APIが503を返した場合は指数バックオフで再試行し、解消しない場合はフォールバックモデルへ切り替えます。

## テスト

```bash
python -m unittest discover -s tests
```

OCRの画面動作を手動確認するときは、次の項目を確認してください。

- CSVを読み込み、写真を1枚以上選択してOCRを実行すると、処理中の写真名・枚数・経過時間が表示され、完了後に結果が表示されてボタンが再度有効になる。
- 写真未選択、CSV未選択または未読込では、必要な操作を促すメッセージが表示される。
- OCR APIがエラーを返した場合、エラーが表示され、ボタンが再度有効になる。
- 0° / 90° / 180° / 270°の画像、EXIF向き付き画像、見開き画像で向き・ページ順を確認する。見開き画像は左右ページが分割され、中央の影や文字を分割線で切らないことも確認する。
- 赤字・黒字・発音記号を含む画像で文字の濃さを確認し、薄い網掛けや裏写りが背景ノイズとして強調されないことを確認する。
- ローカルOCRを実行せずにGeminiでCSVを作成できることを確認する。Geminiへ送信されるのは前処理画像だけで、OCRテキストは含まれない。
- `osd`データがない場合や向き判定に失敗した場合、OCRが継続し、警告が表示される。

## データの扱い

`Data/` 全体はGit管理対象外です。写真、CSV、Ankiパッケージ、プリセットはこのPC上にのみ保存されます。
