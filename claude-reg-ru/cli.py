#!/usr/bin/env python3
"""Консольный запуск без графического интерфейса."""

from __future__ import annotations

import argparse
import sys
import time

from claude_reg import settings as cfg
from claude_reg.engine import RegistrationEngine
from claude_reg.proxy_pool import ProxyPool, check_proxy


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Автоматическая регистрация Claude через CrowMail"
    )
    parser.add_argument("-n", "--count", type=int, help="сколько аккаунтов создать")
    parser.add_argument("-i", "--interval", type=int, help="пауза между аккаунтами, сек")
    parser.add_argument("--domain", help="домен CrowMail")
    parser.add_argument("--api-key", help="ключ CrowMail dk_… (для приватного домена)")
    parser.add_argument("--proxy", action="append", default=[], help="прокси, можно несколько")
    parser.add_argument("--headless", action="store_true", help="без окна браузера")
    parser.add_argument("--check-proxies", action="store_true", help="только проверить прокси")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    cfg.ensure_dirs()
    config = cfg.load_config()

    if args.domain:
        config["crowmail"]["domain"] = args.domain
    if args.api_key:
        config["crowmail"]["api_key"] = args.api_key
    if args.count:
        config["register"]["count"] = args.count
    if args.interval is not None:
        config["register"]["interval"] = args.interval
    if args.headless:
        config["browser"]["headless"] = True
    if args.proxy:
        pool = ProxyPool.from_config(config["proxy"])
        added, errors = pool.add_many(args.proxy)
        config["proxy"] = pool.to_config()
        print(f"Добавлено прокси: {added}")
        for error in errors:
            print(f"  пропущено: {error}")
    cfg.save_config(config)

    if args.check_proxies:
        pool = ProxyPool.from_config(config["proxy"])
        if not pool.items:
            print("Список прокси пуст")
            return 1
        for proxy in pool.items:
            ok, latency, error = check_proxy(proxy)
            mark = "OK" if ok else "НЕТ"
            print(f"{mark:3} {proxy.raw} {int(latency * 1000)} мс {error}")
        return 0

    def emit(level: str, message: str) -> None:
        print(f"{time.strftime('%H:%M:%S')} [{level:7}] {message}", flush=True)

    engine = RegistrationEngine(config, emit)
    results = engine.run(config["register"]["count"], config["register"]["interval"])
    ok = sum(1 for item in results if item.success)
    print(f"Итог: {ok} из {len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
