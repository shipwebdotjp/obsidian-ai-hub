# obsidian-ai-hub LaunchAgent 管理 Makefile

PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.plist
LABEL=jp.shipweb.obsidian-ai-hub
HITL_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.hitl-worker.plist
HITL_LABEL=jp.shipweb.obsidian-ai-hub.hitl-worker
WEB_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.web.plist
WEB_LABEL=jp.shipweb.obsidian-ai-hub.web
TTS_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.tts.plist
TTS_LABEL=jp.shipweb.obsidian-ai-hub.tts
EMBEDDING_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.embedding.plist
EMBEDDING_LABEL=jp.shipweb.obsidian-ai-hub.embedding
ACTIVITY_SAMPLER_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.activity-sampler.plist
ACTIVITY_SAMPLER_LABEL=jp.shipweb.obsidian-ai-hub.activity-sampler
ACTIVITY_CAMERA_SAMPLER_PLIST=~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.activity-camera-sampler.plist
ACTIVITY_CAMERA_SAMPLER_LABEL=jp.shipweb.obsidian-ai-hub.activity-camera-sampler
DOMAIN=gui/$(shell id -u)

.PHONY: install install-all install-hitl-worker install-web install-tts install-embedding install-activity-sampler install-activity-camera setup-tts start stop restart restart-base restart-hitl-worker restart-web restart-tts restart-embedding restart-activity-sampler restart-activity-camera reload reload-hitl-worker reload-web reload-tts reload-embedding reload-activity-sampler reload-activity-camera enable enable-hitl-worker enable-web enable-tts enable-embedding enable-activity-sampler enable-activity-camera disable disable-hitl-worker disable-web disable-tts disable-embedding disable-activity-sampler disable-activity-camera status status-hitl-worker status-web status-tts status-embedding status-activity-sampler status-activity-camera logs logs-hitl-worker logs-web logs-tts logs-embedding logs-activity-sampler logs-activity-camera errorlogs errorlogs-hitl-worker errorlogs-web errorlogs-tts errorlogs-embedding errorlogs-activity-sampler errorlogs-activity-camera activity-pilot-report build-web dev-web lint typecheck check-python check-frontend check jules-setup serve serve-debug opcheck-serve opcheck-start opcheck-stop

# インストール（初回のみ）
install:
	bash ./install.sh

# アプリ本体の全サービスインストール（job_runner + hitl-worker + Web）
# MLX 読み上げエンジンは任意。使う場合だけ `make install-tts` を実行する。
install-all:
	bash ./install.sh all

# hitl-worker のみインストール
install-hitl-worker:
	bash ./install.sh hitl-worker

# Web サーバーのみインストール
install-web:
	bash ./install.sh web

# 読み上げエンジンのみインストール
install-tts:
	bash ./install.sh tts

# 埋め込みサービスのみインストール
install-embedding:
	bash ./install.sh embedding

# 活動ログ・シャドー計測サンプラーのみインストール（パイロット用）
install-activity-sampler:
	bash ./install.sh activity-sampler

# デスクカメラ観測サンプラーのみインストールして登録（任意）
install-activity-camera:
	bash ./install.sh activity-camera
	$(MAKE) reload-activity-camera

# 読み上げエンジン本体（mlx-audio の uv tool venv）をセットアップ
setup-tts:
	bash ./scripts/setup_tts_engine.sh

# Jules VM用環境構築セットアップ
jules-setup:
	uv sync --frozen --all-extras
	uv run pyright
	npm --prefix frontend ci
	uv run playwright install --with-deps chromium

# 起動（登録済み前提）
start:
	launchctl start $(LABEL)

# 停止
stop:
	launchctl stop $(LABEL)

# 再起動（通常はこれ）: job_runner + hitl-worker + Web サーバー
# 活動ログ・パイロットは任意。インストール済みなら一緒に再起動する。
# MLX 読み上げエンジンは任意の別プロセスなので、通常の restart には含めない。
# MLX を使っている場合だけ `make restart-tts` を実行する。
# Web は未インストールでも job_runner / hitl-worker の再起動を完了させるため、
# 個別 target を失敗許容で呼ぶ（直接 `make restart-web` した場合は失敗が分かる）。
restart: restart-base restart-hitl-worker
	-$(MAKE) restart-web
	-$(MAKE) restart-embedding
	-$(MAKE) restart-activity-sampler
	-$(MAKE) restart-activity-camera

# job_runner 再起動
restart-base:
	launchctl kickstart -k $(DOMAIN)/$(LABEL)

# Web サーバー再起動（コード変更時）
restart-web:
	launchctl kickstart -k $(DOMAIN)/$(WEB_LABEL)

# hitl-worker 再起動（コード変更時）
restart-hitl-worker:
	launchctl kickstart -k $(DOMAIN)/$(HITL_LABEL)

# 読み上げエンジン再起動（モデル設定変更時）
restart-tts:
	launchctl kickstart -k $(DOMAIN)/$(TTS_LABEL)

# 埋め込みサービス再起動（コード・モデル設定変更時）
restart-embedding:
	launchctl kickstart -k $(DOMAIN)/$(EMBEDDING_LABEL)

# 活動ログ・シャドー計測サンプラー再起動（コード変更時）
restart-activity-sampler:
	launchctl kickstart -k $(DOMAIN)/$(ACTIVITY_SAMPLER_LABEL)

# デスクカメラ観測サンプラー再起動（コード・設定変更時）
restart-activity-camera:
	launchctl kickstart -k $(DOMAIN)/$(ACTIVITY_CAMERA_SAMPLER_LABEL)

# plist再読み込み（設定変更時）
reload:
	launchctl bootout $(DOMAIN) $(PLIST) || true
	launchctl bootstrap $(DOMAIN) $(PLIST)

# hitl-worker plist再読み込み
reload-hitl-worker:
	launchctl bootout $(DOMAIN) $(HITL_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(HITL_PLIST)

# Web サーバー plist再読み込み
reload-web:
	launchctl bootout $(DOMAIN) $(WEB_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(WEB_PLIST)

# 読み上げエンジン plist再読み込み
reload-tts:
	launchctl bootout $(DOMAIN) $(TTS_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(TTS_PLIST)

# 埋め込みサービス plist再読み込み
reload-embedding:
	launchctl bootout $(DOMAIN) $(EMBEDDING_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(EMBEDDING_PLIST)

# 活動ログ・シャドー計測サンプラー plist再読み込み
reload-activity-sampler:
	launchctl bootout $(DOMAIN) $(ACTIVITY_SAMPLER_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(ACTIVITY_SAMPLER_PLIST)

# デスクカメラ観測サンプラー plist再読み込み
reload-activity-camera:
	launchctl bootout $(DOMAIN) $(ACTIVITY_CAMERA_SAMPLER_PLIST) || true
	launchctl bootstrap $(DOMAIN) $(ACTIVITY_CAMERA_SAMPLER_PLIST)

# 有効化（自動起動ON）
enable:
	launchctl bootstrap $(DOMAIN) $(PLIST)

# hitl-worker 有効化
enable-hitl-worker:
	launchctl bootstrap $(DOMAIN) $(HITL_PLIST)

# Web サーバー有効化
enable-web:
	launchctl bootstrap $(DOMAIN) $(WEB_PLIST)

# 読み上げエンジン有効化
enable-tts:
	launchctl bootstrap $(DOMAIN) $(TTS_PLIST)

# 埋め込みサービス有効化
enable-embedding:
	launchctl bootstrap $(DOMAIN) $(EMBEDDING_PLIST)

# 活動ログ・シャドー計測サンプラー有効化
enable-activity-sampler:
	launchctl bootstrap $(DOMAIN) $(ACTIVITY_SAMPLER_PLIST)

# デスクカメラ観測サンプラー有効化
enable-activity-camera:
	launchctl bootstrap $(DOMAIN) $(ACTIVITY_CAMERA_SAMPLER_PLIST)

# 無効化（自動起動OFF）
disable:
	launchctl bootout $(DOMAIN) $(PLIST)

# hitl-worker 無効化
disable-hitl-worker:
	launchctl bootout $(DOMAIN) $(HITL_PLIST)

# Web サーバー無効化
disable-web:
	launchctl bootout $(DOMAIN) $(WEB_PLIST)

# 読み上げエンジン無効化
disable-tts:
	launchctl bootout $(DOMAIN) $(TTS_PLIST)

# 埋め込みサービス無効化
disable-embedding:
	launchctl bootout $(DOMAIN) $(EMBEDDING_PLIST)

# 活動ログ・シャドー計測サンプラー無効化
disable-activity-sampler:
	launchctl bootout $(DOMAIN) $(ACTIVITY_SAMPLER_PLIST)

# デスクカメラ観測サンプラー無効化
disable-activity-camera:
	launchctl bootout $(DOMAIN) $(ACTIVITY_CAMERA_SAMPLER_PLIST)

# 状態確認
status:
	launchctl list | grep $(LABEL) || true

# hitl-worker 状態確認
status-hitl-worker:
	launchctl list | grep $(HITL_LABEL) || true

# 読み上げエンジン状態確認
status-tts:
	@launchctl list | grep $(TTS_LABEL) || true

# 埋め込みサービス状態確認
status-embedding:
	@launchctl list | grep $(EMBEDDING_LABEL) || true

# デスクカメラ観測サンプラー状態確認
status-activity-camera:
	@launchctl list | grep $(ACTIVITY_CAMERA_SAMPLER_LABEL) || true

# 活動ログ・シャドー計測サンプラー状態確認
status-activity-sampler:
	@launchctl list | grep $(ACTIVITY_SAMPLER_LABEL) || true

# Web サーバー状態確認
status-web:
	@launchctl list | grep $(WEB_LABEL) || true
	@uv run python -c "from obsidian_ai_hub.utils.config import read_web_status; s = read_web_status(); print('Web startup status:', s.get('status') or 'unknown'); print('Last error:', s.get('error')) if s.get('error') else None"

# 標準ログ表示
logs:
	tail -f /tmp/obsidian_merge.log

# 読み上げエンジン標準ログ表示
logs-tts:
	tail -f /tmp/obsidian_tts.log

# 埋め込みサービス標準ログ表示
logs-embedding:
	tail -f /tmp/obsidian_embedding.log

# 活動ログ・シャドー計測サンプラーのログ表示
logs-activity-sampler:
	tail -F logs/activity_pilot/sampler.log

# デスクカメラ観測サンプラーのログ表示
logs-activity-camera:
	tail -F logs/activity_camera/camera_sampler.log

# hitl-worker 標準ログ表示
logs-hitl-worker:
	tail -f /tmp/obsidian_hitl_worker.log

# Web サーバー標準ログ表示
logs-web:
	tail -f /tmp/obsidian_web.log

# エラーログ表示
errorlogs:
	tail -f /tmp/obsidian_merge.err

# hitl-worker エラーログ表示
errorlogs-hitl-worker:
	tail -f /tmp/obsidian_hitl_worker.err

# Web サーバーエラーログ表示
errorlogs-web:
	tail -f /tmp/obsidian_web.err

# 読み上げエンジンエラーログ表示
errorlogs-tts:
	tail -f /tmp/obsidian_tts.err

# 埋め込みサービスエラーログ表示
errorlogs-embedding:
	tail -f /tmp/obsidian_embedding.err

# 活動ログ・シャドー計測サンプラーの警告・エラーログ表示
errorlogs-activity-sampler:
	tail -F logs/activity_pilot/sampler.log /tmp/obsidian_activity_sampler.err 2>&1 | grep --line-buffered -E "WARNING|ERROR|CRITICAL|Traceback"

# デスクカメラ観測サンプラーの警告・エラーログ表示
errorlogs-activity-camera:
	tail -F logs/activity_camera/camera_sampler.log /tmp/obsidian_activity_camera_sampler.err 2>&1 | grep --line-buffered -E "WARNING|ERROR|CRITICAL|Traceback"

# 活動ログ・シャドー計測の比較レポート（既定は全期間）
activity-pilot-report:
	uv run python -m obsidian_ai_hub.activity.pilot_analysis

# Python の lint（Ruff。src / tests / scripts を対象）
lint:
	uv run ruff check src tests scripts

# Python の段階的型検査（Pyright。pyrightconfig.json の対象範囲）
# 初回実行時に Node.js ランタイムを取得するため、jules-setup でも事前実行する。
typecheck:
	uv run pyright

# 標準ゲート（Python）: Ruff・Pyright・全 pytest を実行する。uv sync 済みの .venv が前提。
check-python: lint typecheck
	uv run pytest tests/

# 標準ゲート（フロントエンド）: audit・Vitest・本番ビルドを実行する。
# frontend/node_modules が npm ci で準備済みであることが前提（インストールは含めない）。
check-frontend:
	npm --prefix frontend run audit
	npm --prefix frontend test
	npm --prefix frontend run build

# 標準ゲート（全体）: Python とフロントエンドの両方を検証する。
check: check-python check-frontend

# Memory Review Web UI のフロントエンドをビルド（dist を生成、CI 用は npm ci）
build-web:
	cd frontend && npm ci && npm run build

npm-build:
	cd frontend && npm run build

# Memory Review Web UI の開発サーバ（Vite + FastAPI を別portで起動する想定）
npm-dev:
	cd frontend && npm run dev

# Web UI の開発サーバ（OBSIDIAN_AI_HUB_API_TOKEN が必須。localhost bind 固定）
serve:
	uv run -m obsidian_ai_hub ops serve

serve-restart:
	lsof -ti :8765 | xargs kill
	uv run -m obsidian_ai_hub ops serve

serve-debug:
	uv run -m obsidian_ai_hub ops serve --debug

# 隔離サンドボックス（別DB・別Vault・別ポート、worker 有効。実データを変更しない）
opcheck-serve:
	bash ./scripts/opcheck_serve.sh

# 隔離サンドボックスのバックグラウンド起動・停止（エージェント用。PID を .opcheck/server.pid に保存）
opcheck-start:
	bash ./scripts/opcheck_start.sh

opcheck-stop:
	bash ./scripts/opcheck_stop.sh
