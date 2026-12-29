# HTML Inspector
ビルド不要・外部CDN不要のブラウザ内HTML解析ツールです。GitHub Pagesのリポジトリサブパス配信に対応します。

メイン画面は `js/app-standalone.js` に処理をまとめた通常のJavaScriptとして起動するため、`file://` で直接開いてもボタン操作が動作します。

## 起動
`index.html`をダブルクリックしてブラウザで開くだけで利用できます。ローカルHTTPサーバーは不要です。GitHub Pagesへ配置しても動作します。外部通信は不要です。

## 機能
- HTML/HTM/XHTML/TXT複数ファイル、ドロップ、貼り付け、内蔵サンプル
- BOM/meta charsetによるUTF-8/UTF-16/Shift_JIS/EUC-JP/ISO-2022-JP判定
- DOM概要、見出し、リンク、画像/メディア、メタ/OGP/JSON-LD、タグ統計、監査
- 検索、フィルタ、ソート、カード/リスト切替、履歴とUndo削除
- JSON/CSV/ZIP出力、JSONインポート、ライト/ダークテーマ
- GAS接続用クライアントとサンプルCode.gs

## GitHub Pages
1. `html-analyzer`配下の内容をリポジトリへ配置。
2. Settings → Pagesで公開ブランチ/フォルダを選択。
3. アセット参照はすべて`./`相対パスなので`/<repo-name>/`でも動作。
4. `tests/test-runner.html`でテストを実行。

## Security / limitations
解析HTMLはDOMParserにのみ渡し、ページへ移植しません。表示はcreateElement/textContentを利用し、危険URLはリンク化しません。履歴には元HTML全文を保存しません。文字コード推定はBOM/meta宣言ベースであり、宣言なしの文字コードを完全自動判定するものではありません。大容量解析性能は端末に依存します。
