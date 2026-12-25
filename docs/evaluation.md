# 分類評測紀錄

各題組的完整結果與分析；目前結果的摘要見 README 的 Results。各節標題中的版本為量測或記錄當時的版本，新的在前。

## 規則修改前後（v1.1.0a9）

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

## 5G 與 4G 對照題組（v1.1.0a8）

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

## 電信現場題組（v1.1.0a7）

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

## 分類準確率（v1.1.0a5 量測，v1.1.0a6 記錄）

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

### 混合式的 5 筆錯誤

| id | 訊息 | 標註 | 判斷來源 | 標註覆核 | 分析 |
|---|---|---|---|---|---|
| L16 | RRU not responding on CPRI port 2 | hardware，並接受 environment、other | LLM | 已覆核 | 三個可接受類別皆未選中，屬 LLM 判斷錯誤 |
| L28 | FATAL: remaining connection slots are reserved for superuser | database | LLM | 未覆核 | 資料庫連線數用盡，現象同時接近 capacity；v1.1.0a7 依類別定義（資料庫連線）維持 database |
| L50 | System clock has been updated | other | LLM | 未覆核 | 可視為正常訊息或系統設定變動；v1.1.0a7 依類別定義維持 other |
| L52 | power saving feature activated on cell 3 | other | LLM | 已覆核 | 標註備註已載明有歧義（正常訊息、變更或小區） |
| L54 | user feedback form submitted: great board design failed to load image | other | 規則 | 未覆核 | 規則 `E-HW-001` 的 `board.*(fault\|fail)` 跨字比對到「board design failed」，誤判為 hardware |

LLM 對前四筆實際選擇的類別待確認，需由原始評測檔取得。標註只依訊息現象覆核，不以 LLM 的答案為依據；若覆核後調整標註，新舊數值並列。L54 的規則未修改：依測試題調整規則會使評測失去意義，處理方式見 Future Improvements。

## 分類準確率（v1.1.0a5，LLM 執行前的紀錄）

| 方法 | 正確 | 準確率 | 只計主要類別 | 狀態 |
|---|---|---|---|---|
| 規則 | 22／54 | 40.7% | 38.9% | 暫定；有歧義的 9 筆已人工覆核，其餘 45 筆為草稿 |
| LLM | — | — | — | 待確認（NOT RUN） |
| 混合式（規則優先，未命中採 LLM） | — | — | — | 待確認（NOT RUN） |

告警描述的是現象，同一現象可能有多種成因。標註以 `also_accept` 記錄其他合理類別，並同時列出放寬與嚴格兩種準確率。v1.1.0a5 新增「環境」類別，目前沒有對應規則。

與 v1.1.0a1 的差異：分類規則未變；增加的 1 筆來自 RRU 無回應的標註改為可接受多個類別。

## 分類準確率（v1.1.0a1，歷史紀錄）

| 方法 | 正確 | 準確率 | 狀態 |
|---|---|---|---|
| 規則 | 21／54 | 38.9% | 暫定；標註為草稿，已人工覆核 0 筆 |
| LLM | — | — | 待確認（NOT RUN） |
| 混合式（規則優先，未命中採 LLM） | — | — | 待確認（NOT RUN） |

評測資料刻意納入規則未涵蓋的寫法，用於量測規則的缺口，不代表真實 log 的分布。未回覆的筆數計為錯誤。

以上數值來自虛構的模擬資料，用於說明工具行為，不代表任何實際環境的效益。
