"""Configuración común de las pruebas funcionales.

Las pruebas funcionales comprueban el comportamiento de la aplicación desde
fuera: se hacen peticiones HTTP reales a la API y se verifica la respuesta.
No nos importa cómo está implementado por dentro, sino que el usuario reciba
lo que el sistema promete (crear un ticket, que otro usuario no pueda verlo,
que un token caducado no sirva, etc.).

Para que las pruebas no toquen la base de datos real usamos un archivo SQLite
temporal en /tmp/opencode. La aplicación se importa DESPUÉS de definir
DATABASE_URL para que SQLAlchemy cree el motor contra ese archivo.
"""

import os
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# Permite importar el paquete "app" aunque pytest se ejecute desde otra ruta.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

TEST_DB = Path("/tmp/opencode/tickets-functional-tests.db")
TEST_DB.parent.mkdir(parents=True, exist_ok=True)

# Estas variables se definen antes de importar la app.
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["SECRET_KEY"] = "functional-test-secret"
os.environ["REFRESH_SECRET_KEY"] = "functional-test-refresh-secret"
os.environ["REFRESH_COOKIE_SECURE"] = "false"
os.environ["REFRESH_COOKIE_SAMESITE"] = "lax"
os.environ["CORS_ORIGINS"] = "*"
# Sin credenciales OAuth para probar también el caso "proveedor no configurado".
os.environ["GITHUB_CLIENT_ID"] = ""
os.environ["GITHUB_CLIENT_SECRET"] = ""
os.environ["GOOGLE_CLIENT_ID"] = ""
os.environ["GOOGLE_CLIENT_SECRET"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app import crud, models, schemas  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

DEFAULT_PASSWORD = "Password123"


@dataclass
class UserSession:
    """Un usuario de prueba con su propio cliente HTTP y su cookie de sesión."""

    client: TestClient
    user_id: int
    username: str
    email: str
    password: str
    access_token: str
    refresh_token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


@pytest.fixture(autouse=True)
def reset_database():
    """Cada prueba empieza con la base de datos vacía (aislamiento)."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def make_user():
    """Fábrica de usuarios.

    Registra y hace login por la API. El rol se cambia directamente en la base
    de datos porque la aplicación no tiene un endpoint para asignar roles.
    Cada usuario recibe su propio TestClient para no mezclar cookies.
    """
    clients: list[TestClient] = []

    def _make(role: str = "user", prefix: str = "user") -> UserSession:
        username = f"{prefix}_{uuid.uuid4().hex[:8]}"
        email = f"{username}@example.com"
        client = TestClient(app)
        clients.append(client)

        response = client.post(
            "/api/auth/register",
            json={
                "username": username,
                "email": email,
                "password": DEFAULT_PASSWORD,
            },
        )
        assert response.status_code == 201, response.text
        user_id = response.json()["id"]

        if role != "user":
            with SessionLocal() as db:
                user = crud.get_user(db, user_id)
                user.role = models.UserRole(role)
                db.commit()

        login = client.post(
            "/api/auth/login",
            data={"username": username, "password": DEFAULT_PASSWORD},
        )
        assert login.status_code == 200, login.text
        tokens = login.json()

        return UserSession(
            client=client,
            user_id=user_id,
            username=username,
            email=email,
            password=DEFAULT_PASSWORD,
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
        )

    yield _make

    for client in clients:
        client.close()


@pytest.fixture
def client():
    """Cliente HTTP anónimo (sin sesión)."""
    test_client = TestClient(app)
    yield test_client
    test_client.close()


def create_ticket(
    user: UserSession,
    *,
    title: str,
    description: str | None = None,
    status: str = "open",
    priority: str = "medium",
) -> dict:
    """Atajo para crear un ticket por la API y comprobar que se creó."""
    response = user.client.post(
        "/api/tickets",
        headers=user.headers,
        json={
            "title": title,
            "description": description,
            "status": status,
            "priority": priority,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def new_ticket():
    """Expone el atajo ``create_ticket`` a las pruebas."""
    return create_ticket


# ---------------------------------------------------------------------------
# Servidor real + navegador para las pruebas funcionales de la interfaz web
# ---------------------------------------------------------------------------


@dataclass
class WebServer:
    base_url: str
    db_path: Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def web_server():
    """Arranca Uvicorn con una base SQLite propia para las pruebas de UI.

    Es un servidor HTTP real, no el TestClient de FastAPI, porque el navegador
    necesita una URL a la que conectarse.
    """
    db_path = Path("/tmp/opencode/tickets-browser-tests.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    database_url = f"sqlite:///{db_path}"

    setup_engine = create_engine(
        database_url, connect_args={"timeout": 10}
    )
    Base.metadata.create_all(bind=setup_engine)
    setup_engine.dispose()

    port = _free_port()
    env = os.environ.copy()
    env.update(
        DATABASE_URL=database_url,
        SECRET_KEY="web-test-secret",
        REFRESH_SECRET_KEY="web-test-refresh-secret",
        REFRESH_COOKIE_SECURE="false",
        REFRESH_COOKIE_SAMESITE="lax",
        CORS_ORIGINS="*",
        PYTHONUNBUFFERED="1",
    )

    log_path = Path("/tmp/opencode/uvicorn-web-tests.log")
    log_file = log_path.open("w")
    process = subprocess.Popen(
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
        cwd=PROJECT_ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"

    try:
        ready = False
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            try:
                response = httpx.get(f"{base_url}/health", timeout=1.0)
                if response.status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)

        if not ready:
            log_file.flush()
            log = log_path.read_text(errors="replace")
            raise RuntimeError(
                f"El servidor de pruebas no arrancó. Log:\n{log}"
            )

        yield WebServer(base_url=base_url, db_path=db_path)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log_file.close()


@pytest.fixture(scope="session")
def browser():
    """Navegador Chromium de Playwright.

    Por defecto es headless. Para verlo en pantalla:
        HEADED=1 SLOW_MO=300 pytest -m web
    """
    from playwright.sync_api import sync_playwright

    headless = os.getenv("HEADED", "0") != "1"
    slow_mo = int(os.getenv("SLOW_MO", "0"))

    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(
            headless=headless, slow_mo=slow_mo
        )
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    """Página nueva con cookies y localStorage aislados por prueba."""
    context = browser.new_context(
        viewport={"width": 1280, "height": 900},
        locale="es-ES",
    )
    new_page = context.new_page()
    new_page.set_default_timeout(10_000)
    new_page.set_default_navigation_timeout(30_000)
    yield new_page
    context.close()


@pytest.fixture
def browser_admin(web_server):
    """Crea un administrador directamente en la base del servidor de UI.

    La aplicación no tiene endpoint para asignar roles, así que para probar
    acciones de admin desde la interfaz sembramos el usuario en la BD.
    """
    username = f"admin_{uuid.uuid4().hex[:8]}"
    password = DEFAULT_PASSWORD
    admin_engine = create_engine(
        f"sqlite:///{web_server.db_path}",
        connect_args={"timeout": 10},
    )
    with Session(admin_engine) as db:
        crud.create_user(
            db,
            schemas.UserCreate(
                username=username,
                email=f"{username}@example.com",
                password=password,
                role=models.UserRole.admin,
            ),
        )
    admin_engine.dispose()
    return username, password
