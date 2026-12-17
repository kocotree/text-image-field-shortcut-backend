#!/bin/sh
# Deploy an already built digest from the app directory while ingress is idle.
set -eu
umask 077
printf '%s\n' "$IMAGE_DIGEST" | grep -Eq '^sha256:[0-9a-f]{64}$'
image="ghcr.io/kocotree/text-image-field-shortcut-backend@$IMAGE_DIGEST"
for file in .env.platform .env .env.storage .release compose.platform.yaml; do
    test -s "$file"
done
compose() {
    docker compose --env-file .release -f compose.platform.yaml "$@"
}
docker pull "$image"
# The previous config and image stay available on this host.
stage=$(mktemp -d .rollback.XXXXXXXX)
cp .release compose.platform.yaml "$stage/"
cp .incoming/compose.platform.yaml .compose.next
printf 'IMAGE_RELEASE=%s\n' "$image" > .release.next
docker compose --env-file .release.next -f .compose.next config --quiet
# Avoid interrupting any recent requests and queued work.
if docker compose --env-file .release -f compose.platform.yaml logs --since 25m backend | grep -q 'api.request.received:'; then
    echo "Recent image requests, retry in a quiet window." >&2
    exit 1
fi
start_and_check() {
    compose up -d --no-build --pull never --wait --wait-timeout 90 &&
    curl --fail --silent --show-error --noproxy '*' --max-time 10 --retry 3 --retry-all-errors \
        --resolve text-image-field-shortcut.kktree.cn:443:127.0.0.1 \
        https://text-image-field-shortcut.kktree.cn/health | grep -q healthy
}
if mv .compose.next compose.platform.yaml && mv .release.next .release && start_and_check; then
    echo "Verified release. Previous configuration in $stage"
else
    cp "$stage/.release" "$stage/compose.platform.yaml" .
    start_and_check || echo "Rollback needs attention" >&2
    exit 1
fi
