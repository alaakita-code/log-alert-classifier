#!/usr/bin/env bash
# 建立 PR 前的內容檢查：提交紀錄的 AI 署名、過程紀錄檔、本機路徑與金鑰。結束碼 0 為通過。
set -uo pipefail
base=$(git merge-base HEAD "${1:-origin/main}") || { echo "無法檢查：找不到比較基準"; exit 2; }
bad=0
report() { [ -z "$2" ] || { printf '%s：\n%s\n' "$1" "$2"; bad=1; }; }

report "提交紀錄含 AI 署名" "$(git log "$base"..HEAD --format='%h 作者：%an%n%h 提交者：%cn%n%B' \
  | grep -Ei '(作者|提交者)：.*(claude|codex|copilot)|co-authored-by:|generated (with|by)|claude-session|🤖')"
report "含個人過程紀錄檔" "$(git -c core.quotepath=off ls-files \
  | grep -Ei '(^|/)(STATE|LESSONS|HANDOFF|WORKLOG|SESSION)[^/]*\.(md|txt)$|(^|/)journal[^/]*(\.(md|txt)$|/)|(^|/)_records/|交接|工作日誌')"
report "新增內容含本機路徑" "$(git diff "$base" HEAD -- . ':!scripts/check_branch.sh' \
  | grep -nE '^\+.*([A-Za-z]:\\+(Users|Downloads)|AppData|/home/[a-z]+/|/Users/[A-Za-z]+/)')"
report "新增內容疑似金鑰（僅列行號）" "$(git diff "$base" HEAD -- . ':!scripts/check_branch.sh' \
  | grep -nE '^\+.*(ghp_[A-Za-z0-9]{20}|github_pat_[A-Za-z0-9_]{20}|AIza[A-Za-z0-9_-]{30}|BEGIN [A-Z ]*PRIVATE KEY)' | cut -d: -f1)"
[ "$bad" = 0 ] && echo "通過：可建立 PR"
exit "$bad"
