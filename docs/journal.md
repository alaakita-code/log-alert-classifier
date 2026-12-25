## 2026-12-26 — v1.1.0a10:回應遮蔽修正

- push 原以整份回應文字取代 Token,Token 極短時會破壞 JSON 結構,使成功的匯入顯示為程式錯誤;改為只遮蔽要顯示的文字。一般長度的 Token 不受影響。
- pytest 112 通過 9 略過。

## 2026-12-26 — 正式平台銜接驗證(程式未變更)

- 以 v1.1.0a9 將 16 筆模擬告警送往正式平台:匯入 16,略過 0,格式不符 0。
- TPE-A03 五筆歸為一個事件,根因候選 R-TX-001,與本機模擬後端一致。
- 平台的 AI 摘要於此次事件實際產出。
- 觀察:TPE-OSS-APP01 沒有符合的平台規則,根因候選為時間最早的登入失敗(警告),而非同事件中的資料庫連線錯誤(緊急);屬平台端可改進項目。
- README 新增平台事件截圖。

## 2026-12-26 — 文件整理(程式未變更)

- README 只保留目前狀態,由 621 行減為 438 行;歷次結果與細節移至 docs/history.md、docs/evaluation.md、docs/design.md。
- 各版本測試結果由逐段文字改為單一表格;已完成的改進項目與原始規劃差異移至 docs/history.md。
- 以程式逐行比對,原內容除改寫為表格者外均保留。
- v1.1.0a9 的 GitHub Actions 三項工作成功(dc1086c)。

## 2026-12-26 — v1.1.0a9:人工判斷流程與 5G 介面規則

- 新增 src/lac/review.py、config/learned.yaml、指令 review import／status／approve。決策:無法辨識者先由人員判斷;同一特徵累積 20 筆、一致率 95%、2 台設備後可進入觀察,觀察期再有 5 筆一致才可轉為自動;每次進階需核准。門檻為初始值。
- 已分類事件抽查 10%,用於發現規則命中但判錯的情況;自動分類後判斷不同時提示停用。
- HTML 報告上方新增待人工處理清單,輸出 review_queue.csv;事件末端新增 review_reason 欄位。
- 規則:新增 E-CORE-001、E-CAP-001,E-CELL-001 補上 NG-Setup。基地台與核心網斷線由 INFO 提高為 CRITICAL。
- 新增 data/eval/labels_holdout.csv(10 筆),未用於規則修改:6/10 增為 9/10。
- 相同模擬 log 的既有欄位(前 20 欄)與平台匯出檔不變。
- pytest 111 通過 9 略過;破壞測試 6 項均被攔下;報告於 390 與 1280 寬度無橫向捲動。
- 未執行:以實際累積的判斷紀錄校正門檻、Streamlit 顯示、LLM 對新題組的評測、對正式平台送出。

## 2026-12-26 — v1.1.0a8:5G 與 4G 對照題組

- 新增 data/eval/labels_5g.csv、labels_4g.csv(各 7 筆),其中 6 組為相同狀況的 5G 與 4G 訊息。
- 訊息取自 Open5GS(eb17109)與 srsRAN 4G(9d2aac7)原始碼,出處記於 label_note;位址等變數為示範值。非商用網路 log。
- 規則結果:5G 1/7、4G 3/7。E-CELL-001 含 S1 但不含 NG,相同的接入失敗在 5G 未命中;4G「基地台數量達上限」被誤判為 cell。
- 標註為草稿,尚未人工覆核。分類規則未變更。
- 新增測試 1 項:成對訊息的標註一致、每筆具備出處。CI 新增兩組規則評測。
- pytest 95 通過 9 略過。
- 未執行:LLM 對新題組的評測、完整 log 行的解析、對正式平台送出。

## 2026-12-26 — v1.1.0a7:電信現場題組與同步類別

- 新增 data/eval/labels_telecom.csv(10 筆):停電、光纖中斷、雨衰、空調故障、壅塞、扇區無訊號、板卡故障、參數調整、門禁、GPS 同步遺失。狀況與類別經人工確認,log 文字為擬稿。
- 新增類別 synchronization;GPS 同步遺失以此為主要類別,並接受 hardware、environment。
- 規則在新題組為 1/10,9 筆未命中,沒有誤判;一般題組維持 22/54。分類規則未變更。
- L25、L28、L44、L46、L50 依類別定義判定,標註不變,不計入人工覆核。
- 類別涵蓋測試改為檢查兩組題目合計涵蓋所有類別。
- CI 新增電信現場題組的規則評測。
- pytest 94 通過 9 略過。
- 未執行:LLM 對新題組的評測、對正式平台送出。

## 2026-12-26 — v1.1.0a6:平台 Token、LLM 評測結果與本機端對端測試

- push 加上標頭 X-Ingest-Token,由環境變數 OSS_INGEST_TOKEN 提供。原行為不送 Token,平台 v1.4.x 會回應 401。
- 同時修正:urllib 預設會跟隨 301/302/303 並轉送自訂標頭;Token 含換行時,底層錯誤訊息會帶出內容;回應不是 JSON 時程式中斷;未核對筆數。http 僅限本機。
- push 的輸出由平台 JSON 原文改為筆數摘要;push_file 的回傳欄位改為 sent、imported、duplicates、rejected、reasons、warnings。
- 匯出檔原本只依 5000 筆拆檔,中文訊息可能超過平台的 2 MB 上限;改為兩項上限都檢查。寫檔不再經換行轉換。
- 合約測試的模組路徑改用檔案網址,避免 Windows 無法載入;Windows 上尚未執行。
- 新增 tests/test_push.py(26 項)與 tests/platform_server.mjs;以平台 v1.4.3(3eea8b4)執行:匯入 16 筆,重送新增 0 筆,Token 錯誤寫入 0 筆,TPE-A03 五筆歸為一個事件。
- 另以 5000 筆送往本機模擬後端:匯入 5000 筆,重送略過 5000 筆;不代表 Cloudflare 免費方案的執行限制。
- pytest 94 通過 9 略過;破壞測試 7 項均被攔下。
- 與 v1.1.0a5 比對相同輸入:events.csv 與匯出 CSV 完全相同;events.json 與 report.html 僅版本號不同;manifest 新增 max_bytes_per_file。
- 記錄 LLM 評測結果與 5 筆錯誤分析;分類規則與標註未變更。
- 未執行:對正式平台送出、FastAPI、PostgreSQL、Docker、Streamlit(相關程式未變更)、GitHub Actions。

## 2026-12-26 — v1.1.0a5:標註覆核與換行格式

- 有歧義的 9 筆標註完成人工覆核。機櫃高溫改為 environment,並接受 hardware;RRU 無回應維持 hardware,並接受 environment、other。
- 評測新增 also_accept 與 strict_accuracy;規則準確率 22/54(40.7%),只計主要類別為 21/54(38.9%);分類規則未變。
- 分類提示加上「依現象分類,不推測根本原因」。
- .gitattributes 統一文字檔為 LF,消除 Windows 的換行轉換警告。

## 2026-12-26 — v1.1.0a4:流程圖修正與 CI 套件更新

- v1.1.0a3 首次推上 GitHub,test(3.11、3.13)與 docker 三項工作成功。
- README 流程圖在 GitHub 無法繪製:虛線標籤含句點(migrate.py)被視為語法;改用加引號的標籤,並以 Mermaid 實際繪製確認。
- 新增 tests/test_readme.py(2 項),檢查流程圖標籤寫法與圖片路徑。
- actions/checkout、setup-python、setup-node、upload-artifact 更新為 v7,處理 Node.js 20 停用提醒;執行結果以 CI 為準。

## 2026-12-26 — v1.1.0a3:使用者環境驗證與儀表板修正

- 使用者環境(Windows,Docker 29.10.2)以 v1.1.0a2 驗證:pytest 61 通過 9 略過;範例分析 96 行、23 筆事件;api 與 db 健康檢查通過;/analyze 回應 200;重啟 API 後 P1 仍為 3 筆;備份還原演練四張資料表相符。
- 儀表板:圖表可縮放,座標會偏離 0(出現負值刻度);改用固定座標的規格,並依嚴重程度排序。
- 儀表板清單改為中文欄名,事件說明移到前段。
- 新增 tests/test_dashboard_view.py(3 項)。v1.1.0a3 儀表板已於使用者環境以桌機寬度確認,截圖存於 docs/images;手機寬度待確認。

## 2026-12-26 — v1.1.0a2:PostgreSQL、搬遷核對與備份還原演練

- store.py 改為依目標字串支援 SQLite 與 PostgreSQL;新增 migrate.py、scripts/backup_drill.sh、.env.example、.gitattributes、tests/test_store.py(17 項)。
- docker-compose.yml 新增 db 服務與健康檢查,API 改用 PostgreSQL,連接埠改為只開放本機。
- parsers.py 將 NUL 與不成對代理字元換成替代字元;此類字元會使資料庫寫入失敗。
- pytest 69 通過 1 略過;PostgreSQL 測試經 libpq 轉接程式對 PostgreSQL 16 執行,psycopg 驅動待確認。
- 備份還原演練通過;還原後竄改資料時正確判定不符並以結束碼 1 結束。
- 破壞測試 4 項均被攔下:編號未接續、略過搬遷核對、未處理 NUL、參數符號轉換不完整。
- CI 新增 PostgreSQL 服務、搬遷步驟與 Docker 工作,尚未在 GitHub 執行。

## 2026-12-26 — v1.1.0a1:LLM 類別建議與準確率評測

- 新增 src/lac/classifier.py、src/lac/evaluate.py、data/eval/labels.csv(54 筆,標註草稿)、tests/test_classifier.py(19 項)。
- 事件新增 llm_category、llm_reason、llm_source 三欄,附加於 CSV 與 JSON 末端;HTML 報告僅在有建議時顯示。
- 相同輸入比對 v1.0.0:23 筆事件的既有欄位與平台匯出檔完全一致。
- pytest 52 通過 1 略過(test_api);平台合約測試以 c7a69c3 執行。
- 破壞測試 4 項均被攔下:略過遮蔽、覆寫 category、錯誤訊息外洩金鑰、無回覆不計入分母。
- 規則準確率 21/54(38.9%),標註未經人工覆核,數值為暫定。
- 未執行:真實 Gemini API、FastAPI、Docker、GitHub Actions、PostgreSQL。

## 2026-11-16 — log-alert-classifier v1.0.0 建立並與 OSS Alarm Intelligence 銜接

- 新增專案 log-alert-classifier:src/lac 十二個檔案、config/rules.yaml(9 條事件規則)、dashboard.py、Dockerfile、docker-compose.yml、.github/workflows/ci.yml。
- 模擬 log 三份共 96 行:已解析 94、無法解析 2、去重後事件 23(P1 3、P2 4、P3 8、P4 8)。
- 銜接方式定為檔案合約:匯出 site_id/description/severity/timestamp,單批 5000 筆拆檔;平台 repo 未修改。
- 合約測試以平台 repo c7a69c3 的 csv_parse.js、normalize.js、rca_engine.js 執行:16 筆全數正規化成功,R-TX-001/R-PWR-001/R-HW-001/R-CELL-001 命中,TPE-A03 五筆事件併為一筆 Incident,根因 R-TX-001。
- pytest:設定 OSS_ALARM_REPO 時 33 通過 1 略過;未設定時 32 通過 2 略過。
- 破壞測試兩項皆被攔下:canonical 改名使合約測試失敗;去重時間窗改為 1 秒使 6 項測試失敗。
- HTML 報告於 390 與 1280 寬度以無頭瀏覽器檢查,無橫向捲動。
- 未執行:FastAPI 服務與 test_api、Streamlit、Docker 建置、GitHub Actions、Ollama、對正式平台的 push、Python 3.11。
- 未執行:alaakita-verify(交付物非 AlaAkita 單檔 HTML 工具)、lesson_counter.py(需於治理 repo 執行)。
- 平台 repo 最後提交為 2026-07-15,且不含 workers/routes/analytics.js;已部署版本是否與 repo 一致待確認。
- 合約測試初版傳入規則引擎的欄位名稱為 raw_text,平台 consumer 實際以 text 傳入,導致根因全數落入 R-DEFAULT;比對 workers/consumer.js 後修正測試的欄位對應 [錯誤:contract-field-mapping]
- README 改為九段固定結構(Problem Statement、Architecture、Tech Stack、Features、How to Run、Testing、CI/CD、Results、Future Improvements);原有的驗證狀態表與規劃差異表保留並移入對應段落。
- 新增 docs/images 報告截圖 2 張(桌機、手機);Streamlit 截圖未擷取,待確認。
- CI 加入 pytest-cov 與 pytest-html 參數;覆蓋率數值與測試報告未於建置環境產生,待確認。
