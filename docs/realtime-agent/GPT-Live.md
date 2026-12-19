# GPT-Live 入門

> For the complete documentation index, see [llms.txt](/llms.txt). Markdown versions of documentation pages are available by appending `.md` to the page URL.

GPT-Live は音声でユーザーと会話し、その間にバックエンドのエージェントが情報を調べ、ツールを使ってタスクを完了します。GPT-Live は話しながら相手の声を聞くこともできます（**全二重通信**）。タスクをバックエンドに任せることを**委譲**と呼びます。

[GPT-Live-1.2](https://developers.openai.com/ja-JP/api/docs/models/gpt-live-1.2) では、ユーザーは会話しながら[リアルタイムで映像を共有](#add-video)できます。

**[GPT-Live のトレーニングを開始](https://developers.openai.com/api/training/gpt-live)** すると、音声アプリを構築し、話し方を調整して、バックエンドのツールに接続するまでの手順を学べます。

以下では、サインインせずに音声会話を試せます。

## 映像の追加

Playground で映像の共有を試すには、**Preview camera** を選択し、続いて **Start with video** を選択します。すでに通話中の場合は、**Share camera** を選択します。**Stop sharing** を選択すると、カメラをオフにして会話を続けられます。

アプリでは、映像とマイクの音声を同じ WebRTC 接続で送信します。[WebRTC の実装例](https://developers.openai.com/ja-JP/api/docs/guides/voice-webrtc.md?api=live#share-video)に沿って、ユーザーが通話中にカメラのオンとオフを切り替えられるようにします。

## GPT-Live とバックエンドの役割

- **GPT-Live は会話を担当します。** ユーザーの話を聞いて音声で応答し、いつバックエンドに処理を依頼するかを判断します。会話のスタイルとタスクを委譲する条件を短いプロンプトで指定します。
- **バックエンドは委譲されたタスクを担当します。** Responses 委譲では、対応する Responses モデルを使用します。文字起こしとともに、[通話中のユーザーの直近の発話音声を含める](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md#include-the-callers-audio)こともできます。クライアント委譲では、アプリケーションで実行する任意のモデル、エージェントハーネス、サービスを接続できます。バックエンドは推論を行い、ツールを使って結果を返します。その結果を GPT-Live がユーザーに伝えます。詳細な指示、業務ルール、ツールを使うワークフローはバックエンドに定義します。

アプリケーションは権限を確認し、必要な確認を得たうえで、自社のシステムにアクセスする関数を実行し、タスクの進捗を保存します。通話中のユーザーがアシスタントの発話を遮っても、バックエンドの処理は続行できます。タスクを最後まで実行するかキャンセルするかは、アプリケーションが判断します。GPT-Live と、Realtime を使う音声アプリや複数のモデルを順につなぐ音声アプリとの比較は、[音声エージェント](https://developers.openai.com/ja-JP/api/docs/guides/voice-agents.md)を参照してください。





## バックエンドの実行方式

まずは **[Responses 委譲](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md?delegation-mode=responses#configure-responses-delegation)** を選びます。この方式では、OpenAI がバックエンドモデルを実行し、モデルと GPT-Live の間で会話のコンテキストと処理結果を受け渡します。独自の関数ツールは引き続きアプリケーションで実行します。既存のエージェントを接続したい場合や、バックエンドのコンテキスト、処理の実行、返す結果を自分で制御したい場合は、**[クライアント委譲](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md?delegation-mode=client#configure-client-delegation)** を選びます。

方式の比較と設定の詳細は、[委譲モードの選択](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md#choose-a-delegation-mode)を参照してください。モードはセッションの作成時に選びます。モードを変更するには、新しいセッションを開始してください。

## 最初のセッションへの接続

まずは [GPT-Live WebRTC クイックスタート](https://developers.openai.com/ja-JP/api/docs/guides/voice-webrtc.md?api=live)に沿って進めます。ブラウザとサーバーの実装例では、マイク入力とスピーカー出力を接続し、ウェブ検索ができる Responses バックエンドを使います。

マイク、HTTPS または localhost で配信するウェブページ、OpenAI プロジェクトの API キーを持つ信頼できるサーバーが必要です。キーはサーバーで保管してください。

1. セッションのモデルを [`gpt-live-1.2`](https://developers.openai.com/ja-JP/api/docs/models/gpt-live-1.2) に設定します。短い[会話用プロンプト](https://developers.openai.com/ja-JP/api/docs/guides/live-prompting.md)を書き、どのようなときにバックエンドに処理を依頼するかを GPT-Live に指示します。
2. クイックスタートに沿って、ブラウザのマイク入力、音声再生、イベントチャネルを接続します。サーバーはセッションを作成し、ブラウザから届いた接続オファーを送信してアンサーを受け取ります。
3. イベント `session.started` を待ってから、最新の情報が必要な質問をします。アシスタントの回答にバックエンドの検索結果が反映されていることを確認します。
4. 会話を終えて[セッションを閉じ](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#usage-and-graceful-close)、最終的な使用量を取得して接続を解放します。

GPT-Live の音声セッションの料金は、セッションの継続時間に応じて決まります。バックエンドのモデルとツールの利用料金は別途かかります。現在の単価は [GPT-Live の料金](https://developers.openai.com/ja-JP/api/docs/pricing.md#live-session-duration)を、コストを削減する方法は[コストの最適化](https://developers.openai.com/ja-JP/api/docs/guides/voice-latency-cost.md?api=live)を参照してください。

## サンプルアプリとクライアント SDK

- **[OpenAI Live Console](https://github.com/openai/openai-live-console)** は、GPT-Live との会話やタスクの委譲を試し、バックエンドでのツールの動作を確認できるローカルのサンプルアプリです。
- **[Switchboard OpenAI Live Toolkit](https://github.com/switchboard-sdk/openai-live-toolkit)** は、iOS 向けの GPT-Live アプリを開発するためのサードパーティ製 React Native SDK です。

## 接続方式の選択

- **[WebRTC](https://developers.openai.com/ja-JP/api/docs/guides/voice-webrtc.md?api=live)** では、マイクの音声、任意の映像入力、音声による応答をメディアトラックで送受信します。JSON イベントはデータチャネルで送受信します。ユーザーが会話を始める前に接続を準備するには、[Instant Connect](https://developers.openai.com/ja-JP/api/docs/guides/voice-webrtc.md?api=live#use-instant-connect) を使用します。
- **[WebSocket](https://developers.openai.com/ja-JP/api/docs/guides/voice-websockets.md?api=live)** も利用できます。音声と制御イベントを 1 つの接続で送受信します。
- **[電話と SIP](https://developers.openai.com/ja-JP/api/docs/guides/voice-sip.md?api=live)** は、電話による通話を接続するために使います。

お客様は、ご自身およびエンドユーザーによる API の利用が、適用されるすべての法令に準拠するようにする責任を負います。これには、必要な同意を得ること、架電禁止、架電時間帯、オプトアウトに関する該当の要件を守ること、義務付けられた情報開示を行うことが含まれます。

バックエンドから既存のセッションを監視または制御するには、[サーバー側の接続](https://developers.openai.com/ja-JP/api/docs/guides/voice-server-controls.md?api=live)を追加します。この追加の WebSocket 接続を**サイドバンド**と呼びます。音声は引き続きセッションのメイン接続を通じて送受信します。

## パートナーサービスとの連携

アプリケーションですでに **LiveKit**、**Twilio**、**Telnyx**、**Bandwidth**、**Daily/Pipecat** のいずれかを使っている場合は、[パートナー連携の概要](https://developers.openai.com/ja-JP/api/docs/guides/live-partner-integrations.md)に沿って、既存の通話や音声ストリームを GPT-Live に接続します。

## 次の開発ステップ

- 会話のスタイルやタスクの委譲方法を調整するには、[GPT-Live のプロンプト設計](https://developers.openai.com/ja-JP/api/docs/guides/live-prompting.md)を参照してください。
- ツールを接続し、バックエンドのレイテンシを削減するには、[委譲とツール](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md)を参照してください。
- コンテキスト、文字起こし、セッションのライフサイクルを管理する方法は、[セッション管理](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md)を参照してください。
- Realtime またはテキストベースのエージェントに適した移行方法を選ぶには、[GPT-Live への移行](https://developers.openai.com/ja-JP/api/docs/guides/live-migration.md)を参照してください。
- 会話とタスクの結果をテストする方法は、[音声エージェントの評価](https://developers.openai.com/cookbook/examples/audio/voice_agent_evaluation?translationFallback=ja-JP)を参照してください。