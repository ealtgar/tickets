"""Comprobaciones locales de resistencia a abuso y DDoS.

Son pruebas de seguridad: simulan una ráfaga de intentos de login y un cuerpo
de petición desproporcionado. No se ejecutan contra producción.
"""

from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

pytestmark = pytest.mark.ddos


def _burst_login(base_url: str, requests: int = 60, workers: int = 20) -> list[int]:
    def attempt(index: int) -> int:
        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            response = client.post(
                "/api/auth/login",
                data={
                    "username": f"victima_{index}",
                    "password": "intento-invalido",
                },
            )
            return response.status_code

    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(attempt, range(requests)))


def test_rafaga_de_login_no_provoca_errores_5xx(web_server):
    """Una ráfaga de logins fallidos no debe tumbar el servidor."""
    statuses = _burst_login(web_server.base_url)

    assert statuses, "No se envió ninguna petición"
    assert all(status < 500 for status in statuses), (
        f"La ráfaga produjo errores 5xx: {sorted(set(statuses))}"
    )

    with httpx.Client(base_url=web_server.base_url, timeout=10.0) as client:
        health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "healthy"}


@pytest.mark.xfail(
    reason="Hallazgo: no hay rate limiting; una ráfaga de logins nunca "
    "devuelve 429. Si se añade un middleware, esta prueba pasará.",
    strict=False,
)
def test_rafaga_de_login_esta_limitada(web_server):
    """Tras suficientes intentos seguidos, la API debería responder 429."""
    statuses = _burst_login(web_server.base_url, requests=100, workers=25)

    assert 429 in statuses, (
        "No se observó rate limiting: todos los intentos fueron procesados. "
        f"Códigos: {sorted(set(statuses))}"
    )


def test_payload_grande_se_rechaza_sin_error_500(web_server):
    """Un cuerpo enorme debe rechazarse de forma controlada, no con un 500."""
    huge = "A" * (1024 * 1024)  # 1 MiB
    with httpx.Client(base_url=web_server.base_url, timeout=30.0) as client:
        response = client.post(
            "/api/auth/register",
            json={
                "username": huge,
                "email": "payload@example.com",
                "password": "Password123",
            },
        )

    assert response.status_code in (413, 414, 422), (
        "El servidor no rechazó el payload grande de forma controlada: "
        f"{response.status_code} {response.text[:200]}"
    )
