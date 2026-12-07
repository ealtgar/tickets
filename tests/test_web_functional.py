"""Pruebas funcionales de la interfaz web con Playwright.

Aquí no se llama a la API directamente: se abre un navegador Chromium, se
hacen clics y se escribe en los campos como lo haría una persona. Se verifica
lo que aparece en pantalla y también que el estado de la sesión se conserve.
"""

import uuid

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.web

PASSWORD = "Password123"


# ---------------------------------------------------------------------------
# Helpers de navegación
# ---------------------------------------------------------------------------


def unique_user(prefix: str = "ui") -> tuple[str, str, str]:
    username = f"{prefix}_{uuid.uuid4().hex[:8]}"
    return username, f"{username}@example.com", PASSWORD


def go_to_app(page, base_url: str) -> None:
    page.goto(base_url)
    expect(page.locator("#auth-view")).to_be_visible()


def register_via_ui(page, base_url: str, prefix: str = "ui") -> tuple[str, str, str]:
    username, email, password = unique_user(prefix)
    go_to_app(page, base_url)

    page.click("#toggle-auth")
    expect(page.locator("#register-form")).to_be_visible()
    page.fill("#register-username", username)
    page.fill("#register-email", email)
    page.fill("#register-password", password)
    page.click("#register-form button[type='submit']")

    expect(page.locator("#toast")).to_contain_text("Cuenta creada")
    expect(page.locator("#login-form")).to_be_visible()
    return username, email, password


def login_via_ui(page, base_url: str, username: str, password: str) -> None:
    go_to_app(page, base_url)
    page.fill("#login-username", username)
    page.fill("#login-password", password)
    page.click("#login-form button[type='submit']")

    expect(page.locator("#app-view")).to_be_visible()
    expect(page.locator("#current-user")).to_have_text(username)


def register_and_login(page, base_url: str, prefix: str = "ui") -> str:
    username, _, password = register_via_ui(page, base_url, prefix)
    login_via_ui(page, base_url, username, password)
    return username


def create_ticket_via_ui(
    page,
    *,
    title: str,
    description: str = "",
    priority: str = "medium",
    status: str = "open",
) -> None:
    page.click("#new-ticket-btn")
    expect(page.locator("#modal")).to_be_visible()
    page.fill("#create-title", title)
    page.fill("#create-description", description)
    page.select_option("#create-priority", priority)
    page.select_option("#create-status", status)
    page.click("#create-form button[type='submit']")

    expect(page.locator("#modal")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text("Ticket creado")
    expect(page.locator(".ticket-title", has_text=title)).to_be_visible()


def open_ticket(page, title: str) -> None:
    page.locator(".ticket", has_text=title).click()
    expect(page.locator("#modal")).to_be_visible()
    expect(page.locator("#modal h2")).to_have_text(title)


def add_comment_via_ui(page, body: str) -> None:
    page.fill("#comment-body", body)
    page.click("#comment-form button[type='submit']")
    expect(page.locator("#comment-list")).to_contain_text(body)


def api_create_ticket(
    page,
    base_url: str,
    token: str,
    *,
    title: str,
    description: str = "",
    status: str = "open",
    priority: str = "medium",
) -> dict:
    response = page.request.post(
        f"{base_url}/api/tickets",
        headers={"Authorization": f"Bearer {token}"},
        data={
            "title": title,
            "description": description or None,
            "status": status,
            "priority": priority,
        },
    )
    assert response.ok, response.text()
    return response.json()


def session_token(page) -> str:
    token = page.evaluate("localStorage.getItem('tickets_token')")
    assert token, "La interfaz no guardó el access token"
    return token


# ---------------------------------------------------------------------------
# Pruebas
# ---------------------------------------------------------------------------


def test_pagina_carga_y_muestra_login(page, web_server):
    """La SPA arranca, muestra el login y los botones OAuth."""
    go_to_app(page, web_server.base_url)

    expect(page).to_have_title("Tickets")
    expect(page.locator("#login-form")).to_be_visible()
    expect(page.locator("#register-form")).to_be_hidden()
    expect(page.locator("#login-username")).to_be_visible()
    expect(page.locator("#login-password")).to_be_visible()
    expect(page.locator(".btn-oauth-github")).to_be_visible()
    expect(page.locator(".btn-oauth-google")).to_be_visible()


@pytest.mark.xfail(
    reason="Hallazgo: el frontend convierte cualquier 401 en 'Sesión expirada', "
    "así que un login incorrecto no muestra 'Usuario o contraseña incorrectos'",
    strict=False,
)
def test_login_incorrecto_muestra_error(page, web_server):
    """Credenciales malas: se queda en el login y muestra un aviso."""
    go_to_app(page, web_server.base_url)
    page.fill("#login-username", "usuario_que_no_existe")
    page.fill("#login-password", "incorrecta")
    page.click("#login-form button[type='submit']")

    expect(page.locator("#toast")).to_contain_text("Usuario o contraseña incorrectos")
    expect(page.locator("#auth-view")).to_be_visible()
    expect(page.locator("#app-view")).to_be_hidden()


def test_registro_login_y_sesion_persistente(page, web_server):
    """Registro, login y recarga: la sesión se recupera desde localStorage."""
    username = register_and_login(page, web_server.base_url, prefix="sesion")

    expect(page.locator("#app-view")).to_be_visible()
    expect(page.locator("#current-user")).to_have_text(username)
    expect(page.locator("#tickets")).to_contain_text("No hay tickets que mostrar.")
    assert page.evaluate("localStorage.getItem('tickets_session')") == "1"

    # Recargar la página debe mantener la sesión y volver a cargar los tickets.
    page.reload()
    expect(page.locator("#app-view")).to_be_visible()
    expect(page.locator("#current-user")).to_have_text(username)


def test_crear_ticket_desde_la_interfaz(page, web_server):
    """El formulario de nuevo ticket crea y pinta el ticket en el listado."""
    register_and_login(page, web_server.base_url, prefix="crear")
    title = "Error al iniciar sesión UI"
    description = "El botón de entrar no responde"

    create_ticket_via_ui(
        page,
        title=title,
        description=description,
        priority="high",
        status="open",
    )

    ticket = page.locator(".ticket", has_text=title)
    expect(ticket).to_be_visible()
    expect(ticket.locator(".ticket-desc")).to_have_text(description)
    expect(ticket.locator(".badge.priority-high")).to_have_text("Alta")
    expect(ticket.locator(".badge.status-open")).to_have_text("Abierto")

    # El modal se cerró tras crear.
    expect(page.locator("#modal")).to_be_hidden()


def test_abrir_ticket_y_anadir_comentario(page, web_server):
    """El detalle muestra los datos y permite añadir un comentario."""
    register_and_login(page, web_server.base_url, prefix="comentar")
    title = "Ticket con comentario UI"
    create_ticket_via_ui(page, title=title, description="Detalle del ticket")

    open_ticket(page, title)
    expect(page.locator("#modal")).to_contain_text("Todavía no hay comentarios.")
    expect(page.locator("#modal h3")).to_have_text("Comentarios (0)")

    body = "Estoy revisando este problema desde la interfaz"
    add_comment_via_ui(page, body)

    expect(page.locator("#comment-list")).to_contain_text(body)
    expect(page.locator("#modal h3")).to_have_text("Comentarios (1)")


def test_filtros_y_busqueda(page, web_server):
    """Los filtros de estado/prioridad y la búsqueda actualizan el listado."""
    register_and_login(page, web_server.base_url, prefix="filtros")
    token = session_token(page)

    api_create_ticket(
        page,
        web_server.base_url,
        token,
        title="Fallo de login",
        description="No carga el formulario",
        status="open",
        priority="high",
    )
    api_create_ticket(
        page,
        web_server.base_url,
        token,
        title="Mejora de rendimiento",
        description="Optimizar consultas",
        status="in_progress",
        priority="low",
    )
    api_create_ticket(
        page,
        web_server.base_url,
        token,
        title="Documentación",
        description="Actualizar el manual",
        status="closed",
        priority="medium",
    )

    page.reload()
    expect(page.locator(".ticket-title")).to_have_count(3)

    page.select_option("#filter-status", "in_progress")
    expect(page.locator(".ticket-title")).to_have_count(1)
    expect(page.locator(".ticket-title")).to_have_text("Mejora de rendimiento")

    page.select_option("#filter-status", "")
    expect(page.locator(".ticket-title")).to_have_count(3)

    page.fill("#search", "manual")
    expect(page.locator(".ticket-title")).to_have_count(1)
    expect(page.locator(".ticket-title")).to_have_text("Documentación")

    page.fill("#search", "no-existe-esto")
    expect(page.locator("#tickets")).to_contain_text("No hay tickets que mostrar.")

    page.fill("#search", "")
    page.select_option("#filter-priority", "low")
    expect(page.locator(".ticket-title")).to_have_count(1)
    expect(page.locator(".ticket-title")).to_have_text("Mejora de rendimiento")


def test_paginacion(page, web_server):
    """Con más de 10 tickets se puede pasar de página y volver."""
    register_and_login(page, web_server.base_url, prefix="paginas")
    token = session_token(page)

    for index in range(11):
        api_create_ticket(
            page,
            web_server.base_url,
            token,
            title=f"Ticket paginado {index:02d}",
        )

    page.reload()
    expect(page.locator(".ticket-title")).to_have_count(10)
    expect(page.locator("#page-info")).to_have_text("1–10 de 11")
    expect(page.locator("#prev-page")).to_be_disabled()

    page.click("#next-page")
    expect(page.locator(".ticket-title")).to_have_count(1)
    expect(page.locator("#page-info")).to_have_text("11–11 de 11")
    expect(page.locator("#next-page")).to_be_disabled()

    page.click("#prev-page")
    expect(page.locator("#page-info")).to_have_text("1–10 de 11")
    expect(page.locator("#prev-page")).to_be_disabled()


def test_cerrar_sesion(page, web_server):
    """El botón Salir limpia la sesión y vuelve al formulario de login."""
    register_and_login(page, web_server.base_url, prefix="logout")
    assert page.evaluate("localStorage.getItem('tickets_token')")

    page.click("#logout-btn")

    expect(page.locator("#auth-view")).to_be_visible()
    expect(page.locator("#app-view")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text("Sesión finalizada")
    assert page.evaluate("localStorage.getItem('tickets_token')") is None


def test_admin_elimina_ticket(page, web_server, browser_admin):
    """Un admin puede borrar un ticket desde el detalle, aceptando el confirm."""
    username, password = browser_admin
    login_via_ui(page, web_server.base_url, username, password)
    title = "Ticket que el admin va a borrar"
    create_ticket_via_ui(page, title=title)
    open_ticket(page, title)

    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#delete-ticket")

    expect(page.locator("#modal")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text("Ticket eliminado")
    expect(page.locator(".ticket-title", has_text=title)).to_have_count(0)


# ---------------------------------------------------------------------------
# Hallazgo: borrar comentario desde la interfaz no funciona
# ---------------------------------------------------------------------------


@pytest.mark.xfail(
    reason="Hallazgo: el botón Eliminar comentario llama a /api/comments/{id}, "
    "pero la ruta existe en /api/tickets/comments/{id} y devuelve 405",
    strict=False,
)
def test_eliminar_comentario_desde_la_interfaz(page, web_server, browser_admin):
    """Desde el detalle, el admin debe poder borrar un comentario."""
    username, password = browser_admin
    login_via_ui(page, web_server.base_url, username, password)
    title = "Ticket para borrar comentario UI"
    create_ticket_via_ui(page, title=title)
    open_ticket(page, title)

    body = "Comentario que debería desaparecer"
    add_comment_via_ui(page, body)
    expect(page.locator("#modal h3")).to_have_text("Comentarios (1)")

    page.click("[data-delete-comment]")

    expect(page.locator("#comment-list")).not_to_contain_text(body, timeout=3_000)
    expect(page.locator("#modal h3")).to_have_text("Comentarios (0)")
