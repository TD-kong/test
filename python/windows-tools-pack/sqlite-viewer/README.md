# DBファイルビューア（SQLite Viewer）

SQLite データベースファイル（`.db` / `.sqlite` / `.sqlite3`）の中身をブラウザで確認できる、
**読み取り専用**の Web アプリです。

- **Python 標準ライブラリのみ**で動作します（`pip install` 不要、CDN・外部通信なし）
- 元の DB ファイルは**一切変更されません**（常に読み取り専用 `mode=ro` で開きます）
- 社内 PC にフォルダごとコピーして `start.bat` をダブルクリックするだけで使えます

## 前提

- Windows + **Python 3.10 以上**（追加インストール不要）
  - Python が入っていない場合は https://www.python.org/ からインストールし、
    「Add python.exe to PATH」にチェックを入れてください
- ブラウザ（Edge / Chrome など）

## 起動・停止

| 操作 | 方法 |
|---|---|
| 起動 | `start.bat` をダブルクリック → ブラウザで http://127.0.0.1:8001/ が開きます |
| 停止 | `stop.bat` をダブルクリック |
| 再起動 | `restart.bat` |
| 状態確認 | `status.bat` |

コマンドラインから直接起動することもできます。

```bat
py -3 app.py                  :: config.ini の設定で起動
py -3 app.py --port 9000      :: ポート指定
py -3 app.py --host 0.0.0.0   :: 社内共有（下記「社内共有の注意」を参照）
```

## 使い方

DB の開き方は4通りあります。

1. **サンプルDBを開く** … 動作確認用のサンプル（社員・商品・注文などのテーブル入り。
   初回起動時に `data/sample.db` が自動生成されます）
2. **ファイルを選ぶ / ドラッグ＆ドロップ** … `.db` / `.sqlite` / `.sqlite3` ファイルを
   ブラウザへアップロードして開きます。アップロードされたファイルは `uploads/` に保存されます
   （上限 200MB、`config.ini` の `max_upload_mb` で変更可）
3. **パスで開く** … サーバ（このアプリが動いている PC）から見えるパスを直接指定します。
   社内共有フォルダの DB も開けます（例: `\\fileserver\share\data.db`、`C:\data\app.db`）。
   アップロード不要なので大きな DB に向いています
4. **最近開いたDB** … 過去に開いたパスがブラウザ（localStorage）に保存され、ワンクリックで開き直せます

### 画面の機能

- **左側：テーブル／ビュー一覧**（行数付き、名前で絞り込み可）
- **データタブ**
  - ページング（50 / 100 / 200 件）
  - 列見出しクリックで昇順／降順ソート
  - テーブル内検索（テキスト列を横断して部分一致検索）
  - 列別フィルタ（列見出し下の入力欄、部分一致、Enter で適用）
  - NULL は `NULL`、BLOB はサイズ＋hex 先頭表示、長文はダブルクリックで全文表示
  - 行コピー（TSV。Excel にそのまま貼り付けられます）
  - CSV 出力（このページ／絞り込み全件）、JSON 出力（絞り込み全件）
    ※ CSV は Excel で文字化けしない BOM 付き UTF-8 です
- **スキーマタブ** … カラム名／型／NOT NULL／主キー／デフォルト値／外部キー、
  インデックス一覧、CREATE 文
- **SQLコンソール** … SELECT を実行して結果をグリッド表示（Ctrl+Enter で実行、
  履歴はブラウザに保存、結果の CSV 出力可）
- **オブジェクトSQLタブ** … テーブル／ビュー／インデックス／トリガーの CREATE 文一覧
- **DB情報タブ** … ファイルサイズ、page_size、encoding、user_version、journal_mode、
  テーブル数など。整合性チェック（`PRAGMA integrity_check`）も実行できます

## 読み取り専用の安全性

このビューアは「中身を見るだけ」の道具として、以下の多重防御をしています。

1. DB は SQLite の URI `mode=ro`（読み取り専用）で開きます。
   ジャーナルファイルも作られず、元のファイルは変更されません
2. SQL コンソールは **SELECT / WITH / 読み取り用 PRAGMA のみ**許可します。
   `INSERT` / `UPDATE` / `DELETE` / `DROP` / `ALTER` / `ATTACH` / `VACUUM` などは
   実行前に拒否され、複数文の同時実行もできません
3. SQLite の authorizer でも書き込み系アクションを遮断しています
4. クエリには上限行数（既定 500 件）とタイムアウト（既定 10 秒）があります
5. アップロードファイルは SQLite ヘッダを検証し、ファイル名を無害化して `uploads/` に保存します

### SQL の制限

- 実行できるのは `SELECT`、`WITH ... SELECT`、読み取り専用 PRAGMA
  （`table_info`、`integrity_check`、`page_size` など）のみです
- 書き込み系の文・キーワードを含む SQL はエラーになります
- 結果は上限行数で打ち切られます（画面で変更可、最大は `config.ini` の `max_row_limit`）

## 社内共有の注意

既定では自分の PC からだけアクセスできる `127.0.0.1` で待ち受けます。
社内の他の人にも使ってもらう場合は `config.ini` の `host` を `0.0.0.0` にするか、
`py -3 app.py --host 0.0.0.0` で起動してください。

> ⚠ **認証機能はありません。** `0.0.0.0` で起動すると、社内ネットワークから
> アクセスできる人全員が、この PC から見える DB ファイル（パス指定含む）を
> 閲覧できます。**社内ネットワーク限定**で使い、インターネットに公開しないでください。
> Windows ファイアウォールの許可ダイアログが出た場合は「プライベートネットワーク」のみ許可してください。

## 大きな DB についての注意

- アップロード上限は 200MB です。それ以上の DB は「パスで開く」を使ってください
- テーブル一覧の行数カウントや全体検索、整合性チェックは、大きな DB では時間がかかることがあります
- 他のアプリが書き込み中の DB（特に WAL モード）は、読み取り専用では開けない場合があります。
  その場合は DB ファイル（`-wal` / `-shm` ファイルも一緒に）をコピーしてから開いてください

## フォルダ構成

```
sqlite-viewer/
├─ app.py            … サーバ本体（標準ライブラリのみ）
├─ config.ini        … 設定（ホスト・ポート・上限など）
├─ start.bat         … 起動
├─ stop.bat          … 停止
├─ restart.bat       … 再起動
├─ status.bat        … 状態確認
├─ requirements.txt  … 追加パッケージ不要の明記のみ
├─ README.md         … このファイル
├─ static/
│   ├─ index.html    … 画面
│   ├─ style.css
│   └─ app.js
├─ data/             … サンプルDB（sample.db、初回起動時に自動生成）
├─ uploads/          … アップロードされたDBファイルの保存先
└─ logs/             … サーバログ（server.log）
```

## 設定（config.ini）

| 項目 | 既定値 | 説明 |
|---|---|---|
| `host` | `127.0.0.1` | 待ち受けアドレス。社内共有は `0.0.0.0` |
| `port` | `8001` | ポート番号（`start.bat` の `PORT` と合わせてください） |
| `max_upload_mb` | `200` | アップロード上限（MB） |
| `default_row_limit` | `500` | SQL コンソールの既定上限行数 |
| `max_row_limit` | `5000` | 上限行数の最大値／全件エクスポートの上限 |
| `query_timeout_sec` | `10` | SQL クエリのタイムアウト（秒） |

## API 一覧

すべて JSON（エクスポート系を除く）。`db` パラメータには開いている DB のサーバ上パスを渡します。

| メソッド | パス | 説明 |
|---|---|---|
| GET | `/api/health` | ヘルスチェック |
| GET | `/api/config` | 上限などの設定値 |
| POST | `/api/open` | パス指定で DB を開く `{"path": "..."}` |
| POST | `/api/open-sample` | サンプル DB を開く |
| POST | `/api/upload` | DB アップロード（raw body + `X-Filename` ヘッダ、または multipart/form-data） |
| GET | `/api/tables?db=...` | テーブル／ビュー一覧（行数付き） |
| GET | `/api/schema?db=...&table=...` | スキーマ（カラム・FK・インデックス・CREATE文） |
| GET | `/api/rows?db=...&table=...&page=&page_size=&sort=&dir=&q=&filters=` | データ取得（ページング・ソート・検索・列別フィルタ） |
| GET | `/api/objects?db=...` | テーブル／ビュー／インデックス／トリガーの SQL 一覧 |
| GET | `/api/dbinfo?db=...` | DB 情報 |
| GET | `/api/integrity?db=...` | 整合性チェック |
| POST | `/api/query` | SQL 実行 `{"db": "...", "sql": "SELECT ...", "limit": 500}` |
| GET | `/api/export?db=...&table=...&format=csv\|json&scope=page\|all` | テーブルデータ出力 |
| POST | `/api/export-query` | SQL 結果の CSV 出力 `{"db": "...", "sql": "...", "limit": 500}` |

## トラブルシュート

- **「Python が見つかりません」と出る**
  Python 3.10 以上をインストールし、PATH に追加してください（インストール時の
  「Add python.exe to PATH」チェック）。`py --version` がコマンドプロンプトで動くか確認してください
- **起動しない／ブラウザが開いても表示されない**
  `logs/server.log` を確認してください。ポート 8001 が他のアプリに使われている場合は、
  `config.ini` の `port` と `start.bat` の `PORT` を両方変更してください
- **「SQLite データベースファイルではありません」と出る**
  SQLite 以外のファイル（Excel、Access の `.mdb` / `.accdb`、暗号化された DB など）は開けません
- **パスで開けない（ファイルが見つからない）**
  パスは「このアプリが動いている PC」から見たパスです。共有フォルダの場合は
  `\\サーバ名\共有名\...` の UNC パスで指定してください
- **書き込み中の DB が開けない**
  WAL モードで使用中の DB は読み取り専用で開けないことがあります。
  DB ファイルをコピーしてから開いてください
- **検索や行数表示が遅い**
  大きなテーブルでは全体検索・行数カウントに時間がかかります。
  SQL コンソールで `WHERE` 条件や `LIMIT` を付けて絞り込んでください
