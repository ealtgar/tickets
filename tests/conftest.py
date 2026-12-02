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
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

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

from app import crud, models  # noqa: E402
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
