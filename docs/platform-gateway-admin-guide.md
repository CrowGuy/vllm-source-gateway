# Platform gateway 管理說明

Platform gateway 是用同一份程式碼另外部署的 instance。它把 request 轉送到公司 AI platform 和部門自架的 LLM，與共用 gateway（port 8080）各自獨立運作。

- 使用者的連線方式見 [platform-gateway-user-guide.md](platform-gateway-user-guide.md)。
- `authorization_by_department` 的完整規則見 [README](../README.md#per-department-upstream-keys-authorization_by_department)。

名詞：

- **專案**：設定檔裡的一個 `department`。`coding_agent` 也是一個專案。
- **Gateway key**：我們自己產生、發給使用者的 key。
- **Platform key**：公司 platform 依專案核發的 key，只存在 gateway，不發給使用者。

## 第一次部署

### 1. 建立設定檔

在 repo 根目錄執行：

```bash
cp config.platform.example.yaml config.platform.yaml
cp .env.platform.example .env.platform
cp docker-compose.platform.example.yml docker-compose.platform.yml
chmod 600 .env.platform
```

| 檔案 | 要改的內容 |
|---|---|
| `config.platform.yaml` | upstream 的網址和 model、專案名稱、對應的環境變數名稱 |
| `.env.platform` | 所有 key 的值 |
| `docker-compose.platform.yml` | 通常不用改 |

- 這三個檔案都已被 git 忽略。`.env.platform` 含有真實的 key，絕不可 commit。值裡如果有 `$`，整個值要用單引號包起來，否則 Compose 會把它當成變數。
- `config.platform.yaml` 要讓 container 內的使用者（uid 10001）讀得到，權限保持 `644` 即可。
- 其他設定值（timeout、大小上限等）沿用範例。

### 2. 確認沒有同名的 model

Platform 和自架 LLM 不可有同名的 model。Gateway 只依 model 名稱決定送往哪裡，而且不會改寫名稱，所以同名時其中一邊必須改用不同的名稱提供服務。

分別查詢兩邊實際提供的名稱，再和 `config.platform.yaml` 的 `models` 比對：

```bash
curl -sS -H "Authorization: Bearer ${PLATFORM_KEY}" https://PLATFORM_HOST/v1/models
curl -sS -H "Authorization: Bearer ${SELF_HOSTED_TOKEN}" http://SELF_HOSTED_HOST:8000/v1/models
```

設定檔內有同名 model 時，gateway 會啟動失敗。但 gateway 只看設定檔，不會去查 upstream，所以這一步仍要人工確認。

### 3. 限制可連線的網段

`/metrics`、`/models`、`/v1/models` 和 `/readyz` 都不需要 key。能連到 port 8081 的人就能看到專案名稱、用量和 model 清單，因此要用防火牆限制只有部門網段和 Prometheus 主機能連線。

Docker 對外開放的 port 會繞過主機上的 `ufw` 規則。請用網路設備的防火牆，或在主機的 `DOCKER-USER` chain 設定規則，並從不允許的網段實際測試一次。

### 4. 檢查設定並啟動

```bash
docker compose -f docker-compose.platform.yml build
docker compose -f docker-compose.platform.yml run --rm platform-gateway \
  python -c "from vllm_source_gateway.config import load_config; load_config('/app/config.platform.yaml'); print('config ok')"
docker compose -f docker-compose.platform.yml up -d
```

第二個指令只檢查設定，不會啟動服務。設定有錯時會指出相關的 upstream、專案、環境變數或 model，不會印出 key 的值。

確認結果：

```bash
docker compose -f docker-compose.platform.yml ps
curl -fsS http://127.0.0.1:8081/livez
curl -fsS http://127.0.0.1:8081/v1/models
docker ps --filter name=vllm-source-gateway   # 共用 gateway 的啟動時間應該沒有變
```

健康偵測是關閉的，所以 `/readyz` 永遠回報正常，`/v1/models` 的 `status` 也永遠是 `online`，兩者都不代表 upstream 真的可用。要確認 upstream，請實際送一個 request。

### 與共用 gateway 的隔離

Compose 專案名稱、container 名稱、image tag、設定檔、環境變數檔和 port 都和共用 gateway 不同。操作時一律加上 `-f docker-compose.platform.yml`，就只會影響 platform gateway。

## 日常操作

### 套用變更：離峰重啟

設定檔只在啟動時讀取，環境變數檔只在建立 container 時讀取，所以單純 `restart` 不會套用新的 key。每次修改後一律重建 container：

1. 選離峰時段，並事先通知使用者。**進行中的 request 會中斷**：Compose 停止 container 時預設只等 10 秒。
2. 執行上面「檢查設定」的指令，確認印出 `config ok`。設定有錯時 container 會不斷重啟，所以要先檢查。
3. 重建 container：

   ```bash
   docker compose -f docker-compose.platform.yml up -d --force-recreate
   ```

4. 用 `/livez` 和一個實際的 request 確認服務正常。

流量管控關閉時，`gateway_inflight_requests` 不會有資料，所以無法從 metrics 得知還有多少 request 進行中。

升級程式版本時，先替目前的 image 留一份，再重新 build：

```bash
docker tag vllm-source-gateway:platform vllm-source-gateway:platform-previous
docker compose -f docker-compose.platform.yml up -d --build
```

要退回時，把 `platform-previous` 重新 tag 成 `platform`，再執行 `up -d --force-recreate`。

### 新增專案

1. 向 platform 管理單位申請該專案的 platform key。
2. 產生 gateway key：

   ```bash
   openssl rand -hex 32
   ```

3. 在 `.env.platform` 加入兩個變數：

   ```env
   GATEWAY_KEYS_PROJECT_C=<產生的 gateway key>
   PLATFORM_KEY_PROJECT_C=<platform 核發的 key>
   ```

4. 在 `config.platform.yaml` 加入**兩處**，少一處就會啟動失敗：

   ```yaml
   upstreams:
     - name: "platform"
       authorization_by_department:
         project_c: "PLATFORM_KEY_PROJECT_C"

   departments:
     project_c:
       api_keys_from_env: "GATEWAY_KEYS_PROJECT_C"
   ```

5. 依「套用變更」重啟，用新的 key 測試後再發給使用者。

專案名稱會成為 metrics 的 `department` label，之後改名會讓用量紀錄斷開。

### 更換 gateway key

同一個專案可以同時使用多把 gateway key，用量都算在同一個專案。

1. 產生新 key，加在舊 key 後面，以逗號分隔：

   ```env
   GATEWAY_KEYS_PROJECT_A=<舊 key>,<新 key>
   ```

2. 重啟，然後把新 key 發給使用者，並約定停用舊 key 的日期。
3. 到期後移除舊 key，再重啟一次。

Metrics 和 log 都不會記錄用的是哪一把 key，所以無法從 gateway 得知還有誰在用舊 key，要直接向使用者確認。

`coding_agent` 由全員共用一把 key。Key 外洩或有人離職時要全員更換。如果是外洩，請直接換掉舊 key，不要並存。

### 更換 platform key

使用者不需要做任何事。

1. 取得新的 platform key，並確認舊 key 還能用多久。
2. 在 `.env.platform` 換掉該專案的 `PLATFORM_KEY_*`。每個專案只能設定一把。
3. 在舊 key 失效前重啟，並用該專案的 gateway key 送一個 platform model 的 request。
4. 確認成功後，再請 platform 停用舊 key。

## 判斷 `401` 的來源

先看回應內容：

| 回應內容 | 來源 | 原因 | 處理方式 |
|---|---|---|---|
| `{"detail":"missing api key"}` | Gateway | 沒有帶 key，或 header 格式不對 | 請使用者檢查 `Authorization: Bearer` 或 `X-API-Key` |
| `{"detail":"unknown api key"}` | Gateway | Gateway key 無效或已停用 | 比對 `.env.platform`，並確認修改後有重建 container |
| 其他內容 | Upstream | Request 送到 platform 時，是該專案的 platform key 無效或過期；送到自架 LLM 時，是共用的 `UPSTREAM_*_TOKEN` 不對 | 更換對應的 key |

沒有回應內容時，看 log 或 metrics 的 `failure_origin`：

```bash
docker compose -f docker-compose.platform.yml logs platform-gateway | grep '"status_code":401'
curl -sS http://127.0.0.1:8081/metrics | grep '^gateway_http_request_failures_total'
```

- `failure_origin="gateway"` 且 `department="unknown"`：gateway key 有問題。
- `failure_origin="upstream"`：upstream 拒絕，`department` 就是受影響的專案。

Metrics 只區分 `4xx` 和 `5xx`，要確認是不是 `401` 得看 log。

## 監控

### 用 `job` 區分兩個 gateway

兩個 gateway 的 metrics 名稱和 label 相同，在 Prometheus 用不同的 `job` 區分：

```yaml
scrape_configs:
  - job_name: vllm_gateway            # 共用 gateway（既有）
    static_configs:
      - targets: ["GATEWAY_HOST:8080"]

  - job_name: vllm_platform_gateway   # platform gateway
    static_configs:
      - targets: ["GATEWAY_HOST:8081"]
        labels:
          env: prod
          region: tw
          instance_name: vllm-platform-gateway
```

查詢時加上 `job`，例如各專案過去 24 小時的 token 用量：

```promql
sum by (department, model_name) (
  increase(gateway_prompt_tokens_total{job="vllm_platform_gateway"}[24h])
)
+
sum by (department, model_name) (
  increase(gateway_generation_tokens_total{job="vllm_platform_gateway"}[24h])
)
```

**加入新的 `job` 前要先處理既有的 recording rules。** `vllm-usage-observability` 目前的 `department:*` 和 `gateway:*` 規則大多只依 `env`、`region` 等 label 分組，沒有保留 `job`。兩個 gateway 的 `env` 和 `region` 相同時（如上例），數字會合在一起，例如 `department="unknown"`。請在那些規則的 `by (...)` 加上 `job`，或讓 platform gateway 使用不同的 `env`。

### 自架 LLM 的總用量

自架 LLM 的用量分散在兩個 gateway，要看總量就把兩個 `job` 加總：

```promql
sum by (model_name) (
  increase(gateway_prompt_tokens_total{job=~"vllm_gateway|vllm_platform_gateway", model_name="gemma-4-31b"}[24h])
)
```

輸出 token 改用 `gateway_generation_tokens_total`。Platform gateway 直接連到自架 LLM，不經過共用 gateway，所以不會重複計算。

### 用量偏低時

Token 只在 upstream 明確回報用量時才統計，不會估算。查看各狀態的次數：

```bash
curl -sS http://127.0.0.1:8081/metrics | grep '^gateway_model_token_accounting_total'
```

`missing_usage` 偏高的常見原因：

- 使用者的 `chat/completions` streaming 沒有帶 `include_usage`。
- 使用者在串流結束前就斷線。
- Upstream 回傳錯誤，例如 platform key 過期。先用 `gateway_http_request_failures_total` 排除這一項。
