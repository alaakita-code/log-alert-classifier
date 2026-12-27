# log-alert-classifier

[![CI](https://github.com/alaakita-code/log-alert-classifier/actions/workflows/ci.yml/badge.svg)](https://github.com/alaakita-code/log-alert-classifier/actions/workflows/ci.yml)

Log 解析、嚴重度分類、告警去重與優先序工具，並可把結果匯出給 OSS Alarm Intelligence 做站點關聯與 Incident 管理。

*Parses syslog, application and network-device logs, classifies severity, de-duplicates repeated alerts into events, ranks them by priority, and exports the result as CSV, JSON, an HTML report, and an alarm file that the OSS Alarm Intelligence platform can import.*


## Problem Statement｜解決的問題

維運值班時，同一個故障會在設備與系統 log 中重複出現數十次，並夾雜大量一般訊息。人員需要逐行閱讀才能判斷先處理哪一項，容易延誤影響範圍最大的故障。

本工具把原始 log 整理成「去重後、已排序」的事件清單：

- 同一設備、同一小區、同一無線單元、同一錯誤在 5 分鐘內只產生一筆事件；不同小區、RRU 與載波各自獨立。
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
  K --> E[evidence.md／evidence.json<br>evidence.py]
  E -.->|"人工或 AI 分析後的回答"| EC[核對行號<br>check_answer]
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
| 解析 | regex 解析 syslog（RFC 3164，含或不含 PRI）、網路設備 log（`%FAC-SEV-MNEMONIC`）、應用程式文字 log；JSON 行以結構化方式解析；設備告警列表（文字匯出檔）依表頭時區與提示字元補上時間與設備。取出 timestamp、host、severity、message、error code |
| 分類 | 來源嚴重度對應為 INFO、WARNING、ERROR、CRITICAL；`config/rules.yaml` 的事件規則只會把嚴重度往上調 |
| 去重聚合 | 同一 host、同一小區、同一無線單元或載波、同一錯誤（錯誤碼，無錯誤碼時用規則編號或訊息特徵），自首筆起算 300 秒內只產生一筆事件 |
| 優先序 | 分數＝嚴重度＋頻率＋影響範圍，三個組成都保留在輸出中 |
| 輔助說明 | 依規則檔產生事件說明、可能原因、建議處理 |
| 機敏值遮蔽 | 訊息中的 password、token、secret、api_key、community、Bearer 值（含 `access_token`、`client_secret`、JSON 欄位、連線字串密碼與常見金鑰格式）在解析時即換成 `****`。`password is …` 這類自然語句不在遮蔽範圍 |

計分方式、資料庫與 LLM 類別建議的設計細節見 [docs/design.md](docs/design.md)。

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
| 重複匯入 | 相同 log 重新分析會得到相同的三個鍵值欄位，平台的重複檢查可辨識。描述含小區（例如 `cell 3`）、無線單元（例如 `RRU-1`）與聚合次數（例如 `x12`），同一份 log 後續增加內容而使次數改變時，該事件會視為新告警。v1.1.0a12 起加入小區、v1.1.0a14 起加入無線單元，較早匯出而含有這些資訊的告警重新匯入時也會視為新告警 |

匯入方式二選一：

1. 在平台的「匯入」頁上傳 `alarm_export_001.csv`。
2. 以命令列送出。先設定環境變數 `OSS_INGEST_TOKEN`，輸入內容不會顯示，也不會留在指令紀錄：

```powershell
# Windows PowerShell
$env:OSS_INGEST_TOKEN = [System.Net.NetworkCredential]::new("", (Read-Host "Token" -AsSecureString)).Password
```

```bash
# macOS／Linux
read -rs OSS_INGEST_TOKEN && export OSS_INGEST_TOKEN
```

```bash
python -m lac push --url https://<平台網域>/api/alarms/import --file out/alarm_export_001.csv
```

Token 不寫入輸出與錯誤訊息，也不接受以命令列參數提供。各種錯誤情況的處理見 [docs/design.md](docs/design.md)。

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
src/lac/alarm_listing.py 設備告警列表解析
src/lac/outage.py        站台失連前後的異常查看
src/lac/evidence.py      證據包與回答行號核對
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
docs/                    設計細節、評測紀錄、測試與驗證紀錄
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

- 解析四類 log 來源、五種格式：syslog、網路設備 log、應用程式文字 log、應用程式 JSON log、設備告警列表。
- 站台失連查看：貼上 Log 與失連時間，列出前後的異常，標示高溫、冷氣、風扇、斷電、電池與重啟。
- 四級嚴重度分類：INFO、WARNING、ERROR、CRITICAL。
- 告警去重與聚合：同一設備、同一小區、同一無線單元、同一錯誤 300 秒內只產生一筆事件，保留次數與首末時間。
- 優先序計分與 P1–P4 分級，計分組成可檢視。
- 規則式事件說明、可能原因、建議處理，並標明為輔助分析。
- 機敏值遮蔽。
- 無法解析的行不丟棄，列於報告與 JSON。
- 輸出 CSV、JSON、單檔 HTML 報告、SQLite。
- 證據包：時間軸與最早錯誤的前後文，全部附檔名與行號；可核對回答引用的行號是否存在。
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

匯入 OSS Alarm Intelligence 後的事件（截圖為平台 v1.4.4 本機執行，模擬資料；正式網站於 2026-12-26 匯入同一批資料，歸類結果相同）：同站點的傳輸中斷、小區離線與登入失敗共 5 筆歸為一個事件，根因候選為傳輸中斷。

![平台事件：TPE-A03 的 5 筆告警歸為一個事件](docs/images/platform-incident.png)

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
| `evidence.md`、`evidence.json` | 證據包，以及可引用的行號清單 |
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

### 站台失連查看

儀表板選「站台失連」，內建三個模擬案例（機櫃風扇故障、冷氣故障、停電後電池耗盡），也可自行貼上 Log 並輸入失連時間，依時間列出前後的異常。命令列用法：

```bash
python -m lac outage site.log --at "2026-12-27 17:00" --hours 24
```

```text
12/27 14:00  Cabinet fan failure（風扇）  SITE001 L2
12/27 16:00  BBU overheating（高溫）  SITE001 L4
12/27 17:00  ── 失連 ──
12/27 19:30  Unit restarted（重啟）  SITE001 L6
```

僅列出紀錄，不判定原因，也不區分站台環境；現場環境類型多，案例僅為示例。設備訊息保留原文，旁邊附中文標記。標記字樣位於 `config/rules.yaml` 的 `outage_marks`；目前以模擬資料驗證，未標記的警告以上紀錄仍會列出。

### 證據包與行號核對

`analyze` 會一併產生 `out/evidence.md`。將其交由人工或 AI 分析，回答存成 `answer.md` 後核對：

```bash
python -m lac check answer.md --evidence out/evidence.json
```

| 結束碼 | 意義 |
|---|---|
| 0 | 每條假設都有證據包內的行號與驗證指令，或回答為「證據不足」 |
| 1 | 行號不存在、缺檔名、缺行號或缺驗證指令 |
| 2 | 檔案無法讀取 |

核對通過只表示行號存在，不表示推論正確。證據包已遮蔽機敏值並將 IPv4 與 MAC 換成代號，但**保留設備名稱與檔名**，提供給外部服務前需自行確認。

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

### 目前結果（v1.1.0a16，共 282 個案例）

| 環境 | 通過 | 略過 | 失敗 |
|---|---:|---:|---:|
| 建置環境（Linux，Python 3.11、3.12、3.13，含 PostgreSQL 16 與平台 repo） | 282 | 0 | 0 |
| 使用者環境（Windows，Node.js 22，含平台 repo；PostgreSQL 未啟用），v1.1.0a12 | 180 | 8 | 0 |
| 使用者環境（Windows，Node.js 22，含平台 repo；PostgreSQL 未啟用），v1.1.0a14 | 226 | 8 | 0 |
| 使用者環境（Windows；PostgreSQL 未啟用），v1.1.0a15 | 239 | 8 | 0 |
| GitHub Actions（Python 3.11、3.13，含 PostgreSQL 與平台 repo；Docker 工作另行通過），v1.1.0a14 | 234 | 0 | 0 |
| GitHub Actions（Python 3.11、3.13；Docker 工作另行通過），v1.1.0a15 | 247 | 0 | 0 |
| 使用者環境（Windows；PostgreSQL 未啟用），v1.1.0a16 | 274 | 8 | 0 |

v1.1.0a16 之後的結果由 GitHub Actions 記錄，不再逐版列入本表。

略過的項目需要額外環境，不影響其他測試：

| 測試 | 啟用方式 |
|---|---|
| 平台銜接，5 項 | 設定 `OSS_ALARM_REPO` 為平台 repo 的本機路徑，並安裝 Node.js 22 |
| PostgreSQL，8 項 | 設定 `LAC_TEST_PG=postgresql://` 與 `PG*` 連線變數 |
| `test_api.py`，1 項 | 安裝 `requirements-dev.txt` |

```bash
# 啟用平台銜接測試
git clone https://github.com/alaakita-code/oss-alarm-intelligence ../oss-alarm-intelligence
OSS_ALARM_REPO=../oss-alarm-intelligence pytest tests/test_bridge.py tests/test_push.py
```

平台銜接測試使用平台 repo 的實際程式：一項驗證匯出檔的解析、正規化與根因規則；其餘四項以 `tests/platform_server.mjs` 在本機啟動平台（SQLite 取代 D1），從 log 分析執行到事件歸類。

### 測試內容

| 測試檔 | 案例數 | 涵蓋內容 |
|---|---|---|
| `test_parsers.py` | 28 | 四種格式解析、嚴重度對應、無法解析的行、機敏值遮蔽 |
| `test_pipeline.py` | 14 | 分類、去重時間窗邊界（299／300／301 秒）、優先序計分、規則檔檢查 |
| `test_end_to_end.py` | 5 | 命令列完整流程、各輸出檔一致性、SQLite、輸出不含機敏值 |
| `test_cells.py` | 50 | 3GPP、設備商與開放原始碼軟體的小區寫法、不同站點的相同編號、不同小區獨立、同小區去重、不誤認其他數字、既有判斷特徵不變 |
| `test_units.py` | 23 | RRU、RRH、RMOD 與載波各自獨立、同單元去重、不誤認溫度與電壓等數值 |
| `test_outage.py` | 35 | 站台失連前後的異常、時間範圍、標記字樣、解除訊息、相同訊息合併、模擬案例、儀表板貼上 |
| `test_alarm_listing.py` | 13 | 告警列表解析、嚴重度、表頭時區、設備名稱來源、重複匯出不累加、終端機顏色碼、其他內容仍列為無法解析 |
| `test_evidence.py` | 17 | 根因切片、行號可回溯原始行、遮蔽與位址代號、格式跳脫、回答核對、命令列流程 |
| `test_bridge.py` | 6 | 匯出合約、5000 筆與 2 MB 拆檔、平台合約測試 |
| `test_push.py` | 30 | Token 傳送與檢查、HTTPS 限制、不跟隨重新導向、錯誤回報不含 Token、筆數核對、對平台實際程式的端對端測試 |
| `test_review.py` | 16 | 待處理清單、抽查、匯入檢查、累積門檻、觀察與自動分類、停用、5G 斷線事件 |
| `test_api.py` | 1 | API 完整流程 |
| `test_readme.py` | 2 | README 流程圖語法與圖片路徑 |
| `test_dashboard_view.py` | 3 | 儀表板欄位名稱、順序與圖表規格 |
| `test_store.py` | 17 | 儲存、篩選、失敗回復、特殊字元、搬遷核對；8 項分別對 SQLite 與 PostgreSQL 執行，1 項與資料庫種類無關 |
| `test_classifier.py` | 22 | LLM 請求、遮蔽、分批、重試、回應驗證、錯誤隔離、金鑰不外洩、評測計算（以本機模擬伺服器執行） |

### 尚未驗證的項目

| 項目 | 狀態 |
|---|---|
| 以真實 Gemini API 執行 `analyze` | 尚未在使用者環境中執行（NOT RUN） |
| 人工判斷的累積門檻 | 尚無實際累積資料可校正 |
| Ollama 改寫說明 | 未以實際模型執行 |
| 儀表板手機寬度 | 待確認 |
| 以真實 log 與真實 AI 回答使用證據包 | 尚未在使用者環境中執行（NOT RUN） |

## CI/CD

工作流程檔：`.github/workflows/ci.yml`，於推送到 `main`、`feat/**` 分支與每個 pull request 時執行。

```text
推送 feat/** ─▶ test（Linux）┐
              ├ windows      ├─ 全部通過 ─▶ open-pr 建立 PR ─▶ 人員檢視並合併
              ├ docker       │
              └ content      ┘  任一失敗則不建立 PR
```

PR 標題與說明取自最後一筆提交訊息。首次使用須在 repo 的 Settings → Actions → General 勾選「Allow GitHub Actions to create and approve pull requests」。合併不自動執行。

| 步驟 | 內容 |
|---|---|
| 測試矩陣 | Linux 的 Python 3.11 與 3.13；Windows 的 Python 3.13（不含 PostgreSQL 測試） |
| 內容檢查 | `scripts/check_branch.sh`：AI 署名、過程紀錄檔、本機路徑與金鑰 |
| 合約測試 | 另外取出 `alaakita-code/oss-alarm-intelligence`，以其程式驗證匯出檔，並執行 log 到平台事件的端對端測試 |
| 測試與覆蓋率 | `pytest --cov=lac`，產生 `coverage.xml` 與 `pytest-report.html` |
| 資料庫搬遷 | 將範例分析的 SQLite 搬到 PostgreSQL 並核對 |
| Docker（獨立工作） | 建置並啟動全部服務、經 API 分析範例、重啟後確認資料仍在、執行備份還原演練 |
| 規則評測 | 對五組標註資料執行 `python -m lac evaluate`，不使用金鑰 |
| 範例分析 | 產生模擬 log 並執行完整分析 |
| 產出物 | 上傳 `out/`（事件 CSV／JSON、HTML 報告、平台匯入檔、測試報告、覆蓋率） |

本專案沒有部署步驟（CD）：交付形式為命令列工具與容器映像定義，未設定自動發布。

最新執行狀態見本文件頂端的徽章。

## Results｜成果

以內建模擬 log 量測（三個檔案，96 行）：

| 指標 | 數值 |
|---|---|
| 支援的 log 格式 | 5 種（syslog、網路設備、應用程式文字、應用程式 JSON、設備告警列表） |
| 事件規則 | 11 條，涵蓋 8 個類別（傳輸、電力、硬體、小區、資料庫、資安、容量、組態變更） |
| 解析成功 | 96 行中 94 行；其餘 2 行為刻意放入的損毀行，均列入報告 |
| 去重效果 | 94 行聚合為 23 筆事件，需檢視的項目減少約 76% |
| 單一事件最大聚合數 | 20 行併為 1 筆（登入失敗） |
| 優先級分布 | P1 3 筆、P2 4 筆、P3 8 筆、P4 8 筆 |
| 平台匯入 | 正式網站：送出 16 筆，匯入 16 筆，0 筆錯誤（2026-12-26） |
| 平台根因命中 | 4 條平台規則命中（R-TX-001、R-PWR-001、R-HW-001、R-CELL-001） |
| 平台關聯 | 正式網站：TPE-A03 的 5 筆告警併為 1 個事件，根因候選為傳輸中斷，與本機結果一致 |
| 破壞測試 | 20 項（不移除終端機控制碼、忽略表頭時區、重複匯出累加次數、忽略提示字元、不同告警物件合併、單元不列入鍵值、事件編號不含單元、平台描述不含單元、不保留上層設備、不支援階層式物件名稱、小區不列入鍵值、事件編號不含小區、平台描述不含小區、規則文字改名、去重時間窗改為 1 秒、切片不分種類、不核對行號、末行號不更新、取消連線字串遮蔽、證據包不遮蔽）均被測試攔下 |
| 機敏值 | 模擬 log 中 2 處機敏值，在 9 個輸出檔（含資料庫）中出現 0 次 |
| 證據包 | 模擬大量連鎖錯誤：50,000 行整理為 85 行，注入的根因有列入，分析加輸出約 1.6 秒 |

### 分類準確率

| 題組 | 筆數 | 規則 | LLM | 混合式 |
|---|---:|---:|---:|---:|
| 一般題組 | 54 | 40.7% | 88.9% | 90.7% |
| 電信現場題組 | 10 | 1／10 | 未執行 | 未執行 |
| 5G 與 4G 驗證題組 | 10 | 9／10 | 未執行 | 未執行 |

「混合式」為規則優先，規則無法辨識時採用 LLM（`gemini-3.5-flash-lite`）。

- **數值為暫定**：一般題組僅 9 筆標註經人工覆核；混合式的 95% 信賴區間為 80.1%–96.0%。
- **混合式與 LLM 只差 1 筆**，不足以判定何者較準；混合式的差別在於規則可判定者不需送往外部服務，結果也固定。
- **5G 與 4G**：原規則只含 4G 介面名稱 `S1`，相同故障在 5G 無法辨識。補上規則後，未用於修改的驗證題組由 6／10 增為 9／10。
- **電信現場題組**用於找出規則缺口，目前規則涵蓋不足；無法辨識者列入人工處理，不猜測類別。

題目為虛構或取自開放原始碼軟體的訊息，不代表真實環境的命中率。各題組內容、錯誤分析與歷次結果見 [docs/evaluation.md](docs/evaluation.md)。

## Future Improvements｜後續改進

| 項目 | 說明 |
|---|---|
| 電信現場規則 | 電池供電、光訊號中斷、微波衰減、扇區停止服務、參數變更等寫法目前無規則（見電信現場題組），以評測資料以外的樣本撰寫 |
| 人工判斷門檻 | 累積實際判斷紀錄後，檢討 20 筆、95% 等初始值是否合適 |
| 儀表板顯示待人工處理清單 | 目前僅 HTML 報告與 CSV 提供 |
| 告警列表的格式 | 實際指令與輸出格式以各企業的產品為準；格式不同時列入無法解析，需另行調整 |
| 告警列表的其他形式 | 不含時間的列表與歷史紀錄尚未支援 |
| 多檔案匯入 | 不同資料夾的同名檔案一次匯入時僅保留最後一個；同一筆告警跨檔案重複出現時次數會累加；連線失敗的設備不會另外提示。尚未處理，目前應分次匯入 |
| 開放原始碼 log 格式 | 目前只取訊息文字評測；完整 log 行的解析尚未支援，可用 Open5GS 實際執行產生的 log 驗證 |
| 小區編號寫法 | `cell_id_patterns` 依公開文件撰寫，尚未以真實 log 驗證；扇區（sector）未獨立，因磁碟訊息也使用該字 |
| 無線單元的寫法 | 支援 3GPP 物件名稱、`RMOD` 與 RRU／RRH 文字；其他寫法於 `unit_id_patterns` 新增 |
| 其他硬體物件 | 天線、光纖鏈路、電源模組等不同物件目前仍會併為同一事件，需先確認哪些應視為獨立 |
| 人工判斷筆數的計算 | 不同小區各計一筆，單一故障影響多個小區時筆數會較快累積；取得實際紀錄後檢討門檻 |
| 同步類規則 | v1.1.0a7 新增「同步」類別，目前無規則 |
| 環境類規則 | 溫度、濕度、淹水等告警目前無規則；新增時需以評測資料以外的樣本撰寫，避免規則遷就測試題 |
| 硬體規則誤判 | `E-HW-001` 的 `board.*(fault\|fail)` 允許中間夾雜任意文字；收斂時需以評測資料以外的樣本撰寫與驗證 |
| 規則單一來源 | 事件規則的 `canonical` 與平台 `rca_rules.yaml` 目前靠合約測試保持一致；可改由同一份規則檔產生兩邊設定 |
| 即時接收 | 目前為檔案批次分析；可加入 syslog UDP／TCP 接收與增量去重 |
| 去重跨批次 | 去重狀態目前只在單次分析內；可把開啟中的事件存入資料庫，跨批次延續時間窗 |
| 站點對照表 | 站點代碼目前由 host 命名規則推導；可改讀設備清單對照表 |
| 規則維護介面 | 提供規則檔的檢查與試跑畫面，降低新增規則的門檻 |
| 測試用戶端套件 | `starlette.testclient` 的 `httpx` 棄用提示已於 v1.1.0a16 改用 `httpx2` 解決 |
| Ollama 改寫說明的評估 | 建立固定案例集，比對改寫說明與規則式說明的正確性，再決定是否預設啟用 |
| 覆蓋率門檻 | v1.1.0a16 於建置環境量得 94%，尚未在 CI 設定最低門檻 |

## 資料來源

範例 log 由 `src/lac/samples.py` 產生，主機名稱、位址與訊息皆為虛構，不含任何真實環境資料。

`data/eval/labels_5g.csv` 與 `labels_4g.csv` 引用 [Open5GS](https://github.com/open5gs/open5gs) 與 [srsRAN 4G](https://github.com/srsran/srsRAN_4G) 原始碼中的個別訊息文字，兩者皆採 GNU AGPL v3；本專案未納入其程式碼。
