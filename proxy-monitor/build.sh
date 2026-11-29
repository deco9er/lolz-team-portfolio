#!/bin/sh
set -eu
cd "$(dirname "$0")"

arch=${1:-amd64}
case "$arch" in
    amd64|arm64) ;;
    *) echo "Usage: sh build.sh [amd64|arm64]" >&2; exit 2 ;;
esac

mkdir -p dist
name="proxymonitor-linux-$arch"
docker buildx build --platform "linux/$arch" \
    --tag "proxymonitor:$arch" \
    --provenance=false --load .
docker image save --output "dist/$name.tar" "proxymonitor:$arch"
gzip -f "dist/$name.tar"
printf '%s\n' "dist/$name.tar.gz"

docker buildx build --target package --output type=local,dest=dist .
printf '%s\n' 'Готов пакет .deb в dist/'
