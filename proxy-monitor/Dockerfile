FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS debian-package
WORKDIR /build
COPY --chmod=0644 app.py monitor.py settings.py /pkg/usr/lib/proxymonitor/
COPY --chmod=0644 README.md /pkg/usr/share/doc/proxymonitor/
COPY --chmod=0644 .env.example /pkg/usr/share/doc/proxymonitor/env.example
COPY --chmod=0644 packaging/debian/control /pkg/DEBIAN/control
COPY --chmod=0755 packaging/debian/proxymonitor /pkg/usr/bin/proxymonitor
RUN find /pkg -type d -exec chmod 0755 {} + \
    && mkdir /out \
    && dpkg-deb --root-owner-group --build /pkg /out/proxymonitor_1.1.0_all.deb \
    && dpkg-deb --info /out/proxymonitor_1.1.0_all.deb

FROM scratch AS package
COPY --from=debian-package /out/ /

FROM debian:bookworm-slim AS image

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl python3 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/data \
    && chown 65532:65532 /app/data

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 \
    PROXYMON_SOURCES_FILE=/app/data/sources.txt
COPY app.py monitor.py settings.py ./
USER 65532:65532
RUN python3 /app/app.py --help >/dev/null && curl --version >/dev/null
VOLUME ["/app/data"]
ENTRYPOINT ["python3", "/app/app.py"]
CMD ["--watch"]
