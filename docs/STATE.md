1. 現況:v1.1.0a3——儀表板圖表改為自 0 起且不隨捲動縮放,清單改中文欄名並調整順序;v1.1.0a2 已於使用者環境通過 pytest(61 通過 9 略過)、Docker 啟動、PostgreSQL 重啟後保留資料、備份還原演練。
2. 治理/進行中的規則或框架:規則單一來源為 config/rules.yaml;LLM 只提出建議,不改 category、level、優先序;金鑰與資料庫密碼只從環境變數讀取;未驗證項目標示待確認。
3. 未結事項/下一步:推上 GitHub 由 CI 驗證;人工覆核 data/eval/labels.csv;以真實 Gemini API 執行評測。
