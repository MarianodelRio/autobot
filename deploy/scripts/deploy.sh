#!/usr/bin/env bash
# Deploy a published, immutable image. Run on the VPS as the deploy user only.
set -euo pipefail
# deploy.yml runs this over SSH; if the connection drops mid-run, bash would
# otherwise receive SIGHUP and die before switching images, rolling back or
# writing deploys.jsonl. Ignore it instead: there is no sudo access on this host
# to detach the process with systemd-run, so this is the one thing that can be
# done locally to keep a deploy from being abandoned half-done by a dropped link.
trap '' HUP
# The same over SSH for a closed pipe: once the connection is gone, the next `echo` to
# it would raise SIGPIPE and kill the script after the database was migrated but before
# the images were switched (or half-way through a rollback), with no alert and no line in
# deploys.jsonl. Ignored dispositions are inherited, so docker and tee ignore it too.
trap '' PIPE

# shellcheck source=./lib.sh
source "$(dirname "$0")/lib.sh"
mkdir -p var/state/ops
# Everything this script (and every command it runs) prints goes through tee into
# var/deploy.log, which survives a dropped connection; CI still sees it live. With
# SIGPIPE ignored, a write to the closed SSH pipe fails with EPIPE, and
# `--output-error=warn` makes tee keep writing the file instead of exiting at the first
# failed write (its default for a pipe). Stdout and stderr each get their own tee so they
# stay separate streams for the caller. The log is rotated once at the start, never while
# writing.
if [[ -f var/deploy.log && $(stat -c '%s' var/deploy.log 2>/dev/null || echo 0) -gt 1048576 ]]; then
  mv -f var/deploy.log var/deploy.log.1
fi
exec > >(exec tee -a --output-error=warn var/deploy.log) \
  2> >(exec tee -a --output-error=warn var/deploy.log >&2)
printf '=== deploy %s started %s ===\n' "${1:-?}" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
# A leftover half-written dump (a crash, a full disk) never outlives the run that made it.
trap 'rm -f var/backups/pre-migrate.dump.tmp' EXIT
# ssh-deploy.sh takes this lock itself, before its `git checkout`, and tells us so
# with AUTOBOT_DEPLOY_LOCK_HELD=1 (fd 9 is inherited and still holds it).
if [[ ${AUTOBOT_DEPLOY_LOCK_HELD:-} != 1 ]]; then
  exec 9>var/.deploy.lock
  # backup.sh holds this lock in shared mode while it dumps the database (every hour), and
  # containers.sh probes it for microseconds: wait for them instead of failing.
  flock -w "${AUTOBOT_DEPLOY_LOCK_TIMEOUT:-120}" 9 || {
    echo 'Another deployment is running, or a backup is still dumping the database (both hold var/.deploy.lock); retry in a few minutes' >&2
    exit 1
  }
fi

# Solo un tag de versión (vMAJOR.MINOR.PATCH) es un identificador válido: cierre del
# puente de CHG-11 (la oleada 1 aceptó también un SHA de 40 hex durante la transición).
identifier_re='^v[0-9]+\.[0-9]+\.[0-9]+$'
# La versión *anterior* sí puede ser un SHA: es lo que dejó en var/.deployed-sha el último
# despliegue previo a ADR-037, y a donde vuelve el rollback del primer tag.
previous_re='^(v[0-9]+\.[0-9]+\.[0-9]+|[0-9a-f]{40})$'
if [[ $# -ne 1 || ! $1 =~ $identifier_re ]]; then
  echo 'Usage: deploy/scripts/deploy.sh <vMAJOR.MINOR.PATCH-tag>' >&2
  exit 2
fi
target=$1
via=deploy
previous=$(cat var/.deployed-sha 2>/dev/null || true)
previous_valid=true
if [[ -n $previous && ! $previous =~ $previous_re ]]; then
  previous='' previous_valid=false
fi

# The service list follows the compose file that is checked out: rolling back to a commit
# from before ADR-020 must not ask for a `web-panel` that file does not define (there, `web`
# still holds the owner credentials and serves the panel's API), nor, from before ADR-023,
# for the `worker-calendar` and `worker-periodic` it lacks. Called again whenever the
# checkout changes.
app_svcs=() owner_svc=web
refresh_services() {
  local defined want
  defined=$("${compose[@]}" config --services 2>/dev/null) || defined=
  app_svcs=() owner_svc=web
  if [[ -z $defined ]]; then
    app_svcs=(web worker-inbound worker-outbound panel)
    return
  fi
  for want in web web-panel worker-inbound worker-calendar worker-periodic worker-outbound worker-owner panel; do
    if grep -qx "$want" <<<"$defined"; then app_svcs+=("$want"); fi
  done
  if grep -qx web-panel <<<"$defined"; then owner_svc=web-panel; fi
}

checkout_previous() {
  if [[ -n $previous && -d .git ]] && ! git checkout --quiet --detach "$previous"; then
    echo 'Could not restore previous repository configuration' >&2
  fi
}
restore_checkout() {
  checkout_previous
  refresh_services
}

# One attempt only: ambiguous Telegram delivery must not be retried blindly. A third
# argument of "informational" saves it already resolved (a one-off notice, ADR-031).
alert_ops() {
  local informational=False
  [[ ${3:-} == informational ]] && informational=True
  "${compose[@]}" run --rm web python manage.py shell -c \
    "from autobot.runtime.notifications import send_ops_alert; send_ops_alert('$1', None, '$2', informational=$informational)" \
    || echo 'Could not send ops alert; check deployment logs' >&2
}

# One line per attempt, read by the panel; `web-panel` mounts var/state/ops read-only.
record_deploy() {
  printf '{"at":"%s","sha":"%s","previous":"%s","result":"%s","via":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$target" "$previous" "$1" "$via" >>var/state/ops/deploys.jsonl
}

# ssh-deploy.sh has already checked out the target: a refusal before anything was touched
# must put the files of the running containers back too, and leave a trace.
refuse() {
  echo "$1" >&2
  restore_checkout
  alert_ops deploy_aborted '🔴 Despliegue abortado antes de empezar: revisar logs'
  record_deploy aborted
  exit 1
}

# server-migrate.sh creates var/.frozen on the origin right before the cutover,
# so that nothing (CI, an operator, a cron) can deploy there while the destination
# is taking over; also checked by restore.sh. Stopped on purpose: no alert.
if [[ -f var/.frozen ]]; then
  echo 'var/.frozen is set (a migration is in progress); refusing to deploy' >&2
  checkout_previous
  exit 1
fi
[[ $previous_valid == true ]] || refuse 'Invalid var/.deployed-sha; refusing deploy'
# .env on disk is enough for docker compose itself (${VAR:?} substitution); this
# shell also needs PUBLIC_HOST, for the HTTPS check after a successful deploy.
deploy/scripts/ensure-env.sh || refuse 'The environment is not valid; nothing was deployed'
set -a
# shellcheck disable=SC1091
source .env
set +a
export SHA="$target"
refresh_services

# tag a deploy that exactly undoes the last recorded one as "rollback", so
# `make rollback` (rollback_target.py) can refuse to chain a second one back onto
# the broken image the first rollback just moved away from. The *last successful*
# ("deployed") entry is what matters, not the last line: an "already", "aborted"
# or "rolled_back" attempt in between must not hide it (rollback_target.py applies
# the same rule when computing what to roll back to).
if [[ -f var/state/ops/deploys.jsonl ]]; then
  last_previous=$(python3 -c '
import json, sys
last_previous = ""
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        entry = json.loads(line)
    except ValueError:
        continue
    if entry.get("result") == "deployed":
        last_previous = entry.get("previous", "")
print(last_previous)
' <var/state/ops/deploys.jsonl 2>/dev/null) || last_previous=
  [[ -n $last_previous && $last_previous == "$target" ]] && via=rollback
fi

# A tenant already degraded before this deploy must never block it, including pausing
# it: only a tenant that becomes degraded *because of this deploy* does. Best
# effort: unreachable (e.g. the first deployment) counts as no pre-existing ones.
baseline_degraded=0
if response=$(curl --silent --show-error --fail --max-time 2 http://127.0.0.1:"${AUTOBOT_WEB_HOST_PORT:-8000}"/health/internal 2>/dev/null); then
  baseline_degraded=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["tenants"]["degraded"])' \
    <<<"$response" 2>/dev/null) || baseline_degraded=0
fi

wait_health() {
  local deadline=$((SECONDS + 60)) response attempt
  for ((attempt=0; attempt<30 && SECONDS<deadline; attempt++)); do
    if response=$(curl --silent --show-error --fail --max-time 2 http://127.0.0.1:"${AUTOBOT_WEB_HOST_PORT:-8000}"/health/internal 2>/dev/null) && \
      python3 -c 'import json,sys; r=json.load(sys.stdin); t=r["tenants"]
assert r["status"] == "ok" and t["degraded"] <= int(sys.argv[1]) and t["unreadable"] == 0' \
        "$baseline_degraded" <<<"$response" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# The panel container (its Caddy answers /healthz by itself) and web-panel, the API behind
# it (ADR-020): web-panel has no published port, so its own Docker healthcheck is the
# only way to see it from the host.
wait_panel() {
  local deadline=$((SECONDS + 60)) id attempt
  for ((attempt = 0; attempt < 30 && SECONDS < deadline; attempt++)); do
    if curl --silent --show-error --fail --max-time 2 http://127.0.0.1:"${AUTOBOT_PANEL_HOST_PORT:-8080}"/healthz >/dev/null 2>&1; then
      [[ $owner_svc == web-panel ]] || return 0  # a pre-ADR-020 checkout has no web-panel
      id=$("${compose[@]}" ps -q web-panel 2>/dev/null) || id=
      if [[ -n $id && $(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null) == healthy ]]; then
        return 0
      fi
    fi
    sleep 2
  done
  return 1
}

# No worker has an HTTP endpoint: a crash at start shows as a stopped container or
# a restart under `restart: unless-stopped`, so each must stay up and unrestarted for
# ~10 s (the workers this checkout defines: five since ADR-035).
wait_worker() {
  local service id sample
  for service in "${app_svcs[@]}"; do
    [[ $service == worker-* ]] || continue
    id=$("${compose[@]}" ps -q "$service") || return 1
    [[ -n $id ]] || return 1
    for sample in 1 2 3 4 5; do
      [[ $(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$id") == 'true 0' ]] || return 1
      [[ $sample == 5 ]] || sleep 2
    done
  done
}

# `up` only recreates a container if its own definition changed, never because
# the content of a bind-mounted file did; reload Caddy by hand whenever its config
# did, instead of leaving it silently serving the previous one.
reload_caddy_if_changed() {
  local current previous_hash
  current=$(sha256sum deploy/caddy/Caddyfile | cut -d' ' -f1)
  previous_hash=$(cat var/.caddy-config-sha 2>/dev/null || true)
  if [[ $current != "$previous_hash" ]]; then
    # Only remembered once reloaded: a failed reload is retried on the next deploy.
    if "${compose[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then
      printf '%s' "$current" >var/.caddy-config-sha
    else
      echo 'Could not reload Caddy; it may still be running the previous config' >&2
      alert_ops deploy_caddy_reload '🟡 No se pudo recargar Caddy: puede seguir con la configuración anterior' informational
    fi
  fi
}

# `up --no-deps` of the application never touches `db`, but the compose files may differ in
# how db is attached (ADR-020 moved it to its own network): after going back to another
# checkout, bring db in line with it first (a no-op when its definition did not change, a
# recreate of db alone, with its data volume, when it did), or the restored `web` could not
# reach it.
realign_db() {
  "${compose[@]}" up -d --wait db || echo 'Could not realign db with the restored compose file; operator action required' >&2
}

if [[ $previous == "$target" ]]; then
  if wait_health; then
    echo 'Already deployed and healthy'
    record_deploy already
    exit 0
  fi
  echo 'Recorded image is unhealthy; restarting services' >&2
  "${compose[@]}" up --no-deps -d "${app_svcs[@]}"
  if wait_health && wait_panel; then
    record_deploy already
    exit 0
  fi
  record_deploy rollback_failed
  exit 1
fi

# A failure before switching images leaves the previous containers running: only the
# checkout made by ssh-deploy.sh must go back, so files match what is running.
abort() {
  echo 'Deployment failed before switching images; previous image kept' >&2
  restore_checkout
  if [[ -n $previous ]]; then
    export SHA="$previous"  # the new image may not even have been pulled
  fi
  realign_db
  # init-roles.sh creates the roles but no longer grants table access (apply_grants
  # does); reapply the real grants so an aborted deploy never leaves them half done.
  "${compose[@]}" run --rm "$owner_svc" python manage.py apply_grants \
    || echo 'Could not reapply grants after aborting; fp_app may still have broad permissions' >&2
  alert_ops deploy_aborted '🔴 Despliegue abortado antes de cambiar la imagen: revisar logs'
  record_deploy aborted
  exit 1
}

# db and caddy are pinned by digest, but nothing ever explicitly pulled
# them; `up` would only pull on first use, deep inside its own retry/error handling.
# Pulling them here catches a registry outage (or a cache that lost that digest)
# the same way the other images already do, instead of surfacing mid-`up`.
"${compose[@]}" pull db caddy || abort
# The first deployment needs PostgreSQL before a one-shot migration container.
"${compose[@]}" up -d --wait db || abort
"${compose[@]}" exec -T db bash /docker-entrypoint-initdb.d/init-roles.sh || abort
"${compose[@]}" pull "${app_svcs[@]}" || abort
# Logs are not critical: victorialogs never aborts or rolls back a deployment.
"${compose[@]}" pull victorialogs || echo 'Could not pull victorialogs; logs will be unavailable' >&2
"${compose[@]}" up -d victorialogs || echo 'Could not start victorialogs; logs will be unavailable' >&2

# a dump right before a migration that will actually run something, so a bad one
# can be restored by hand; `abort`/`rollback` put the previous *code* back but never
# touch the schema a migration already changed. This is why migrations must only
# expand the schema (add, never remove/rename what the previous release still reads):
# a contract migration belongs to a later deploy, once rolling back to this one is
# no longer a concern.
if ! "${compose[@]}" run --rm "$owner_svc" python manage.py migrate --check --noinput >/dev/null 2>&1; then
  echo 'Pending migrations: dumping the database before applying them' >&2
  mkdir -p var/backups
  pre_dump=var/backups/pre-migrate.dump
  rm -f "$pre_dump.tmp"
  # Same rule as backup.sh: a full disk must fail here, loudly, not leave a truncated
  # dump that looks like a safety net. The dump is compressed, so the database's size is
  # an upper bound; unknown (psql failed) falls back to the minimum.
  db_bytes=$("${compose[@]}" exec -T db psql -U postgres -d autobot -Atc \
    "select pg_database_size('autobot')" 2>/dev/null | tr -d '[:space:]') || db_bytes=
  [[ $db_bytes =~ ^[0-9]+$ ]] || db_bytes=0
  required=${AUTOBOT_BACKUP_MIN_FREE_BYTES:-536870912}
  ((db_bytes > required)) && required=$db_bytes
  free_bytes=$(df --output=avail -B1 var/backups | tail -n 1 | tr -d ' ')
  if [[ ! $free_bytes =~ ^[0-9]+$ ]] || ((free_bytes < required)); then
    echo "Not enough free disk space for the pre-migration dump (${free_bytes:-?} bytes free, $required needed)" >&2
    abort
  fi
  # It holds every client's data: owner-only, like the other backups (umask 077).
  if ! (umask 077 && "${compose[@]}" exec -T db pg_dump -U postgres -d autobot -Fc \
    >"$pre_dump.tmp"); then
    abort
  fi
  # A truncated dump is worse than none: pg_restore --list reads the table of contents a
  # cut-off custom-format dump lacks (the same check backup.sh makes).
  if [[ ! -s $pre_dump.tmp ]] || ! "${compose[@]}" exec -T db pg_restore --list <"$pre_dump.tmp" >/dev/null; then
    echo 'The pre-migration dump failed pg_restore --list' >&2
    abort
  fi
  mv "$pre_dump.tmp" "$pre_dump" || abort
fi
# lock_timeout: a migration that has to wait for a lock held by live traffic would
# otherwise queue behind it and, with every new query queueing behind the migration, stall
# all writes. After the timeout it fails instead, which aborts the deploy cleanly and
# leaves the schema as it was (a migration runs in its own transaction); retry later.
"${compose[@]}" run --rm -e PGOPTIONS="-c lock_timeout=${AUTOBOT_MIGRATE_LOCK_TIMEOUT:-5s}" \
  "$owner_svc" python manage.py migrate --noinput || abort
"${compose[@]}" run --rm "$owner_svc" python manage.py apply_grants || abort
"${compose[@]}" run --rm "$owner_svc" python manage.py tenant_config validate --all || abort
"${compose[@]}" run --rm "$owner_svc" python manage.py seed_demos || abort

rollback() {
  echo 'New image failed its health checks; restoring previous image' >&2
  local result=rollback_failed
  if [[ -n $previous ]]; then
    export SHA="$previous"
    restore_checkout
    local failed=0
    realign_db
    if ! "${compose[@]}" up --no-deps -d "${app_svcs[@]}"; then
      echo 'Could not restart previous image; operator action required' >&2
      failed=1
    fi
    if ! wait_health; then
      echo 'Rollback health check failed; operator action required' >&2
      failed=1
    fi
    if ! wait_worker; then
      echo 'Rollback worker check failed; operator action required' >&2
      failed=1
    fi
    if ! wait_panel; then
      echo 'Rollback panel check failed; operator action required' >&2
      failed=1
    fi
    if ! "${compose[@]}" up --no-deps -d caddy; then
      echo 'Could not restart Caddy; operator action required' >&2
      failed=1
    else
      reload_caddy_if_changed
    fi
    [[ $failed -eq 0 ]] && result=rolled_back
  else
    echo 'No previous SHA; first deployment needs operator action' >&2
  fi
  alert_ops deploy_rollback '🔴 Despliegue fallido: revisar estado de salud'
  record_deploy "$result"
  exit 1
}

# --remove-orphans: drops containers of services no longer defined (the single
# `worker` from before the split into inbound and outbound workers), which would otherwise keep running the old image.
"${compose[@]}" up --no-deps --remove-orphans -d "${app_svcs[@]}" || rollback
wait_health || rollback
wait_worker || rollback
wait_panel || rollback
"${compose[@]}" up --no-deps -d caddy || rollback
reload_caddy_if_changed
printf '%s\n' "$target" >var/.deployed-sha.tmp
mv var/.deployed-sha.tmp var/.deployed-sha
record_deploy deployed
alert_ops deploy_ok "🟢 Desplegado ${target:0:7}" informational
# never aborts or rolls back (DNS/certificate issuance can lag a first deploy,
# and reverting the image would not fix either); just makes sure an operator finds
# out if HTTPS stops answering. --resolve checks Caddy and its own certificate
# directly over loopback, without depending on DNS (which the external monitor
# already watches on its own); retried for up to a minute so a first deploy, where
# Caddy may still be requesting its certificate, doesn't report a false alarm.
if [[ -n ${PUBLIC_HOST:-} ]]; then
  https_ok=false
  https_deadline=$((SECONDS + ${AUTOBOT_HTTPS_CHECK_TIMEOUT:-60}))
  # localprod: Caddy's internal CA issues a certificate for `localhost` that
  # nothing trusts system-wide; production always keeps this unset and verifies
  # the real one.
  insecure=()
  [[ ${AUTOBOT_HTTPS_INSECURE:-false} == true ]] && insecure=(--insecure)
  while ((SECONDS < https_deadline)); do
    if curl --silent --show-error --fail --max-time 5 "${insecure[@]}" \
      --resolve "$PUBLIC_HOST:${AUTOBOT_CADDY_HTTPS_PORT:-443}:127.0.0.1" "https://$PUBLIC_HOST:${AUTOBOT_CADDY_HTTPS_PORT:-443}/health" >/dev/null 2>&1; then
      https_ok=true
      break
    fi
    sleep "${AUTOBOT_HTTPS_CHECK_INTERVAL:-5}"
  done
  if [[ $https_ok != true ]]; then
    echo 'HTTPS check failed after deploying; verify Caddy/TLS manually' >&2
    alert_ops deploy_https_check '🟡 HTTPS no respondió tras desplegar: revisar Caddy/TLS' informational
  fi
fi
echo "Deployed $target"
