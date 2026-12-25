"""log-alert-classifier：log 解析、嚴重度分類、告警去重與優先序。"""

__version__ = "1.1.0a10"
LEVELS = ("INFO", "WARNING", "ERROR", "CRITICAL")
LEVEL_RANK = {name: i for i, name in enumerate(LEVELS)}
ADVISORY_NOTICE = "事件說明、可能原因與建議處理為輔助分析，僅供人員判讀參考，不作為自動決策依據。"
