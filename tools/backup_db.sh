#!/usr/bin/env bash
# 数据库备份：SQLite 用 .backup 保证一致性，Postgres 用 pg_dump；默认保留 14 天。
# 用法：tools/backup_db.sh [备份目录]（默认 ./backups）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT_DIR="${1:-$ROOT/backups}"
RETENTION_DAYS="${ORBIT_BACKUP_DAYS:-14}"
DB_URL="${ORBIT_DATABASE_URL:-sqlite:///$ROOT/backend/orbit.db}"
STAMP="$(date +%Y%m%d-%H%M%S)"

mkdir -p "$OUT_DIR"

case "$DB_URL" in
  sqlite:///*)
    DB_PATH="${DB_URL#sqlite:///}"
    if [ ! -f "$DB_PATH" ]; then
      echo "找不到 SQLite 数据库：$DB_PATH" >&2
      exit 1
    fi
    TARGET="$OUT_DIR/orbit-$STAMP.db"
    sqlite3 "$DB_PATH" ".backup '$TARGET'"
    gzip -f "$TARGET"
    echo "已备份：$TARGET.gz（$(du -h "$TARGET.gz" | cut -f1)）"
    ;;
  postgresql://*|postgres://*)
    TARGET="$OUT_DIR/orbit-$STAMP.sql"
    pg_dump --no-owner --no-privileges "$DB_URL" > "$TARGET"
    gzip -f "$TARGET"
    echo "已备份：$TARGET.gz（$(du -h "$TARGET.gz" | cut -f1)）"
    ;;
  *)
    echo "不支持的数据库连接：$DB_URL" >&2
    exit 1
    ;;
esac

find "$OUT_DIR" -name 'orbit-*.gz' -type f -mtime +"$RETENTION_DAYS" -print -delete | sed 's/^/已清理过期备份：/'
