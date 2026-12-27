# 設計細節

本文件收錄 README 未展開的設計內容。

## 資料庫、搬遷與備份

| 項目 | 做法 |
|---|---|
| 選擇資料庫 | `store.connect()` 依目標字串判斷：`postgresql://` 為 PostgreSQL，其餘為 SQLite 檔案路徑 |
| 連線資訊 | 由 `PGHOST`、`PGUSER`、`PGPASSWORD`、`PGDATABASE` 提供，密碼不出現在指令與連線字串 |
| 交易 | 一次分析的四張資料表在同一交易寫入，失敗時全部取消 |
| 搬遷 | `migrate()` 確認目標為空 → 複製 → 逐表比對筆數與 SHA-256 → 全部相符才提交；來源只讀取，runs 編號沿用並接續 |
| 備份演練 | 備份後還原到臨時資料庫，逐表比對筆數與內容，最後移除臨時資料庫；不符時結束碼為 1 |
| JSON 欄位型別 | 採 TEXT。資料只整筆讀出，查詢條件皆有獨立欄位，兩種資料庫可維持相同結構 |

命令列 `analyze` 固定輸出 SQLite 檔；API 服務由 `LAC_DB` 決定。

## LLM 類別建議（選用）

| 步驟 | 函式 | 做法 |
|---|---|---|
| 挑選 | `select_targets()` | 只送規則未命中且嚴重度達 WARNING 的事件 |
| 遮蔽 | `sanitize()` | 再次遮蔽機敏值，並移除 IP 與 MAC；不送出主機名稱欄位 |
| 組請求 | `build_request()` | 每批 10 筆，以 JSON Schema 的 enum 限制可用類別；類別取自 `config/rules.yaml` 的規則與 `extra_categories`，加上 `other`；依現象分類，不推測根本原因 |
| 呼叫 | `call_api()` | 429、500、503 與連線錯誤最多嘗試 3 次，間隔遞增 |
| 驗證 | `parse_reply()` | 捨棄未知 id、重複 id 與清單外的類別 |
| 寫入 | `apply()` | 只寫 `llm_category`、`llm_reason`、`llm_source` |

任一批失敗時保留規則結果並列出錯誤，其他批次照常處理。訊息本文若含主機名稱或人名，不在自動遮蔽範圍；Gemini 免費方案的內容會用於改善其產品，真實環境的 log 不應以免費方案送出。

## 小區獨立

| 項目 | 做法 |
|---|---|
| 取得編號 | `cell_of()` 依 `config/rules.yaml` 的 `cell_id_patterns` 由訊息取出；JSON log 優先採用 `cell_id`、`cellId`、`cell` 欄位 |
| 支援的寫法 | 見下表；其他寫法於 `config/rules.yaml` 新增，不需修改程式 |
| 上層設備 | 訊息含 `MeContext` 或 Nokia 上層物件時一併保留，例如 `MRBTS-1/LNBTS-1/LNCEL-1`，不同站點的相同編號不會混淆 |
| 去重鍵值 | host＋特徵＋小區；沒有小區的訊息與先前相同 |
| 事件編號 | 有小區時納入計算，同一秒的不同小區不會重號；沒有小區的事件編號不變 |
| 訊息特徵 | 不含小區，因此已核准的自動分類與既有判斷紀錄繼續適用 |
| 平台匯出 | 描述加入 `cell <編號>`，避免平台以站點、描述、時間判為重複 |
| 多個小區 | 依出現順序相連，例如換手由 1 到 2 記為 `1,2`，與 `2,1` 為不同事件 |

| 來源 | 寫法 | 依據 |
|---|---|---|
| Ericsson、3GPP | `EUtranCellFDD=`、`EUtranCellTDD=`、`NRCellDU=`、`NRCellCU=`、`UtranCell=`、`cellLocalId`、`nRPCI` | 3GPP TS 28.541、TS 28.659 |
| Nokia | `LNCEL-1`、`NRCELL-1`、`WCEL-1`、`BCF-100/BTS-101` | 公開的 NetAct 與 Single RAN 文件 |
| Samsung | `CELL_NUM` | 公開的 LTE eNB 指令說明 |
| srsRAN、Amarisoft | `pci=501`、`cell_id`、`n_id_cell` | 專案文件與公開 log |
| 一般文字 | `cell 1`、`小區 1` | — |

以上依公開文件撰寫，實際告警的文字可能不同。

## 無線單元與載波獨立

同一設備上的不同 RRU 屬不同硬體，更換對象不同；不同載波亦各自記錄。做法與小區相同：`unit_of()` 依 `unit_id_patterns` 取出，列入去重鍵值、事件編號與平台描述，不列入訊息特徵。

| 寫法 | 記錄為 |
|---|---|
| `FieldReplaceableUnit=RRU-1`、`RRU 1`、`RRU_ID=1` | `RRU-1` |
| `RRH#1` | `RRH-1` |
| `MRBTS-9876/EQM-1/RMOD-1` | `MRBTS-9876/EQM-1/RMOD-1` |
| `SectorCarrier=1`、`NRSectorCarrier=1` | `SECTORCARRIER-1`、`NRSECTORCARRIER-1` |

訊息同時含小區與單元時兩者都保留，例如「小區 1 RRU-2」。數字後接溫度、電壓、百分比等單位時不視為單元編號。

## 證據包

| 步驟 | 函式 | 做法 |
|---|---|---|
| 行號 | `pipeline.aggregate()` | 每筆事件記錄 `first_ref`、`last_ref`，格式為 `<檔名>:L<行號>`；不影響去重與計分 |
| 切片 | `_pick_slices()`、`_windows()` | 依時間取前 3 種不同特徵的 ERROR 以上事件，各取前後 8 行；重疊範圍合併 |
| 時間軸 | `build()` | 優先順位前 20 筆警告以上事件，加上切片對應的事件，依首次時間排序；未列出的筆數寫入證據包 |
| 遮蔽 | `build()` | 機敏值換成 `****`；IPv4 與 MAC 換成 `<ADDR1>` 等代號，同一位址使用同一代號 |
| 核對 | `check_answer()` | 逐條檢查行號是否在證據包內；多個來源時必須寫明檔名 |

切片取三種不同的錯誤，而非只取第一筆，因為最早的錯誤可能與故障無關。

## 優先序計分

| 組成 | 計算 | 範圍 |
|---|---|---|
| 嚴重度 | CRITICAL 100、ERROR 60、WARNING 30、INFO 5 | 5–100 |
| 頻率 | 10 × log2(事件內筆數)，上限 30 | 0–30 |
| 影響範圍 | 規則的 scope（site 16、service 8、device 0）＋同站點、同類別、時間重疊的其他設備每台 8，上限 24 | 0–40 |

分數 120 以上為 P1，80 以上 P2，40 以上 P3，其餘 P4。門檻與權重都在 `config/rules.yaml`。

## 平台送出（push）的處理方式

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
