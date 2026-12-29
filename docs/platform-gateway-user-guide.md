# Platform gateway 使用說明

用一個 URL 和一把 gateway key，就能使用公司 AI platform 和部門自架的 LLM。不需要申請白名單，也不需要保管 platform key。

各工具的設定於 2026-12-29 依官方文件整理，尚未逐一實測。工具更新後如有出入，以文末的官方文件為準。

## 連線資訊

| 項目 | 內容 |
|---|---|
| URL | `http://GATEWAY_HOST:8081`（`GATEWAY_HOST` 請向管理者詢問） |
| Key | 管理者發給各專案的 gateway key。IDE 和 coding agent 請用 `coding_agent` 專案的 key，用量才不會混進其他專案 |
| Key 的帶法 | `Authorization: Bearer <key>` 或 `X-API-Key: <key>`，擇一即可；兩個都帶時以 `X-API-Key` 為準 |
| Request 大小上限 | 100 MB |

支援的 API：

- `GET /v1/models`
- `POST /v1/chat/completions`
- `POST /v1/responses`
- `POST /v1/messages`

不支援 `embeddings`、`completions`（自動補全）、`messages/count_tokens` 等其他 API。

以下範例都假設 key 已放在環境變數，不要把 key 寫進程式碼或 commit：

```bash
export GATEWAY_API_KEY="<你的 gateway key>"
```

## 查詢可用的 model

```bash
curl http://GATEWAY_HOST:8081/v1/models
```

把回傳的 `id` 填進 `model`，gateway 會依名稱送往 platform 或自架 LLM。瀏覽器也可以開啟 `http://GATEWAY_HOST:8081/models` 查看。

- `status` 永遠是 `online`，不代表 model 目前真的可用。
- 清單列出所有 model。Platform 的 model 能不能用，由 platform 依你的專案權限決定。

## 從程式連線

Base URL 要包含 `/v1`：

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url="http://GATEWAY_HOST:8081/v1",
    api_key=os.environ["GATEWAY_API_KEY"],
    timeout=600,  # 秒
)

stream = client.chat.completions.create(
    model="MODEL_NAME",
    messages=[{"role": "user", "content": "你好"}],
    stream=True,
    stream_options={"include_usage": True},
)
for chunk in stream:
    if chunk.choices:
        print(chunk.choices[0].delta.content or "", end="")
```

### Streaming 要帶 `include_usage`

`chat/completions` 使用 streaming 時，要帶 `stream_options: {"include_usage": true}`，這個 request 的 token 才會列入統計。沒帶也能正常使用，但用量會漏算。

帶了之後，最後會多一個 `choices` 為空的 chunk，程式要能處理，如上例的 `if chunk.choices`。非 streaming 的 request、`responses` 和 `messages` 不需要這個設定。

### 請自行設定 timeout

Gateway 的 timeout 是 24 小時，等同不會主動中斷，要等多久由你的程式決定。請依工作性質設定 timeout，避免卡住的 request 一直占用連線。

OpenAI Python SDK 預設 10 分鐘 timeout，而且會自動重試 2 次，所以一個逾時的 request 最多可能送出 3 次。不想重試時設定 `max_retries=0`。

## Cline 等使用 `chat/completions` 的工具

在 Cline 的設定選擇：

| 欄位 | 值 |
|---|---|
| API Provider | `OpenAI Compatible` |
| Base URL | `http://GATEWAY_HOST:8081/v1` |
| API Key | 你的 gateway key |
| Model ID | `/v1/models` 查到的名稱 |
| Context Window Size | 該 model 實際的 context 長度 |

其他相容 OpenAI 的工具也是填這幾項。請確認工具使用 `chat/completions`，並在有選項時開啟 `include_usage`。從 Cline 目前的原始碼來看，它會自動帶上。

Continue 也可以用 `provider: openai`、`apiBase: http://GATEWAY_HOST:8081/v1` 連線，但專案已停止維護，不建議新使用者採用。它的 autocomplete 和 embeddings 功能無法使用這個 gateway。

## Codex CLI

Codex 只支援 `responses` API。編輯**使用者層級**的 `~/.codex/config.toml`；寫在專案內的 `.codex/config.toml` 時，provider 設定會被忽略。

```toml
model = "MODEL_NAME"
model_provider = "platform-gateway"
model_context_window = 131072   # 改成該 model 實際的 context 長度
web_search = "disabled"

[model_providers.platform-gateway]
name = "Platform gateway"
base_url = "http://GATEWAY_HOST:8081/v1"
env_key = "GATEWAY_API_KEY"     # 環境變數的名稱，不是 key 本身
wire_api = "responses"
supports_websockets = false
stream_idle_timeout_ms = 300000 # 超過 5 分鐘沒收到資料就中斷，可視需要調大
```

- `model`、`web_search` 等設定要放在第一個 `[...]` 區段之前。
- 一定要設定 `model_context_window`，否則 Codex 會以預設值估算不認得的 model，可能超過實際上限。
- Model 必須支援 tool calling。

## Claude Code

> **這種用法不受 Anthropic 官方支援。** Anthropic 不支援透過任何 gateway 把 Claude Code 導向非 Claude 的 model。遇到問題時請先找 gateway 管理者，不要向 Anthropic 回報。

Base URL **不要**加 `/v1`。在要使用的終端機執行，只會影響這個終端機：

```bash
export ANTHROPIC_BASE_URL="http://GATEWAY_HOST:8081"
export ANTHROPIC_AUTH_TOKEN="$GATEWAY_API_KEY"
export ANTHROPIC_MODEL="MODEL_NAME"
export ANTHROPIC_DEFAULT_OPUS_MODEL="MODEL_NAME"
export ANTHROPIC_DEFAULT_SONNET_MODEL="MODEL_NAME"
export ANTHROPIC_DEFAULT_HAIKU_MODEL="MODEL_NAME"
export ANTHROPIC_DEFAULT_FABLE_MODEL="MODEL_NAME"
export CLAUDE_CODE_MAX_CONTEXT_TOKENS=131072   # 改成該 model 實際的 context 長度
claude
```

- 每個 `ANTHROPIC_DEFAULT_*_MODEL` 都要設定，否則背景工作或切換 model 時會送出 gateway 沒有的名稱，得到 `404`。
- 不要同時設定 `ANTHROPIC_API_KEY`，以免出現驗證衝突的警告。
- `~/.claude/settings.json` 的 `env` 會蓋過終端機的環境變數。設定沒有生效時先檢查這裡。

限制：

- Model 必須開啟 tool calling，否則無法讀寫檔案或執行指令。
- 內建的 WebSearch 無法使用。需要搜尋時，請另外設定提供搜尋功能的 MCP server。
- Gateway 沒有 `count_tokens`，所以 `/context` 顯示的是估算值。
- 依 vLLM 的說明，名稱含 `/` 的 model 不能直接使用。Gateway 不會改寫名稱，只能選擇名稱不含 `/` 的 model。
- 預設約 5 分鐘沒收到任何資料就會中斷，可參考官方的 network configuration 文件調整。

出現以下情況時再加上對應的設定：

| 情況 | 設定 |
|---|---|
| 錯誤訊息含 `Unexpected value(s)` 或 `Extra inputs are not permitted` | `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` |
| Upstream 不接受 `thinking` | `CLAUDE_CODE_DISABLE_THINKING=1` |
| 輸出 token 上限超過 model 的 context 長度 | 調低 `CLAUDE_CODE_MAX_OUTPUT_TOKENS`（預設 32000） |

## 常見錯誤

| 狀態碼 | 回應內容 | 原因與處理方式 |
|---|---|---|
| `401` | `{"detail":"missing api key"}` | 沒有帶 key，檢查 header |
| `401` | `{"detail":"unknown api key"}` | Gateway key 錯誤或已停用，向管理者確認 |
| `401` | 其他內容 | Gateway 到 platform 或自架 LLM 的 key 有問題，請通知管理者 |
| `400`、`422` | `invalid json body`、`request body must be a json object`、`missing model` | Request 內容格式錯誤，或沒有填 `model` |
| `404` | `{"detail":"unknown model '...'"}` | Model 名稱錯誤，用 `/v1/models` 查詢 |
| `404` | `{"detail":"Not Found"}` | 路徑不支援，常見原因是 base URL 多了或少了 `/v1` |
| `413` | `request body too large` | Request 超過 100 MB |
| `502` | `upstream request failed` | Gateway 連不上該 model 的服務，請通知管理者 |
| `504` | `upstream request timed out` | Gateway 等候逾時。上限為 24 小時，正常情況不會發生 |

Platform 或自架 LLM 回傳的錯誤，gateway 會原樣傳回狀態碼和內容，請依內容處理。

## 官方文件

- [OpenAI Python SDK](https://github.com/openai/openai-python/blob/main/README.md)
- [Cline：OpenAI Compatible](https://docs.cline.bot/provider-config/openai-compatible)
- [Continue](https://github.com/continuedev/continue)
- Codex CLI：[設定參考](https://learn.chatgpt.com/docs/config-file/config-reference)、[連接 gateway](https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway)
- Claude Code：[LLM gateway](https://code.claude.com/docs/en/llm-gateway)、[環境變數](https://code.claude.com/docs/en/env-vars)、[network configuration](https://code.claude.com/docs/en/network-config)
- [vLLM 的 Claude Code 整合說明](https://docs.vllm.ai/en/latest/serving/integrations/claude_code/)
