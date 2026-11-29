# flashcard-vault

スマホ優先・ローカル保存対応の単語帳Webアプリです。Vite + React + TypeScript + Tailwind CSS + Supabase Auth/PostgreSQL を使用します。Supabaseの環境変数が未設定でもローカルモードで起動できます。

## 起動

```bash
npm install
npm run dev
```

## Supabase設定

1. Supabaseでプロジェクトを作成します。
2. SQL Editorで `supabase/schema.sql` の内容を実行します。
3. `.env.example` を `.env` にコピーし、SupabaseのProject URLとanon/public keyを設定します。
4. `npm run dev` を再起動します。

`service_role` キーはフロントエンドに設定しないでください。RLSはログインユーザー自身のデータに限定しています。

## ビルド・静的ホスティング

```bash
npm run build
```

生成された `dist/` をGitHub Pages等へ配置します。`vite.config.ts` は `base: './'` を使用し、画面切替はReact stateで行うためSPA用のサーバールーティング設定は不要です。

## 機能

- ローカルデータ保存、カード・デッキ作成/編集/削除、検索、状態フィルタ、ソート、カード/リスト表示
- フラッシュカード学習、読み上げ、キーボード操作、復習間隔の更新
- JSONバックアップ/インポート、サンプルデータ、テーマ切替、Supabaseメール認証と手動同期
- モバイル下部ナビ、レスポンシブUI、ダークモード、PWA manifest

同期は未送信のUpsertキューを送信し、レコードの `updated_at` を比較してマージします。削除は論理削除として保存します。
