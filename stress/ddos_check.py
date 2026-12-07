#!/usr/bin/env python3
"""Comprobaciones de resistencia a abuso (DDoS) para Tickets API.

No pretende tumbar nada: lanza una ráfaga corta y controlada y comprueba si la
aplicación tiene defensas básicas:

1. ¿Limita peticiones repetidas? (respuesta 429)
2. ¿Se mantiene disponible? (no debe haber errores 5xx)
3. ¿Rechaza cuerpos de petición desproporcionados? (413/422, nunca 500)

Por defecto solo permite localhost. Para un despliegue remoto hace falta
``--allow-remote`` y el número de peticiones se limita automáticamente.
No ejecutes esto contra producción sin autorización.

Ejemplos:

    # Ráfaga local contra el login
    python stress/ddos_check.py --url http://127.0.0.1:8000

    # Incluir prueba de payload grande (solo local)
    python stress/ddos_check.py --url http://127.0.0.1:8000 --payload-check
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from collections import Counter
from urllib.parse import urlparse

import httpx

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in LOCAL_HOSTS


async def one_request(client: httpx.AsyncClient, args) -> tuple[int | None, float, str | None, dict]:
    started = time.perf_counter()
    try:
        if args.path == "health":
            response = await client.get("/health")
        elif args.path == "login":
            response = await client.post(
                "/api/auth/login",
                data={
                    "username": f"victima_{uuid.uuid4().hex[:6]}",
                    "password": "intento-invalido",
                },
            )
        else:  # register
            username = f"flood_{uuid.uuid4().hex[:10]}"
            response = await client.post(
                "/api/auth/register",
                json={
                    "username": username,
                    "email": f"{username}@example.com",
                    "password": "Password123",
                },
            )
        return response.status_code, time.perf_counter() - started, None, dict(response.headers)
    except Exception as exc:  # noqa: BLE001
        return None, time.perf_counter() - started, f"{type(exc).__name__}: {exc}", {}


async def burst(args) -> tuple[Counter, list[float], Counter, float]:
    statuses: Counter = Counter()
    errors: Counter = Counter()
    latencies: list[float] = []
    queue: asyncio.Queue[int] = asyncio.Queue()
    for index in range(args.requests):
        queue.put_nowait(index)

    limits = httpx.Limits(
        max_connections=max(args.concurrency * 2, 10),
        max_keepalive_connections=max(args.concurrency, 10),
    )

    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"),
        timeout=httpx.Timeout(args.timeout),
        limits=limits,
        headers={"User-Agent": "tickets-ddos-check/1.0 (prueba controlada)"},
    ) as client:

        async def worker() -> None:
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                status, latency, error, _headers = await one_request(client, args)
                latencies.append(latency)
                if error:
                    errors[error] += 1
                elif status is not None:
                    statuses[status] += 1
                if status is not None and status >= 500:
                    errors[f"HTTP {status}"] += 1

        started = time.perf_counter()
        await asyncio.gather(
            *(asyncio.create_task(worker()) for _ in range(args.concurrency))
        )
        elapsed = time.perf_counter() - started

    return statuses, latencies, errors, elapsed


async def payload_check(args) -> tuple[int, str]:
    """Envía un JSON enorme y comprueba que no provoque un 500."""
    huge = "A" * args.payload_kb * 1024
    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"),
        timeout=httpx.Timeout(args.timeout),
    ) as client:
        response = await client.post(
            "/api/auth/register",
            json={
                "username": huge,
                "email": f"{uuid.uuid4().hex[:8]}@example.com",
                "password": "Password123",
            },
        )
    return response.status_code, response.text[:200]


def print_report(args, statuses, latencies, errors, elapsed) -> bool:
    total = sum(statuses.values()) + sum(errors.values())
    five_xx = sum(
        count for key, count in errors.items() if key.startswith("HTTP 5")
    )
    rate_limited = statuses.get(429, 0)
    duration_avg = elapsed / total if total else 0

    print()
    print("=" * 62)
    print("COMPROBACIÓN DE ABUSO / DDOS")
    print("=" * 62)
    print(f"Objetivo:          {args.url}")
    print(f"Ráfaga:            {args.requests} peticiones")
    print(f"Concurrencia:      {args.concurrency}")
    print(f"Endpoint:          {'POST /api/auth/' + args.path if args.path != 'health' else 'GET /health'}")
    print(f"Duración:          {elapsed:.2f} s ({duration_avg * 1000:.0f} ms/petición)")
    if latencies:
        print(
            "Latencia (s):      "
            f"avg={statistics.mean(latencies):.3f} "
            f"p95={sorted(latencies)[int((len(latencies) - 1) * 0.95)]:.3f} "
            f"max={max(latencies):.3f}"
        )
    print(
        "Códigos HTTP:      "
        + ", ".join(f"{code}={count}" for code, count in sorted(statuses.items()))
    )
    print(f"Errores de red/5xx: {sum(errors.values())}")
    for message, count in errors.most_common(5):
        print(f"  - {message}: {count}")

    if rate_limited:
        print(f"Rate limiting:     SÍ detectado ({rate_limited} respuestas 429)")
    else:
        print("Rate limiting:     NO detectado (ninguna respuesta 429)")
        print(
            "  Recomendación: añadir un middleware de límite por IP para "
            "/api/auth/login y /api/auth/register."
        )

    if five_xx:
        print("Disponibilidad:    FALLO (hubo errores 5xx)")
    else:
        print("Disponibilidad:    OK (sin errores 5xx)")

    return five_xx == 0 and (rate_limited > 0 or not args.require_rate_limit)


async def run(args) -> int:
    try:
        async with httpx.AsyncClient(
            base_url=args.url.rstrip("/"), timeout=httpx.Timeout(args.timeout)
        ) as client:
            health = await client.get("/health")
            if health.status_code != 200:
                print(
                    f"Health check falló: {health.status_code} {health.text}",
                    file=sys.stderr,
                )
                return 2
    except httpx.HTTPError as exc:
        print(f"No se pudo contactar con {args.url}: {exc}", file=sys.stderr)
        return 2

    statuses, latencies, errors, elapsed = await burst(args)
    ok = print_report(args, statuses, latencies, errors, elapsed)

    if args.payload_check:
        print()
        print("-" * 62)
        print(f"Comprobación de payload grande ({args.payload_kb} KiB)")
        try:
            code, preview = await payload_check(args)
        except httpx.HTTPError as exc:
            print(f"  ERROR de red: {exc}")
            ok = False
        else:
            print(f"  HTTP {code}: {preview!r}")
            if code >= 500:
                print("  FALLO: el servidor devolvió un error 5xx.")
                ok = False
            elif code in (413, 414, 422):
                print("  OK: el cuerpo fue rechazado de forma controlada.")
            elif code == 201:
                print("  AVISO: aceptó un cuerpo enorme; considera limitar tamaño.")
            else:
                print(f"  Resultado inesperado: HTTP {code}")

    if args.json:
        print(
            json.dumps(
                {
                    "url": args.url,
                    "requests": args.requests,
                    "concurrency": args.concurrency,
                    "statuses": dict(statuses),
                    "latencies": latencies,
                    "errors": dict(errors),
                    "elapsed": elapsed,
                    "ok": ok,
                },
                indent=2,
            )
        )
    return 0 if ok else 1


def parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="Comprobación controlada de defensas ante abuso/DDoS.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--path",
        choices=["login", "register", "health"],
        default="login",
    )
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument(
        "--require-rate-limit",
        action="store_true",
        help="Devuelve error si no se observa ninguna respuesta 429",
    )
    parser.add_argument(
        "--payload-check",
        action="store_true",
        help="Envía además un cuerpo grande para comprobar su rechazo",
    )
    parser.add_argument("--payload-kb", type=int, default=1024)
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Permite un destino que no sea localhost (máx. 200 peticiones)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    remote = not is_local(args.url)
    if remote and not args.allow_remote:
        parser.error(
            "Destino remoto detectado. No se ejecuta sin --allow-remote; "
            "una prueba de abuso contra producción requiere autorización."
        )
    if remote:
        args.requests = min(args.requests, 200)
        args.concurrency = min(args.concurrency, 20)
        if args.path == "register":
            parser.error("No se permite crear cuentas en masa en un host remoto.")
        if args.payload_check:
            parser.error("La prueba de payload grande solo se permite en local.")
    if args.requests <= 0 or args.concurrency <= 0:
        parser.error("--requests y --concurrency deben ser mayores que 0.")
    return args


def main() -> int:
    args = parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
