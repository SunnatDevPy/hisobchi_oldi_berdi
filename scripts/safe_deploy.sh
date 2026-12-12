#!/usr/bin/env bash
# Safe zero-panic production deploy script for Hisobchi Bot + API.
# 1. Snapshots current git commit & Docker image for instant rollback
# 2. Creates a pre-deploy compressed PostgreSQL backup (retains last 10)
# 3. Fast-forward pulls latest main from origin (with retry)
# 4. Builds new Docker image BEFORE stopping the running container
# 5. Restarts hisobchi-bot and verifies /health returns status=ok within 30s
# 6. Automatically rolls back to previous commit & image if anything fails

set -euo pipefail
umask 077

if [[ -z "${APP_DIR:-}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  APP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
fi
cd "${APP_DIR}"

SERVICE_NAME="hisobchi-bot"
PG_CONTAINER="hisobchi-postgres"
HEALTH_URL="http://127.0.0.1:8088/health"
BACKUP_DIR="${APP_DIR}/data/backups"

# Load POSTGRES_USER / POSTGRES_DB from .env if present (without failing on comments/empty lines)
PG_USER="hisobchi"
PG_DB="hisobchi_db"
if [[ -f "${APP_DIR}/.env" ]]; then
  env_user="$(grep -E '^POSTGRES_USER=' "${APP_DIR}/.env" | tail -n1 | cut -d= -f2- | tr -d '\r"'\'' ' || true)"
  env_db="$(grep -E '^POSTGRES_DB=' "${APP_DIR}/.env" | tail -n1 | cut -d= -f2- | tr -d '\r"'\'' ' || true)"
  [[ -n "${env_user}" ]] && PG_USER="${env_user}"
  [[ -n "${env_db}" ]] && PG_DB="${env_db}"
fi

PREV_SHA="$(git rev-parse HEAD)"
echo "[deploy] Current HEAD: ${PREV_SHA}"

# Tag currently running image for instant rollback (no rebuild needed on rollback)
CUR_IMAGE="$(docker inspect --format='{{.Config.Image}}' "${SERVICE_NAME}" 2>/dev/null || true)"
ROLLBACK_TAG=""
if [[ -n "${CUR_IMAGE}" ]]; then
  ROLLBACK_TAG="${CUR_IMAGE%%:*}:rollback"
  docker tag "${CUR_IMAGE}" "${ROLLBACK_TAG}" 2>/dev/null || ROLLBACK_TAG=""
  echo "[deploy] Saved rollback image tag: ${ROLLBACK_TAG:-none}"
fi

# Step 1: Pre-deploy PostgreSQL backup (keep last 10)
mkdir -p "${BACKUP_DIR}"
if docker ps --format '{{.Names}}' | grep -qx "${PG_CONTAINER}"; then
  STAMP="$(date -u +%Y%m%d_%H%M%S)"
  BK_FILE="${BACKUP_DIR}/pre_deploy_${STAMP}.sql.gz"
  echo "[deploy] Creating pre-deploy DB backup -> ${BK_FILE}"
  if docker exec "${PG_CONTAINER}" pg_dump -U "${PG_USER}" -d "${PG_DB}" | gzip -9 > "${BK_FILE}"; then
    ls -1t "${BACKUP_DIR}"/pre_deploy_*.sql.gz 2>/dev/null | tail -n +11 | xargs -r rm -f
  else
    echo "[deploy] WARNING: pg_dump failed; aborting deploy for safety." >&2
    rm -f "${BK_FILE}"
    exit 1
  fi
fi

# Step 2: Pull latest main cleanly (with retry for transient GitHub TLS blips)
echo "[deploy] Fetching origin/main..."
git fetch origin main || (sleep 3 && git fetch origin main)
TARGET_SHA="$(git rev-parse origin/main)"
if [[ "${PREV_SHA}" == "${TARGET_SHA}" ]]; then
  echo "[deploy] Already at ${TARGET_SHA}; verifying service health..."
  if curl -fsS --max-time 5 "${HEALTH_URL}" | grep -q '"status":"ok"'; then
    echo "[deploy] Already up-to-date and healthy."
    exit 0
  fi
fi

git checkout main
if ! git pull --ff-only origin main; then
  echo "[deploy] ERROR: git pull --ff-only failed (local changes or diverged history)." >&2
  exit 1
fi
NEW_SHA="$(git rev-parse HEAD)"
echo "[deploy] Updated code: ${PREV_SHA:0:7} -> ${NEW_SHA:0:7}"

rollback() {
  echo "[deploy] ROLLBACK triggered! Restoring ${PREV_SHA:0:7}..." >&2
  docker logs --tail 40 "${SERVICE_NAME}" >&2 || true
  git reset --hard "${PREV_SHA}" >/dev/null 2>&1 || true
  if [[ -n "${ROLLBACK_TAG}" && -n "${CUR_IMAGE}" ]]; then
    docker tag "${ROLLBACK_TAG}" "${CUR_IMAGE}" >/dev/null 2>&1 || true
    docker compose up -d --no-build "${SERVICE_NAME}" >&2 || true
  else
    docker compose up -d --build "${SERVICE_NAME}" >&2 || true
  fi
  sleep 4
  if curl -fsS --max-time 5 "${HEALTH_URL}" | grep -q '"status":"ok"'; then
    echo "[deploy] Rollback succeeded — previous version is healthy." >&2
  else
    echo "[deploy] CRITICAL: Rollback health check failed! Manual intervention needed." >&2
  fi
}

# Step 3: Build new image BEFORE touching running container
echo "[deploy] Building ${SERVICE_NAME} image..."
if ! docker compose build "${SERVICE_NAME}"; then
  echo "[deploy] Build failed — running container was NOT touched. Resetting git HEAD." >&2
  git reset --hard "${PREV_SHA}" >/dev/null 2>&1 || true
  exit 1
fi

# Step 4: Recreate service & verify /health within 30 seconds
echo "[deploy] Restarting ${SERVICE_NAME}..."
if ! docker compose up -d "${SERVICE_NAME}"; then
  rollback
  exit 1
fi

HEALTHY=0
for i in $(seq 1 15); do
  sleep 2
  if curl -fsS --max-time 4 "${HEALTH_URL}" 2>/dev/null | grep -q '"status":"ok"'; then
    HEALTHY=1
    break
  fi
  echo "[deploy] Waiting for /health... (${i}/15)"
done

if [[ "${HEALTHY}" -ne 1 ]]; then
  echo "[deploy] ERROR: ${SERVICE_NAME} failed /health check after 30s." >&2
  rollback
  exit 1
fi

# Step 5: Cleanup dangling images & old Docker build cache (keep max 1 GB)
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --keep-storage=1GB >/dev/null 2>&1 || true
echo "[deploy] SUCCESS: ${PREV_SHA:0:7} -> ${NEW_SHA:0:7} is LIVE and healthy!"
