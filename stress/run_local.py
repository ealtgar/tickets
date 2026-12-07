#!/usr/bin/env python3
"""Arranca un servidor local aislado y ejecuta estrés + comprobación DDoS.

No usa PostgreSQL ni tus datos: crea /tmp/opencode/tickets-stress.db, arranca
Uvicorn en un puerto libre y lo apaga al terminar.

Uso:
    python stress/run_local.py
    python stress/run_local.py --users 30 --duration 15
    python stress/run_local.py --skip-ddos
    python stress/run_local.py --skip-stress --ddos-requests 200
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path("/tmp/opencode/tickets-stress.db")
LOG_PATH = Path("/tmp/opencode/uvicorn-stress.log")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def server_env(port: int) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        DATABASE_URL=f"sqlite:///{DB_PATH}",
        SECRET_KEY="stress-test-secret",
        REFRESH_SECRET_KEY="stress-test-refresh-secret",
        REFRESH_COOKIE_SECURE="false",
        REFRESH_COOKIE_SAMESITE="lax",
        CORS_ORIGINS="*",
        PYTHONUNBUFFERED="1",
        PORT=str(port),
    )
    return env


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Servidor local aislado + estrés + DDoS check.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument(
        "--max-requests", type=int, default=0, help="0 = sin límite"
    )
    parser.add_argument("--ddos-requests", type=int, default=100)
    parser.add_argument("--ddos-concurrency", type=int, default=20)
    parser.add_argument("--skip-stress", action="store_true")
    parser.add_argument("--skip-ddos", action="store_true")
    args = parser.parse_args()

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.unlink(missing_ok=True)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = server_env(port)

    print(f"Base de datos temporal: {DB_PATH}")
    print(f"Servidor local:         {base_url}")

    # Crear el esquema antes de arrancar Uvicorn.
    schema = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app import models  # noqa: F401  (registra las tablas)\n"
            "from app.database import Base, engine\n"
            "Base.metadata.create_all(bind=engine)",
        ],
        cwd=ROOT,
        env=env,
        check=False,
    )
    if schema.returncode != 0:
        print("No se pudo crear el esquema de la base de datos.", file=sys.stderr)
        return 2

    log_file = LOG_PATH.open("w")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )

    exit_code = 0
    try:
        ready = False
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if server.poll() is not None:
                break
            try:
                if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)

        if not ready:
            log_file.flush()
            print(
                f"El servidor no arrancó. Log:\n{LOG_PATH.read_text(errors='replace')}",
                file=sys.stderr,
            )
            return 2

        if not args.skip_stress:
            print("\n[1/2] Prueba de carga local")
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "stress" / "stress_test.py"),
                    "--url",
                    base_url,
                    "--scenario",
                    "mixed",
                    "--users",
                    str(args.users),
                    "--duration",
                    str(args.duration),
                    "--max-requests",
                    str(args.max_requests),
                    "--allow-writes",
                ],
                cwd=ROOT,
            )
            exit_code = max(exit_code, result.returncode)

        if not args.skip_ddos:
            print("\n[2/2] Comprobación de abuso/DDoS local")
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "stress" / "ddos_check.py"),
                    "--url",
                    base_url,
                    "--requests",
                    str(args.ddos_requests),
                    "--concurrency",
                    str(args.ddos_concurrency),
                    "--payload-check",
                ],
                cwd=ROOT,
            )
            exit_code = max(exit_code, result.returncode)
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        log_file.close()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
