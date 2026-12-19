# WebRTC

> For the complete documentation index, see [llms.txt](/llms.txt). Markdown versions of documentation pages are available by appending `.md` to the page URL.

使用する API を選ぶと、接続手順とセッションイベントを確認できます。



## ブラウザから GPT-Live への接続

WebRTC を使って、ブラウザやモバイルアプリから GPT-Live に音声と、必要に応じて映像を送信します。このガイドでは、ブラウザを例に接続手順を説明します。マイク入力、任意の映像入力、生成された音声は、接続時にネゴシエーションしたメディアトラックで送受信します。文字起こし、セッションの更新、タスクの委任に関する JSON イベントはデータチャネルで送受信します。

すでに音声アプリがある場合は、[既存の WebRTC 構成に映像を追加](#add-video-to-an-existing-app)してください。

ブラウザは Session Description Protocol（SDP）のオファーを作成します。このクイックスタートでは、アプリケーションサーバーがプロジェクトの API キーを使って `POST /v1/live/sessions` にオファーを送信し、アンサーを受け取ります。キーとセッション設定は信頼できるサーバーで管理してください。

ユーザーがまもなく会話を始める可能性がある場合は、[Instant Connect を使用](#use-instant-connect)して、事前にオファーとアンサーを交換しておきます。

**[GPT-Live のトレーニングを始める](https://developers.openai.com/api/training/gpt-live)** と、音声アプリを作成し、アプリの話し方をカスタマイズして、バックエンドのツールと連携させる手順を学べます。

### 前提条件

以下を用意してください。

- GPT-Live にアクセスできるプロジェクトの API キー
- 使用する SDK のサンプルを実行できるサーバー環境（Node.js のサンプルには Node.js 22.6 以降が必要）
- HTTPS または localhost でページを開き、マイクの使用を許可したブラウザ。映像を試すにはカメラも必要です。カメラ映像の共有を選択すると、ブラウザがカメラの使用許可を求めます。

このサンプルでは、Responses API を介して、ホスト型ウェブ検索を利用できる `gpt-6-luna` にリクエストの処理を委任します。バックエンドへの指示とアプリケーションのツールについては、[タスクの委任とツール](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md)を参照してください。音声とバックエンドの使用量については、[コストの最適化](https://developers.openai.com/ja-JP/api/docs/guides/voice-latency-cost.md?api=live)を参照してください。

### 接続の流れ

1. ユーザーの操作をきっかけにマイクへのアクセス許可を求め、マイクのトラックをピア接続に追加します。
2. 通話中にユーザーが映像を共有できるようにする場合は、送信専用の映像トランシーバーを追加します。SDP オファーを作成する前に、データチャネルを作成し、イベントリスナーを登録します。
3. ローカル記述を設定し、ICE 候補の収集が完了するのを待ってから、オファーをサーバーに送信します。
4. サーバーから、`session` と `transport: { type: "webrtc", sdp: ... }` を含む JSON を POST で OpenAI に送信します。
5. 返された SDP アンサーをリモート記述として設定します。データチャネルで `session.started` を受信してから、アプリケーションのコマンドを送信します。

`POST /v1/live/sessions` を使用する場合は、HTTP リクエストでセッションが開始されます。**データチャネルで `session.start` を送信しないでください。** サンプルの `oai-events` という文字列はデータチャネルのラベルです。ユーザーが話し始めるのを待ってから推論を開始するには、[スタンバイを設定](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#configure-standby)してください。

デフォルトの起動設定で `POST /v1/live/sessions` を使って WebRTC セッションを作成すると、初期化時に音声利用時間 15 秒分の料金が請求されます。この金額はセッション開始後の利用時間に応じた料金に充当されるため、実際の利用時間に 15 秒分が加算されることはありません。料金の計算方法については、[WebRTC の初期化料金](https://developers.openai.com/ja-JP/api/docs/guides/voice-latency-cost.md?api=live#webrtc-initialization-charges)を参照してください。

### アプリケーションサーバーの作成

新しいディレクトリにサーバーのサンプルを保存し、サーバーの環境変数 `OPENAI_API_KEY` を設定します。TypeScript の場合は Node.js 22.6 以降を使用します。サンプルを `server.ts` として保存し、`npm install openai express`、`npm pkg set type=module` の順に実行します。Python の場合は `openai` をインストールします。このサンプルは `127.0.0.1` で待ち受け、`http://localhost:3000` からのセッションリクエストを受け付けます。また、実行ディレクトリから `index.html` を配信します。

Go の場合はサンプルを `main.go` として保存し、`go mod init live-demo` でモジュールを初期化してから、`github.com/openai/openai-go/v3@v3.85.1` を `go get` でインストールします。Go 1.26 以降で `go run .` を実行します。Java の場合は Maven の依存関係に `com.openai:openai-java:4.95.0` を追加して、`LiveConnectionWebrtcExample` クラスを実行します。Ruby 3.3 以降の場合は、`openai` のバージョン 0.110.0 と `webrick` を、それぞれ `gem install openai -v 0.110.0` と `gem install webrick` でインストールします。サンプルを `server.rb` として保存し、`ruby server.rb` を実行します。

以下からサーバーで使用する言語を選んでください。どのサンプルもポート 3000 で `index.html` を配信し、同じ `/api/session` エンドポイントを提供します。Live に対応したバージョンの SDK を使用し、一度に実行するサンプルは 1 つだけにしてください。

```typescript
import express from "express";
import OpenAI from "openai";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

const app = express();
const client = new OpenAI({ maxRetries: 0 });
const port = 3000;
const origin = `http://localhost:${port}`;
const indexPath = resolve("index.html");

app.use(express.json({ limit: "64kb" }));
app.get("/", async (_request, response) => {
  response.type("html").send(await readFile(indexPath, "utf8"));
});

// Local-only demo. Add your application's authentication and authorization
// before exposing session creation to other users.
app.post("/api/session", async (request, response) => {
  if (request.headers.origin !== origin) {
    response.status(403).json({ error: "Unexpected request origin" });
    return;
  }
  if (typeof request.body?.sdp !== "string" || !request.body.sdp.trim()) {
    response.status(400).json({ error: "An SDP offer is required" });
    return;
  }
  if (!process.env.OPENAI_API_KEY) {
    response.status(503).json({ error: "Set OPENAI_API_KEY on the server" });
    return;
  }

  try {
    const result = await client.live.create({
      session: {
        model: "gpt-live-1.2",
        instructions:
          "Be concise. Answer questions about the camera view directly. If you cannot see a detail, ask for a closer look. Delegate requests that need web search to the backend.",
        delegation: {
          type: "responses",
          responses: {
            model: "gpt-6-luna",
            instructions:
              "Use web search when current facts are needed. Return concise, grounded results for a spoken conversation.",
            tools: [{ type: "web_search" }],
            tool_choice: "auto",
          },
        },
      },
      transport: {
        type: "webrtc",
        sdp: request.body.sdp,
      },
    });
    // Preserve the SDK's typed session ID and SDP answer.
    response.status(201).json(result);
  } catch (error) {
    if (!(error instanceof OpenAI.APIError)) throw error;
    console.error("Live session creation failed", error.status);
    response
      .status(error.status ?? 502)
      .json({ error: "Live session creation failed" });
  }
});

app.listen(port, "127.0.0.1", () => console.log(`Open ${origin}`));
```

```python
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from openai import APIError, OpenAI
from openai.types.live.media_session_config_param import MediaSessionConfigParam
from pydantic import BaseModel, Field, ValidationError

client = OpenAI(max_retries=0)
origin = "http://localhost:3000"


class SDPOffer(BaseModel):
    sdp: str = Field(min_length=1)


class SessionHandler(BaseHTTPRequestHandler):
    def reply(
        self, status: int, body: bytes, content_type: str = "application/json"
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path != "/":
            self.reply(404, b"{}")
            return
        self.reply(200, Path("index.html").read_bytes(), "text/html")

    def do_POST(self) -> None:
        # Local-only demo: add application authentication before exposing it.
        if self.path != "/api/session":
            self.reply(404, b"{}")
            return
        if self.headers.get("Origin") != origin:
            self.reply(403, b'{"error":"Unexpected request origin"}')
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length > 65536:
            self.reply(413, b'{"error":"SDP offer is too large"}')
            return
        if length <= 0:
            self.reply(400, b'{"error":"An SDP offer is required"}')
            return
        try:
            offer = SDPOffer.model_validate_json(self.rfile.read(length))
            if not offer.sdp.strip():
                self.reply(400, b'{"error":"An SDP offer is required"}')
                return
        except ValidationError:
            self.reply(400, b'{"error":"An SDP offer is required"}')
            return
        session: MediaSessionConfigParam = {
            "model": "gpt-live-1.2",
            "instructions": "Be concise. Answer questions about the camera view directly. If you cannot see a detail, ask for a closer look. Delegate requests that need web search to the backend.",
            "delegation": {
                "type": "responses",
                "responses": {
                    "model": "gpt-6-luna",
                    "instructions": "Use web search when current facts are needed. Return concise, grounded results for a spoken conversation.",
                    "tools": [{"type": "web_search"}],
                    "tool_choice": "auto",
                },
            },
        }
        try:
            result = client.live.create(
                session=session, transport={"type": "webrtc", "sdp": offer.sdp}
            )
        except APIError as error:
            self.reply(
                getattr(error, "status_code", 502),
                b'{"error":"Live session creation failed"}',
            )
            return
        # Return the SDK's typed session ID and SDP answer unchanged.
        self.reply(201, result.model_dump_json().encode())


if __name__ == "__main__":
    print(f"Open {origin}")
    ThreadingHTTPServer(("127.0.0.1", 3000), SessionHandler).serve_forever()
```

```go
package main

import (
	"encoding/json"
	"fmt"
	"github.com/openai/openai-go/v3"
	"github.com/openai/openai-go/v3/live"
	"github.com/openai/openai-go/v3/option"
	"io"
	"log"
	"net/http"
	"os"
	"strings"
	"time"
)

func main() {
	client := openai.NewClient(option.WithMaxRetries(0))
	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" || r.Method != http.MethodGet {
			http.NotFound(w, r)
			return
		}
		http.ServeFile(w, r, "index.html")
	})
	mux.HandleFunc("/api/session", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		if r.Header.Get("Origin") != "http://localhost:3000" {
			http.Error(w, "Forbidden", 403)
			return
		}
		if os.Getenv("OPENAI_API_KEY") == "" {
			http.Error(w, "Server API key is not configured", 503)
			return
		}
		body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 64*1024))
		if err != nil {
			http.Error(w, "Invalid SDP offer", 413)
			return
		}
		var offer struct {
			SDP string `json:"sdp"`
		}
		if err := json.Unmarshal(body, &offer); err != nil || strings.TrimSpace(offer.SDP) == "" {
			http.Error(w, "SDP offer is required", 400)
			return
		}
		result, err := client.Live.New(r.Context(), live.LiveNewParams{
			Session: live.MediaSessionConfigParam{
				Model:        "gpt-live-1.2",
				Instructions: openai.String("Be concise. Answer questions about the camera view directly. If you cannot see a detail, ask for a closer look. Delegate requests that need web search to the backend."),
				Delegation: live.MediaSessionConfigDelegationUnionParam{OfResponses: &live.MediaSessionConfigDelegationResponsesParam{Responses: live.ResponsesDelegationConfigParam{
					Model:        "gpt-6-luna",
					Instructions: openai.String("Use web search when current facts are needed. Return concise, grounded results for a spoken conversation."),
					Tools:        []live.ResponsesDelegationConfigToolUnionParam{{OfWebSearch: &live.ResponsesDelegationConfigToolWebSearchParam{}}},
					ToolChoice:   live.ResponsesDelegationConfigToolChoiceUnionParam{OfLiveToolChoiceEnum: openai.String("auto")},
				}}},
			},
			Transport: live.LiveNewParamsTransport{Sdp: offer.SDP},
		})
		if err != nil {
			log.Printf("Live session creation failed: %T", err)
			http.Error(w, "Session creation failed", 502)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusCreated)
		if err := json.NewEncoder(w).Encode(result); err != nil {
			log.Print("Could not write session response")
		}
	})
	server := &http.Server{Addr: "127.0.0.1:3000", Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	fmt.Println("Open http://localhost:3000")
	log.Fatal(server.ListenAndServe())
}
```

```java
import com.openai.client.okhttp.OpenAIOkHttpClient;
import com.openai.models.live.*;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;

public final class LiveConnectionWebrtcExample {
  public static void main(String[] args) throws Exception {
    var client = OpenAIOkHttpClient.builder().fromEnv().maxRetries(0).build();
    var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 3000), 0);
    server.createContext(
        "/",
        exchange -> {
          try (exchange) {
            var path = exchange.getRequestURI().getPath();
            int status;
            byte[] body;
            String contentType = "text/plain; charset=utf-8";
            if (path.equals("/") && exchange.getRequestMethod().equals("GET")) {
              status = 200;
              body = Files.readAllBytes(Path.of("index.html"));
              contentType = "text/html; charset=utf-8";
            } else if (!path.equals("/api/session")) {
              status = 404;
              body = "Not found".getBytes(StandardCharsets.UTF_8);
            } else if (!exchange.getRequestMethod().equals("POST")) {
              status = 405;
              body = "Method not allowed".getBytes(StandardCharsets.UTF_8);
            } else if (!"http://localhost:3000"
                .equals(exchange.getRequestHeaders().getFirst("Origin"))) {
              status = 403;
              body = "Forbidden".getBytes(StandardCharsets.UTF_8);
            } else if (System.getenv("OPENAI_API_KEY") == null
                || System.getenv("OPENAI_API_KEY").isBlank()) {
              status = 503;
              body = "Server API key is not configured".getBytes(StandardCharsets.UTF_8);
            } else {
              var offer = exchange.getRequestBody().readNBytes(64 * 1024 + 1);
              String sdp = "";
              if (offer.length <= 64 * 1024) {
                try {
                  var request = com.openai.core.ObjectMappers.jsonMapper().readTree(offer);
                  if (request != null && request.path("sdp").isTextual()) {
                    sdp = request.path("sdp").asText();
                  }
                } catch (com.fasterxml.jackson.core.JsonProcessingException error) {
                  // Invalid browser JSON is rejected below without creating a session.
                }
              }
              if (offer.length > 64 * 1024 || sdp.isBlank()) {
                status = offer.length > 64 * 1024 ? 413 : 400;
                body = "Invalid SDP offer".getBytes(StandardCharsets.UTF_8);
              } else {
                try {
                  var result =
                      client
                          .live()
                          .create(
                              LiveCreateParams.builder()
                                  .session(
                                      MediaSessionConfig.builder()
                                          .model("gpt-live-1.2")
                                          .instructions(
                                              "Be concise. Answer questions about the camera view directly. If you cannot see a detail, ask for a closer look. Delegate requests that need web search to the backend.")
                                          .responsesDelegation(
                                              ResponsesDelegationConfig.builder()
                                                  .model("gpt-6-luna")
                                                  .instructions(
                                                      "Use web search when current facts are needed. Return concise, grounded results for a spoken conversation.")
                                                  .addToolWebSearch()
                                                  .toolChoice(
                                                      ResponsesDelegationConfig.ToolChoice
                                                          .LiveToolChoiceEnum.AUTO)
                                                  .build())
                                          .build())
                                  .transport(LiveCreateParams.Transport.builder().sdp(sdp).build())
                                  .build());
                  body = com.openai.core.ObjectMappers.jsonMapper().writeValueAsBytes(result);
                  status = 201;
                  contentType = "application/json";
                } catch (RuntimeException error) {
                  System.err.println(
                      "Live session creation failed: " + error.getClass().getSimpleName());
                  status = 502;
                  body = "Session creation failed".getBytes(StandardCharsets.UTF_8);
                }
              }
            }
            exchange.getResponseHeaders().set("Content-Type", contentType);
            exchange.sendResponseHeaders(status, body.length);
            exchange.getResponseBody().write(body);
          }
        });
    Runtime.getRuntime()
        .addShutdownHook(
            new Thread(
                () -> {
                  server.stop(0);
                  client.close();
                }));
    server.start();
    System.out.println("Open http://localhost:3000");
  }
}
```

```ruby
require "openai"
require "webrick"
require "json"
client = OpenAI::Client.new(api_key: ENV["OPENAI_API_KEY"] || "", max_retries: 0)
server = WEBrick::HTTPServer.new(BindAddress: "127.0.0.1", Port: 3000)
server.mount_proc "/" do |request, response|
  response["Content-Type"] = "text/plain; charset=utf-8"
  if request.path == "/" && request.request_method == "GET"
    response["Content-Type"] = "text/html; charset=utf-8"
    response.body = File.read("index.html")
  elsif request.path != "/api/session"
    response.status = 404
    response.body = "Not found"
  elsif request.request_method != "POST"
    response.status = 405
    response.body = "Method not allowed"
  elsif request["origin"] != "http://localhost:3000"
    response.status = 403
    response.body = "Forbidden"
  elsif ENV["OPENAI_API_KEY"].to_s.empty?
    response.status = 503
    response.body = "Server API key is not configured"
  else
    raise WEBrick::HTTPStatus::LengthRequired if request.content_length.nil?
    raise WEBrick::HTTPStatus::BadRequest if request["transfer-encoding"]
    raise WEBrick::HTTPStatus::RequestEntityTooLarge if request.content_length.to_i > 64 * 1024

    offer = request.body.to_s
    raise WEBrick::HTTPStatus::RequestEntityTooLarge if offer.bytesize > 64 * 1024

    begin
      payload = JSON.parse(offer)
    rescue JSON::ParserError
      raise WEBrick::HTTPStatus::BadRequest
    end
    sdp = payload.is_a?(Hash) ? payload["sdp"] : nil
    raise WEBrick::HTTPStatus::BadRequest unless sdp.is_a?(String) && !sdp.strip.empty?

    begin
      result = client.live.create(
        session: {
          model: "gpt-live-1.2",
          instructions: "Be concise. Answer questions about the camera view directly. If you cannot see a detail, ask for a closer look. Delegate requests that need web search to the backend.",
          delegation: {
            type: :responses,

            responses: {
              model: "gpt-6-luna",
              instructions: "Use web search when current facts are needed. Return concise, grounded results for a spoken conversation.",
              tools: [{ type: :web_search }],

              tool_choice: :auto
            }
          }
        },
        transport: {
          type: :webrtc,
          sdp: sdp
        }
      )
      response.status = 201
      response["Content-Type"] = "application/json"
      response.body = result.to_json
    rescue OpenAI::Errors::Error => error
      warn "Live session creation failed: #{error.class}"
      response.status = 502
      response.body = "Session creation failed"
    end
  end
end
trap("INT") { server.shutdown }
puts "Open http://localhost:3000"
server.start
```


サーバーを他のユーザーに公開する前に、アプリケーションの認証、認可、リクエスト制限、HTTPS を使って `/api/session` を保護してください。このローカル用サンプルのオリジンチェックでは、ユーザーは認証されません。

### ブラウザクライアントの作成

サーバーを実行するディレクトリに `index.html` を作成します。

```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>GPT-Live connection</title>
  </head>
  <body>
    <script type="module">
      // Paste the compiled contents of browser.js here.
    </script>
  </body>
</html>
```


次の TypeScript コードを `browser.ts` として保存します。このコードは音声会話を開始し、ユーザーが通話中にカメラのオンとオフを切り替えられるようにします。`/api/session` はアプリケーションサーバーのルートです。

```typescript
const start = document.createElement("button");
start.textContent = "Start conversation";
const stop = document.createElement("button");
stop.textContent = "End conversation";
stop.disabled = true;
const camera = document.createElement("button");
camera.textContent = "Share camera";
camera.disabled = true;
const cameraStatus = document.createElement("p");
cameraStatus.setAttribute("role", "status");
const status = document.createElement("p");
const audio = new Audio();
audio.autoplay = true;
audio.controls = true;
document.body.append(start, stop, camera, status, cameraStatus, audio);

let peer: RTCPeerConnection;

let events: RTCDataChannel | undefined;

let microphone: MediaStream;
let video: RTCRtpTransceiver | undefined;
let cameraTrack: MediaStreamTrack | undefined;

function releaseCamera() {
  cameraTrack?.stop();
  cameraTrack = undefined;
  camera.textContent = "Share camera";
}

function reportCamera(content: string) {
  if (events?.readyState !== "open") return;
  events.send(
    JSON.stringify({
      type: "session.thinking.append",
      event_id: crypto.randomUUID(),
      delegation_id: null,
      content,
    })
  );
}

async function stopSharing(current: RTCRtpTransceiver) {
  if (current !== video) return;
  camera.disabled = true;
  releaseCamera();
  try {
    await current.sender.replaceTrack(null);
  } catch {
    // Capture has stopped even if the connection closed during detachment.
  }
  if (current !== video) return;
  cameraStatus.textContent = "Camera off.";
  camera.disabled = false;
  reportCamera(
    "The caller stopped sharing the camera. The last view may be out of date."
  );
}

camera.addEventListener("click", async () => {
  const current = video;
  if (!current || !ready) return;
  if (cameraTrack) return stopSharing(current);
  camera.disabled = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true });
    const [track] = stream.getVideoTracks();
    // The call may have ended while the permission prompt was open.
    if (current !== video) return track.stop();
    cameraTrack = track;
    await current.sender.replaceTrack(track);
    if (current !== video) return;
    if (track.readyState === "ended") {
      await stopSharing(current);
      return;
    }
    track.addEventListener("ended", () => {
      if (track === cameraTrack) void stopSharing(current);
    });
    camera.textContent = "Stop sharing";
    cameraStatus.textContent = "Sharing camera.";
    reportCamera("The caller is sharing the camera.");
  } catch {
    if (current !== video) return;
    releaseCamera();
    cameraStatus.textContent =
      "Couldn't share the camera. You can keep talking.";
  } finally {
    if (current === video) camera.disabled = false;
  }
});

function closeCamera() {
  camera.disabled = true;
  video = undefined;
  releaseCamera();
  cameraStatus.textContent = "";
}

let closeTimeout: ReturnType<typeof setTimeout> | undefined;
let ready = false;
let finalized = false;

function cleanup() {
  clearTimeout(closeTimeout);
  closeCamera();
  microphone?.getTracks().forEach((track) => track.stop());
  const closingEvents = events;
  events = undefined;
  closingEvents?.close();
  peer?.close();
  audio.srcObject = null;
  ready = false;
  start.disabled = false;
  stop.disabled = true;
}

start.addEventListener("click", async () => {
  start.disabled = true;
  finalized = false;
  status.textContent = "Connecting…";
  try {
    const connection = new RTCPeerConnection();
    peer = connection;
    connection.addEventListener("track", (event) => {
      audio.srcObject = new MediaStream([event.track]);
      audio.play().catch(() => {
        status.textContent =
          "Select play on the audio controls to hear the assistant.";
      });
    });
    microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
    for (const track of microphone.getAudioTracks()) {
      connection.addTrack(track, microphone);
    }

    // Negotiate video now. Ask for camera permission only when sharing.
    video = connection.addTransceiver("video", { direction: "sendonly" });

    // Create the event channel before creating the SDP offer.
    events = connection.createDataChannel("oai-events");
    events.addEventListener("message", ({ data }) => {
      const event = JSON.parse(data);
      if (event.type === "session.started") {
        ready = true;
        stop.disabled = false;
        camera.disabled = video?.currentDirection !== "sendonly";
        if (camera.disabled) {
          cameraStatus.textContent =
            "Video unavailable. You can keep talking.";
        }
        status.textContent = "Connected: " + event.session.id;
      } else if (event.type === "session.closed") {
        finalized = true;
        console.log("Final session usage", event.usage);
        status.textContent = "Conversation ended.";
        cleanup();
      } else {
        // Save transcript and nested Responses events as needed by your app.
        console.log(event);
      }
    });
    events.addEventListener("close", (event) => {
      if (event.target !== events) return;
      if (!finalized) {
        status.textContent = "Disconnected without final session usage.";
        cleanup();
      }
    });

    const offer = await connection.createOffer();
    await connection.setLocalDescription(offer);
    if (connection.iceGatheringState !== "complete") {
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => {
          connection.removeEventListener("icegatheringstatechange", onState);
          reject(new Error("Timed out while gathering ICE candidates"));
        }, 10_000);
        function onState() {
          if (connection.iceGatheringState !== "complete") return;
          clearTimeout(timeout);
          connection.removeEventListener("icegatheringstatechange", onState);
          resolve(undefined);
        }
        connection.addEventListener("icegatheringstatechange", onState);
        onState();
      });
    }

    const sdp = connection.localDescription?.sdp;
    if (!sdp) throw new Error("Missing local SDP offer");
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sdp }),
    });
    if (!response.ok) throw new Error(await response.text());

    const result = await response.json();
    console.log("Created session", result.session.id);
    await connection.setRemoteDescription({
      type: "answer",
      sdp: result.transport.sdp,
    });
    // The HTTP request started this session. Do not send session.start here.
  } catch (error) {
    status.textContent =
      error instanceof Error ? error.message : String(error);
    cleanup();
  }
});

stop.addEventListener("click", () => {
  if (!ready || !events || events.readyState !== "open") return;
  stop.disabled = true;
  closeCamera();
  status.textContent = "Finishing the conversation…";
  // The session.closed handler is already registered. Keep media and events
  // alive while pending work drains; only clean up after the final event.
  events.send(JSON.stringify({ type: "session.close" }));
  closeTimeout = setTimeout(() => {
    status.textContent = "Incomplete finalization: no session.closed event.";
    cleanup();
  }, 15_000);
});
```


次のコマンドで `browser.ts` をコンパイルします。その後、モジュールスクリプト内のコメントを、生成された `browser.js` ファイルの内容で置き換えます。

```bash
npm install --save-dev esbuild
npx esbuild browser.ts --format=esm --outfile=browser.js
```


選んだサーバーを起動し（`node --experimental-strip-types server.ts` または `python server.py`）、`http://localhost:3000` を開いて **Start conversation** を選択します。ステータスが **Connected** に変わったら、最新情報が必要な質問をして、ホスト型ウェブ検索を試してください。ブラウザが自動再生をブロックした場合は、音声の再生コントロールを使用してください。

### 映像の共有

`gpt-live-1.2` では、同じ WebRTC 接続で映像とマイクの音声を送信できます。

GPT-Live は受信した映像からフレームをサンプリングし、サイズを変更します。高解像度の映像をストリーミングしていても、一瞬の動きを見逃したり、小さな文字を読み間違えたりすることがあります。

自分のアプリでサンプルを実行してください。開始時はカメラがオフになっています。

1. **Share camera** を選択し、カメラへのアクセスを許可します。商品代金が 20 ドルで送料が無料の注文概要の例をカメラに映します。紙に書いたものでもかまいません。
2. 送料を 5 ドルに、合計金額を 25 ドルに変更します。「合計金額が増えたのはなぜですか？」と質問し、GPT-Live が送料を理由として挙げることを確認します。
3. **Stop sharing** を選択し、会話を続けます。もう一度 **Share camera** を選択して、元の注文概要をカメラに映します。何が変わったかを質問します。セッション ID は変わらないはずです。

2 つ目のテストでは、ホワイトボードに `Tu chante` と書き、`Est-ce que c’est correct ?` と質問します。フランス語では、`chante` と `chantes` は同じ発音です。アシスタントが `Tu chante` を `Tu chantes` に訂正するか確認してください。

#### 既存のアプリへの映像の追加

ブラウザでは、`connection.addTransceiver("video", { direction: "sendonly" })` を呼び出します。必ずその**後に** `createOffer()` を呼び出してください。これで、カメラを起動せずに映像のネゴシエーションを行えます。サーバーでは、`session.model` を `gpt-live-1.2` に設定し、マイクの音声と H.264 映像を含むオファーを `transport.sdp` で送信します。最初のオファーに音声とデータしか含まれていなかった場合は、映像を含むオファーで新しいセッションを開始してください。

`session.started` を受信した後、ユーザーの操作をきっかけにカメラへのアクセス許可を求めます。映像トラックを `sender.replaceTrack(videoTrack)` に渡します。共有を停止するには、`sender.replaceTrack(null)` を呼び出し、ローカルのカメラトラックを停止します。マイクのトラックは動作させたままにしてください。オファーを再度交換しなくても、同じ送信側オブジェクトに別の映像トラックを設定できます。

#### 画面や canvas の共有

他の映像ソースにも同じ送信側オブジェクトを使用します。クリックハンドラー内のカメラへのアクセス要求を、以下のいずれかのソースを取得する処理に置き換え、ボタンのラベルとコンテキストメッセージもそれに合わせて更新します。

- **画面またはウィンドウ。** クリックハンドラーから `navigator.mediaDevices.getDisplayMedia({ video: true, audio: false })` を呼び出します。共有する対象は通話中のユーザーが選べるようにします。ユーザーがブラウザから共有を停止した場合は、トラックの `ended` イベントを処理します。
- **canvas。** `canvas.captureStream()` を呼び出し、表示内容の変化に合わせて描画を続けます。ダッシュボードの場合は、通話中のユーザーが話題にしたいグラフや表示値だけを描画します。

ラベルや数字が小さい場合は、通話中のユーザーに拡大を依頼してください。取引に必要な値はすべて、アプリケーションのデータと照合してください。

#### 会話と映像の同期

`replaceTrack(null)` を呼び出すと、新しいフレームの送信が停止します。それまでの画像は会話の一部として残ります。共有を停止してからしばらくの間は、GPT-Live が[タスクの委任](https://developers.openai.com/ja-JP/api/docs/guides/live-delegation.md?delegation-mode=responses#add-images-and-visual-context)時に、バッファーに残っている直近のフレームを Responses モデルに送信できます。ブラウザのサンプルでは、[`session.thinking.append`](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#add-context-during-the-conversation) を使って共有の開始と停止を通知します。

現在の映像に関する質問に GPT-Live がどう答えるかを指定するには、データチャネルで `session.instructions.append` を送信し、`delegation_id: null` と一意の `event_id` を指定します。`content` には次の例を使用してください。

- **共有を停止したとき。** 「カメラはオフです。これまでの画像は過去の記録として扱ってください。今何が見えるかを聞かれたら、現在の映像は見られないと答えてください。」
- **`replaceTrack(videoTrack)` が成功した後。** 「共有が再開されました。新しいフレームを使って、今映っているものを説明してください。」

変更をユーザーに知らせずにこれらの更新を送るには、各指示に「この変更はユーザーに伝えないでください」と追加します。[スタンバイ](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#configure-standby)中に共有状態が変わった場合は、`session.resumed` を受信した時点で現在の状態を送信してください。

音声は正常に動作しているのにカメラ映像が送信されない場合は、SDP オファーに `m=video` と H.264 が含まれていることと、アンサーで映像の受信が承諾されていることを確認してください。`sender.track` がライブ状態であることと、映像の内容が変化するにつれて `sender.getStats()` で確認できる映像の送信バイト数が増えることも確認します。ユーザーがカメラへのアクセスを拒否した場合は、音声だけで会話を続けられるようにしてください。

### セッションレスポンスの読み取り

`POST /v1/live/sessions` が成功すると、HTTP 201 とともにセッション ID と SDP アンサーが返されます。

```json
{
  "session": { "id": "live_123" },
  "transport": { "type": "webrtc", "sdp": "<SDP answer>" }
}
```


`result.session.id` を読み取り、`result.transport.sdp` を `setRemoteDescription` に渡します。セッション ID の内部構造は解釈せず、プレフィックスも含めてそのまま保持してください。

接続開始時の遅延を減らす方法については、[WARP を使った WebRTC 接続](https://developers.openai.com/ja-JP/api/docs/guides/realtime-webrtc-warp.md)を参照してください。

### メディアとイベントの処理

マイクの音声はメディアトラックで送信し、生成された音声もメディアトラックで受信します。WebRTC は SDP を使って音声形式をネゴシエーションするため、セッション設定では `audio.format` を省略してください。データチャネルで `session.input_audio.append` を送信しないでください。`session.output_audio.delta` もデータチャネルには届きません。

文字起こしの差分、セッションコマンド、ネストされた `response.event` メッセージにはデータチャネルを使用します。文字起こしの処理とライフサイクルイベントについては、[セッションの管理](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md)を参照してください。サーバーにイベント用の独立した接続が必要な場合は、[サーバー側の制御](https://developers.openai.com/ja-JP/api/docs/guides/voice-server-controls.md?api=live)を参照してください。

会話を終了するには、`session.close` を送信し、`session.closed` が届くまでイベントの受信を続けてから、ピア接続を閉じてマイクのトラックを停止します。サンプルでは、コマンドを送信する前に最終イベントのリスナーを登録しています。最終イベントを受信する前に接続が失敗またはタイムアウトすると、最終的な使用量は確認できません。最終的な使用量の扱いについては、[使用量と正常終了](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#usage-and-graceful-close)を参照してください。

## Instant Connect の使用

Instant Connect を使うと、ユーザーが Live セッションを開始しそうなときに、アプリケーションで WebRTC 接続を準備しておけます。ユーザーが実際にセッションを開始すると、ブラウザは追加の HTTP リクエストを送信せずに、保存しておいた SDP アンサーを適用します。

- **自動で開始。** クライアントの接続時にセッションを開始するには、`session` を含めます。デフォルトでは、クライアントは `session.started` で指示と入力履歴を受け取ります。この構成では Webhook は不要です。
- **[サーバーから開始](https://developers.openai.com/ja-JP/api/docs/guides/voice-server-controls.md?api=live#start-an-instant-connect-session-from-your-server)。** クライアントのデータチャネルに指示と履歴を送信しないようにするには、`session` を省略します。プロジェクトの API キー、Webhook のサブスクリプション、サーバーコマンド用のサイドバンド WebSocket が必要です。

### 接続の準備

1. [ブラウザのクイックスタート](#create-the-browser-client)と同じ手順でピア接続とデータチャネルを作成します。ただし、この時点ではマイクへのアクセスは要求しません。[メッセージ受信時と切断時のハンドラー](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#recover-from-a-failed-connection)を登録します。
2. ピア接続で `addTransceiver("audio")` を呼び出し、マイクのトラックがない状態でオファーに音声を含めます。返されたトランシーバーの `sender` を保存します。
3. SDP オファーを作成し、ローカル記述を設定して、ICE 候補の収集が完了するのを待ちます。`localDescription.sdp` をサーバーに送信します。ピア接続は開いたままにします。
4. サーバー側で、`POST /v1/live/sessions` を `POST /v1/live/connections` に変更します。送信先のベース URL は `https://api.openai.com` です。Live API への書き込み権限を持つキーを使用し、サーバーで管理してください。

`Authorization: Bearer $OPENAI_API_KEY` と `Content-Type: application/json` を設定します。リクエストボディには JSON オブジェクトを 1 つ送信します。クエリパラメーターは省略してください。自動で開始する場合は、`model` を[セッション設定](https://developers.openai.com/ja-JP/api/docs/guides/live-conversations.md#configure-a-session)に含めます。

```json
{
  "transport": { "type": "webrtc", "sdp": "<browser SDP offer>" },
  "session": { "model": "gpt-live-1.1" }
}
```


キーが組織のみに属している場合は、必ず `session` を含めてください。[Webhook のメタデータ](https://developers.openai.com/ja-JP/api/docs/guides/voice-server-controls.md?api=live#start-an-instant-connect-session-from-your-server)を指定するには、任意の `app` オブジェクトを使用します。事前にネゴシエーションしたデータチャネルを使用する場合は、作成時と更新時に[その ID を `transport` に含めてください](https://developers.openai.com/ja-JP/api/docs/guides/realtime-webrtc-warp.md#connect-to-gpt-live)。

OpenAI は `201 Created` とともに**接続チケット**を返します。

```json
{
  "id": "<connection ID>",
  "expires_at": 1800000000,
  "transport": { "type": "webrtc", "sdp": "<server SDP answer>" }
}
```


- **サーバー側**では、更新に備えて `id` と `expires_at`（Unix 時間、秒単位）を保存します。`transport.sdp` はオファーを作成したクライアントにのみ返します。レスポンスに `Cache-Control: private, no-store` を設定します。
- **アプリケーション側**では、`result.transport.sdp` をメモリに保存します。チケットにはセッション ID がないため、クイックスタートで行った `result.session.id` の取得は省略します。ユーザーがキャンセルした場合は、ピア接続を閉じます。

### 会話の開始

ユーザーが **Start conversation** を選択したら、元のピア接続で `setRemoteDescription` を呼び出します。このとき、`type` には `"answer"` を、`sdp` には保存しておいたアンサーを設定します。ICE の接続性チェックによってチケットが有効になります。

同時に、`getUserMedia` でマイクへのアクセス許可を求めます。音声トラックを取得したらすぐに `sender.replaceTrack(track)` を呼び出し、音声の送信を開始します。接続の試行がすでに終了している場合や、`replaceTrack` が失敗した場合は、`track.stop()` を呼び出します。

デフォルトのイベント設定で自動的にセッションを開始する場合は、データチャネルで `session.started` を受信してからコマンドを送信します。このイベントから `session.id` を読み取ります。`session.start` は送信しないでください。

### チケットの更新

チケットの有効期限が近づいたら、チケットを更新してください。

`POST /v1/live/connections/{id}` を送信します。チケットの `id` と、同じプロジェクトのキーを使用してください。組織が直接所有するチケットの場合は、その組織をスコープとするキーを使用します。

SDP オファーと、保持したい設定をすべて再送信します。`app` を省略すると、そのメタデータが消去されます。プロジェクトのチケットで `session` を省略すると、サーバーからセッションを開始する方式に切り替わります。

| レスポンス | 対応手順 |
| ------------- | ------------------------------------------------------------------------------------------------------------------ |
| `200 OK` | 元のピア接続、チケット ID、アンサーをそのまま保持します。新しい `expires_at` を保存します。OpenAI は新しいオファーを無視します。 |
| `201 Created` | 新たに発行されたチケットを保存します。更新用のオファーを作成したピア接続で、新しいチケットのアンサーを使用します。 |

  

  


[WebRTC](https://webrtc.org/) は、リアルタイムアプリケーションの構築に使える高機能な標準インターフェース群です。OpenAI の Realtime API では、WebRTC のピア接続を介してリアルタイムモデルに接続できます。

ブラウザ上で動作する音声変換アプリケーションを開発する場合は、まず[音声エージェント](https://developers.openai.com/ja-JP/api/docs/guides/voice-agents.md)を参照してください。このガイドでは、Agents SDK の高水準のヘルパーと API を使って Realtime セッションを管理する方法を説明しています。WebRTC インターフェースは高機能で柔軟ですが、Agents SDK よりも低水準の操作が必要です。

ウェブブラウザやモバイル端末などのクライアントから Realtime モデルに接続する場合は、より安定したパフォーマンスを得るために、WebSockets よりも WebRTC の使用を推奨します。

WebRTC を使ったユーザーインターフェースの構築について詳しくは、[MDN のドキュメント](https://developer.mozilla.org/en-US/docs/Web/API/WebRTC_API)を参照してください。

## 概要

Realtime API では、ブラウザからの接続に統合インターフェースと一時 API キー（[OpenAI REST API で生成](https://developers.openai.com/api/reference/resources/realtime/subresources/client_secrets/methods/create?translationFallback=ja-JP)）の 2 つの方式を利用できます。セットアップを簡単にし、接続を速くするには、統合インターフェースを使用してください。この方式では、セッションの初期化にアプリケーションサーバーを経由する必要があります。

### 統合インターフェースを使った接続

ウェブブラウザをクライアントとして、統合インターフェースで WebRTC 接続を初期化する手順は次のとおりです。

1. ブラウザは、WebRTC ピア接続の SDP データを使って、開発者が管理するサーバーにリクエストを送信します。
2. サーバーは、その SDP とセッション設定をマルチパートフォームにまとめ、OpenAI の Realtime API に送信します。このリクエストの認証には、サーバーの[標準 API キー](https://platform.openai.com/settings/organization/api-keys)を使用します。

#### 統合インターフェースによるセッションの作成

統合インターフェースで Realtime API セッションを作成するには、`/v1/realtime/calls` にリクエストを送る小規模なサーバー側アプリケーションを構築するか、その処理を既存のアプリケーションに組み込みます。バックエンドサーバーでは、[標準 API キー](https://platform.openai.com/settings/organization/api-keys)を使ってこのリクエストを認証します。

次の例では、アプリケーションサーバーから Realtime API セッションを作成します。

```typescript
import express from "express";

const app = express();

// Parse raw SDP payloads posted from the browser
app.use(express.text({ type: ["application/sdp", "text/plain"] }));

const sessionConfig = JSON.stringify({
  type: "realtime",
  model: "gpt-realtime-2.1",
  audio: { output: { voice: "marin" } },
});

// An endpoint which creates a Realtime API session.
app.post("/session", async (req, res) => {
  const fd = new FormData();
  fd.set("sdp", req.body);
  fd.set("session", sessionConfig);

  try {
    const r = await fetch("https://api.openai.com/v1/realtime/calls", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
        "OpenAI-Safety-Identifier": "hashed-user-id",
      },
      body: fd,
    });
    // Send back the SDP we received from the OpenAI REST API
    const sdp = await r.text();
    res.set(
      "Content-Type",
      r.ok ? "application/sdp" : (r.headers.get("Content-Type") ?? "text/plain")
    );
    const location = r.headers.get("Location");
    if (location) res.set("Location", location);
    res.status(r.status).send(sdp);
  } catch (error) {
    console.error("Session creation error:", error);
    res.status(500).json({ error: "Failed to create session" });
  }
});

app.listen(3000);
```

```python
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import requests

ORIGIN = "http://127.0.0.1:3000"
SESSION = {
    "type": "realtime",
    "model": "gpt-realtime-2.1",
    "audio": {"output": {"voice": "marin"}},
}


def signaling_query(path: str) -> dict[str, str]:
    target = urlsplit(path)
    if target.path != "/session" or target.scheme or target.netloc or target.fragment:
        raise ValueError("Invalid signaling path")
    if target.query:
        raise ValueError("Unexpected query parameters")
    return {}


def main() -> None:
    key = os.environ["OPENAI_API_KEY"]
    if not key.strip():
        raise ValueError("OPENAI_API_KEY must not be empty")

    # This is an HTTP signaling example, not a browser media implementation.
    # Authenticate application users before public deployment and derive their
    # hashed safety IDs. Keep this credential server-side; use HTTPS publicly.
    class SessionHandler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(30)

        def reply(
            self,
            status: int,
            body: bytes,
            content_type: str,
            location: str | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            if location:
                self.send_header("Location", location)
            if status == 405:
                self.send_header("Allow", "POST")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            self.close_connection = True

        def do_POST(self) -> None:
            try:
                path = urlsplit(self.path).path
            except ValueError:
                self.reply(
                    400, b'{"error":"Invalid signaling request"}', "application/json"
                )
                return
            if path != "/session":
                self.reply(404, b'{"error":"Not found"}', "application/json")
                return
            if self.headers.get("Origin", ORIGIN) != ORIGIN:
                self.reply(403, b'{"error":"Origin not allowed"}', "application/json")
                return
            if self.headers.get_content_type() not in ("application/sdp", "text/plain"):
                self.reply(415, b'{"error":"Expected SDP"}', "application/json")
                return
            try:
                query = signaling_query(self.path)
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("A single Content-Length is required")
                length = int(lengths[0])
                if not 0 < length <= 1024 * 1024:
                    raise ValueError("Invalid SDP length")
                self.connection.settimeout(30)
                offer = self.rfile.read(length)
                if (
                    len(offer) != length
                    or offer.decode("utf-8").splitlines()[0] != "v=0"
                ):
                    raise ValueError("Invalid SDP offer")
            except (ValueError, OSError):
                self.reply(
                    400, b'{"error":"Invalid signaling request"}', "application/json"
                )
                return
            try:
                # requests generates multipart boundaries; SDP bytes remain intact.
                with requests.post(
                    "https://api.openai.com/v1/realtime/calls",
                    params=query,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "OpenAI-Safety-Identifier": "hashed-user-id",
                        "Accept": "application/sdp",
                    },
                    files={
                        "sdp": (None, offer, "application/sdp"),
                        "session": (None, json.dumps(SESSION), "application/json"),
                    },
                    timeout=(10, 60),
                    allow_redirects=False,
                ) as upstream:
                    status = upstream.status_code
                    body = upstream.content
                    content_type = (
                        "application/sdp"
                        if 200 <= status < 300
                        else upstream.headers.get("Content-Type", "text/plain")
                    )
                    location = upstream.headers.get("Location")
            except requests.RequestException:
                self.reply(
                    502, b'{"error":"Failed to create session"}', "application/json"
                )
                return
            self.reply(status, body, content_type, location)

        def method_not_allowed(self) -> None:
            self.reply(405, b'{"error":"Method not allowed"}', "application/json")

        do_GET = method_not_allowed
        do_PUT = method_not_allowed
        do_PATCH = method_not_allowed
        do_DELETE = method_not_allowed
        do_HEAD = method_not_allowed
        do_OPTIONS = method_not_allowed

        def log_message(self, format: str, *args: object) -> None:
            return  # Do not log signaling bodies or upstream errors.

    with ThreadingHTTPServer(("127.0.0.1", 3000), SessionHandler) as server:
        server.daemon_threads = False
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return  # Close the listening socket and wait for handler threads.


if __name__ == "__main__":
    main()
```

```go
func handler(client openai.Client) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /session", func(w http.ResponseWriter, r *http.Request) {
		offer, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 64*1024))
		if err != nil || strings.TrimSpace(string(offer)) == "" {
			http.Error(w, "A valid SDP offer is required", http.StatusBadRequest)
			return
		}
		opts := []option.RequestOption{
			option.WithHeader("OpenAI-Safety-Identifier", "hashed-user-id"),
		}
		response, err := client.Realtime.Calls.New(r.Context(), realtime.CallNewParams{
			Sdp: string(offer),
			Session: realtime.RealtimeSessionCreateRequestParam{
				Model: "gpt-realtime-2.1",
				Audio: realtime.RealtimeAudioConfigParam{
					Output: realtime.RealtimeAudioConfigOutputParam{
						Voice: realtime.RealtimeAudioConfigOutputVoiceUnionParam{
							OfString: openai.String("marin"),
						},
					},
				},
			},
		}, opts...)
		if err != nil {
			http.Error(w, "Could not create Realtime call", http.StatusBadGateway)
			return
		}
		defer response.Body.Close()
		w.Header().Set("Content-Type", "application/sdp")
		w.Header().Set("Location", response.Header.Get("Location"))
		w.WriteHeader(response.StatusCode)
		if _, err := io.Copy(w, response.Body); err != nil {
			log.Print("Could not write SDP answer")
		}
	})
	return mux
}
```

```java
import com.openai.client.okhttp.OpenAIOkHttpClient;
import com.openai.models.realtime.*;
import com.openai.models.realtime.calls.CallCreateParams;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;

var client = OpenAIOkHttpClient.fromEnv();

// Authenticate your application's users before exposing this server publicly.
var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 3000), 0);
server.createContext(
    "/session",
    exchange -> {
      int status = 200;
      byte[] body;
      exchange.getResponseHeaders().set("Content-Type", "application/sdp");
      try {
        if (!exchange.getRequestMethod().equals("POST")) {
          status = 405;
          body = "Method not allowed".getBytes(StandardCharsets.UTF_8);
        } else {
          byte[] offer = exchange.getRequestBody().readNBytes(1024 * 1024 + 1);
          if (offer.length > 1024 * 1024)
            throw new IllegalArgumentException("SDP offer is too large");
          try (var response =
              client
                  .realtime()
                  .calls()
                  .withRawResponse()
                  .create(
                      CallCreateParams.builder()
                          .sdp(new String(offer, StandardCharsets.UTF_8))
                          .session(
                              RealtimeSessionCreateRequest.builder()
                                  .model("gpt-realtime-2.1")
                                  .audio(
                                      RealtimeAudioConfig.builder()
                                          .output(
                                              RealtimeAudioConfigOutput.builder()
                                                  .voice("marin")
                                                  .build())
                                          .build())
                                  .build())
                          .putAdditionalHeader("OpenAI-Safety-Identifier", "hashed-user-id")
                          .build())) {
            status = response.statusCode();
            body = response.body().readAllBytes();
            response.headers().values("Location").stream()
                .findFirst()
                .ifPresent(location -> exchange.getResponseHeaders().set("Location", location));
          }
        }
      } catch (IllegalArgumentException error) {
        status = 400;
        body = "Invalid SDP offer".getBytes(StandardCharsets.UTF_8);
      } catch (RuntimeException error) {
        status = 502;
        body = "Could not create session".getBytes(StandardCharsets.UTF_8);
      }
      if (status >= 400) exchange.getResponseHeaders().set("Content-Type", "text/plain");
      exchange.sendResponseHeaders(status, body.length);
      try (var output = exchange.getResponseBody()) {
        output.write(body);
      } finally {
        exchange.close();
      }
    });
Runtime.getRuntime()
    .addShutdownHook(
        new Thread(
            () -> {
              server.stop(0);
              client.close();
            }));
server.start();
```

```ruby
require "openai"
require "webrick"
require "json"
require "uri"

client = OpenAI::Client.new(max_retries: 0)
server = WEBrick::HTTPServer.new(
  BindAddress: "127.0.0.1", Port: Integer(ENV.fetch("PORT", "3000")),
  Logger: WEBrick::Log.new($stderr), AccessLog: []
)
server.mount_proc("/session") do |request, response|
  unless request.request_method == "POST" && request.path == "/session"
    response.status = 405
    next
  end
  begin
    options = { extra_headers: { "OpenAI-Safety-Identifier" => "hashed-user-id" } }
    upstream = client.realtime.calls.create(
      sdp: request.body.to_s,
      session: {
        type: :realtime,
        model: "gpt-realtime-2.1",
        audio: { output: { voice: :marin } }
      },
      request_options: options
    )
    response.status = upstream.status
    response["Content-Type"] = "application/sdp"
    # Resolve against the API origin before WEBrick normalizes Location headers.
    location = upstream.headers["location"]
    response["Location"] = URI.join(client.base_url.to_s, location).to_s if location
    response.body = upstream.body.to_a.join
  rescue OpenAI::Errors::APIError => error
    response.status = error.status || 502
    response["Content-Type"] = "application/json"
    response.body = JSON.generate(error.body)
  rescue
    response.status = 500
    response["Content-Type"] = "application/json"
    response.body = JSON.generate(error: "Failed to create session")
  end
end
trap("INT") { server.shutdown }
trap("TERM") { server.shutdown }
server.start
```


アプリケーションがエンドユーザーごとに[安全性識別子](https://developers.openai.com/ja-JP/api/docs/guides/safety-best-practices.md#implement-safety-identifiers)を割り当てている場合は、サーバー側のこのリクエストに `OpenAI-Safety-Identifier` ヘッダーとして含めてください。内部ユーザー ID をハッシュ化した値など、ユーザーごとに一定でプライバシーを保護できる値を使用します。識別子は 128 文字以内にしてください。ヘッダーはブラウザではなく、信頼できるバックエンドで設定してください。

#### サーバーへの接続

ブラウザでは、標準の WebRTC API を使って、アプリケーションサーバー経由で Realtime API に接続できます。クライアントは `POST` リクエストで SDP データをサーバーに送信します。

```typescript
// Create a peer connection
const pc = new RTCPeerConnection();

// Set up to play remote audio from the model
audioElement.current = document.createElement("audio");
audioElement.current.autoplay = true;
pc.ontrack = (e) => (audioElement.current.srcObject = e.streams[0]);

// Add local audio track for microphone input in the browser
const ms = await navigator.mediaDevices.getUserMedia({
  audio: true,
});
pc.addTrack(ms.getTracks()[0]);

// Set up data channel for sending and receiving events
const dc = pc.createDataChannel("oai-events");

// Start the session using the Session Description Protocol (SDP)
const offer = await pc.createOffer();
await pc.setLocalDescription(offer);

const sdpResponse = await fetch("/session", {
  method: "POST",
  body: offer.sdp,
  headers: {
    "Content-Type": "application/sdp",
  },
});

const answer = {
  type: "answer",
  sdp: await sdpResponse.text(),
};
await pc.setRemoteDescription(answer);
```


### 一時トークンを使った接続

ウェブブラウザをクライアントとして、一時 API キーで WebRTC 接続を初期化する手順は次のとおりです。

1. ブラウザは、開発者が管理するサーバーに一時 API キーの発行をリクエストします。
1. 開発者のサーバーは[標準 API キー](https://platform.openai.com/settings/organization/api-keys)を使って [OpenAI REST API](https://developers.openai.com/api/reference/resources/realtime/subresources/client_secrets/methods/create?translationFallback=ja-JP) に一時キーをリクエストし、発行されたキーをブラウザに返します。
1. ブラウザは一時キーを使って OpenAI の Realtime API でセッションを直接認証し、[WebRTC ピア接続](https://developer.mozilla.org/en-US/docs/Web/API/RTCPeerConnection)を確立します。

![WebRTC を介して Realtime API に接続する流れ](https://openaidevs.retool.com/api/file/55b47800-9aaf-48b9-90d5-793ab227ddd3)

#### 一時トークンの作成

クライアント側で使用する一時トークンを作成するには、[OpenAI REST API](https://developers.openai.com/api/reference/resources/realtime/subresources/client_secrets/methods/create?translationFallback=ja-JP) に一時キーをリクエストする小規模なサーバー側アプリケーションを構築するか、その処理を既存のアプリケーションに組み込みます。バックエンドサーバーでは、[標準 API キー](https://platform.openai.com/settings/organization/api-keys)を使ってこのリクエストを認証します。

次の例では、アプリケーションサーバーから REST API を使って一時 API キーを作成します。

```typescript
import express from "express";

const app = express();

const sessionConfig = JSON.stringify({
  session: {
    type: "realtime",
    model: "gpt-realtime-2.1",
    audio: {
      output: {
        voice: "marin",
      },
    },
  },
});

// An endpoint which would work with the client code above - it returns
// the contents of a REST API request to this protected endpoint
app.get("/token", async (req, res) => {
  res.set("Cache-Control", "no-store");
  try {
    const response = await fetch(
      "https://api.openai.com/v1/realtime/client_secrets",
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
          "Content-Type": "application/json",
          "OpenAI-Safety-Identifier": "hashed-user-id",
        },
        body: sessionConfig,
      }
    );

    const data = await response.json();
    res.status(response.status).json(data);
  } catch (error) {
    console.error("Token generation error:", error);
    res.status(500).json({ error: "Failed to generate token" });
  }
});

app.listen(3000);
```

```python
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openai import APIError, OpenAI

MODEL = "gpt-realtime-2.1"
ORIGIN = "http://127.0.0.1:3000"


def validate_credential(payload: dict) -> None:
    session = payload.get("session", {})
    if (
        not isinstance(payload.get("value"), str)
        or not payload["value"].strip()
        or not isinstance(payload.get("expires_at"), int)
        or payload["expires_at"] <= time.time()
        or session.get("type") != "realtime"
        or session.get("model") != MODEL
        or session.get("audio", {}).get("output", {}).get("voice") != "marin"
    ):
        raise ValueError("Invalid Realtime client credential")


def main() -> None:
    # Local demonstration only. Before public deployment, authenticate the
    # requesting application user and derive their stable hashed safety ID.
    # Keep OPENAI_API_KEY on the server and serve the browser from ORIGIN.
    with OpenAI(timeout=30.0, max_retries=0) as client:

        class TokenHandler(BaseHTTPRequestHandler):
            def setup(self) -> None:
                super().setup()
                self.connection.settimeout(30)

            def reply(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                if status == 405:
                    self.send_header("Allow", "GET")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                self.close_connection = True

            def do_GET(self) -> None:
                if self.path != "/token":
                    self.reply(404, {"error": "Not found"})
                    return
                if self.headers.get("Origin", ORIGIN) != ORIGIN:
                    self.reply(403, {"error": "Origin not allowed"})
                    return
                try:
                    secret = client.realtime.client_secrets.create(
                        session={
                            "type": "realtime",
                            "model": MODEL,
                            "audio": {"output": {"voice": "marin"}},
                        },
                        extra_headers={"OpenAI-Safety-Identifier": "hashed-user-id"},
                    )
                    payload = secret.model_dump(mode="json", exclude_unset=True)
                    validate_credential(payload)
                except (APIError, ValueError, TypeError, AttributeError):
                    self.reply(502, {"error": "Could not create client credential"})
                    return
                self.reply(200, payload)

            def method_not_allowed(self) -> None:
                self.reply(405, {"error": "Method not allowed"})

            do_POST = method_not_allowed
            do_PUT = method_not_allowed
            do_PATCH = method_not_allowed
            do_DELETE = method_not_allowed
            do_HEAD = method_not_allowed
            do_OPTIONS = method_not_allowed

            def log_message(self, format: str, *args: object) -> None:
                # Avoid logging URLs, credentials, or upstream error details.
                return

        with ThreadingHTTPServer(("127.0.0.1", 3000), TokenHandler) as server:
            server.daemon_threads = False
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return  # The context managers close the listener and SDK client.


if __name__ == "__main__":
    main()
```

```go
func handler(client openai.Client) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /token", func(w http.ResponseWriter, r *http.Request) {
		secret, err := client.Realtime.ClientSecrets.New(r.Context(), realtime.ClientSecretNewParams{
			Session: realtime.ClientSecretNewParamsSessionUnion{
				OfRealtime: &realtime.RealtimeSessionCreateRequestParam{
					Model: "gpt-realtime-2.1",
					Audio: realtime.RealtimeAudioConfigParam{
						Output: realtime.RealtimeAudioConfigOutputParam{
							Voice: realtime.RealtimeAudioConfigOutputVoiceUnionParam{
								OfString: openai.String("marin"),
							},
						},
					},
				},
			},
		}, option.WithHeader("OpenAI-Safety-Identifier", "hashed-user-id"))
		if err != nil {
			http.Error(w, "Could not create client credential", http.StatusBadGateway)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		if _, err := io.WriteString(w, secret.RawJSON()); err != nil {
			log.Print("Could not write client credential")
		}
	})
	return mux
}
```

```java
import com.openai.client.okhttp.OpenAIOkHttpClient;
import com.openai.core.ObjectMappers;
import com.openai.models.realtime.*;
import com.openai.models.realtime.clientsecrets.ClientSecretCreateParams;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;



var client = OpenAIOkHttpClient.fromEnv();
// Authenticate your application's users before exposing this server publicly.
var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 3000), 0);
server.createContext(
    "/token",
    exchange -> {
      int status = 200;
      byte[] body;
      try {
        if (!exchange.getRequestMethod().equals("GET")) {
          status = 405;
          body = "{\"error\":\"Method not allowed\"}".getBytes(StandardCharsets.UTF_8);
        } else {
          var secret =
              client
                  .realtime()
                  .clientSecrets()
                  .create(
                      ClientSecretCreateParams.builder()
                          .putAdditionalHeader("OpenAI-Safety-Identifier", "hashed-user-id")
                          .session(
                              RealtimeSessionCreateRequest.builder()
                                  .model("gpt-realtime-2.1")
                                  .audio(
                                      RealtimeAudioConfig.builder()
                                          .output(
                                              RealtimeAudioConfigOutput.builder()
                                                  .voice("marin")
                                                  .build())
                                          .build())
                                  .build())
                          .build());
          body = ObjectMappers.jsonMapper().writeValueAsBytes(secret);
        }
      } catch (RuntimeException error) {
        status = 502;
        body =
            "{\"error\":\"Could not create client credential\"}"
                .getBytes(StandardCharsets.UTF_8);
      }
      exchange.getResponseHeaders().set("Content-Type", "application/json");
      exchange.getResponseHeaders().set("Cache-Control", "no-store");
      exchange.sendResponseHeaders(status, body.length);
      try (var output = exchange.getResponseBody()) {
        output.write(body);
      } finally {
        exchange.close();
      }
    });
Runtime.getRuntime()
    .addShutdownHook(
        new Thread(
            () -> {
              server.stop(0);
              client.close();
            }));
server.start();
```

```csharp
using System;
using System.ClientModel;
using System.ClientModel.Primitives;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using OpenAI.Realtime;
#pragma warning disable OPENAI002

const string Model = "gpt-realtime-2.1";
const string Origin = "http://127.0.0.1:3000";

string key = Environment.GetEnvironmentVariable("OPENAI_API_KEY")
    ?? throw new InvalidOperationException("Set OPENAI_API_KEY on the server.");
// Local demonstration: authenticate users before public deployment,
// derive their hashed safety IDs, and use HTTPS. Keep this key private.
using HttpClient http = new();
http.DefaultRequestHeaders.Add("OpenAI-Safety-Identifier", "hashed-user-id");
RealtimeClient client = new(new ApiKeyCredential(key), new RealtimeClientOptions
{
    Transport = new HttpClientPipelineTransport(http)
});
using HttpListener listener = new();
listener.Prefixes.Add(Origin + "/");
using CancellationTokenSource shutdown = new();
ConsoleCancelEventHandler cancel = (_, e) =>
{
    e.Cancel = true;
    shutdown.Cancel();
};
Console.CancelKeyPress += cancel;
try
{
    listener.Start();
    while (!shutdown.IsCancellationRequested)
    {
        HttpListenerContext context = await listener.GetContextAsync().WaitAsync(shutdown.Token);
        try
        {
            context.Response.ContentType = "application/json";
            context.Response.Headers["Cache-Control"] = "no-store";
            string body;
            if (context.Request.Url?.AbsolutePath != "/token"
                || !string.IsNullOrEmpty(context.Request.Url?.Query))
            {
                context.Response.StatusCode = 404;
                body = "{\"error\":\"Not found\"}";
            }
            else if (context.Request.HttpMethod != "GET")
            {
                context.Response.StatusCode = 405;
                context.Response.Headers["Allow"] = "GET";
                body = "{\"error\":\"Method not allowed\"}";
            }
            else if (context.Request.Headers["Origin"] is string origin && origin != Origin)
            {
                context.Response.StatusCode = 403;
                body = "{\"error\":\"Origin not allowed\"}";
            }
            else
            {
                try
                {
                    using CancellationTokenSource timeout = CancellationTokenSource.CreateLinkedTokenSource(shutdown.Token);
                    timeout.CancelAfter(TimeSpan.FromSeconds(30));
                    ClientResult<CreateClientSecretResult> result = await client.CreateRealtimeClientSecretAsync(
                        new CreateClientSecretOptions
                        {
                            SessionOptions = new RealtimeConversationSessionOptions
                            {
                                Model = Model,
                                AudioOptions = new RealtimeConversationSessionAudioOptions
                                {
                                    OutputAudioOptions = new RealtimeConversationSessionOutputAudioOptions
                                    {
                                        Voice = RealtimeVoice.Marin
                                    }
                                }
                            }
                        }, timeout.Token);
                    body = result.GetRawResponse().Content.ToString();
                    ValidateCredential(body);
                    context.Response.StatusCode = 200;
                }
                catch (Exception error) when (error is ClientResultException
                    or OperationCanceledException or InvalidOperationException or JsonException)
                {
                    context.Response.StatusCode = 502;
                    body = "{\"error\":\"Could not create client credential\"}";
                }
            }
            byte[] bytes = Encoding.UTF8.GetBytes(body);
            context.Response.ContentLength64 = bytes.Length;
            if (context.Request.HttpMethod != "HEAD")
                await context.Response.OutputStream.WriteAsync(bytes, shutdown.Token);
        }
        catch (Exception error) when (error is HttpListenerException or System.IO.IOException)
        {
            // The caller disconnected; never log the credential body.
            Console.Error.WriteLine("Token client disconnected.");
        }
        finally
        {
            context.Response.Close();
        }
    }
}
catch (OperationCanceledException) when (shutdown.IsCancellationRequested)
{
    // Ctrl+C cancels the listener wait or the current response write.
}
finally
{
    listener.Stop();
    Console.CancelKeyPress -= cancel;
}

static void ValidateCredential(string json)
{
    using JsonDocument document = JsonDocument.Parse(json);
    JsonElement root = document.RootElement;
    if (!root.TryGetProperty("value", out JsonElement value)
        || value.ValueKind != JsonValueKind.String
        || string.IsNullOrWhiteSpace(value.GetString())
        || !root.TryGetProperty("expires_at", out JsonElement expiry)
        || !expiry.TryGetInt64(out long expiresAt)
        || expiresAt <= DateTimeOffset.UtcNow.ToUnixTimeSeconds()
        || !root.TryGetProperty("session", out JsonElement session)
        || !session.TryGetProperty("type", out JsonElement type)
        || type.GetString() != "realtime"
        || !session.TryGetProperty("model", out JsonElement model)
        || model.GetString() != Model
        || !session.TryGetProperty("audio", out JsonElement audio)
        || !audio.TryGetProperty("output", out JsonElement output)
        || !output.TryGetProperty("voice", out JsonElement voice)
        || voice.GetString() != "marin")
    {
        throw new InvalidOperationException("Invalid Realtime client credential.");
    }
}

#pragma warning restore OPENAI002
```

```ruby
require "openai"
require "webrick"
require "json"
require "uri"

client = OpenAI::Client.new(max_retries: 0)
server = WEBrick::HTTPServer.new(
  BindAddress: "127.0.0.1", Port: Integer(ENV.fetch("PORT", "3000")),
  Logger: WEBrick::Log.new($stderr), AccessLog: []
)
server.mount_proc("/token") do |request, response|
  response["Cache-Control"] = "no-store"
  response["Content-Type"] = "application/json"
  unless request.request_method == "GET" && request.path == "/token"
    response.status = 405
    next
  end
  begin
    token = client.realtime.client_secrets.create(
      session: {
        type: :realtime,
        model: "gpt-realtime-2.1",
        audio: { output: { voice: :marin } }
      },
      request_options: {
        include_raw_body: true,
        extra_headers: { "OpenAI-Safety-Identifier" => "hashed-user-id" }
      }
    )
    upstream = token.last_response or raise "Missing token response metadata"
    response.status = upstream.status
    response.body = upstream.body or raise "Missing token response body"
  rescue OpenAI::Errors::APIError => error
    response.status = error.status || 502
    response.body = JSON.generate(error.body)
  rescue
    response.status = 500
    response.body = JSON.generate(error: "Failed to generate token")
  end
end
trap("INT") { server.shutdown }
trap("TERM") { server.shutdown }
server.start
```


HTTP リクエストを送受信できるプラットフォームであれば、このようなサーバーエンドポイントを作成できます。**OpenAI の標準 API キーはサーバーでのみ使用し、ブラウザでは使用しないでください。**

一時トークンを使用する場合は、クライアントシークレットを作成するサーバー側のリクエストに `OpenAI-Safety-Identifier` を設定してください。識別子は 128 文字以内にしてください。Realtime API は発行した一時トークンにこの識別子を紐付けるため、ブラウザがそのトークンで接続する際に安全性識別子を送信する必要はありません。

#### サーバーへの接続

ブラウザでは、標準の WebRTC API と一時トークンを使って Realtime API に接続できます。クライアントはまずサーバーのエンドポイントからトークンを取得し、次に SDP データを一時トークンとともに `POST` リクエストで Realtime API に送信します。

```typescript
// Get a session token for OpenAI Realtime API
const tokenResponse = await fetch("/token");
const data = await tokenResponse.json();
const EPHEMERAL_KEY = data.value;

// Create a peer connection
const pc = new RTCPeerConnection();

// Set up to play remote audio from the model
audioElement.current = document.createElement("audio");
audioElement.current.autoplay = true;
pc.ontrack = (e) => (audioElement.current.srcObject = e.streams[0]);

// Add local audio track for microphone input in the browser
const ms = await navigator.mediaDevices.getUserMedia({
  audio: true,
});
pc.addTrack(ms.getTracks()[0]);

// Set up data channel for sending and receiving events
const dc = pc.createDataChannel("oai-events");

// Start the session using the Session Description Protocol (SDP)
const offer = await pc.createOffer();
await pc.setLocalDescription(offer);

const sdpResponse = await fetch("https://api.openai.com/v1/realtime/calls", {
  method: "POST",
  body: offer.sdp,
  headers: {
    Authorization: `Bearer ${EPHEMERAL_KEY}`,
    "Content-Type": "application/sdp",
  },
});

const answer = {
  type: "answer",
  sdp: await sdpResponse.text(),
};
await pc.setRemoteDescription(answer);
```


## WARP による接続遅延の削減

WebRTC Abridged Roundtrip Protocol（WARP）は、Realtime API の音声セッションの開始にかかる時間を短縮します。各最適化を個別に有効にすることも、組み合わせて WARP のハンドシェイク全体を利用することもできます。

ネイティブクライアントのセットアップ、ブラウザの対応状況、オリジントライアルの利用手順、統合インターフェースでの接続の流れについては、[WARP を使った WebRTC 接続](https://developers.openai.com/ja-JP/api/docs/guides/realtime-webrtc-warp.md)を参照してください。

## イベントの送受信

Realtime API セッションの管理には、開発者がクライアントから送信する[クライアントイベント](https://developers.openai.com/api/reference/resources/realtime/client-events?translationFallback=ja-JP#session.update)と、セッションのライフサイクルに関する通知として Realtime API が生成する[サーバーイベント](https://developers.openai.com/api/reference/resources/realtime/server-events?translationFallback=ja-JP#error)を使用します。

WebRTC を介して Realtime モデルに接続する場合、[WebSockets](https://developers.openai.com/ja-JP/api/docs/guides/voice-websockets.md?api=realtime) の場合のように、モデルから届く音声イベントを細かく処理する必要はありません。上記の手順で設定した WebRTC ピア接続オブジェクトが、音声イベントの処理をすべて担います。

その他のクライアントイベントやサーバーイベントの送受信には、WebRTC ピア接続の[データチャネル](https://developer.mozilla.org/en-US/docs/Web/API/WebRTC_API/Using_data_channels)を使用できます。

```typescript
// Reuse dc from the preceding browser connection example.

// Listen for server events
dc.addEventListener("message", (e) => {
  const event = JSON.parse(e.data);
  console.log(event);
});

// Send client events
const event = {
  type: "conversation.item.create",
  item: {
    type: "message",
    role: "user",
    content: [
      {
        type: "input_text",
        text: "hello there!",
      },
    ],
  },
};
const sendGreeting = () => dc.send(JSON.stringify(event));
if (dc.readyState === "open") {
  sendGreeting();
} else if (dc.readyState === "connecting") {
  dc.addEventListener("open", sendGreeting, { once: true });
} else {
  throw new Error("The data channel has closed before greeting was sent.");
}
```


Realtime での会話の管理について詳しくは、[Realtime 会話ガイド](https://developers.openai.com/ja-JP/api/docs/guides/realtime-conversations.md)を参照してください。

[Realtime コンソール](https://github.com/openai/openai-realtime-console/)

この軽量なサンプルアプリで、WebRTC を使った Realtime API 接続を試せます。