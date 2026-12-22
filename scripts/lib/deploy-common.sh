#!/bin/bash
# Shared helpers for DevMind blue/green deployment scripts.

GRACE_HEALTH_RETRIES="${GRACE_HEALTH_RETRIES:-100}"
GRACE_HEALTH_INTERVAL="${GRACE_HEALTH_INTERVAL:-3}"

detect_compose() {
    if docker compose version >/dev/null 2>&1; then
        COMPOSE=(docker compose)
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE=(docker-compose)
    else
        die "Neither 'docker compose' nor 'docker-compose' is available."
    fi
}

compose() {
    "${COMPOSE[@]}" "$@"
}

current_color() {
    cat "$DEPLOY_PATH/.active_color" 2>/dev/null || echo "blue"
}

other_color() {
    [ "$1" = "green" ] && echo "blue" || echo "green"
}

color_version() {
    local color="$1"
    if [ -f "$DEPLOY_PATH/.color_versions" ]; then
        sed -n "s/^${color}=//p" "$DEPLOY_PATH/.color_versions" | tail -1
    fi
}

write_color_version() {
    local color="$1" version="$2"
    local file="$DEPLOY_PATH/.color_versions"
    touch "$file"
    grep -v "^${color}=" "$file" > "${file}.tmp" || true
    printf "%s=%s\n" "$color" "$version" >> "${file}.tmp"
    mv "${file}.tmp" "$file"
}

wait_for_healthy_container() {
    local container="$1"
    local i status
    for i in $(seq 1 "$GRACE_HEALTH_RETRIES"); do
        status=$(
            docker inspect \
                --format='{{if .State.Health}}{{.State.Health.Status}}{{end}}' \
                "$container" 2>/dev/null || true
        )
        if [ "$status" = "healthy" ]; then
            return 0
        fi
        sleep "$GRACE_HEALTH_INTERVAL"
    done
    status=$(
        docker inspect \
            --format='{{if .State.Health}}{{.State.Health.Status}}{{end}}' \
            "$container" 2>/dev/null || true
    )
    [ "$status" = "healthy" ]
}

read_renderer_version() {
    local container="$1" version
    version="$(docker exec "$container" python manage.py shell -c \
        'from quotation.services.export_renderer import CURRENT_RENDERER_VERSION; print(CURRENT_RENDERER_VERSION)' \
        | tail -n 1)" || return 1
    [[ "$version" =~ ^[A-Za-z0-9_.-]+$ ]] || return 1
    printf "%s" "$version"
}

# The preflight runs on the candidate image without starting a consumer.
# Include already-pinned jobs as well as the renderers used by both API colors.
renderer_compatibility_code() {
    cat <<'PYCODE'
import os
import sys
from quotation.models import ExportJob, ExportJobStatus
from quotation.services.export_renderer import SUPPORTED_RENDERER_VERSIONS

required = set(os.environ["DEPLOY_REQUIRED_RENDERER_VERSIONS"].split(","))
required.update(ExportJob.objects.filter(
    status__in=[
        ExportJobStatus.QUEUED,
        ExportJobStatus.RENDERING_EXCEL,
        ExportJobStatus.CONVERTING_PDF,
    ],
).values_list("renderer_version", flat=True).distinct())
missing = required - SUPPORTED_RENDERER_VERSIONS
if missing:
    print("Worker does not support required renderers:", ", ".join(sorted(missing)))
    sys.exit(1)
print("Worker supports all API and pending renderers.")
PYCODE
}

# Check this exact container, not any worker responding on the shared broker.
wait_for_ready_worker() {
    local expected_image_id="${1:-}" i running_image_id
    for i in $(seq 1 "$GRACE_HEALTH_RETRIES"); do
        running_image_id="$(docker inspect -f '{{.Image}}' \
            backend-worker 2>/dev/null || true)"
        if [ -n "$running_image_id" ] \
            && { [ -z "$expected_image_id" ] || [ "$running_image_id" = "$expected_image_id" ]; } \
            && docker exec backend-worker python -c '
import socket
import sys
from core.celery import app

node = "celery@" + socket.gethostname()
inspector = app.control.inspect(destination=[node], timeout=3)
queues = (inspector.active_queues() or {}).get(node, [])
tasks = (inspector.registered() or {}).get(node, [])
required = {"quotation_render", "document_archive"}
sys.exit(0 if required <= {queue["name"] for queue in queues}
         and "quotation.tasks.render_quotation_export" in tasks else 1)
' >/dev/null 2>&1; then
            return 0
        fi
        sleep "$GRACE_HEALTH_INTERVAL"
    done
    return 1
}

set_traffic_color() {
    local color="$1"
    local tmp_file upstream_file backup_file
    upstream_file="$DEPLOY_PATH/docker/nginx/conf.d/upstream.conf"
    log "Pointing nginx upstreams to ${color}"
    tmp_file="$(mktemp "${upstream_file}.XXXXXX")"
    backup_file="$(mktemp "${upstream_file}.backup.XXXXXX")"
    cp "$upstream_file" "$backup_file"
    sed -E \
        -e "s/backend-api-(blue|green)/backend-api-${color}/g" \
        -e "s/frontend-(blue|green)/frontend-${color}/g" \
        "$upstream_file" > "$tmp_file"
    mv "$tmp_file" "$upstream_file"
    if ! docker exec nginx nginx -t || ! docker exec nginx nginx -s reload; then
        log "nginx switch failed; restoring previous upstream configuration"
        mv "$backup_file" "$upstream_file"
        if ! docker exec nginx nginx -t || ! docker exec nginx nginx -s reload; then
            log "Unable to reload restored nginx configuration; inspect nginx"
        fi
        return 1
    fi
    rm -f "$backup_file"
    log "Traffic now points to ${color}"
}

switch_traffic() {
    local from="$1" to="$2"
    log "Switching nginx upstreams: ${from} -> ${to}"
    set_traffic_color "$to"
}
