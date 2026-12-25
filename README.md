# log-alert-classifier

[![CI](https://github.com/alaakita-code/log-alert-classifier/actions/workflows/ci.yml/badge.svg)](https://github.com/alaakita-code/log-alert-classifier/actions/workflows/ci.yml)

Log 解析、嚴重度分類、告警去重與優先序工具，並可把結果匯出給 OSS Alarm Intelligence 做站點關聯與 Incident 管理。

*Parses syslog, application and network-device logs, classifies severity, de-duplicates repeated alerts into events, ranks them by priority, and exports the result as CSV, JSON, an HTML report, and an alarm file that the OSS Alarm Intelligence platform can import.*


## Problem Statement｜解決的問題

維運值班時，同一個故障會在設備與系統 log 中重複出現數十次，並夾雜大量一般訊息。人員需要逐行閱讀才能判斷先處理哪一項，容易延誤影響範圍最大的故障。

本工具把原始 log 整理成「去重後、已排序」的事件清單：

- 同一設備、同一錯誤在 5 分鐘內只產生一筆事件。
- 依嚴重度、頻率與影響範圍計分，列出優先處理順序，計分組成全部可檢視。
- 事件可匯入 OSS Alarm Intelligence，由平台接續做同站點關聯與根因判定。

事件說明、可能原因與建議處理為輔助分析，僅供人員判讀參考，不作為自動決策依據。嚴重度、去重與優先序完全由規則計算，不經過語言模型。v1.1 起可選用 LLM API 為規則未命中的事件提出類別建議，建議獨立存放並標示待人工確認，不改變上述結果。

## Architecture｜架構

```mermaid
flowchart LR
  A[syslog] --> P
  B[應用程式 log<br>文字與 JSON] --> P
  C[網路設備 log] --> P
  P[解析<br>parsers.py] --> K[分類 → 去重聚合 → 優先序 → 輔助說明<br>pipeline.py]
  R[(config/rules.yaml)] --> K
  K -.->|"規則未命中且達 WARNING"| L[遮蔽 → LLM API → 回應驗證<br>classifier.py]
  L -.->|"類別建議"| O1
  L -.->|"類別建議"| O2
  D[(data/eval 標註資料)] --> V[準確率評測<br>evaluate.py]
  K -->|"規則無法辨識、抽查"| Q[review_queue.csv<br>人工判斷]
  Q -->|"累積、觀察、核准"| W[(config/learned.yaml<br>review.py)]
  W --> K
  K --> O1[events.csv／events.json]
  K --> O2[report.html]
  K --> O3[(SQLite 或 PostgreSQL<br>store.py)]
  O3 -.->|"搬遷並逐表核對<br>migrate.py"| PG[(PostgreSQL)]
  PG -.->|"backup_drill.sh"| BK[備份檔與還原演練]
  K --> O4[alarm_export_NNN.csv]
  O4 -->|"push_file()，X-Ingest-Token"| X[OSS Alarm Intelligence<br>POST /api/alarms/import]
  X --> Y[站點關聯、根因規則、Incident]
  O3 --> F[FastAPI]
  K --> S[Streamlit 儀表板]
```

| 階段 | 做法 |
|---|---|
| 解析 | regex 解析 syslog（RFC 3164，含或不含 PRI）、網路設備 log（`%FAC-SEV-MNEMONIC`）、應用程式文字 log；JSON 行以結構化方式解析。取出 timestamp、host、severity、message、error code |
| 分類 | 來源嚴重度對應為 INFO、WARNING、ERROR、CRITICAL；`config/rules.yaml` 的事件規則只會把嚴重度往上調 |
| 去重聚合 | 同一 host、同一錯誤（錯誤碼，無錯誤碼時用規則編號或訊息特徵），自首筆起算 300 秒內只產生一筆事件 |
| 優先序 | 分數＝嚴重度＋頻率＋影響範圍，三個組成都保留在輸出中 |
| 輔助說明 | 依規則檔產生事件說明、可能原因、建議處理 |
| 機敏值遮蔽 | 訊息中的 password、token、secret、api_key、community、Bearer 值在解析時即換成 `****`，所有輸出與資料庫都不含原值 |

### 資料庫、搬遷與備份

| 項目 | 做法 |
|---|---|
| 選擇資料庫 | `store.connect()` 依目標字串判斷：`postgresql://` 為 PostgreSQL，其餘為 SQLite 檔案路徑 |
| 連線資訊 | 由 `PGHOST`、`PGUSER`、`PGPASSWORD`、`PGDATABASE` 提供，密碼不出現在指令與連線字串 |
| 交易 | 一次分析的四張資料表在同一交易寫入，失敗時全部取消 |
| 搬遷 | `migrate()` 確認目標為空 → 複製 → 逐表比對筆數與 SHA-256 → 全部相符才提交；來源只讀取，runs 編號沿用並接續 |
| 備份演練 | 備份後還原到臨時資料庫，逐表比對筆數與內容，最後移除臨時資料庫；不符時結束碼為 1 |
| JSON 欄位型別 | 採 TEXT。資料只整筆讀出，查詢條件皆有獨立欄位，兩種資料庫可維持相同結構 |

命令列 `analyze` 固定輸出 SQLite 檔；API 服務由 `LAC_DB` 決定。

### LLM 類別建議（選用）

| 步驟 | 函式 | 做法 |
|---|---|---|
| 挑選 | `select_targets()` | 只送規則未命中且嚴重度達 WARNING 的事件 |
| 遮蔽 | `sanitize()` | 再次遮蔽機敏值，並移除 IP 與 MAC；不送出主機名稱欄位 |
| 組請求 | `build_request()` | 每批 10 筆，以 JSON Schema 的 enum 限制可用類別；類別取自 `config/rules.yaml` 的規則與 `extra_categories`，加上 `other`；依現象分類，不推測根本原因 |
| 呼叫 | `call_api()` | 429、500、503 與連線錯誤最多嘗試 3 次，間隔遞增 |
| 驗證 | `parse_reply()` | 捨棄未知 id、重複 id 與清單外的類別 |
| 寫入 | `apply()` | 只寫 `llm_category`、`llm_reason`、`llm_source` |

任一批失敗時保留規則結果並列出錯誤，其他批次照常處理。訊息本文若含主機名稱或人名，不在自動遮蔽範圍；Gemini 免費方案的內容會用於改善其產品，真實環境的 log 不應以免費方案送出。

### 人工判斷流程

規則無法辨識的事件不猜測類別，交由人員判斷；同一種訊息累積足夠且一致的判斷後，經核准才改為自動分類。

```text
規則無法辨識且達 WARNING ──→ review_queue.csv ──→ 人員填寫 ──→ 判斷紀錄
                                                              │
   累積中 ──→ 可進入觀察 ──核准──→ 觀察中 ──→ 可轉為自動 ──核准──→ 自動分類
                                  （不生效）                      │
                                            抽查判斷不同 ──→ 提示停用
```

| 階段 | 條件（初始值，位於 `config/rules.yaml` 的 `review`） |
|---|---|
| 可進入觀察 | 同一特徵 20 筆以上、一致率 95% 以上、至少 2 台設備 |
| 可轉為自動 | 觀察期間再有 5 筆判斷，且全部一致 |
| 自動分類後 | 已分類事件抽查 10%（至少 1 筆）；出現不同判斷時提示停用 |

- 「特徵」為錯誤碼，或將數字與位址換成 `#` 後的訊息文字。
- 自動分類只決定類別，不改嚴重度；每次進階都需填寫核准人。
- 同一事件重複匯入只計一次；與既有判斷不同時保留原紀錄並提示。
- 門檻為初始值，尚無實際累積資料可供校正。
- 規則已命中但判錯的事件不會進入無法辨識清單，由抽查發現。

### 優先序計分

| 組成 | 計算 | 範圍 |
|---|---|---|
| 嚴重度 | CRITICAL 100、ERROR 60、WARNING 30、INFO 5 | 5–100 |
| 頻率 | 10 × log2(事件內筆數)，上限 30 | 0–30 |
| 影響範圍 | 規則的 scope（site 16、service 8、device 0）＋同站點、同類別、時間重疊的其他設備每台 8，上限 24 | 0–40 |

分數 120 以上為 P1，80 以上 P2，40 以上 P3，其餘 P4。門檻與權重都在 `config/rules.yaml`。

### 與 OSS Alarm Intelligence 的銜接

兩個專案各自獨立部署，以檔案合約銜接；本專案不修改平台程式。以下內容對應平台 v1.4.3。

| 項目 | 內容 |
|---|---|
| 分工 | 本專案負責 log 到事件；平台負責同站點事件關聯、根因規則與 Incident 狀態管理 |
| 合約 | CSV 欄位 `site_id`、`description`、`severity`、`timestamp`；單批上限 5000 筆且檔案不超過 2 MB，超過任一項自動拆檔。時間一律帶時區 |
| 驗證 | 標頭 `X-Ingest-Token`；`push` 從環境變數 `OSS_INGEST_TOKEN` 讀取 |
| 筆數核對 | 送出筆數需等於平台回報的匯入加略過筆數，不符時視為失敗 |
| 嚴重度對應 | CRITICAL→critical、ERROR→major、WARNING→warning；INFO 不匯出 |
| 站點代碼 | 由 host 依 `site_id_pattern` 取出（`TPE-A03-RTR01` → `TPE-A03`）；不符合者以 host 本身為站點 |
| 根因規則命中 | 事件規則的 `canonical` 文字對應平台 `rca_rules.yaml` 的比對樣式（Transmission、Power、Hardware、Cell） |
| 重複匯入 | 相同 log 重新分析會得到相同的三個鍵值欄位，平台的重複檢查可辨識。描述含聚合次數（例如 `x12`），同一份 log 後續增加內容而使次數改變時，該事件會視為新告警 |

匯入方式二選一：

1. 在平台的「匯入」頁上傳 `alarm_export_001.csv`。
2. 以命令列送出。先設定環境變數 `OSS_INGEST_TOKEN`，輸入內容不會顯示，也不會留在指令紀錄：

```powershell
# Windows PowerShell（NOT RUN：尚未在使用者環境中執行）
$env:OSS_INGEST_TOKEN = [System.Net.NetworkCredential]::new("", (Read-Host "Token" -AsSecureString)).Password
```

```bash
# macOS／Linux
read -rs OSS_INGEST_TOKEN && export OSS_INGEST_TOKEN
```

```bash
python -m lac push --url https://<平台網域>/api/alarms/import --file out/alarm_export_001.csv
```

`push` 的處理方式：

| 情況 | 結果 |
|---|---|
| 未設定 Token，或含空白、換行、非英數符號 | 不送出，結束碼 1 |
| 網址不是 `https://`（本機除外） | 不送出，結束碼 1 |
| Token 錯誤 | 回報 HTTP 401，結束碼 1 |
| 網址被重新導向 | 停止，不轉送 Token，結束碼 1 |
| 連線中斷或逾時 | 平台可能已收到資料；以同一檔案重送不會重複新增 |
| 有格式不符的列 | 列出前 5 筆原因，結束碼 1 |
| 全部匯入或重複 | 顯示匯入與略過筆數，結束碼 0 |

Token 不寫入輸出與錯誤訊息，也不接受以命令列參數提供。正式平台的資料無法由介面刪除，測試時請使用本機模擬後端。

### 專案結構

```
config/rules.yaml        分類、去重、優先序與平台匯出設定
src/lac/parsers.py       log 解析與機敏值遮蔽
src/lac/pipeline.py      分類、去重聚合、優先序、輔助說明
src/lac/service.py       命令列、API、儀表板共用的分析進入點
src/lac/outputs.py       CSV、JSON、HTML
src/lac/store.py         SQLite 與 PostgreSQL
src/lac/migrate.py       資料庫搬遷與核對
scripts/backup_drill.sh  備份與還原演練
src/lac/bridge.py        OSS Alarm Intelligence 匯出與送出
src/lac/llm.py           選用的 Ollama 改寫
src/lac/review.py        人工判斷流程
config/learned.yaml      經核准的自動分類（初始為空）
src/lac/classifier.py    選用的 LLM API 類別建議
src/lac/evaluate.py      分類準確率評測
data/eval/labels.csv     評測用標註資料，一般題組 54 筆（虛構）
data/eval/labels_telecom.csv  電信現場題組 10 筆（虛構）
data/eval/labels_holdout.csv  規則修改後的驗證題組 10 筆（取自開放原始碼軟體的訊息）
data/eval/labels_5g.csv、labels_4g.csv  5G 與 4G 對照題組各 7 筆（取自開放原始碼軟體的訊息）
src/lac/samples.py       模擬 log 產生器（內容固定）
src/lac/api.py           FastAPI
dashboard.py             Streamlit
tests/                   pytest
```

## Tech Stack｜技術棧

| 類別 | 使用項目 |
|---|---|
| 語言 | Python 3.11 以上 |
| 資料處理 | pandas、regex（標準函式庫 `re`）、PyYAML |
| 資料庫 | SQLite（標準函式庫 `sqlite3`）；PostgreSQL 16（`psycopg` 3） |
| API | FastAPI、Uvicorn |
| 儀表板 | Streamlit；另有不需安裝的單檔 HTML 報告 |
| 測試 | pytest、pytest-cov、pytest-html；合約測試另需 Node.js 22 |
| 容器 | Docker、Docker Compose |
| CI | GitHub Actions |
| 選用 | Ollama（本機語言模型，僅改寫說明文字）；Gemini API（類別建議，以標準函式庫 `urllib` 呼叫，無額外套件） |

## Features｜功能

- 解析三類 log 來源、四種格式：syslog、網路設備 log、應用程式文字 log、應用程式 JSON log。
- 四級嚴重度分類：INFO、WARNING、ERROR、CRITICAL。
- 告警去重與聚合：同一設備、同一錯誤 300 秒內只產生一筆事件，保留次數與首末時間。
- 優先序計分與 P1–P4 分級，計分組成可檢視。
- 規則式事件說明、可能原因、建議處理，並標明為輔助分析。
- 機敏值遮蔽。
- 無法解析的行不丟棄，列於報告與 JSON。
- 輸出 CSV、JSON、單檔 HTML 報告、SQLite。
- 匯出 OSS Alarm Intelligence 匯入檔，並可用 `push` 指令送出。
- FastAPI 端點與 Streamlit 儀表板。
- 選用 Ollama 改寫前 10 筆事件的說明。
- 選用 LLM API 為規則未命中的事件提出類別建議。
- 規則無法辨識的事件列入待人工處理清單；判斷紀錄達門檻並經核准後改為自動分類。
- 以標註資料計算規則、LLM 與混合式的準確率、各類別 precision／recall 與錯誤清單。

HTML 報告（桌機寬度）：

![HTML 報告：統計與優先處理清單](docs/images/report-priority-list.png)

HTML 報告（手機寬度）：

<img src="docs/images/report-mobile.png" alt="HTML 報告手機版面" width="320">

Streamlit 儀表板（v1.1.0a3，內建模擬 log）：

![儀表板：統計與圖表](docs/images/dashboard-overview.png)

![儀表板：優先處理清單](docs/images/dashboard-priority-list.png)

### API 端點

| 端點 | 用途 |
|---|---|
| `GET /health` | 服務狀態 |
| `POST /analyze` | 上傳一個或多個 log 檔（表單欄位 `files`），回傳統計與前 10 筆事件 |
| `GET /events` | 最新一次分析的事件，可用 `level`、`priority`、`limit` 篩選 |
| `GET /events/{event_id}` | 單一事件 |
| `GET /export/alarms.csv` | 平台匯入 CSV |
| `GET /report` | HTML 報告 |

## How to Run｜執行方式

### 本機

需要 Python 3.11 以上。

```bash
python -m venv .venv
# Windows：.venv\Scripts\activate    macOS／Linux：source .venv/bin/activate
pip install -r requirements-dev.txt

# 產生模擬 log 並分析（Windows PowerShell 請把 PYTHONPATH 設定改為 $env:PYTHONPATH="src"）
export PYTHONPATH=src
python -m lac samples --out samples
python -m lac analyze samples/app.log samples/network_device.log samples/syslog.log --out out --year 2026

uvicorn lac.api:app --app-dir src --port 8000     # API 文件在 /docs
streamlit run dashboard.py                        # 儀表板
```

輸出在 `out/`：

| 檔案 | 內容 |
|---|---|
| `events.csv`、`events.json` | 去重後事件與優先序；JSON 另含統計與無法解析的行 |
| `review_queue.csv` | 待人工處理清單，含抽查事件 |
| `report.html` | 單檔報告，手機與桌機皆可開啟 |
| `lac.db` | SQLite，每次分析為一個 run |
| `alarm_export_NNN.csv`、`alarm_export_manifest.json` | OSS Alarm Intelligence 匯入檔 |

### Docker

先將 `.env.example` 複製為 `.env`，填入自訂的 `POSTGRES_PASSWORD`；未設定時服務不會啟動。連接埠只開放本機存取。以下指令已於使用者環境執行（v1.1.0a2，Docker 29.10.2、Compose 5.8.1）。

```bash
docker compose up --build
# API：http://localhost:8000/docs    儀表板：http://localhost:8501
```

備份並演練還原（在沒有分析工作時執行）：

```bash
docker compose exec db sh /scripts/backup_drill.sh
```

備份檔存於 `backups` volume，與資料庫位於同一台主機；正式使用時需另行複製到其他位置，並定期清理舊檔。

### 人工判斷

```bash
# 1. 分析後，在 out/review_queue.csv 填寫 human_category 與 reviewer
python -m lac review import --file out/review_queue.csv
# 2. 檢視各特徵的累積情況
python -m lac review status
# 3. 達到條件後核准；--mode 為 observe、enforce 或 off
python -m lac review approve --signature "<特徵>" --mode observe --by <核准人>
```

可用類別：`capacity`、`cell`、`change`、`database`、`environment`、`hardware`、`power`、`security`、`synchronization`、`transmission`、`other`。

判斷紀錄存於 `review/decisions.csv`，含設備名稱與訊息，已列入 `.gitignore`。`config/learned.yaml` 會納入版本控制，內含訊息特徵；使用真實 log 時，提交前需確認不含機敏內容。以 Excel 另存為 CSV 亦可匯入。

### 資料庫搬遷

```bash
python -m lac migrate --from out/lac.db --to postgresql://
```

目標需為空的資料庫，任一資料表已有資料即停止。

### 選用：Ollama 改寫說明

```bash
python -m lac analyze samples/*.log --ollama-model <本機模型名稱>
```

只改寫前 10 筆事件的三個說明欄位，並在 `summary_source` 標示 `ollama:<模型>`。連線失敗或回應格式不符時保留規則式說明。

### 選用：LLM API 類別建議與評測

金鑰由環境變數 `GEMINI_API_KEY` 提供，不得寫入程式碼、設定檔或指令紀錄。`evaluate --llm-model` 已於使用者環境以真實 API 執行（v1.1.0a5）；`analyze --llm-model` 只以模擬伺服器測試，對真實 API 尚未在使用者環境中執行（NOT RUN）。

```bash
python -m lac evaluate                       # 只評測規則，不需金鑰
python -m lac evaluate --llm-model           # 規則、LLM、混合式三者比較
python -m lac evaluate --labels data/eval/labels_telecom.csv --out out/telecom   # 電信現場題組
python -m lac evaluate --labels data/eval/labels_5g.csv --out out/5g             # 5G 題組
python -m lac evaluate --labels data/eval/labels_4g.csv --out out/4g             # 4G 題組
python -m lac analyze samples/*.log --llm-model
```

`--llm-model` 後可接模型名稱，省略時採用 `gemini-3.5-flash-lite`。評測結果寫入 `out/evaluation.md` 與 `out/evaluation.json`，再次執行會覆寫，需保留的結果請先另存。

## Testing｜測試

```bash
pytest                                             # 全部測試
pytest --cov=lac --cov-report=term-missing         # 覆蓋率
pytest --html=out/pytest-report.html --self-contained-html   # HTML 測試報告
```

| 測試檔 | 案例數 | 涵蓋內容 |
|---|---|---|
| `test_parsers.py` | 8 | 四種格式解析、嚴重度對應、無法解析的行、機敏值遮蔽 |
| `test_pipeline.py` | 14 | 分類、去重時間窗邊界（299／300／301 秒）、優先序計分、規則檔檢查 |
| `test_end_to_end.py` | 5 | 命令列完整流程、各輸出檔一致性、SQLite、輸出不含機敏值 |
| `test_bridge.py` | 6 | 匯出合約、5000 筆與 2 MB 拆檔、平台合約測試 |
| `test_push.py` | 26 | Token 傳送與檢查、HTTPS 限制、不跟隨重新導向、錯誤回報不含 Token、筆數核對、對平台實際程式的端對端測試 |
| `test_review.py` | 16 | 待處理清單、抽查、匯入檢查、累積門檻、觀察與自動分類、停用、5G 斷線事件 |
| `test_api.py` | 1 | API 完整流程 |
| `test_readme.py` | 2 | README 流程圖語法與圖片路徑 |
| `test_dashboard_view.py` | 3 | 儀表板欄位名稱、順序與圖表規格 |
| `test_store.py` | 17 | 儲存、篩選、失敗回復、特殊字元、搬遷核對；8 項分別對 SQLite 與 PostgreSQL 執行，1 項與資料庫種類無關 |
| `test_classifier.py` | 22 | LLM 請求、遮蔽、分批、重試、回應驗證、錯誤隔離、金鑰不外洩、評測計算（以本機模擬伺服器執行） |

合約測試 `tests/test_bridge.py::test_platform_accepts_export` 會以平台 repo 內的 `csv_parse.js`、`normalize.js`、`rca_engine.js` 實際處理匯出檔。端對端測試 `tests/test_push.py::test_log_to_platform_incidents_end_to_end` 以 `tests/platform_server.mjs` 在本機啟動平台的 Worker 程式（SQLite 取代 D1），從 log 分析到平台歸類完整執行一次。兩者執行前設定平台 repo 的本機路徑：

```bash
git clone https://github.com/alaakita-code/oss-alarm-intelligence ../oss-alarm-intelligence
OSS_ALARM_REPO=../oss-alarm-intelligence pytest tests/test_bridge.py tests/test_push.py
```

未設定 `OSS_ALARM_REPO` 時這兩項測試會略過，其餘測試不受影響。

PostgreSQL 測試需設定 `LAC_TEST_PG=postgresql://` 與 `PG*` 連線變數，未設定時略過；每項測試使用獨立 schema。

使用者環境測試結果（v1.1.0a2，Windows，未設定 `OSS_ALARM_REPO` 與 `LAC_TEST_PG`）：70 個案例中 61 個通過、9 個略過，`test_api.py` 已執行並通過。

v1.1.0a9 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO`，未設定 `LAC_TEST_PG`）：120 個案例中 111 個通過、9 個略過；略過項目與 v1.1.0a8 相同。

v1.1.0a8 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO`，未設定 `LAC_TEST_PG`）：104 個案例中 95 個通過、9 個略過；略過項目與 v1.1.0a7 相同。

使用者環境測試結果（v1.1.0a7，Windows，未設定 `OSS_ALARM_REPO` 與 `LAC_TEST_PG`）：103 個案例中 93 個通過、10 個略過。

v1.1.0a7 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO`，未設定 `LAC_TEST_PG`）：103 個案例中 94 個通過、9 個略過；略過項目與 v1.1.0a6 相同。

使用者環境測試結果（v1.1.0a6，Windows，未設定 `OSS_ALARM_REPO` 與 `LAC_TEST_PG`）：103 個案例中 93 個通過、10 個略過。

v1.1.0a6 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO`，未設定 `LAC_TEST_PG`）：103 個案例中 94 個通過、9 個略過；略過者為 8 項 PostgreSQL 測試與 `test_api.py`，相關程式未變更。

v1.1.0a5 測試結果（Python 3.13，建置環境，未設定 `LAC_TEST_PG`）：77 個案例中 68 個通過、9 個略過；略過項目與 v1.1.0a3 相同。

v1.1.0a4 測試結果（Python 3.13，建置環境，未設定 `LAC_TEST_PG`）：75 個案例中 66 個通過、9 個略過；略過項目與 v1.1.0a3 相同。

v1.1.0a3 測試結果（Python 3.13，建置環境，未設定 `LAC_TEST_PG`）：73 個案例中 64 個通過、9 個略過；略過者為 8 項 PostgreSQL 測試與 `test_api.py`。資料庫與 API 程式與 v1.1.0a2 相同。

v1.1.0a2 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO` 與 `LAC_TEST_PG`）：70 個案例中 69 個通過、1 個略過；略過原因同下。建置環境未安裝 `psycopg`，PostgreSQL 測試以 libpq 轉接程式對 PostgreSQL 16 伺服器執行，SQL 已驗證，`psycopg` 驅動本身待確認。

v1.1.0a1 測試結果（Python 3.13，建置環境，已設定 `OSS_ALARM_REPO`）：53 個案例中 52 個通過、1 個略過；略過原因同下。

v1.0.0 測試結果（Python 3.13，建置環境）：34 個案例中 33 個通過、1 個略過。略過的是 `test_api.py`，原因為建置環境未安裝 FastAPI。

覆蓋率：待確認。建置環境未安裝 pytest-cov，尚未量測；數值由 CI 的 `coverage.xml` 與終端機輸出提供。

HTML 測試報告：待確認。建置環境未安裝 pytest-html，尚未產生；CI 會產生並上傳。

### 驗證狀態

| 項目 | 狀態 | 備註 |
|---|---|---|
| 解析、分類、去重、優先序、輸出、SQLite | 已驗證 | pytest，Python 3.13 |
| 平台合約（解析、正規化、根因規則、關聯） | 已驗證 | 以平台 v1.4.3（提交 `3eea8b4`）的程式實際執行；v1.1.0a5 以前依據提交 `c7a69c3` |
| 人工判斷流程（累積、觀察、自動、停用） | 已驗證 | 以模擬資料測試；尚無實際累積的判斷紀錄 |
| 待人工處理清單於 Streamlit 儀表板顯示 | 尚未實作 | 目前提供於 HTML 報告與 CSV |
| HTML 報告版面（390 與 1280 寬度） | 已驗證 | 無頭瀏覽器，無橫向捲動 |
| `push`：Token、重新導向、錯誤回報、筆數核對 | 已驗證 | 對本機測試伺服器送出 |
| log 到平台事件的完整流程 | 已驗證 | 平台 v1.4.3 程式於本機執行；匯出 16 筆全數匯入，重送新增 0 筆，Token 錯誤時寫入 0 筆 |
| `push` 對正式平台送出 | 待確認 | 未對已部署的平台執行，以免寫入測試資料 |
| 已部署平台與 repo 是否一致 | 已確認 | 平台 v1.4.3 已於 2026-12-26 部署，依 2026-12-26 交接紀錄；平台 repo 的 `STATE.md` 尚待更新。原列為提交 `c7a69c3`，待確認 |
| FastAPI 服務與 `tests/test_api.py` | 已驗證 | 使用者環境，v1.1.0a2；測試通過，容器內 `/analyze`、`/events` 回應正常 |
| Streamlit 儀表板 | 已驗證 | 使用者環境，v1.1.0a3，桌機寬度；手機寬度待確認 |
| Docker 映像與 docker compose | 已驗證 | 使用者環境，v1.1.0a2；三項服務啟動，api 與 db 健康檢查通過 |
| GitHub Actions 工作流程 | 已驗證 | v1.1.0a3 首次執行，test（3.11、3.13）與 docker 三項工作成功；v1.1.0a4 更新 actions 版本後亦成功；v1.1.0a6（提交 `f09cc0f`）與 v1.1.0a7（提交 `38e6b33`）三項工作成功 |
| 覆蓋率與 HTML 測試報告 | 待確認 | 建置環境未安裝 pytest-cov 與 pytest-html |
| Ollama 改寫說明 | 待確認 | 未連線實測；失敗時的保留行為為程式設計，未以實際模型驗證 |
| PostgreSQL：SQL、交易、搬遷核對 | 已驗證 | PostgreSQL 16，經 libpq 轉接程式執行 |
| PostgreSQL：`psycopg` 驅動 | 已驗證 | 使用者環境，v1.1.0a2；API 寫入後重啟，資料仍可查詢。GitHub Actions 的搬遷步驟亦通過；`test_store.py` 於 CI 的通過筆數待確認 |
| 備份與還原演練腳本 | 已驗證 | 建置環境與使用者環境容器內皆通過 |
| `docker-compose.yml` 語法 | 已驗證 | 實際啟動亦已驗證，見上列 |
| LLM 類別建議：請求、重試、驗證、錯誤隔離 | 已驗證 | 以本機模擬伺服器執行 |
| 真實 Gemini API：`evaluate` | 已驗證 | 使用者環境，v1.1.0a5；54 筆全部取得回覆 |
| 真實 Gemini API：`analyze` | 待確認 | 尚未在使用者環境中執行（NOT RUN） |
| LLM 準確率 | 暫定 | 已量測，見 Results；其餘 45 筆標註尚未人工覆核 |
| Python 3.11、3.12 | 3.11 已驗證；3.12 待確認 | 3.11 與 3.13 由 GitHub Actions 執行 |

## CI/CD

工作流程檔：`.github/workflows/ci.yml`，於推送到 `main` 與每個 pull request 時執行。

| 步驟 | 內容 |
|---|---|
| 測試矩陣 | Python 3.11 與 3.13 |
| 合約測試 | 另外取出 `alaakita-code/oss-alarm-intelligence`，以其程式驗證匯出檔，並執行 log 到平台事件的端對端測試 |
| 測試與覆蓋率 | `pytest --cov=lac`，產生 `coverage.xml` 與 `pytest-report.html` |
| 資料庫搬遷 | 將範例分析的 SQLite 搬到 PostgreSQL 並核對 |
| Docker（獨立工作） | 建置並啟動全部服務、經 API 分析範例、重啟後確認資料仍在、執行備份還原演練 |
| 規則評測 | 對五組標註資料執行 `python -m lac evaluate`，不使用金鑰 |
| 範例分析 | 產生模擬 log 並執行完整分析 |
| 產出物 | 上傳 `out/`（事件 CSV／JSON、HTML 報告、平台匯入檔、測試報告、覆蓋率） |

本專案沒有部署步驟（CD）：交付形式為命令列工具與容器映像定義，未設定自動發布。

工作流程已於 2026-12-26 首次執行，三項工作皆成功；執行徽章位於本文件頂端。

## Results｜成果

以內建模擬 log 量測（三個檔案，96 行）：

| 指標 | 數值 |
|---|---|
| 支援的 log 格式 | 4 種（syslog、網路設備、應用程式文字、應用程式 JSON） |
| 事件規則 | 11 條（v1.1.0a9 新增核心介面中斷、數量上限 2 條），涵蓋 8 個類別（傳輸、電力、硬體、小區、資料庫、資安、容量、組態變更） |
| 解析成功 | 96 行中 94 行；其餘 2 行為刻意放入的損毀行，均列入報告 |
| 去重效果 | 94 行聚合為 23 筆事件，需檢視的項目減少約 76% |
| 單一事件最大聚合數 | 20 行併為 1 筆（登入失敗） |
| 優先級分布 | P1 3 筆、P2 4 筆、P3 8 筆、P4 8 筆 |
| 平台匯入 | 匯出 16 筆，平台正規化程式全數接受，0 筆錯誤 |
| 平台根因命中 | 4 條平台規則命中（R-TX-001、R-PWR-001、R-HW-001、R-CELL-001） |
| 平台關聯 | TPE-A03 的 5 筆事件併為 1 個 Incident，根因判定為傳輸中斷 |
| 自動化測試 | v1.1.0a6：103 個案例；94 個通過，9 個於建置環境略過（v1.0.0 為 34 個案例） |
| 破壞測試 | 2 項（規則文字改名、去重時間窗改為 1 秒）均被測試攔下 |
| 機敏值 | 模擬 log 中 2 處機敏值，在 6 個輸出檔（含資料庫）中出現 0 次 |

### 分類準確率（v1.1.0a5 量測，v1.1.0a6 記錄）

| 方法 | 正確 | 準確率 | 95% 信賴區間 | 只計主要類別 |
|---|---:|---:|---|---|
| 規則 | 22／54 | 40.7% | 28.7%–54.0% | 38.9% |
| LLM | 48／54 | 88.9% | 77.8%–94.8% | 待確認 |
| 混合式（規則優先，未命中採 LLM） | 49／54 | 90.7% | 80.1%–96.0% | 待確認 |

模型為 `gemini-3.5-flash-lite`，於使用者環境執行，54 筆全部取得回覆。信賴區間採 Wilson 法。數值為暫定，解讀時需注意：

- 54 筆標註中 9 筆已人工覆核，其餘 45 筆未經人工覆核；其中 L25、L28、L44、L46、L50 已依類別定義判定，標註不變。
- 量測時的類別清單不含 v1.1.0a7 新增的「同步」，之後重新執行 LLM 的結果不可直接與本表比較。
- 混合式與 LLM 只差 1 筆，不足以判定何者較準。混合式的差別在於 54 筆中有 16 筆由規則直接判定（15 筆正確），不需送往外部服務，結果也固定。
- LLM 的「只計主要類別」數值保存在原始評測檔，尚未併入本文件。

#### 混合式的 5 筆錯誤

| id | 訊息 | 標註 | 判斷來源 | 標註覆核 | 分析 |
|---|---|---|---|---|---|
| L16 | RRU not responding on CPRI port 2 | hardware，並接受 environment、other | LLM | 已覆核 | 三個可接受類別皆未選中，屬 LLM 判斷錯誤 |
| L28 | FATAL: remaining connection slots are reserved for superuser | database | LLM | 未覆核 | 資料庫連線數用盡，現象同時接近 capacity；v1.1.0a7 依類別定義（資料庫連線）維持 database |
| L50 | System clock has been updated | other | LLM | 未覆核 | 可視為正常訊息或系統設定變動；v1.1.0a7 依類別定義維持 other |
| L52 | power saving feature activated on cell 3 | other | LLM | 已覆核 | 標註備註已載明有歧義（正常訊息、變更或小區） |
| L54 | user feedback form submitted: great board design failed to load image | other | 規則 | 未覆核 | 規則 `E-HW-001` 的 `board.*(fault\|fail)` 跨字比對到「board design failed」，誤判為 hardware |

LLM 對前四筆實際選擇的類別待確認，需由原始評測檔取得。標註只依訊息現象覆核，不以 LLM 的答案為依據；若覆核後調整標註，新舊數值並列。L54 的規則未修改：依測試題調整規則會使評測失去意義，處理方式見 Future Improvements。

### 規則修改前後（v1.1.0a9）

依 5G 與 4G 對照題組的缺口修改規則，並以另一組未用於修改的訊息驗證。

| 題組 | 用途 | 修改前 | 修改後 |
|---|---|---:|---:|
| 5G | 規則修改的依據 | 1／7 | 7／7 |
| 4G | 規則修改的依據 | 3／7 | 7／7 |
| 驗證題組 | 未用於修改 | 6／10 | 9／10 |
| 一般題組 | 確認未受影響 | 22／54 | 22／54 |
| 電信現場題組 | 確認未受影響 | 1／10 | 1／10 |

5G 與 4G 題組的 7／7 不可視為準確率，因規則依其內容修改。驗證題組中 6 筆異常訊息由 2 筆正確增為 5 筆，4 筆正常訊息維持不誤判；題數少，且與修改依據取自相同軟體，僅供參考。未命中的 1 筆為「Failed to initiate S1 connection」，保留為已知缺口。標註為草稿，尚未人工覆核。

「基地台與核心網斷線」在 Open5GS 記為 INFO；新規則將其提高為 CRITICAL，避免被當成一般訊息略過。

### 5G 與 4G 對照題組（v1.1.0a8）

訊息取自開放原始碼電信軟體的程式碼：Open5GS（5G 核心網與 4G 核心網，提交 `eb17109`）及 srsRAN 4G（4G 基地台，提交 `9d2aac7`）。訊息文字與原始碼一致，位址等變數為填入的示範值；並非商用網路或設備商的 log。各筆出處記於標註檔的 `label_note`。

| 題組 | 規則正確 | 準確率 | LLM、混合式 |
|---|---:|---:|---|
| 5G | 1／7 | 14.3% | 待確認（NOT RUN） |
| 4G | 3／7 | 42.9% | 待確認（NOT RUN） |

| 狀況 | 5G 訊息 | 4G 訊息 | 標註 | 規則：5G | 規則：4G |
|---|---|---|---|---|---|
| 基地台與核心網斷線 | gNB-N2[…] connection refused!!! | eNB-S1[…] connection refused!!! | transmission，並接受 cell | 未命中 | 未命中 |
| 使用者面設備無心跳 | No Heartbeat from UPF … | No Heartbeat from SGW-U … | transmission | 未命中 | 未命中 |
| 基地台數量達上限 | NG-Setup failure: configured gNB limit reached | S1-Setup failure: configured eNB limit reached | capacity | 未命中 | 誤判為 cell |
| PLMN 設定不符 | NG-Setup failure: no advertised PLMN is supported | S1-Setup failure: no advertised PLMN is served | cell | 未命中 | 正確 |
| TAC 設定不符 | NG-Setup failure: no advertised TAI matches amf.tai | S1-Setup failure: no advertised TAI matches mme.tai | cell | 未命中 | 正確 |
| 用戶認證失敗 | Authentication failure(MAC failure) | Authentication failure(MAC failure) | security | 正確 | 正確 |
| 5G 獨有：切片設定不符 | NG-Setup failure: no advertised S-NSSAI matches amf.plmn_support | — | cell | 未命中 | — |
| 4G 基地台：用戶數達上限 | — | Maximum number of connected UEs 64 connected to the eNB. Ignoring PRACH | capacity | — | 未命中 |

規則 `E-CELL-001` 含 4G 介面名稱 `S1`，沒有對應的 5G 介面名稱 `NG`，因此相同的接入失敗在 4G 可辨識、在 5G 未命中。樣本各僅 7 筆，標註為草稿、尚未人工覆核；設定不符類的狀況沿用 L23（S1 建立失敗）的標註方式歸為 cell。v1.1.0a8 未修改規則；修改結果見上一節。

### 電信現場題組（v1.1.0a7）

以常見現場狀況編寫的 10 筆題目，與上述 54 筆分開計分。狀況與類別經人工確認，log 文字為擬稿，非實際設備輸出。

| 方法 | 正確 | 準確率 | 狀態 |
|---|---:|---:|---|
| 規則 | 1／10 | 10.0% | 已量測 |
| LLM | — | — | 待確認（NOT RUN） |
| 混合式 | — | — | 待確認（NOT RUN） |

| id | 現場狀況 | 標註 | 規則判定 |
|---|---|---|---|
| T01 | 停電，改用電池供電 | power | 未命中 |
| T02 | 光纖被挖斷，整站斷線 | transmission | 未命中 |
| T03 | 大雨造成微波訊號變弱 | transmission | 未命中 |
| T04 | 機房冷氣故障，溫度升高 | environment | 未命中（此類別無規則） |
| T05 | 活動人潮造成網路壅塞 | capacity | 未命中 |
| T06 | 單一方向沒有訊號 | cell | 未命中 |
| T07 | 板卡故障燈亮，重開無效 | hardware | 正確 |
| T08 | 夜間調整參數完成 | change | 未命中 |
| T09 | 未申請施工而機房門開啟 | environment | 未命中（此類別無規則） |
| T10 | GPS 同步源遺失 | synchronization，並接受 hardware、environment | 未命中（此類別無規則） |

規則對這些寫法幾乎沒有涵蓋，未命中的事件在正式流程中標為 unclassified，不會被歸入錯誤類別。樣本僅 10 筆，且題目用於找出缺口，不代表真實 log 的命中率。

### 分類準確率（v1.1.0a5，LLM 執行前的紀錄）

| 方法 | 正確 | 準確率 | 只計主要類別 | 狀態 |
|---|---|---|---|---|
| 規則 | 22／54 | 40.7% | 38.9% | 暫定；有歧義的 9 筆已人工覆核，其餘 45 筆為草稿 |
| LLM | — | — | — | 待確認（NOT RUN） |
| 混合式（規則優先，未命中採 LLM） | — | — | — | 待確認（NOT RUN） |

告警描述的是現象，同一現象可能有多種成因。標註以 `also_accept` 記錄其他合理類別，並同時列出放寬與嚴格兩種準確率。v1.1.0a5 新增「環境」類別，目前沒有對應規則。

與 v1.1.0a1 的差異：分類規則未變；增加的 1 筆來自 RRU 無回應的標註改為可接受多個類別。

### 分類準確率（v1.1.0a1，歷史紀錄）

| 方法 | 正確 | 準確率 | 狀態 |
|---|---|---|---|
| 規則 | 21／54 | 38.9% | 暫定；標註為草稿，已人工覆核 0 筆 |
| LLM | — | — | 待確認（NOT RUN） |
| 混合式（規則優先，未命中採 LLM） | — | — | 待確認（NOT RUN） |

評測資料刻意納入規則未涵蓋的寫法，用於量測規則的缺口，不代表真實 log 的分布。未回覆的筆數計為錯誤。

以上數值來自虛構的模擬資料，用於說明工具行為，不代表任何實際環境的效益。

## Future Improvements｜後續改進

| 項目 | 說明 |
|---|---|
| PostgreSQL | 已於 v1.1.0a2 實作。原記載：原始規劃為 SQLite／PostgreSQL，目前只實作 SQLite。資料存取集中在 `src/lac/store.py`，擴充時只需改這一個檔案，並以 Docker Compose 的 PostgreSQL 服務驗證 |
| 電信現場規則 | 電池供電、光訊號中斷、微波衰減、扇區停止服務、參數變更等寫法目前無規則（見電信現場題組），以評測資料以外的樣本撰寫 |
| 人工判斷門檻 | 累積實際判斷紀錄後，檢討 20 筆、95% 等初始值是否合適 |
| 儀表板顯示待人工處理清單 | 目前僅 HTML 報告與 CSV 提供 |
| 5G 介面規則 | 已於 v1.1.0a9 實作。原記載：`E-CELL-001` 只涵蓋 4G 的 S1，需補上 5G 的 NG、N2 介面；並區分「達設定上限」與「接入失敗」。以評測資料以外的樣本撰寫 |
| 開放原始碼 log 格式 | 目前只取訊息文字評測；完整 log 行的解析尚未支援，可用 Open5GS 實際執行產生的 log 驗證 |
| 同步類規則 | v1.1.0a7 新增「同步」類別，目前無規則 |
| 環境類規則 | 溫度、濕度、淹水等告警目前無規則；新增時需以評測資料以外的樣本撰寫，避免規則遷就測試題 |
| 硬體規則誤判 | `E-HW-001` 的 `board.*(fault\|fail)` 允許中間夾雜任意文字；收斂時需以評測資料以外的樣本撰寫與驗證 |
| 規則單一來源 | 事件規則的 `canonical` 與平台 `rca_rules.yaml` 目前靠合約測試保持一致；可改由同一份規則檔產生兩邊設定 |
| 即時接收 | 目前為檔案批次分析；可加入 syslog UDP／TCP 接收與增量去重 |
| 去重跨批次 | 去重狀態目前只在單次分析內；可把開啟中的事件存入資料庫，跨批次延續時間窗 |
| 站點對照表 | 站點代碼目前由 host 命名規則推導；可改讀設備清單對照表 |
| 規則維護介面 | 提供規則檔的檢查與試跑畫面，降低新增規則的門檻 |
| 測試用戶端套件 | `starlette.testclient` 已提示 `httpx` 將由 `httpx2` 取代，待相依套件穩定後更換 |
| 覆蓋率門檻 | 取得首次覆蓋率數值後，在 CI 設定最低門檻 |
| 語言模型評估 | 類別建議的評測已於 v1.1.0a1 建立（`evaluate.py`）；說明文字的評估尚未進行。原規劃：建立固定案例集，比對 Ollama 改寫說明與規則式說明的正確性後再決定是否預設啟用 |

### 與原始規劃的差異

| 規劃項目 | 現況 | 原因 |
|---|---|---|
| SQLite／PostgreSQL | v1.1.0a2 起兩者皆支援；v1.0.0 只實作 SQLite | 建置環境無法安裝 PostgreSQL 驅動，無法驗證；未驗證的程式不納入。資料存取集中在 `src/lac/store.py`，日後擴充只需改這一個檔案 |
| 小型 LLM 摘要 | 預設為規則式說明，Ollama 為選用 | 不需金鑰與網路即可完整執行；語言模型不參與任何判定 |
| 簡單儀表板 | 靜態 `report.html` 與 Streamlit 兩種 | 靜態報告不需安裝即可檢視 |

## 資料來源

範例 log 由 `src/lac/samples.py` 產生，主機名稱、位址與訊息皆為虛構，不含任何真實環境資料。

`data/eval/labels_5g.csv` 與 `labels_4g.csv` 引用 [Open5GS](https://github.com/open5gs/open5gs) 與 [srsRAN 4G](https://github.com/srsran/srsRAN_4G) 原始碼中的個別訊息文字，兩者皆採 GNU AGPL v3；本專案未納入其程式碼。
