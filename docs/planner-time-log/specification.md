# プランナー時間ログ仕様 v1

## 目的

プランナーの週タブを、チップ一覧から時間軸のある週タイムグリッドへ変える。過去の時間の使い方を振り返るために、人が申告した時間ログを正本として追加する。Apple カレンダー / リマインダーは引き続き**書き込み先にはしない**が、終了した時刻付き予定はローカル記録の確定元にできる。記録はJSTの日付をまたげる（最大24時間）。

現状の週タブは7列のチップ一覧で、予定の重なり・空き・現在時刻が分からない。既存の `activity_logs` は15分ごとの観測として存在するが、申告ではない。本仕様では、**手動入力の記録**を正本とし、活動ログは後段で候補としてのみ使う。終了済みの時刻付き定期予定は、入力の手間を省くため既定で自動記録し、イレギュラーだけ「やらなかった」で外す。

決定の背景は [ai_wiki/10-Decisions-Integrations.md](../../ai_wiki/10-Decisions-Integrations.md#プランナーの時間ログと週タイムグリッドスキーマ-v84) を参照。

## スコープ

### Phase A: 週タイムグリッド（読み取り専用）

- 8:00–24:00 の時間軸、7列、終日/時刻なしレーン、現在時刻線。
- Apple予定、定期予定、Inbox保留、AI提案をブロックとして表示。
- 既存の月表示は維持する。

### Phase B1: 手動ログ

- 記録の作成・編集・削除、日別一覧、日合計。
- 5分を最小単位とし、保存は分単位。UIのドラッグ・リサイズは5分スナップ（ドラッグ自体はB4）。
- 未来のローカル予定は作らない。

### Phase B2: 定期予定の自動記録

- 終了済みの時刻付き定期予定（`category=2`）を自動記録。
- 「やらなかった」はその日だけ完全非表示。内部には復活防止の中止記録を残す。
- 定期ルールの変更・削除で過去の記録は変わらない。

### Phase B3: 活動ログ候補

- `activity_logs` からセッション候補を導出し、破線で表示。
- 人が確定したものだけ記録に昇格。却下は非表示。
- 活動ログは書き換えない。

### Phase B4: テンプレート・未来の予定・サマリー

- テンプレートのCRUDとパレット、ドラッグでの記録作成・移動・リサイズ。
- 未来のローカル予定（記録とは別モデル）。
- 日次/週次サマリーに確定記録だけを渡す。

### Phase C: Apple予定の確定と日またぎ記録

- 終了した時刻付きApple予定を、ローカル記録として確定する。
- 確定時にタイトル・カテゴリ・開始・終了を編集できる。
- 記録はJSTの日付をまたげる。手動記録とApple確定は「終了は翌日」で最大24時間。予定は同日のみ。
- プランナーのカテゴリに生活カテゴリ（`睡眠・昼寝` / `食事` / `入浴` / `身支度`）を追加する。活動ログの分類には渡さない。

### Phase C2: カテゴリ管理（プランナー）

- カテゴリを定数から `categories` テーブルへ移し、設定 > カテゴリから追加・リネーム・色変更・並び替え・アーカイブ・復元できるようにする。
- `category_id` は LLMが返しても取り違えにくい短い不変ID（`c01` 形式）にする。表示名は `name` として別に持つ。
- 記録・予定・テンプレートは `category_id` で参照する。既存の `category` 名は表示用キャッシュとして残し、リネーム時に一括更新する。
- 色は `#RRGGBB` の自由設定にし、フロントはインラインstyleで描画する。
- この段階では活動ログの分類プロンプトは固定リストのまま変えない。活動候補は `stable_key` で新しいカテゴリ名に名寄せする。

### Phase C3: 活動ログ分類カテゴリ

- 活動ログの分類に使うカテゴリを `activity_enabled` で選択できるようにする。活動ログ専用カテゴリは作らず、すべてプランナーでも使えるカテゴリにする。
- 分類プロンプトに `category_id` と表示名を渡し、LLMには `category_id` を返させる。
- `activity_logs.category_id` を追加し、既存ログを `stable_key` / `name` でバックフィルする。
- カテゴリに説明文を持たせ、分類プロンプトの補足に使う。
- カテゴリ変更後、次回の定期観測から新しい分類候補になる。

### 非対象

- Appleへの書き込み、HITLの変更。
- AIによる時間ログの自動確定。
- 未来のローカル予定をv1で作ること。
- モバイル専用の編集UI（v1はデスクトップ優先）。
- 複数ユーザー・共有・権限管理。

## 用語

| 用語 | 意味 |
| --- | --- |
| 文脈 | Apple予定、未来の定期予定、Inbox保留、AI提案。Appleは書き込み先にせず、読み取った予定は記録の確定元にできる。 |
| 記録 | 人が申告した確定済みの時間。`planner_time_entries.status='recorded'`。 |
| Apple確定 | 終了した時刻付きApple予定を、編集したうえでローカル記録にしたもの。`source='apple'`。Apple側は変更しない。 |
| 自動記録 | 終了済みの定期予定を、既定値として記録に落としたもの。 |
| 候補 | 活動ログから導出した未確認の時間。確定するまで記録ではない。 |
| やらなかった | 定期予定のその日の occurrence を非表示にした状態。`status='skipped'`。 |
| occurrence | 定期ルールをある日付に展開した1回分。 |
| カテゴリ | 記録・予定・テンプレートを分類するユーザー管理の項目。`categories` の1行。 |
| `category_id` | カテゴリの不変ID。`c01` 形式の短い文字列。LLMの分類結果にも使う。 |
| `stable_key` | リネーム後も変わらない内部キー。活動候補IDのハッシュ入力と旧データの名寄せに使う。APIには出さない。 |

## 時間軸と週ビュー

### 表示範囲

- 既定は 8:00–24:00（16時間）。
- その週に 8:00 より前または 24:00 以降の時刻付きセグメントがある場合は、その週だけ 0:00–24:00 に拡張する。拡張した週はヘッダーに範囲を表示する。
- 終日項目、時刻なしのリマインダー、日付だけのAI提案は、時間軸の外の上部レーンに表示する。
- 日をまたぐ項目は次の「表示モデル」でJST 00:00に分割する。手動記録とApple確定は日をまたげる（最大24時間）。予定は同日のみ。

### 表示モデル（全レイヤー共通）

週グリッドは、レイヤーごとに別々の日時解釈をせず、API境界で正規化した `GridItem` に変換してから描画する。ここを固定しないと、Apple予定・Inbox・AI提案・定期予定・記録で日またぎや終了なしの扱いがばらつく。

- **JST正規化**: APIはすべての日時を `Asia/Tokyo` の ISO 8601（`+09:00`）で返す。オフセットなしの入力はJSTとみなす。日付のみの項目は `YYYY-MM-DD` のまま返す。フロントエンドはブラウザのタイムゾーンに依存せず、`Asia/Tokyo` の壁時計で日付・時刻を導出する。
- **種別**: 開始と終了があり `end > start` なら `block`。開始はあるが終了がない、または `end <= start` なら `marker`。`all_day` または開始時刻がないなら `all_day`。
- **日付への帰属**: `block` と `marker` は開始日のJST日付に属する。`all_day` は開始日から終了日まで（終了日なしなら開始日のみ）の各日に表示する。
- **日またぎの分割**: `block` はJST 00:00で日ごとのセグメントに分割する。各セグメントは `continuesBefore` / `continuesAfter` を持つ。例: 23:30–00:30 は開始日に 23:30–24:00、翌日に 00:00–00:30 として描画する。
- **週外への継続**: 分割セグメントが表示週の外に出る場合は、端のセグメントに「翌日へ続く」「前日から続く」のマーカーを付ける。週外の列は描画しない。
- **終了なしの項目**: 時刻付きなら開始時刻の `marker`（小さな菱形/旗）として描画する。ブロックにはしない。同時刻に複数ある場合は横にずらす。時刻なしなら上部レーンにチップで表示する。
- **終了だけの項目**: 開始がないため `all_day` として上部レーンに置き、警告ログを残す。
- **自動記録との関係**: 日またぎの定期予定は、開始日のセグメントだけを 24:00 でクリップして自動記録する。翌日セグメントは表示のみで、自動記録しない。手動記録とApple確定は日をまたげる。日をまたぐ記録は、日合計・日ログパネル・日次サマリーで日ごとのセグメントに切って扱う。

| レイヤー | 終日 / 時刻なし | 時刻付き・終了あり | 時刻付き・終了なし |
| --- | --- | --- | --- |
| Apple予定 | 上部レーン | ブロック | 開始時刻のマーカー |
| Appleリマインダー | 上部レーン | 開始時刻のマーカー | 開始時刻のマーカー |
| 定期予定 | 上部レーン | ブロック（planned/recorded） | マーカー。自動記録対象外 |
| Inbox保留（calendar） | 上部レーン | ブロック | マーカー |
| Inbox保留（reminder） | 上部レーン | マーカー | マーカー |
| AI提案（calendar） | 上部レーン | ブロック | マーカー |
| AI提案（reminder） | 上部レーン | マーカー | マーカー |
| 時間記録 | なし | ブロック | なし（検証で拒否） |
| 活動ログ候補 | なし | ブロック | なし |
| 未来のローカル予定（B4） | 上部レーン | ブロック | マーカー |

### 目盛りとスナップ

- 1時間 = 64px を既定とする。
- 目盛り線は15分・30分・60分のみ。5分の線は引かない。
- 保存は分単位（秒は切り捨て）。UIのドラッグ・リサイズ・クイック選択は5分にスナップする。
- 最小継続時間は5分。
- Apple予定など外部由来の時刻は丸めず、実時刻の位置に描画する。

### 現在時刻

- 今日の列にだけ、赤い横線と時刻バッジを表示する。1分ごとに更新する。
- 現在時刻が表示範囲外のときは線を出さず、ヘッダーに現在時刻を表示する。
- 今日を含む週を開いたときは、現在時刻の1時間前（範囲内）へ初期スクロールする。今日を含まない週は8:00へスクロールする。
- 現在時刻線は「未来の予定」と「過去の記録」の境界として扱う。

### 重なり

- 同じ層の中（例: Apple予定同士、記録同士）は横に分割する。
- 層をまたぐもの（例: Apple予定と記録）は半透明で重ねる。
- 描画順は、文脈（背面）→ 候補 → 記録（前面）。AI提案は紫の破線で文脈の上に表示する。
- 記録同士の重なりは許可するが、日ヘッダーに警告を出し、日合計は重複を除いた実時間で出す。

### 色とバッジ

- 記録はカテゴリの `color`（`#RRGGBB`）の塗りブロック。カテゴリ未設定はグレー。文字色は背景輝度から白/黒を選ぶ。色はユーザーが設定する。
- 自動記録は同じ塗りに「定期」バッジを付ける。
- Apple予定は青い枠線と薄い塗り。Appleへの書き込みはしない。終了した時刻付き予定はローカル記録の確定元にできる。
- Inbox保留は琥珀の破線。AI提案は紫の破線。
- 活動ログ候補はグレーの破線またはハッチ。
- 今日の日付ヘッダーを強調し、日合計（例: `記録 2h30m`）を表示する。

### 初期リリースの操作

- 空き時間のクリックで追加フォームを開く。既定は30分。
- 記録ブロックのクリックで日ログパネルを開く。
- ドラッグでの作成・移動・リサイズはB4。B1ではフォームとクイック時間ボタンで編集する。

## 記録モデル

### ソースごとの既定値

| ソース | 既定 | 例外 | 表示 |
| --- | --- | --- | --- |
| 手動入力 | 記録 | 編集・削除 | 塗りブロック |
| 定期予定（終了済み） | 自動記録 | やらなかった（非表示） | 塗りブロック＋定期バッジ |
| 活動ログ | 候補 | 記録する / 違う | 破線 |
| テンプレート | 入力の雛形 | なし | 下部パレット |

### `planner_time_entries`

| 列 | 型 | 内容 |
| --- | --- | --- |
| `entry_id` | TEXT PK | `pte_` + UUID hex |
| `entry_date` | TEXT | JSTの日付 `YYYY-MM-DD`。`start_at` から導出 |
| `start_at` | TEXT | ISO 8601（`+09:00`） |
| `end_at` | TEXT | ISO 8601（`+09:00`） |
| `title` | TEXT | 表示名。1–200文字 |
| `category_id` | TEXT NULL | `categories.category_id`。任意 |
| `category` | TEXT NULL | 表示名のキャッシュ。`category_id` から解決した `name` を保存し、リネーム時に更新する。任意 |
| `note` | TEXT NULL | 任意。最大2000文字 |
| `source` | TEXT | `manual` / `recurring` / `activity` / `plan` / `apple` |
| `source_ref` | TEXT NULL | 定期は `rule_id:YYYY-MM-DD`、活動は候補ID、予定は `plan_id`、Appleは `apple:<eventIdentifier>[:<occurrence start>]` |
| `status` | TEXT | `recorded` / `skipped` / `deleted` |
| `created_at` | TEXT | ISO 8601 JST |
| `updated_at` | TEXT | ISO 8601 JST |

- `CHECK (source IN ('manual','recurring','activity','plan','apple'))`
- `CHECK (status IN ('recorded','skipped','deleted'))`
- `CHECK (start_at < end_at)`
- 一意索引 `(source, source_ref) WHERE source_ref IS NOT NULL`。定期・活動・予定・Appleの重複生成を防ぐ。
- 索引 `(entry_date, start_at)` と `(start_at, end_at)`、`(category_id)`。日またぎの交差検索とカテゴリ別集計に使う。
- `skipped` 行はタイムライン・日合計・サマリーの対象外。UIにも出さない。復活防止と復元のためだけに保持する。

### 日付と時刻

- すべてJST。`entry_date` は開始日のJST日付。
- 手動記録とApple確定は日をまたげる。開始日から最大24時間。終了が翌日00:00の場合は開始日に帰属する。
- 日をまたぐ記録は、日合計・日ログパネル・日次サマリーで日ごとのセグメントに切る。日ログパネルの翌日側には「前日から」と表示する。
- 予定は同日以内。終了が翌日00:00の場合は開始日に帰属する。
- 日をまたぐ定期 occurrence は、開始日の24:00でクリップして記録する。翌日分は自動記録しない。
- 未来の記録は作れない。ただし5分単位のスナップによるずれを許容するため、終了が現在時刻+5分以内なら作成できる。

### 検証

- タイトル必須、前後空白を除去。
- カテゴリは任意。指定時は `categories` に存在する `category_id` のみ。アーカイブ済みは既存行の編集と活動候補の確定では許可し、新規の選択肢には出さない。
- 継続時間は5分以上、24時間以内。
- 開始 < 終了。
- 重なりは許可する。作成・更新の応答に重複一覧を含め、UIが警告する。重複判定は日付をまたいだ区間の交差で行う。

### カテゴリ

プランナーの記録・予定・テンプレートと、活動ログの自動分類は、ユーザーが管理する `categories` を共有する。すべてのカテゴリはプランナーで使えるものとし、活動ログ専用カテゴリは作らない。活動ログの自動分類に使うかどうかだけを `activity_enabled` で切り替える。

#### `categories`

| 列 | 型 | 内容 |
| --- | --- | --- |
| `category_id` | TEXT PK | `c` + 2桁の連番（`c01`–`c99`）。99を超えたら `c100`。不変で、アーカイブ後も再利用しない |
| `stable_key` | TEXT UNIQUE | リネーム後も変わらない内部キー。活動候補IDのハッシュ入力と旧データの名寄せに使う。APIには出さない |
| `name` | TEXT UNIQUE COLLATE NOCASE | 表示名。1–30文字、前後空白を除去、制御文字禁止。ASCIIは大文字小文字を区別しない |
| `color` | TEXT | `#RRGGBB`。ユーザーが自由に設定する。既定はパレットから自動割当 |
| `description` | TEXT NULL | 活動ログ分類の補足。C3で追加する |
| `sort_order` | INTEGER | 表示順。10刻みで並べる |
| `activity_enabled` | INTEGER | 1なら活動ログの分類候補にする。C2では読み取り専用、C3で編集する |
| `is_fallback` | INTEGER | 1は活動ログ分類のフォールバック。`その他` だけが1。アーカイブ不可 |
| `archived` | INTEGER | 1は選択肢と分類候補から隠す。既存データの表示は維持する |
| `created_at` | TEXT | ISO 8601 JST |
| `updated_at` | TEXT | ISO 8601 JST |

- `color` の形式と `name` の長さはAPI境界で検証する。
- 初期データは次の13件。`category_id` は固定で、既存環境でも同じIDになる。

| `category_id` | `name` | `activity_enabled` | `is_fallback` |
| --- | --- | --- | --- |
| `c01` | 開発 | 1 | 0 |
| `c02` | 調査・リサーチ | 1 | 0 |
| `c03` | 事務・記録 | 1 | 0 |
| `c04` | コミュニケーション | 1 | 0 |
| `c05` | インプット・読書 | 1 | 0 |
| `c06` | 創作・執筆 | 1 | 0 |
| `c07` | 学習 | 1 | 0 |
| `c08` | 趣味・休憩 | 1 | 0 |
| `c09` | 睡眠・昼寝 | 0 | 0 |
| `c10` | 食事 | 0 | 0 |
| `c11` | 入浴 | 0 | 0 |
| `c12` | 身支度 | 0 | 0 |
| `c13` | その他 | 1 | 1 |

- 初期色は現行の表示に合わせる: `#2563eb` 開発、`#0891b2` 調査・リサーチ、`#475569` 事務・記録、`#059669` コミュニケーション、`#d97706` インプット・読書、`#7c3aed` 創作・執筆、`#4f46e5` 学習、`#f43f5e` 趣味・休憩、`#0369a1` 睡眠・昼寝、`#f97316` 食事、`#06b6d4` 入浴、`#14b8a6` 身支度、`#6b7280` その他。
- `その他` は活動ログ分類のフォールバックなので、アーカイブと `activity_enabled=0` を拒否する（409）。リネームは許可する。

#### 安定IDとリネーム

- `category_id` は表示名と独立した不変ID。LLMには `c01: 開発` の形式で渡し、`c01` を返させる。長いUUIDは使わない。
- `stable_key` は初期13件では元の名前、新規カテゴリでは `category_id` にする。リネームしても変えない。
- 活動候補IDは `sha1(stable_key)[:8]` を使う。初期カテゴリの `stable_key` は元の名前なので、既存の候補IDは変わらない。リネーム後も候補IDが変わらないため、却下済み候補が復活しない。
- リネームは1トランザクションで行う:
  1. `categories.name` を更新する。
  2. `planner_time_entries` / `planner_time_plans` / `planner_time_templates` の `category`（表示名キャッシュ）を `category_id` 一致で更新する。
  3. C3では `activity_logs.category` も `category_id` 一致で更新する。
- `category_id` と `stable_key` は変えない。重複する `name` は409。
- 既存データの `category` は表示名のキャッシュとして残す。書き込み時は `category_id` から `name` を解決して両方を保存する。

#### アーカイブ

- 削除は物理削除ではなく `archived=1`。過去の記録・予定・テンプレートは `category_id` と表示名を保持する。
- アーカイブしたカテゴリは、プランナーの選択肢と活動ログの分類候補から外れる。既存行の表示・編集と活動候補の確定では引き続き参照できる。
- 復元は `PATCH` で `archived=false` にする。アーカイブ済みと同名のカテゴリは新規作成できない（復元を促す）。
- 並び替えは有効なカテゴリ全体の `category_id` を順番に送り、1トランザクションで `sort_order` を更新する。部分的なIDリストは400。
- ハード削除はv1では提供しない。

#### 色

- `color` は `^#[0-9a-fA-F]{6}$` を検証し、小文字に正規化して保存する。
- 追加時の色は固定パレットから自動割当し、設定画面のカラーピッカーで変更できる。
- 週グリッドはカテゴリ色をインラインstyleで描画する。Tailwindの動的クラス生成は使わない。文字色は背景の相対輝度から白または濃色を選ぶ。
- カテゴリ色は記録ブロックだけに使い、Apple予定・Inbox保留・AI提案のレイヤー色は変えない。

#### 活動ログとの関係

- すべてのカテゴリはプランナーで使える。活動ログ専用カテゴリは作らない。
- C2では `logging_activity.py` の分類プロンプトを固定リストのまま変えない。活動候補は `activity_logs.category` を `stable_key` → `name` の順で `categories` に解決し、`category_id` と現在の表示名を返す。
- C3では `activity_enabled=1` かつ `archived=0` のカテゴリを分類プロンプトに渡す。LLMの返り値は `category_id` で検証し、一致しなければ `is_fallback=1` のカテゴリにする。
- C3で `activity_logs.category_id` を追加し、既存ログを `stable_key` → `name` の順でバックフィルする。リネーム済みのカテゴリも旧名から正しく名寄せできる。

### 手動記録・Apple確定の削除

- `source=manual` と `source=apple` は削除できる。
- 削除は `status='deleted'` のトゥームストーンにし、timeline・日合計・サマリーから除外する。UIには出さない。
- 直後の「元に戻す」は同じ行を `status='recorded'` に戻す。再作成ではないため、entry_id・時刻・タイトルは変わらない。
- Apple確定の記録を削除すると、対応するApple予定は未確定として再表示される。
- `deleted` 行はv1では自動削除しない。必要なら将来のクリーンアップで物理削除する。
- 定期・活動の記録は削除ではなく「やらなかった / 違う」を使う。

### 定期予定の自動記録

- 対象は `category=2`（予定）かつ開始・終了時刻を持つ occurrence。終日・時刻なし・`category=1`（タスク）は対象外。
- **安定ID**: `rule_id` は次の順で決める。
  1. 設定ルールに明示 `id` がある場合はそれを使う。形式は `^[a-z0-9][a-z0-9_-]{0,63}$`。
  2. なければ `auto_<identity_hash>`。`identity_hash = sha1(canonical_identity_fields)[:12]`。
- `canonical_identity_fields` は、ルール種別（weekday / date）、曜日または日付パターン、offset、title、category。**時刻は含めない**。
  - 時刻変更は同一ルールとして扱う。過去の記録はスナップショットで不変、未来の occurrence は新しい時刻で展開する。
  - title・曜日/日付パターン・offset・category の変更は新しい `rule_id` になる。過去の記録は旧ID・旧タイトルのまま残る。同一性を保ちたい場合は設定に明示 `id` を付ける。
  - 同一内容のルールが複数ある場合は同じ `rule_id`・同じ `source_ref` になり、自動記録は1行に集約される。重複ブロックは出ない。
  - 同一性が同じで時刻だけ違うルールが複数あり、明示 `id` がない場合は、`source_ref` が衝突するため自動記録を無効にし、明示 `id` を要求する（表示はする）。
  - 明示 `id` の重複は設定エラーとしてログに残し、該当ルールは自動記録の対象外にする（表示はする）。
- 設定ルールは末尾に任意のオブジェクト `{"id": "..."}` を追加できる。既存の配列はそのまま動く。

  ```yaml
  regularly_weekday_events:
    - [[1,2,3,4,5], ["火"], 0, "週日の集会", 2, "19:00", "20:45", {"id": "weekday_meeting"}]
  regularly_date_events:
    - [[1,15], 0, "振込", 2, "10:00", "10:30", {"id": "bank_transfer"}]
  ```

- `source_ref = rule_id:YYYY-MM-DD`。
- `expand_recurring` の返却 item に `rule_id` と `source_ref` を追加する。
- materializer は終了済みで未登録の occurrence を冪等に insert する。既存行は上書きしない。
- 自動記録のカテゴリは未設定（null）。既存の `category` 1/2 はタスク/予定の種別であり、時間ログのカテゴリとは別。

#### 運用契約

- **起動経路**: `job_runner._run_cycle_locked` の毎分サイクルに `materialize_planner_recurring(now)` を組み込む。`jobs/jobs.local.yml` の変更や利用者設定の移行は不要で、既存環境でも `make restart` 後に有効になる。
- **カーソル**: `planner_record_state`（id=1、`last_processed_date`、`updated_at`）で未処理日を回収する。
  - 初回（カーソルなし）は直近7日を補完する。
  - 各実行では `last_processed_date` から今日までを日単位で処理する。今日は毎回処理する（実行中に終了した occurrence を拾うため）。
  - 1日分の処理が成功するたびにカーソルをその日へ進める。失敗した日は進めず、次回実行で再試行する。
  - 停止が7日を超えても、カーソルから日単位で回収する。カーソルがない状態で過去に遡るのは直近7日までとし、それ以前の欠落は許容する。
- **冪等性**: `(source, source_ref)` の一意索引と `INSERT ... ON CONFLICT DO NOTHING` で、再実行・同時実行・重複ルールを1行に固定する。
- **縮退**: `job_runner` が動いていない間は自動記録されない。timeline は終了済みで未記録の定期予定を `planned` のまま返し、UIは「自動記録待ち」と表示する。timeline の取得は書き込みを行わない。runner 復帰後にカーソルから回収する。
- **失敗時**: materializer の例外はログに残し、job_runner のサイクル全体は失敗させない。カーソルは最後に成功した日で止まる。
- **手動実行**: `--materialize-planner-recurring` は同じ関数を呼ぶ運用・デバッグ用の入口として残す。定期ジョブ定義には登録しない。

### やらなかった

- その日の occurrence を完全に非表示にする。日合計にも入れない。
- 内部では `status='skipped'` の行を残し、materializer が復活させないようにする。
- 未来の occurrence を先に「やらなかった」にした場合も、同じ `source_ref` の skipped 行を作る。
- 取り消しは復元APIで行う。未来の occurrence は skipped 行を削除して予定に戻し、過去の occurrence は `status='recorded'` に戻す。

### 活動ログ候補（B3 / 段階5A接続）

- 候補生成は読み取り専用。`activity_logs`、Activity pilot ファイル、カメラ検証ファイルを書き換えない。
- その日の Activity pilot 区間（`logs/activity_pilot/<date>.jsonl`、`ACTIVITY_PILOT_DIR`）がある日は、PC時間層を時間軸に15分画面要約を注釈した粗い候補ブロックを使う（`activity/shadow_candidates.py`）。
  - PC区間の状態は `active_input` / `passive_engaged` / `idle_afk` / `away` / `unknown` を区別する。
  - 画面要約は同一カテゴリで30分以内の間隔を1セッションにまとめ、末尾15分を延長として区間に注釈する。
  - ブロックはカテゴリ注釈ごとに30分ギャップまで連結し、5分未満の切り替えはブロックにせず根拠の `short_switches` 件数に留める。画面注釈のない短いギャップは前ブロックへ吸収する。
  - 画面注釈のない区間は `status='unknown'`、同時刻に PC が `active_input` かつカメラが `present=absent` の場合は `status='unknown_conflict'` とする。
  - 任意のカメラ事実は `ACTIVITY_CAMERA_RUN_DIR`（検証フォルダ形式）または `ACTIVITY_CAMERA_FACTS_DIR`（5Bの日別JSONL、`activity_camera.storage.facts_dir`）のローカル `facts-v2` から採用属性（`person_present` / `object_use`）のみを読み、並行活動・根拠の表示に使う。カメラ未設定・カメラなしでも生成できる。
- Activity pilot 区間がない日は従来どおり `activity_logs` の15分観測を同一カテゴリ・30分ギャップ・末尾15分でセッション化してフォールバックする。
- 未来の候補、確定済み・却下済みの `source_ref` がある候補、確定記録と50%以上重なる候補は出さない。
- カテゴリは `category_id` を保持し、表示名は現在の `categories.name`（ユーザー管理カテゴリ・独自カテゴリを含む）を使う。
- 候補IDは `act_<date>_<start HHMM>_<sha1(stable_keyまたはblock_id)[:8]>`。同じ日・開始時刻・ブロックから同じIDを再導出できる。
- 候補は既存項目に加えて `status`、`confidence`、`concurrent_activities`、`background_info`、`evidence`（画面要約・PC状態・カメラ観測・不明理由）を返す。並行活動・背景情報は表示・根拠のみで初期接続ではDBに保存しない。
- 確定時は `source='activity'`、`status='recorded'` の1行を作る。主カテゴリ・タイトル・時刻（および既存の任意 note）を保存し、元々カテゴリのない未確定候補は本人が明示したカテゴリとタイトルがなければ400で拒否する。二重確定・既処理は409。
- 却下時は `source='activity'`、`status='skipped'` の1行を作る。復元は行を削除して候補を再表示する。
- 操作シナリオ契約の詳細は [案内](../activity-log/stage5-connection.md) を参照。

### テンプレート（B4）

- `planner_time_templates` に `template_id`（`ptm_` + UUID hex）、`title`、`category_id`、`category`（表示名キャッシュ）、`default_duration_min`、`color`、`sort_order`、`archived`、`created_at`、`updated_at` を持つ。
- `default_duration_min` は5分以上、5分単位。
- テンプレートの `color` はパレット上のアクセント色（`slate` / `blue` / `cyan` / `emerald` / `amber` / `violet` / `rose`）で、カテゴリ色とは別。記録ブロックの色はカテゴリ色を使う。
- テンプレートは入力の雛形であり、記録はコピー。テンプレート削除は過去の記録に影響しない。
- パレットのクリックで選択時刻（未選択なら現在時刻）に記録を作る。ドラッグで過去の時間に落とすと、その時刻の記録を作る（B4）。
- 未来の時間に落とす操作は「予定」であり、記録とは別モデルにする。B4で設計する。

### 未来のローカル予定（B4）

未来の予定は記録とは別の `planner_time_plans` テーブルで持つ。予定は意思であり、実施の申告ではないため、`planner_time_entries` には入れない。

| 列 | 型 | 内容 |
| --- | --- | --- |
| `plan_id` | TEXT PK | `ptp_` + UUID hex |
| `plan_date` | TEXT | JSTの日付 `YYYY-MM-DD`。`start_at` から導出 |
| `start_at` | TEXT | ISO 8601（`+09:00`） |
| `end_at` | TEXT | ISO 8601（`+09:00`） |
| `title` | TEXT | 表示名。1–200文字 |
| `category_id` | TEXT NULL | `categories.category_id`。任意 |
| `category` | TEXT NULL | 表示名のキャッシュ。リネーム時に更新する |
| `note` | TEXT NULL | 任意。最大2000文字 |
| `status` | TEXT | `planned` / `done` / `skipped` / `expired` |
| `record_entry_id` | TEXT NULL | 確定時に作った `planner_time_entries.entry_id` |
| `created_at` | TEXT | ISO 8601 JST |
| `updated_at` | TEXT | ISO 8601 JST |

- 状態遷移: `planned → done | skipped | expired`。`done` は記録がリンクされている。`skipped` / `expired` は記録を作らない。
- 時刻が過ぎても自動では記録に変換しない。`status='planned'` のまま残し、UIが `end_at < now` から「未確認」を導出する。
- `planned` の予定はタイトル・カテゴリ・日時・メモを編集できる。日付を変えると `plan_date` は新しい `start_at` から再導出する。未確認（終了済み）でも `planned` なら編集できる。
- 「記録にする」で `source='plan'`、`source_ref=plan_id`、`status='recorded'` の記録を作る。記録の時刻は予定の時刻を初期値にし、実際に合わせて編集できる。予定は `status='done'`、`record_entry_id` を設定する。予定の元の時刻は比較用に残る。
- 「やらなかった」で `status='skipped'` にし、週グリッド・日合計・サマリーから隠す。記録は作らない。
- 過去の未解決予定は、終了から7日過ぎたら runner の日次処理で `status='expired'` にし、週グリッドから隠す。行は履歴として残す。7日以内は「未確認」として操作できる。
- 記録がリンクされた予定は削除できない（409）。リンクされた記録は `DELETE /time-entries/{id}` で削除でき、その場合は予定を `planned` に戻し、`record_entry_id` をNULLにする。予定の元の時刻は残る。
- 日次サマリーは `status='recorded'` の記録だけを `TIME_RECORDS` としてLLMへ渡す。候補・スキップ・削除済み・未来の予定は渡さない。`done` の予定はリンク先の記録として1回だけ数える。週次サマリーは日次サマリーを入力にするため、同じ境界を間接的に守る。
- 予定はローカルのみ。Appleへの書き込みは行わない。Appleへ送る操作は将来の別機能とする。
- timeline は `time_plans` を全状態で返す。週グリッドは `planned` だけを描画し、`done` はリンク先の記録、`skipped` / `expired` は非表示にする。

## Apple予定の確定

- 読み取りは EventKit の `eventIdentifier` と `hasRecurrenceRules` を追加で取得する。
- `source_ref` は次の規則で作る。
  - 単発予定: `apple:<eventIdentifier>`
  - 繰り返し予定: `apple:<eventIdentifier>:<occurrence start ISO>`
  - IDがない場合: `apple:fallback_<sha1(title|start|end)[:16]>`
- 単発予定は時刻を編集しても同じ `source_ref` を保つ。繰り返し予定は occurrence の開始日時が変わるため、時刻編集後は未確定に戻る。記録はスナップショットとして残る。
- 確定対象は**終了した時刻付き予定**のみ。終日・未来の予定は対象外。
- 確定APIは `POST /planner/apple-events/confirm`。`source_ref` / `title` / `start_at` / `end_at` / `category_id` / `note` を受け取り、`source='apple'` の recorded 行を作る。
- 同じ `source_ref` の二重確定は409。確定済みの予定は週グリッドから隠し、月表示では `✓` を付ける。
- 確定した記録を削除すると `status='deleted'` になり、Apple予定は未確定として再表示される。
- Apple側の予定を後から編集しても、記録は同期しない。単発予定は記録済みのまま、繰り返し予定は occurrence キーが変わり未確定に戻る。再確定時の重複は警告で気づけるようにする。
- 確定時のカテゴリは手動で選ぶ。タイトルからの自動推測は行わない。

## 画面

### 週ビュー

- 左に時間軸、右に月〜日の7列。
- 上部に日ヘッダーと終日/時刻なしレーン。
- 時間軸部分だけを縦スクロールし、日ヘッダーと時間軸ラベルは固定する。
- 横スクロールが必要な幅では、時間軸を左に固定したまま7列をスクロールする。
- 空きクリックで追加フォーム、記録クリックで日ログパネル。
- 終了した時刻付きApple予定のクリックで、日ログパネルを「Apple予定を記録にする」フォーム付きで開く。未来・終日は日ログパネルの一覧を開く。
- AI提案クリックは既存の提案詳細パネルを開く。

### 日ログパネル

- 選択日に重なる記録を、その日のセグメントの開始時刻順に一覧表示する。
- 各行に時刻、タイトル、カテゴリ、ソース（手動/定期/活動/予定/Apple）、継続時間、編集・削除・やらなかったを出す。
- 日をまたぐ記録は、翌日側に「前日から」、開始日側に「翌日へ」を付ける。
- 上部に日合計と重複警告。日合計はその日のセグメントの union。
- 追加・編集・Apple確定フォームはタイトル、カテゴリ、開始、終了、「終了は翌日」、メモ、クイック時間（15/30/60/90分）、現在時刻ボタンを持つ。カテゴリは `category_id` を値にし、色付きの選択肢を出す。予定フォームは「終了は翌日」を持たず、同日のみ。
- テンプレートパレットを下部に置く（B4）。
- デスクトップは右ペイン。既存の `SplitHandle` / `usePaneResize` を再利用する。
- 「提案詳細」と「日ログ」は同時に開かない。片方を開くともう片方を閉じる。
- モバイルはv1では週グリッドの横スクロールまで。日ログパネルのモバイル最適化はB4。

### 月ビュー

- 既存のチップ一覧を維持する。
- `skipped` の定期予定は月ビューでも表示しない。
- 確定済みのApple予定は `✓` を付けて薄く残す。確定前の時刻付き予定クリックは、週表示と同じ確定フォームを開く。
- 日合計の小さなバッジは任意。v1では必須にしない。

### 設定 > カテゴリ

- プランナーと活動ログで共有するカテゴリを管理する。プランナー内のモーダルではなく設定画面に置く。
- 一覧は有効なカテゴリを `sort_order` 順に表示し、アーカイブ済みは別セクションに分ける。
- 追加・リネーム・色変更・並び替え・アーカイブ・復元を行う。色はカラーピッカーで自由に選ぶ。
- `is_fallback=1` のカテゴリは「活動ログのフォールバック」と表示し、アーカイブを無効にする。
- C3で「活動ログの分類に使う」チェックボックスと説明文の入力を追加する。チェックを変えた場合、次回の定期観測から反映されることを注記する。
- カテゴリ変更後はtimelineを再取得し、記録・予定・テンプレートの表示名と色を更新する。

## API

既存のBearer認証を使う。エラーは既存のJSON形式に合わせる。カテゴリの書き込みは `category_id` を正本とし、旧来の `category` 名による互換入力は提供しない。

### `GET /api/v1/categories`

- すべてのカテゴリを返す。アーカイブ済みも含む。
- 応答は `{ "categories": [ ... ] }`。各itemは `category_id`、`name`、`color`、`sort_order`、`activity_enabled`、`is_fallback`、`archived`、`created_at`、`updated_at`。
- `description` はC3で追加する。

### `POST /api/v1/categories`

```json
{
  "name": "勉強会",
  "color": "#0ea5e9"
}
```

- `category_id` を `c` + 連番で採番し、`201` で作成したカテゴリを返す。
- `color` 省略時はパレットから自動割当する。`name` の重複は `409`、検証失敗は `400`。
- `activity_enabled` はC2では受け付けない（新規は0）。C3で追加する。

### `POST /api/v1/categories/reorder`

```json
{
  "category_ids": ["c01", "c02", "c03"]
}
```

- 有効なカテゴリ全体を表示順に並べた `category_ids` を受け取り、1トランザクションで `sort_order` を10刻みに更新する。
- 不足・重複・不存在は `400` / `404`。部分更新はしない。

### `PATCH /api/v1/categories/{category_id}`

- `name`、`color`、`description`、`activity_enabled`、`archived` を更新する。並び順は reorder API だけで変更する。
- リネームは表示名キャッシュを一括更新する。`category_id` と `stable_key` は変えない。
- 復元時は `sort_order` を末尾に再割当し、有効カテゴリの並びと衝突しないようにする。
- 対象なし `404`、重複 `409`、検証失敗 `400`。フォールバックのアーカイブは `409`。

### `DELETE /api/v1/categories/{category_id}`

- `archived=1` にする。物理削除はしない。
- `204`。対象なし `404`、`is_fallback=1` は `409`。

### `GET /api/v1/planner/timeline`

- 既存の `apple_events`、`apple_reminders`、`recurring_events`、`inbox_pending`、`ai_proposals` を維持する。
- `categories` を追加する。アーカイブ済みも含み、記録ブロックの色解決に使う。
- `apple_events` の各itemに `source_ref`、`status`（`planned` / `recorded`）、`entry_id` を追加する。
- `recurring_events` の各itemに `source_ref`、`status`（`planned` / `recorded` / `skipped`）、`auto_record`（自動記録対象か）を追加する。
- `time_entries`（`status='recorded'` のみ）を追加する。日またぎの記録も検索範囲と交差すれば返す。各itemは `category_id`、`category`（現在の表示名）、`category_color` を持つ。
- `daily_totals` を追加する: `date`、`recorded_minutes`（重複除去）、`overlap_minutes`。日をまたぐ記録は日ごとに切る。
- `recurring_events` は全occurrenceを返す。月ビューは `planned`/`recorded` を表示し、`skipped` を隠す。週ビューは `planned` を文脈ブロックとして表示し、`recorded` は `time_entries` 側で描画し、`skipped` を隠す。
- `time_plans` は全状態を返す。週ビューは `planned` だけを描画する。各itemは `category_id`、`category`、`category_color` を持つ。
- `time_templates` と `activity_candidates` も `category_id`、`category`、`category_color` を返す。

### `POST /api/v1/planner/time-entries`

手動記録を作成する。

```json
{
  "title": "開発",
  "category_id": "c01",
  "start_at": "2026-11-22T09:00:00+09:00",
  "end_at": "2026-11-22T10:30:00+09:00",
  "note": "プランナー週ビュー"
}
```

- `201` で `{ "entry": ..., "overlaps": [...] }` を返す。
- 5分未満、24時間超、未来、不存在の `category_id` は `400`。保存しない。
- 日をまたぐ記録は許可する。`entry_date` は開始日。

### `PATCH /api/v1/planner/time-entries/{entry_id}`

- 記録のタイトル・`category_id`・開始・終了・メモを更新する。
- `source` は変更しない。
- `manual` / `apple` は日付をまたいで移動できる。`recurring` / `activity` / `plan` は元の日付に固定する。
- 応答は作成と同じ `{ "entry": ..., "overlaps": [...] }`。
- 対象なし `404`、検証失敗 `400`。

### `DELETE /api/v1/planner/time-entries/{entry_id}`

- `source=manual` / `source=apple` の行を `status='deleted'` にする。Apple確定の記録を消すと予定は未確定に戻る。
- `204`。対象なし `404`、`source` がそれ以外なら `409`（skipを使う）。

### `POST /api/v1/planner/apple-events/confirm`

終了した時刻付きApple予定を記録にする。

```json
{
  "source_ref": "apple:ABC123",
  "title": "睡眠・昼寝",
  "start_at": "2026-11-22T23:00:00+09:00",
  "end_at": "2026-11-23T07:00:00+09:00",
  "category_id": "c09",
  "note": null
}
```

- `201` で `{ "entry": ..., "overlaps": [...] }` を返す。
- 同じ `source_ref` の二重確定は `409`。
- 不正な `source_ref`、検証失敗は `400`。Appleへの書き込みは行わない。

### `POST /api/v1/planner/time-entries/skip`

定期 occurrence または活動候補を非表示にする。

```json
{
  "source": "recurring",
  "source_ref": "weekday_meeting:2026-11-22",
  "title": "週日の集会",
  "start_at": "2026-11-22T19:00:00+09:00",
  "end_at": "2026-11-22T20:45:00+09:00"
}
```

- 定期の場合は、指定日の展開結果に `source_ref` が実在するか検証する。不一致は `400`。
- 既存行があれば `status='skipped'` に更新、なければ skipped 行を作る。
- 活動候補の場合は、再導出した候補IDと一致するか検証する（B3）。
- 応答は更新後のentry。UIは完全非表示にし、トーストで取り消しを出す。

### `POST /api/v1/planner/time-entries/{entry_id}/restore`

- `skipped` 行を復元する。
- 定期でoccurrenceが未来なら行を削除して予定に戻す。過去なら `status='recorded'` に戻す。
- 活動候補なら行を削除して候補に戻す。
- 対象なし `404`、`status≠skipped` は `409`。

### B3のAPI

- `POST /api/v1/planner/activity-candidates/{candidate_id}/confirm`
- `POST /api/v1/planner/activity-candidates/{candidate_id}/dismiss`
- 候補は再導出で検証する。確定は `source='activity'`、却下は `status='skipped'` の行を作る。

### B4のAPI

- テンプレート: `GET/POST/PATCH/DELETE /api/v1/planner/time-templates`
- 未来の予定:
  - `POST /api/v1/planner/time-plans` — `planned` 行を作る。
  - `PATCH /api/v1/planner/time-plans/{plan_id}` — `planned` 行の時刻・タイトル・`category_id`・メモを編集する。
  - `POST /api/v1/planner/time-plans/{plan_id}/confirm` — 実際の時刻・タイトル・`category_id`・メモを受け取り、`source='plan'`、`source_ref=plan_id`、`status='recorded'` の記録を作る。予定は `done`、`record_entry_id` を設定する。二重確定は `409`。
  - `POST /api/v1/planner/time-plans/{plan_id}/skip` — `skipped` にし、グリッド・合計・サマリーから隠す。
  - `DELETE /api/v1/planner/time-plans/{plan_id}` — `record_entry_id` がNULLのときだけ許可する。リンク済みは `409`。
  - 一覧は timeline の `time_plans` で返す。別一覧APIは作らない。
- これらは各Phaseで契約を追加する。v1（A+B1+B2）では実装しない。

## データベース

### migration v84（B1/B2）

- `planner_time_entries` と索引を作成する。`source` のCHECKには `plan`、`status` のCHECKには `deleted` を先に含める。
- `planner_record_state`（id=1、`last_processed_date`、`updated_at`）を作成する。materializer のカーソル。
- 既存テーブルは変更しない。
- `PRAGMA user_version = 84`。

### migration v85（B1/B2）

- 旧v84で `status` が `recorded/skipped` だけの環境向けに、`planner_time_entries` を `deleted` 許可付きで再構築する。行は保持する。
- 新規v84（すでに `deleted` を含む）では再構築せず、バージョンだけ進める。
- `PRAGMA user_version = 85`。

### migration v86（B4）

- `planner_time_templates` と `planner_time_plans` を作成する。
- `PRAGMA user_version = 86`。

### migration v87（C）

- `planner_time_entries.source` のCHECKに `apple` を追加し、`(start_at, end_at)` 索引を追加する。
- `PRAGMA user_version = 87`。

### migration v88（C2）

- `categories` テーブルを作成し、初期13件を投入する。
- `planner_time_entries` / `planner_time_plans` / `planner_time_templates` に `category_id TEXT` を追加する。
- 既存の `category` 名を `stable_key` → `name` の順で解決して `category_id` をバックフィルする。未知の名前は履歴保持用のカテゴリを作り、`archived=1` にする。
- `(category_id)` の索引を3テーブルに追加する。
- `PRAGMA user_version = 88`。

### migration v89（C3）

- `activity_logs.category_id TEXT` を追加し、既存ログの `category` を `stable_key` → `name` の順でバックフィルする。リネーム済みの旧名も `stable_key` で解決する。
- `categories.description TEXT` を追加する。
- `(category_id)` の索引を `activity_logs` に追加する。
- `PRAGMA user_version = 89`。

### 書き込み

- 書き込みは `BEGIN IMMEDIATE` を使い、既存の `planner/store.py` のパターンに合わせる。
- materializer は一意索引と `INSERT ... ON CONFLICT DO NOTHING` で冪等にする。
- 同時実行のmaterializerは、一方がinsertし、他方は無視する。

## 集計

- 日合計は、その日に交差する `status='recorded'` の区間を日ごとにクリップし、開始時刻でソートして重なりをマージした union の分数。
- `overlap_minutes = 各区間の合計 - union`。
- カテゴリ別合計は `category_id` で集計し、表示名は現在の `categories.name` を使う。重なりがある日は「参考値」と表示する。
- 週合計は日合計の合計。日をまたぐ記録は各日のセグメントに分けて合計する。
- `skipped`、活動候補、未来の予定は合計に入れない。
- 日次/週次サマリーは `status='recorded'` の行だけを入力にする。日をまたぐ記録はその日の部分に切り、前日からの継続を注記する。

## 操作シナリオ契約

| 段階 | 入力と正本 | 機械可読な識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 手動記録の作成 | フォームの title/category_id/start/end/note、JST正規化 | `entry_id` (`pte_`) | `planner_time_entries` | timeline / 日ログパネル | 5分未満・24時間超・未来・不存在のcategory_idは400で保存しない | なし |
| 手動記録の編集 | `entry_id` + 更新フィールド | `entry_id` | 同行を更新 | timeline / 日ログパネル | 対象なし404、検証失敗400 | なし |
| 手動記録の削除 | `entry_id` | `entry_id` | `status='deleted'` | timeline / 日ログパネル | 対象なし404、source≠manual/apple/planは409 | 非表示（restore可） |
| Apple予定の確定 | `source_ref` + 実際の title/category_id/start/end/note | `source_ref` = `apple:<id>[:<occurrence start>]` | `source='apple'` の recorded 行を作成 | timeline / 日ログパネル / サマリー | 二重確定409、終日・未来・検証失敗は400 | なし（Apple側は変更しない） |
| Apple確定記録の削除 | `entry_id` | `entry_id` | `status='deleted'` | timeline / 予定パネル | 対象なし404、source≠appleは409 | 予定が未確定に戻る（restore可） |
| 予定リンク記録の削除（B4） | `entry_id` | `entry_id` | 記録を物理削除し、予定をplannedへ戻す | timeline / 予定パネル | 対象なし404、source≠planは409 | 予定に戻る |
| 定期の自動記録 | 終了済みoccurrence、`source_ref` | `source_ref` = `rule_id:date` | 行を冪等insert。カーソルを日単位で更新 | timeline | runnerの失敗はログし、カーソルを進めず次回再試行。既存行は上書きしない | なし |
| やらなかった（既存行） | `entry_id` / `source_ref` + status | `entry_id` / `source_ref` | `status='skipped'` | timeline（非表示） | 対象なし404、occurrence不一致400 | 非表示（restore可） |
| やらなかった（未来のoccurrence） | `source=recurring` + `source_ref` + 時刻 | `source_ref` | skipped行をupsert | materializer | occurrenceが正本と一致しない場合は400 | 非表示（restore可） |
| 復元 | `entry_id` | `entry_id` | 過去はrecorded、未来の定期は行削除 | timeline / 日ログパネル | 対象なし404、status不正409 | 非表示の解除 |
| timeline取得 | start/end | - | なし（読み取り専用） | React | 取得失敗はエラー表示、既存表示を保持 | なし |
| 活動候補の確定（B3） | candidate ID + 編集内容 | `source_ref` | recorded行を作成 | timeline | 候補が再導出と一致しない場合は409 | なし |
| 活動候補の却下（B3） | candidate ID | `source_ref` | skipped行を作成 | timeline（非表示） | 同上 | 非表示（restore可） |
| 未来の予定の確定（B4） | `plan_id` + 実際の時刻・内容 | `plan_id` / `source_ref=plan_id` | `time_plans.status='done'` + `time_entries` を作成（1回だけ） | timeline / サマリー | 二重確定は409。記録作成に失敗したら予定はplannedのまま | なし |
| 未来の予定のやらなかった（B4） | `plan_id` | `plan_id` | `status='skipped'` | timeline（非表示） | 対象なし404 | 非表示（restore可） |
| 未確認予定の期限切れ（B4） | `end_at` が7日以上前の `planned` | `plan_id` | `status='expired'` | 履歴のみ | 失敗はログし次回再試行 | 非表示（履歴は残る） |
| 記録リンク付き予定の削除（B4） | `plan_id` | `plan_id` | 削除しない | - | `record_entry_id` が非NULLなら409 | なし |
| テンプレート削除（B4） | `template_id` | `template_id` | 行削除 | パレット | 対象なし404 | 過去記録に影響なし |
| カテゴリ追加 | `name` / `color` | `category_id` (`c01`形式) | `categories` | 設定画面 / timeline | 重複409、検証400 | なし |
| カテゴリのリネーム | `category_id` + 新しい `name` | `category_id` | `categories.name` と各テーブルの `category` キャッシュ | 設定画面 / timeline | 重複409、対象なし404 | 表示名が変わる（復元可） |
| カテゴリの色変更 | `category_id` + `color` | `category_id` | `categories.color` | timeline | 対象なし404、不正色400 | なし |
| カテゴリの並び替え | 有効カテゴリ全体の `category_ids` | `category_id` | `categories.sort_order` | 設定画面 / timeline | 不足・重複400、不存在404 | なし |
| カテゴリのアーカイブ | `category_id` | `category_id` | `archived=1` | timeline（選択肢・分類から除外） | フォールバックは409 | 非表示（restore可） |
| カテゴリの復元 | `category_id` | `category_id` | `archived=0` | timeline | 対象なし404 | 非表示の解除 |
| 活動ログ分類の有効化（C3） | `category_id` + `activity_enabled` | `category_id` | `categories.activity_enabled` | 次回の分類実行 | フォールバックの無効化は409 | 次回観測から変わる |
| 活動ログのカテゴリIDバックフィル（C3） | 既存 `activity_logs.category` | `category_id` | `activity_logs.category_id` | ダッシュボード / 候補 | 未知名はアーカイブカテゴリを作成 | なし（過去ログは保持） |

- 表示名・タイトルは内部IDとして使わない。`source_ref` は `rule_id`（明示IDまたは同一性ハッシュ）と日付から作る。
- カテゴリは `category_id` を参照の正本にし、`name` は表示名として扱う。`stable_key` はリネームしても変えない。
- 活動ログ専用カテゴリは作らない。すべてのカテゴリはプランナーで使え、`activity_enabled` で活動ログ分類だけを切り替える。
- カテゴリの色は `#RRGGBB` の自由設定とし、サーバーで形式を検証する。
- 入力はAPI境界で一度だけ正規化し、以降は正規化済みの値を使う。
- 外部書き込みはない。失敗時に部分保存しない。
- 状態遷移は `recorded → skipped → recorded`、`recorded → deleted → recorded`（手動）、`skipped → 削除（未来の定期/活動）` に限る。
- 同じ `source_ref` の自動記録は一意索引で1行に固定する。

## 段階と完了条件

### Phase A

- 週ビューが時間軸で描画され、既存の4レイヤーがブロックとして見える。
- 現在時刻線、重なり、終日レーン、初期スクロールが動く。
- 月ビューが回帰しない。
- `timeGrid` の純関数テストと `PlannerPage` の週表示テストが通る。
- 画面を手動確認する。

### Phase B1

- 手動記録のCRUDと日合計が動く。
- 5分未満・24時間超・未来・不存在の `category_id` が保存されない。
- 日をまたぐ記録が日ごとに集計される。
- 重複警告と取り消しトーストが動く。
- backend/API/frontendのテストが通る。
- ユーザーガイドを更新する。
- sandboxで作成→編集→削除→日合計を確認し、確認データを削除する。

### Phase B2

- 終了済みの時刻付き定期予定が自動記録される。
- `job_runner` の毎分サイクルから実行され、`jobs.local.yml` の変更なしで動く。
- カーソルで停止後の未処理日を回収し、再実行が冪等である。
- 明示IDまたは同一性ハッシュで、時刻変更が同一ルールとして扱われる。
- やらなかった occurrence が完全非表示になり、復元できる。
- ルール変更で過去の記録が変わらない。
- materializer、skip、restore、timelineのテストが通る。
- ユーザーガイドを更新する。
- sandboxで自動記録とskip/restoreを確認し、生成行を削除する。

### Phase B3

- 活動ログ候補が破線で表示され、確定・却下できる。
- 確定記録と重なる候補が出ない。
- `activity_logs` が書き換わらない。
- テストとユーザーガイド更新。
- sandboxで確認。

### Phase B4

- テンプレートのCRUDとパレット、ドラッグでの記録作成が動く。
- 未来の予定が記録と分離され、`planned → done | skipped | expired` が動く。
- 時刻経過では予定を自動で記録に変換しない。未確認予定は7日後に期限切れにする。
- 記録リンク付き予定の削除拒否と、記録削除時の予定復帰が動く。
- 日次/週次サマリーが確定記録だけを読む。予定・候補・スキップは読まない。
- テストとユーザーガイド更新。
- sandboxで確認。

### Phase C

- 終了した時刻付きApple予定のクリックで確定フォームが開き、時刻を編集して記録にできる。
- Apple予定の `source_ref` が単発・繰り返しで安定し、二重確定は409になる。
- 確定済みの予定は週グリッドから消え、月表示では `✓` になる。記録を削除すると予定が戻る。
- 手動記録とApple確定で日またぎ（最大24時間）が保存でき、日合計・日ログパネル・日次サマリーが日ごとに切る。
- 予定は同日のみで、日またぎは400になる。
- プランナーのカテゴリに生活カテゴリが出る。活動ログの分類プロンプトには出ない。
- テストとユーザーガイド更新。
- sandboxでApple確定→編集→削除→予定復帰と、日またぎ記録の日合計を確認する。

### Phase C2

- `categories` テーブルと初期13件が作成され、既存の記録・予定・テンプレートに `category_id` がバックフィルされる。
- 設定 > カテゴリで追加・リネーム・色変更・並び替え・アーカイブ・復元ができる。
- 記録・予定・テンプレートの作成・編集が `category_id` で動き、表示名と色が現在のカテゴリに追随する。
- リネーム後も活動候補IDが変わらず、却下済み候補が復活しない。
- カテゴリ色が週グリッドの記録ブロックに反映され、文字色のコントラストが保たれる。
- `その他` のアーカイブが409で拒否される。
- backend/API/frontendのテストが通る。
- ユーザーガイドを更新する。
- sandboxでカテゴリ追加→リネーム→色変更→アーカイブ→復元を確認し、確認データを削除する。

### Phase C3

- 設定 > カテゴリで「活動ログの分類に使う」と説明文を編集できる。
- 分類プロンプトが `category_id` と表示名を渡し、LLMの返り値をIDで検証する。不一致はフォールバックにする。
- `activity_logs.category_id` がバックフィルされ、リネーム時に過去ログの表示名も更新される。
- ダッシュボードのカテゴリ一覧がDBから供給される。
- 活動ログ専用カテゴリが作れない（すべてプランナーでも使える）。
- テストとユーザーガイド更新。
- sandboxでカテゴリ追加→活動ログ分類→リネーム→ダッシュボード反映を確認する。

## テストと確認

- Backend: `uv run pytest tests/`。pytestの隔離DBを使い、本番DBを触らない。
- カテゴリのテスト: CRUD、`c01` 形式の採番、リネーム時の表示名キャッシュ更新、アーカイブ/復元、フォールバック保護、既存データのバックフィル、活動候補IDの安定性、色の形式検証。
- Frontend: `npm --prefix frontend test`。設定 > カテゴリのCRUD、色選択、記録フォームの `category_id` 選択、週グリッドの色とコントラストを確認する。
- ブラウザE2Eは追加しない。画面は手動確認する。
- 実DB確認は隔離sandbox（`make opcheck-start`）を優先する。実DBを使う場合は `__opcheck_` 接頭辞を付け、作成IDを控え、終了後に削除して残っていないことを確認する。
- `make restart` でLaunchAgentを再起動し、`scripts/opcheck_wait_ready.sh <port>` で起動を待つ。
- OCRレビューは `ocr review --audience agent -b "<操作シナリオ・不可逆操作・正本/識別子・失敗時>" > /tmp/ocr_review.txt 2>&1` を10分以上で実行し、最大3回。正当な指摘だけ修正し、コミットする。

## 前提

- プランナーのカテゴリは `categories` テーブルで管理する。初期値は仕事8個 + `その他` + 生活4個（合計13）。活動ログの自動分類はC3まで `ACTIVITY_CATEGORIES`（仕事8個 + `その他`）のままで、C3以降は `activity_enabled` で選んだカテゴリをDBから渡す。
- カテゴリはプランナーと活動ログで共有し、活動ログ専用カテゴリは作らない。`category_id` は `c01` 形式の短い不変ID、`stable_key` は内部の不変キーとする。
- 定期予定の同一性は、明示 `id` または同一性ハッシュで固定する。時刻変更は同一ルール、タイトル・曜日/日付パターン・offset・category（数値のタスク/予定種別）の変更は新ルールとして扱う。
- 自動記録は `job_runner` の毎分サイクルで実行し、`jobs.local.yml` のジョブ定義には依存しない。カーソルは `planner_record_state` で回収する。
- 未来のローカル予定は `planner_time_plans` の別テーブルで持つ。v1では作らず、B4で実装する。
- テンプレートのドラッグとモバイルの日ログパネルはB4。
- 活動ログのセッション化は30分ギャップ / 末尾+15分を既定とし、実データで調整する。
