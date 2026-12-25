#!/bin/sh
# 備份並演練還原：備份 → 還原到臨時資料庫 → 逐表比對筆數與內容 → 移除臨時資料庫
# 正式資料庫只讀取。連線資訊取自 PGHOST、PGUSER、PGPASSWORD、PGDATABASE。
# 比對期間若有新資料寫入會判定不符，請在沒有分析工作時執行。
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
SOURCE_DB="${PGDATABASE:-lac}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/lac_$STAMP.dump"
DRILL_DB="lac_restore_drill_$$"
TABLES="runs events logs unparsed"

cleanup() { dropdb --if-exists --maintenance-db="$SOURCE_DB" "$DRILL_DB" >/dev/null 2>&1 || true; }
trap cleanup EXIT

digest() {
  psql -X -At -v ON_ERROR_STOP=1 -d "$1" -c \
    "SELECT count(*) || ' ' || coalesce(md5(string_agg(h, '' ORDER BY h)), '-') FROM (SELECT md5(t::text) AS h FROM $2 t) s"
}

mkdir -p "$BACKUP_DIR"
pg_dump -Fc -d "$SOURCE_DB" -f "$FILE.part"
mv "$FILE.part" "$FILE"
echo "備份完成：$(basename "$FILE")"

createdb --maintenance-db="$SOURCE_DB" -T template0 "$DRILL_DB"
pg_restore --exit-on-error --no-owner -d "$DRILL_DB" "$FILE"

status=0
for table in $TABLES; do
  before="$(digest "$SOURCE_DB" "$table")"
  after="$(digest "$DRILL_DB" "$table")"
  if [ "$before" = "$after" ]; then
    echo "相符 $table：${before%% *} 筆"
  else
    echo "不符 $table：正式 ${before%% *} 筆，還原 ${after%% *} 筆" >&2
    status=1
  fi
done
[ "$status" -eq 0 ] && echo "還原演練通過" || echo "還原演練失敗" >&2
exit "$status"
