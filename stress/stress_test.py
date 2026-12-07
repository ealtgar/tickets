#!/usr/bin/env python3
"""Prueba de carga controlada para la API de tickets.

Genera tráfico concurrente contra un despliegue local o remoto y mide latencia,
throughput y errores. Por seguridad:

- Contra un destino remoto hay que pasar ``--allow-remote``.
- Contra un destino remoto no se permite escribir datos (``--allow-writes``).
- Si el destino es remoto y no se indica ``--max-requests``, se limita a 100.

Ejemplos:

    # Local, mezcla de lecturas y escrituras
    python stress/stress_test.py --url http://127.0.0.1:8000 \
        --scenario mixed --users 20 --duration 10 --allow-writes

    # Producción, solo endpoints públicos y pocas peticiones
    python stress/stress_test.py \
        --url https://tickets-api-td83.onrender.com \
        --scenario public --users 2 --duration 5 --max-requests 10 \
        --allow-remote
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass
class Metrics:
    latencies: list[float] = field(default_factory=list)
    statuses: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)
    sent: int = 0
    completed: int = 0


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in LOCAL_HOSTS


def auth_headers(ctx: dict) -> dict[str, str]:
    if not ctx.get("token"):
        return {}
    return {"Authorization": f"Bearer {ctx['token']}"}


async def setup_context(client: httpx.AsyncClient, args) -> dict:
    """Prepara usuario, token y tickets para los escenarios autenticados."""
    ctx: dict = {"token": args.token, "ticket_ids": []}
    if args.scenario not in {"read", "mixed"}:
        return ctx

    if not ctx["token"]:
        if not args.username:
            if not args.allow_writes:
                raise SystemExit(
                    "El escenario requiere autenticación: pasa --token o "
                    "--username/--password, o usa --allow-writes en local."
                )
            username = f"stress_{uuid.uuid4().hex[:8]}"
            password = "Password123"
            register = await client.post(
                "/api/auth/register",
                json={
                    "username": username,
                    "email": f"{username}@example.com",
                    "password": password,
                },
            )
            if register.status_code not in (201, 400):
                raise SystemExit(
                    f"No se pudo registrar el usuario de estrés: "
                    f"{register.status_code} {register.text}"
                )
        else:
            username = args.username
            password = args.password or ""

        login = await client.post(
            "/api/auth/login",
            data={"username": username, "password": password},
        )
        if login.status_code != 200:
            raise SystemExit(
                f"Login de estrés falló: {login.status_code} {login.text}"
            )
        ctx["token"] = login.json()["access_token"]

    listing = await client.get("/api/tickets", headers=auth_headers(ctx))
    if listing.status_code == 200:
        ctx["ticket_ids"] = [item["id"] for item in listing.json()["items"]]

    if args.scenario == "mixed" and args.allow_writes and not ctx["ticket_ids"]:
        created = await client.post(
            "/api/tickets",
            headers=auth_headers(ctx),
            json={
                "title": f"Ticket inicial de estrés {uuid.uuid4().hex[:6]}",
                "description": "Creado por stress_test.py",
                "priority": "medium",
            },
        )
        if created.status_code == 201:
            ctx["ticket_ids"].append(created.json()["id"])

    return ctx


async def do_request(
    client: httpx.AsyncClient, args, ctx: dict
) -> tuple[str, httpx.Response]:
    scenario = args.scenario

    if scenario == "health":
        return "health", await client.get("/health")

    if scenario == "public":
        if random.random() < 0.7:
            return "health", await client.get("/health")
        return "providers", await client.get("/api/auth/oauth/providers")

    if scenario == "read":
        response = await client.get(
            "/api/tickets",
            headers=auth_headers(ctx),
            params={"limit": 10},
        )
        if response.status_code == 200 and ctx["ticket_ids"]:
            ticket_id = random.choice(ctx["ticket_ids"])
            await client.get(
                f"/api/tickets/{ticket_id}", headers=auth_headers(ctx)
            )
        return "read", response

    # scenario == "mixed"
    roll = random.random()
    if args.allow_writes and roll < 0.15:
        response = await client.post(
            "/api/tickets",
            headers=auth_headers(ctx),
            json={
                "title": f"Ticket de carga {uuid.uuid4().hex[:8]}",
                "description": "Generado por la prueba de estrés",
                "priority": random.choice(["low", "medium", "high"]),
            },
        )
        if response.status_code == 201:
            ctx["ticket_ids"].append(response.json()["id"])
        return "create_ticket", response

    if args.allow_writes and roll < 0.30 and ctx["ticket_ids"]:
        ticket_id = random.choice(ctx["ticket_ids"])
        response = await client.post(
            f"/api/tickets/{ticket_id}/comments",
            headers=auth_headers(ctx),
            json={
                "author": "stress-test",
                "body": f"Comentario de carga {uuid.uuid4().hex[:8]}",
            },
        )
        return "create_comment", response

    if ctx["ticket_ids"] and roll < 0.55:
        ticket_id = random.choice(ctx["ticket_ids"])
        response = await client.get(
            f"/api/tickets/{ticket_id}", headers=auth_headers(ctx)
        )
        return "get_ticket", response

    response = await client.get(
        "/api/tickets",
        headers=auth_headers(ctx),
        params={"limit": 10},
    )
    return "list_tickets", response


async def worker(
    worker_id: int,
    client: httpx.AsyncClient,
    args,
    ctx: dict,
    metrics: Metrics,
    lock: asyncio.Lock,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        async with lock:
            if args.max_requests and metrics.sent >= args.max_requests:
                stop.set()
                return
            metrics.sent += 1

        started = time.perf_counter()
        try:
            label, response = await do_request(client, args, ctx)
            elapsed = time.perf_counter() - started
            async with lock:
                metrics.latencies.append(elapsed)
                metrics.completed += 1
                metrics.statuses[response.status_code] += 1
                if response.status_code >= 400:
                    metrics.errors[f"{label}: HTTP {response.status_code}"] += 1
        except Exception as exc:  # noqa: BLE001 - queremos contar cualquier fallo
            elapsed = time.perf_counter() - started
            async with lock:
                metrics.latencies.append(elapsed)
                metrics.completed += 1
                metrics.errors[f"{type(exc).__name__}: {exc}"] += 1

        if args.think_time > 0 and not stop.is_set():
            await asyncio.sleep(args.think_time)


async def stop_after(seconds: float, stop: asyncio.Event) -> None:
    await asyncio.sleep(seconds)
    stop.set()


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = (len(ordered) - 1) * pct / 100
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    weight = index - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def print_report(args, metrics: Metrics, elapsed: float) -> float:
    total = metrics.completed
    error_count = sum(metrics.errors.values())
    error_rate = (error_count / total * 100) if total else 0.0
    throughput = total / elapsed if elapsed > 0 else 0.0

    print()
    print("=" * 62)
    print("RESULTADO DE LA PRUEBA DE CARGA")
    print("=" * 62)
    print(f"Objetivo:          {args.url}")
    print(f"Escenario:         {args.scenario}")
    print(f"Concurrencia:      {args.users} usuarios virtuales")
    print(f"Duración real:     {elapsed:.2f} s")
    print(f"Peticiones:        {metrics.sent} enviadas / {total} completadas")
    print(f"Throughput:        {throughput:.2f} peticiones/s")
    print(f"Errores:           {error_count} ({error_rate:.2f}%)")

    if metrics.latencies:
        print(
            "Latencia (s):      "
            f"min={min(metrics.latencies):.3f} "
            f"avg={statistics.mean(metrics.latencies):.3f} "
            f"p50={percentile(metrics.latencies, 50):.3f} "
            f"p95={percentile(metrics.latencies, 95):.3f} "
            f"p99={percentile(metrics.latencies, 99):.3f} "
            f"max={max(metrics.latencies):.3f}"
        )

    if metrics.statuses:
        print("Códigos HTTP:      " + ", ".join(
            f"{code}={count}" for code, count in sorted(metrics.statuses.items())
        ))

    if metrics.errors:
        print("Errores principales:")
        for message, count in metrics.errors.most_common(5):
            print(f"  - {message}: {count}")

    return error_rate


async def run(args) -> int:
    timeout = httpx.Timeout(args.timeout)
    limits = httpx.Limits(
        max_connections=max(args.users * 2, 10),
        max_keepalive_connections=max(args.users, 10),
    )
    headers = {"User-Agent": "tickets-stress-test/1.0 (prueba controlada)"}

    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"),
        timeout=timeout,
        limits=limits,
        headers=headers,
    ) as client:
        try:
            health = await client.get("/health")
        except httpx.HTTPError as exc:
            print(f"No se pudo contactar con {args.url}: {exc}", file=sys.stderr)
            return 2
        if health.status_code != 200:
            print(
                f"Health check falló: {health.status_code} {health.text}",
                file=sys.stderr,
            )
            return 2

        try:
            ctx = await setup_context(client, args)
        except SystemExit as exc:
            print(str(exc), file=sys.stderr)
            return 2

        metrics = Metrics()
        lock = asyncio.Lock()
        stop = asyncio.Event()
        started = time.perf_counter()

        workers = [
            asyncio.create_task(
                worker(i, client, args, ctx, metrics, lock, stop)
            )
            for i in range(args.users)
        ]
        duration_task = None
        if args.duration > 0:
            duration_task = asyncio.create_task(stop_after(args.duration, stop))

        await asyncio.gather(*workers)
        stop.set()
        if duration_task:
            duration_task.cancel()
            try:
                await duration_task
            except asyncio.CancelledError:
                pass

        elapsed = time.perf_counter() - started

    error_rate = print_report(args, metrics, elapsed)
    return 1 if error_rate > args.max_error_rate else 0


def parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        description="Prueba de carga controlada para Tickets API.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--scenario",
        choices=["health", "public", "read", "mixed"],
        default="public",
        help="health=solo /health; public=health+providers; "
        "read=listar/ver tickets; mixed=lecturas+escrituras",
    )
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument(
        "--max-requests",
        type=int,
        default=0,
        help="0 = sin límite (limitado a 100 si el destino es remoto)",
    )
    parser.add_argument("--think-time", type=float, default=0.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--token", default=None)
    parser.add_argument("--username", default=None)
    parser.add_argument("--password", default=None)
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="Permite crear tickets/comentarios (solo local)",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Permite apuntar a un host que no sea localhost",
    )
    parser.add_argument(
        "--max-error-rate",
        type=float,
        default=1.0,
        help="Porcentaje de errores a partir del cual se devuelve código 1",
    )
    parser.add_argument("--json", action="store_true", help="Salida JSON")
    args = parser.parse_args(argv)

    remote = not is_local(args.url)
    if remote and not args.allow_remote:
        parser.error(
            "Destino remoto detectado. Añade --allow-remote y limita "
            "--max-requests para evitar generar una carga abusiva."
        )
    if remote and args.allow_writes:
        parser.error(
            "Por seguridad no se permiten escrituras en un despliegue remoto."
        )
    if remote and args.max_requests == 0:
        args.max_requests = 100
        print(
            "[seguridad] Destino remoto: límite automático de 100 peticiones.",
            file=sys.stderr,
        )
    if args.scenario in {"read", "mixed"}:
        if not (args.token or args.username or args.allow_writes):
            parser.error(
                "El escenario autenticado necesita --token, "
                "--username/--password o --allow-writes (local)."
            )
    if args.max_requests <= 0 and args.duration <= 0:
        parser.error("Indica --duration > 0 o --max-requests > 0.")
    if args.users <= 0:
        parser.error("--users debe ser mayor que 0.")
    return args


def main() -> int:
    args = parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
