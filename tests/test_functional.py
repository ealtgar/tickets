"""Pruebas funcionales de la API de tickets.

Cada prueba representa un escenario de negocio y habla con la API por HTTP,
igual que lo haría el frontend o un cliente con curl. Se comprueban tanto los
casos correctos ("feliz") como los errores y los permisos.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_health_responde_ok(client):
    """La API está viva y responde al health check."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_registro_login_y_perfil(client):
    """Flujo básico de alta: registro, duplicados, login y /me."""
    payload = {
        "username": "ana_funcional",
        "email": "ana_funcional@example.com",
        "password": "secreto123",
    }

    registro = client.post("/api/auth/register", json=payload)

    assert registro.status_code == 201, registro.text
    creado = registro.json()
    assert creado["username"] == payload["username"]
    assert creado["email"] == payload["email"]
    assert creado["role"] == "user"
    assert creado["is_active"] is True
    # La contraseña (ni su hash) debe salir en la respuesta.
    assert "password" not in creado
    assert "hashed_password" not in creado

    # No se puede repetir el nombre de usuario ni el correo.
    mismo_usuario = client.post(
        "/api/auth/register",
        json={**payload, "email": "otro@example.com"},
    )
    assert mismo_usuario.status_code == 400
    assert "usuario" in mismo_usuario.json()["detail"].lower()

    mismo_email = client.post(
        "/api/auth/register",
        json={**payload, "username": "otro_usuario"},
    )
    assert mismo_email.status_code == 400
    assert "correo" in mismo_email.json()["detail"].lower()

    # Credenciales incorrectas -> 401.
    mal_login = client.post(
        "/api/auth/login",
        data={"username": payload["username"], "password": "incorrecta"},
    )
    assert mal_login.status_code == 401

    # Login correcto: devuelve access token, refresh token y cookie httpOnly.
    login = client.post(
        "/api/auth/login",
        data={"username": payload["username"], "password": payload["password"]},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["access_token"]
    assert tokens["refresh_token"]
    assert tokens["expires_in"] > 0

    cookie = login.headers["set-cookie"].lower()
    assert "tickets_refresh_token=" in cookie
    assert "httponly" in cookie
    assert "path=/api/auth" in cookie

    # Con el access token se puede leer el perfil; sin él, no.
    sin_token = client.get("/api/auth/me")
    assert sin_token.status_code == 401

    perfil = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert perfil.status_code == 200
    assert perfil.json()["username"] == payload["username"]
    assert "hashed_password" not in perfil.json()


def test_validacion_de_datos_de_registro(client):
    """Datos inválidos se rechazan antes de llegar a la lógica de negocio."""
    base = {
        "username": "valido",
        "email": "valido@example.com",
        "password": "12345678",
    }

    # Contraseña demasiado corta (mínimo 8).
    corta = client.post("/api/auth/register", json={**base, "password": "1234567"})
    assert corta.status_code == 422

    # Nombre de usuario demasiado corto (mínimo 3).
    usuario_corto = client.post(
        "/api/auth/register", json={**base, "username": "ab"}
    )
    assert usuario_corto.status_code == 422

    # Falta un campo obligatorio.
    sin_email = client.post(
        "/api/auth/register", json={"username": "abc", "password": "12345678"}
    )
    assert sin_email.status_code == 422


def test_rutas_protegidas_exigen_token(client):
    """Tickets y usuarios no son públicos."""
    for method, path in [
        ("get", "/api/tickets"),
        ("get", "/api/auth/me"),
        ("get", "/api/auth/sessions"),
        ("get", "/api/users"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 401, f"{path} debería exigir login"


def test_crud_de_tickets_flujo_completo(make_user, new_ticket):
    """Un usuario crea, consulta y un admin actualiza y elimina su ticket."""
    usuario = make_user(prefix="dueno")
    admin = make_user(role="admin", prefix="admin")

    creado = new_ticket(
        usuario,
        title="Error al iniciar sesión",
        description="El formulario no carga",
        priority="high",
    )
    assert creado["title"] == "Error al iniciar sesión"
    assert creado["description"] == "El formulario no carga"
    assert creado["status"] == "open"  # valor por defecto
    assert creado["priority"] == "high"
    assert creado["owner_id"] == usuario.user_id
    ticket_id = creado["id"]

    # El POST devuelve el ticket "resumido"; el detalle es el que trae comentarios.
    detalle = usuario.client.get(
        f"/api/tickets/{ticket_id}", headers=usuario.headers
    )
    assert detalle.status_code == 200
    assert detalle.json()["id"] == ticket_id
    assert detalle.json()["comments"] == []

    listado = usuario.client.get("/api/tickets", headers=usuario.headers)
    assert listado.status_code == 200
    assert listado.json()["total"] == 1
    assert listado.json()["items"][0]["id"] == ticket_id

    # El propietario no puede cambiar estado ni borrar: eso es de manager/admin.
    prohibido = usuario.client.patch(
        f"/api/tickets/{ticket_id}",
        headers=usuario.headers,
        json={"status": "in_progress"},
    )
    assert prohibido.status_code == 403

    # El admin sí puede actualizar parcialmente.
    actualizado = admin.client.patch(
        f"/api/tickets/{ticket_id}",
        headers=admin.headers,
        json={
            "title": "Error al iniciar sesión (revisado)",
            "status": "in_progress",
            "priority": "low",
        },
    )
    assert actualizado.status_code == 200, actualizado.text
    assert actualizado.json()["title"] == "Error al iniciar sesión (revisado)"
    assert actualizado.json()["status"] == "in_progress"
    assert actualizado.json()["priority"] == "low"
    # Los campos no enviados no se tocan.
    assert actualizado.json()["description"] == "El formulario no carga"

    # El admin ve todos los tickets del sistema.
    listado_admin = admin.client.get("/api/tickets", headers=admin.headers)
    assert listado_admin.json()["total"] == 1

    borrado = admin.client.delete(
        f"/api/tickets/{ticket_id}", headers=admin.headers
    )
    assert borrado.status_code == 204
    assert borrado.content == b""

    ya_no_existe = admin.client.get(
        f"/api/tickets/{ticket_id}", headers=admin.headers
    )
    assert ya_no_existe.status_code == 404


def test_un_usuario_no_ve_los_tickets_de_otro(make_user, new_ticket):
    """Aislamiento de datos: cada usuario solo ve lo suyo."""
    ana = make_user(prefix="ana")
    luis = make_user(prefix="luis")
    ticket = new_ticket(ana, title="Ticket privado de Ana")

    # Luis no puede verlo por ID...
    detalle = luis.client.get(
        f"/api/tickets/{ticket['id']}", headers=luis.headers
    )
    assert detalle.status_code == 403

    # ...ni aparece en su listado.
    listado = luis.client.get("/api/tickets", headers=luis.headers)
    assert listado.status_code == 200
    assert listado.json()["total"] == 0

    # Tampoco puede comentarlo.
    comentario = luis.client.post(
        f"/api/tickets/{ticket['id']}/comments",
        headers=luis.headers,
        json={"author": "Luis", "body": "Intento de intrusión"},
    )
    assert comentario.status_code == 403

    # Un manager/admin sí puede verlo (gestión global).
    manager = make_user(role="manager", prefix="manager")
    assert (
        manager.client.get(
            f"/api/tickets/{ticket['id']}", headers=manager.headers
        ).status_code
        == 200
    )


def test_filtros_busqueda_y_paginacion(make_user, new_ticket):
    """El listado filtra por estado, prioridad, texto y pagina resultados."""
    usuario = make_user(prefix="filtros")

    ticket_login = new_ticket(
        usuario,
        title="Error de login",
        description="No carga el formulario",
        status="open",
        priority="high",
    )
    ticket_lento = new_ticket(
        usuario,
        title="Mejora de rendimiento",
        description="Optimizar consultas lentas",
        status="in_progress",
        priority="low",
    )
    ticket_docs = new_ticket(
        usuario,
        title="Documentación",
        description="Actualizar el manual de uso",
        status="closed",
        priority="medium",
    )

    def listar(**params):
        response = usuario.client.get(
            "/api/tickets", headers=usuario.headers, params=params
        )
        assert response.status_code == 200, response.text
        return response.json()

    solo_abiertos = listar(status="open")
    assert solo_abiertos["total"] == 1
    assert solo_abiertos["items"][0]["id"] == ticket_login["id"]

    solo_baja = listar(priority="low")
    assert solo_baja["total"] == 1
    assert solo_baja["items"][0]["id"] == ticket_lento["id"]

    por_texto = listar(search="manual")
    assert por_texto["total"] == 1
    assert por_texto["items"][0]["id"] == ticket_docs["id"]

    sin_resultados = listar(search="no-existe-esto")
    assert sin_resultados["total"] == 0
    assert sin_resultados["items"] == []

    combinado = listar(status="open", priority="low")
    assert combinado["total"] == 0

    pagina = listar(skip=1, limit=1)
    assert pagina["total"] == 3
    assert pagina["skip"] == 1
    assert pagina["limit"] == 1
    assert len(pagina["items"]) == 1

    # Parámetros fuera de rango o valores no permitidos -> 422.
    assert usuario.client.get(
        "/api/tickets", headers=usuario.headers, params={"limit": 101}
    ).status_code == 422
    assert usuario.client.get(
        "/api/tickets", headers=usuario.headers, params={"limit": 0}
    ).status_code == 422
    assert usuario.client.get(
        "/api/tickets", headers=usuario.headers, params={"skip": -1}
    ).status_code == 422
    assert usuario.client.get(
        "/api/tickets", headers=usuario.headers, params={"status": "inventado"}
    ).status_code == 422


def test_permisos_para_actualizar_y_eliminar_tickets(make_user, new_ticket):
    """Actualizar es de manager/admin; eliminar es solo de admin."""
    dueno = make_user(prefix="dueno2")
    manager = make_user(role="manager", prefix="manager2")
    admin = make_user(role="admin", prefix="admin2")
    ticket = new_ticket(dueno, title="Ticket con permisos")
    path = f"/api/tickets/{ticket['id']}"

    # Usuario normal: ni actualizar ni eliminar.
    assert dueno.client.patch(
        path, headers=dueno.headers, json={"status": "closed"}
    ).status_code == 403
    assert dueno.client.delete(path, headers=dueno.headers).status_code == 403

    # Manager: actualizar sí, eliminar no.
    assert manager.client.patch(
        path, headers=manager.headers, json={"status": "closed"}
    ).status_code == 200
    assert manager.client.delete(path, headers=manager.headers).status_code == 403

    # Admin: ambas cosas.
    assert admin.client.patch(
        path, headers=admin.headers, json={"priority": "high"}
    ).status_code == 200
    assert admin.client.delete(path, headers=admin.headers).status_code == 204


def test_comentarios_flujo_y_permisos(make_user, new_ticket):
    """Los comentarios se asocian al ticket y respetan el acceso."""
    ana = make_user(prefix="ana_com")
    luis = make_user(prefix="luis_com")
    manager = make_user(role="manager", prefix="manager_com")
    admin = make_user(role="admin", prefix="admin_com")
    ticket = new_ticket(ana, title="Ticket con comentarios")
    path = f"/api/tickets/{ticket['id']}/comments"

    creado = ana.client.post(
        path,
        headers=ana.headers,
        json={"author": "Ana", "body": "Estoy revisando el problema"},
    )
    assert creado.status_code == 201, creado.text
    comentario = creado.json()
    assert comentario["ticket_id"] == ticket["id"]
    assert comentario["author"] == "Ana"
    assert comentario["body"] == "Estoy revisando el problema"

    listado = ana.client.get(path, headers=ana.headers)
    assert listado.status_code == 200
    assert [c["id"] for c in listado.json()] == [comentario["id"]]

    # El detalle del ticket incluye sus comentarios.
    detalle = ana.client.get(
        f"/api/tickets/{ticket['id']}", headers=ana.headers
    )
    assert detalle.status_code == 200
    assert [c["id"] for c in detalle.json()["comments"]] == [comentario["id"]]

    # Luis no es el dueño: no puede leer ni escribir comentarios.
    assert luis.client.get(path, headers=luis.headers).status_code == 403
    assert luis.client.post(
        path,
        headers=luis.headers,
        json={"author": "Luis", "body": "No debería poder"},
    ).status_code == 403

    # Manager y admin sí pueden leer.
    assert manager.client.get(path, headers=manager.headers).status_code == 200
    assert admin.client.get(path, headers=admin.headers).status_code == 200

    # Solo el admin puede borrar comentarios. La ruta que existe actualmente
    # cuelga de /api/tickets (ver el hallazgo al final del archivo).
    borrar = f"/api/tickets/comments/{comentario['id']}"
    assert luis.client.delete(borrar, headers=luis.headers).status_code == 403
    assert ana.client.delete(borrar, headers=ana.headers).status_code == 403
    assert admin.client.delete(borrar, headers=admin.headers).status_code == 204

    assert ana.client.get(path, headers=ana.headers).json() == []

    # Comentar un ticket inexistente -> 404.
    assert ana.client.post(
        "/api/tickets/999999/comments",
        headers=ana.headers,
        json={"author": "Ana", "body": "Fantasma"},
    ).status_code == 404


def test_gestion_de_usuarios_solo_para_admin(make_user, new_ticket):
    """Listar/ver/borrar usuarios exige admin y respeta las reglas de borrado."""
    admin = make_user(role="admin", prefix="admin_usuarios")
    usuario = make_user(prefix="usuario_borrado")
    otro = make_user(prefix="otro")
    ticket = new_ticket(usuario, title="Ticket que debe sobrevivir")

    # Un usuario normal no puede gestionar usuarios.
    assert usuario.client.get("/api/users", headers=usuario.headers).status_code == 403
    assert usuario.client.get(
        f"/api/users/{admin.user_id}", headers=usuario.headers
    ).status_code == 403
    assert usuario.client.delete(
        f"/api/users/{otro.user_id}", headers=usuario.headers
    ).status_code == 403

    # El admin lista y busca sin exponer hashes.
    listado = admin.client.get("/api/users", headers=admin.headers)
    assert listado.status_code == 200
    assert listado.json()["total"] >= 2
    for item in listado.json()["items"]:
        assert "hashed_password" not in item

    buscado = admin.client.get(
        "/api/users",
        headers=admin.headers,
        params={"search": usuario.username},
    )
    assert buscado.status_code == 200
    assert buscado.json()["total"] == 1
    assert buscado.json()["items"][0]["id"] == usuario.user_id

    solo_admins = admin.client.get(
        "/api/users", headers=admin.headers, params={"role": "admin"}
    )
    assert solo_admins.status_code == 200
    assert solo_admins.json()["total"] >= 1
    assert all(u["role"] == "admin" for u in solo_admins.json()["items"])

    detalle = admin.client.get(
        f"/api/users/{usuario.user_id}", headers=admin.headers
    )
    assert detalle.status_code == 200
    assert detalle.json()["username"] == usuario.username

    # Un admin no puede borrarse a sí mismo.
    auto_borrado = admin.client.delete(
        f"/api/users/{admin.user_id}", headers=admin.headers
    )
    assert auto_borrado.status_code == 400

    # Borrar a otro usuario: 204, desaparece y sus sesiones dejan de valer.
    borrado = admin.client.delete(
        f"/api/users/{usuario.user_id}", headers=admin.headers
    )
    assert borrado.status_code == 204

    assert admin.client.get(
        f"/api/users/{usuario.user_id}", headers=admin.headers
    ).status_code == 404

    refresh_tras_borrado = usuario.client.post(
        "/api/auth/refresh",
        json={"refresh_token": usuario.refresh_token},
    )
    assert refresh_tras_borrado.status_code == 401

    # El ticket no se borra: queda sin propietario y conserva sus datos.
    ticket_restante = admin.client.get(
        f"/api/tickets/{ticket['id']}", headers=admin.headers
    )
    assert ticket_restante.status_code == 200
    assert ticket_restante.json()["owner_id"] is None
    assert ticket_restante.json()["title"] == "Ticket que debe sobrevivir"


def test_rotacion_de_refresh_token_y_deteccion_de_reuso(make_user):
    """Cada refresco rota el token y reutilizar uno viejo corta la sesión."""
    usuario = make_user(prefix="refresh")
    primero = usuario.refresh_token

    # El refresco usa la cookie httpOnly automáticamente.
    refresco = usuario.client.post("/api/auth/refresh")
    assert refresco.status_code == 200, refresco.text
    segundo = refresco.json()["refresh_token"]
    assert segundo != primero
    assert refresco.json()["access_token"]

    # Un cliente sin cookies reutiliza el primer refresh token: debe fallar.
    atacante = TestClient(app)
    try:
        reuso = atacante.post(
            "/api/auth/refresh", json={"refresh_token": primero}
        )
        assert reuso.status_code == 401
        assert "reutilización" in reuso.json()["detail"].lower()
    finally:
        atacante.close()

    # Al detectar el reuso se revoca toda la familia: el token nuevo tampoco vale.
    segundo_intento = usuario.client.post("/api/auth/refresh")
    assert segundo_intento.status_code == 401

    # La sesión queda registrada como revocada por reuso.
    sesiones = usuario.client.get("/api/auth/sessions", headers=usuario.headers)
    assert sesiones.status_code == 200
    assert any(s["revoked_reason"] == "reuse" for s in sesiones.json())
    assert all(not s["active"] for s in sesiones.json())


def test_refresh_token_tambien_funciona_en_el_cuerpo(make_user):
    """Clientes sin cookies pueden enviar el refresh token en el JSON."""
    usuario = make_user(prefix="refresh_body")
    anonimo = TestClient(app)
    try:
        response = anonimo.post(
            "/api/auth/refresh",
            json={"refresh_token": usuario.refresh_token},
        )
        assert response.status_code == 200, response.text
        assert response.json()["refresh_token"] != usuario.refresh_token
    finally:
        anonimo.close()


def test_logout_revoca_la_sesion(make_user):
    """Cerrar sesión invalida el refresh token y borra la cookie."""
    usuario = make_user(prefix="logout")

    response = usuario.client.post("/api/auth/logout")
    assert response.status_code == 204
    assert response.content == b""

    # El servidor manda borrar la cookie (Max-Age=0).
    cookie = response.headers.get("set-cookie", "").lower()
    assert "tickets_refresh_token=" in cookie
    assert "max-age=0" in cookie

    # Aunque alguien guarde el token en el cuerpo, ya no sirve.
    reuso = usuario.client.post(
        "/api/auth/refresh", json={"refresh_token": usuario.refresh_token}
    )
    assert reuso.status_code == 401

    sesiones = usuario.client.get("/api/auth/sessions", headers=usuario.headers)
    assert sesiones.status_code == 200
    assert any(s["revoked_reason"] == "logout" for s in sesiones.json())


def test_logout_all_revoca_todas_las_sesiones(make_user):
    """logout-all cierra todas las sesiones abiertas del usuario."""
    usuario = make_user(prefix="logout_all")

    # Abrimos una segunda sesión con otro login.
    segundo_login = usuario.client.post(
        "/api/auth/login",
        data={"username": usuario.username, "password": usuario.password},
    )
    assert segundo_login.status_code == 200
    segundo_refresh = segundo_login.json()["refresh_token"]

    response = usuario.client.post("/api/auth/logout-all")
    assert response.status_code == 204

    anonimo = TestClient(app)
    try:
        for token in (usuario.refresh_token, segundo_refresh):
            intento = anonimo.post(
                "/api/auth/refresh", json={"refresh_token": token}
            )
            assert intento.status_code == 401
    finally:
        anonimo.close()

    sesiones = usuario.client.get("/api/auth/sessions", headers=usuario.headers)
    assert sesiones.status_code == 200
    assert all(not s["active"] for s in sesiones.json())
    assert any(s["revoked_reason"] == "logout_all" for s in sesiones.json())


def test_los_tokens_no_son_intercambiables(make_user):
    """Un access token no vale para refrescar y un refresh no vale para la API."""
    usuario = make_user(prefix="tokens")

    # Access token usado como refresh -> rechazado. Usamos un cliente limpio
    # porque el cliente del usuario lleva la cookie del refresh token válido.
    anonimo = TestClient(app)
    try:
        assert anonimo.post(
            "/api/auth/refresh", json={"refresh_token": usuario.access_token}
        ).status_code == 401
    finally:
        anonimo.close()

    # Refresh token usado como Bearer -> rechazado.
    assert usuario.client.get(
        "/api/tickets",
        headers={"Authorization": f"Bearer {usuario.refresh_token}"},
    ).status_code == 401

    # Token manipulado -> rechazado.
    assert usuario.client.get(
        "/api/tickets",
        headers={"Authorization": f"Bearer {usuario.access_token}x"},
    ).status_code == 401


def test_oauth_sin_configurar_no_rompe_el_resto(client):
    """Si no hay credenciales OAuth, el login normal sigue funcionando."""
    proveedores = client.get("/api/auth/oauth/providers")
    assert proveedores.status_code == 200
    assert proveedores.json() == {"providers": []}

    login = client.get(
        "/api/auth/oauth/github/login", follow_redirects=False
    )
    assert login.status_code == 302
    assert "oauth_error" in login.headers["location"].lower()

    callback = client.get(
        "/api/auth/oauth/github/callback",
        params={"code": "abc", "state": "inventado"},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert "oauth_error" in callback.headers["location"].lower()


# ---------------------------------------------------------------------------
# Hallazgo de seguridad
# ---------------------------------------------------------------------------
# El registro público acepta el campo "role". Cualquiera puede registrarse
# como administrador sin pasar por un admin. La prueba describe lo que
# DEBERÍA ocurrir; está marcada como xfail para que la suite refleje el estado
# actual sin ocultar el problema.
@pytest.mark.xfail(
    reason="Hallazgo: POST /api/auth/register acepta role=admin y permite "
    "autoasignarse privilegios de administrador",
    strict=False,
)
def test_registro_publico_no_permite_autoasignarse_admin(client):
    """Un usuario anónimo no debería poder crearse con role=admin."""
    response = client.post(
        "/api/auth/register",
        json={
            "username": "intruso_admin",
            "email": "intruso_admin@example.com",
            "password": "Password123",
            "role": "admin",
        },
    )
    assert response.status_code in (400, 403, 422), (
        "El registro público permitió crear un administrador: "
        f"{response.status_code} {response.text}"
    )


@pytest.mark.xfail(
    reason="Hallazgo: el README y el frontend usan DELETE /api/comments/{id}, "
    "pero el router lo publica en /api/tickets/comments/{id}",
    strict=False,
)
def test_endpoint_documentado_para_borrar_comentarios(make_user, new_ticket):
    """El endpoint que documenta el README debe existir y borrar el comentario."""
    admin = make_user(role="admin", prefix="admin_ruta")
    dueno = make_user(prefix="dueno_ruta")
    ticket = new_ticket(dueno, title="Ticket para borrar comentario")

    creado = dueno.client.post(
        f"/api/tickets/{ticket['id']}/comments",
        headers=dueno.headers,
        json={"author": "Ana", "body": "Comentario a borrar"},
    )
    assert creado.status_code == 201
    comment_id = creado.json()["id"]

    borrado = admin.client.delete(
        f"/api/comments/{comment_id}", headers=admin.headers
    )
    assert borrado.status_code == 204, (
        "El endpoint documentado DELETE /api/comments/{id} no funciona: "
        f"{borrado.status_code} {borrado.text}"
    )
