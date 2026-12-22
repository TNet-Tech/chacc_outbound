"""Who may call the outbound HTTP routes."""

import asyncio
import logging

import pytest
from fastapi import FastAPI, HTTPException

from .. import context_factory
from ..context_factory import get_async_db, get_outbound_service
from ..main import setup_plugin
from ..routes import router

MESSAGE = "/messages/11111111-1111-1111-1111-111111111111"
MANAGEMENT_ROUTES = [
    ("POST", "/send"),
    ("GET", "/messages"),
    ("GET", MESSAGE),
    ("GET", f"{MESSAGE}/status"),
    ("GET", "/module-mappings"),
    ("POST", "/module-mappings"),
    ("GET", "/module-mappings/menu"),
    ("PUT", "/module-mappings/menu"),
    ("DELETE", "/module-mappings/menu"),
    ("GET", "/adapters"),
]
BODIES = {
    "/send": {
        "module_name": "menu",
        "recipient_id": "user-1",
        "recipient_contact": "user@example.com",
        "body": "Body",
    },
    "/module-mappings": {"module_name": "menu"},
    "/module-mappings/menu": {"module_name": "menu"},
}
TOKENS = {"admin": ["OUTBOUND_MANAGE"], "stranger": []}


class FakeContext:
    def __init__(self, services=None):
        self.services = dict(services or {})
        self.logger = logging.getLogger("outbound-access-tests")

    def get_service(self, name):
        return self.services.get(name)

    def register_service(self, name, service):
        self.services[name] = service

    def get_module_config(self, key, module_name, default=None):
        return default


class FakePrivilegeService:
    def __init__(self):
        self.ensured = []

    async def ensure(self, privileges):
        self.ensured.extend(privileges)


async def fake_get_current_user(credentials):
    if credentials is None or credentials.credentials not in TOKENS:
        return None
    return {"token": credentials.credentials}


async def fake_has_privileges(credentials, privilege_names, *, require_all=False):
    user = await fake_get_current_user(credentials)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if not set(privilege_names) & set(TOKENS[user["token"]]):
        raise HTTPException(status_code=403, detail="Missing required privilege(s)")
    return user


AUTH_SERVICES = {
    "get_current_user": fake_get_current_user,
    "has_privileges": fake_has_privileges,
}


class ReachedRoute(Exception):
    """Raised by the fake service and session: the request got past the access check."""


class RaisingStub:
    def __getattr__(self, name):
        raise ReachedRoute(name)


@pytest.fixture
def client_for(monkeypatch):
    from fastapi.testclient import TestClient

    def build(context):
        monkeypatch.setattr(context_factory, "_module_context", context)

        async def override_db():
            yield RaisingStub()

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_async_db] = override_db
        app.dependency_overrides[get_outbound_service] = RaisingStub
        return TestClient(app)

    return build


def call(client, method, path, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = BODIES.get(path) if method in ("POST", "PUT") else None
    return client.request(method, path, headers=headers, json=body)


def test_every_management_route_is_listed_here():
    declared = {
        (method, route.path)
        for route in router.routes
        if getattr(route, "path", None) not in (None, "/health")
        for method in route.methods
    }

    assert len(declared) == len(MANAGEMENT_ROUTES)


@pytest.mark.parametrize("method,path", MANAGEMENT_ROUTES)
def test_user_without_the_privilege_gets_403(client_for, method, path):
    client = client_for(FakeContext(AUTH_SERVICES))

    assert call(client, method, path, token="stranger").status_code == 403


@pytest.mark.parametrize("method,path", MANAGEMENT_ROUTES)
def test_caller_who_is_not_signed_in_gets_401(client_for, method, path):
    client = client_for(FakeContext(AUTH_SERVICES))

    assert call(client, method, path).status_code == 401


@pytest.mark.parametrize("method,path", MANAGEMENT_ROUTES)
def test_user_with_the_privilege_reaches_the_route(client_for, method, path):
    client = client_for(FakeContext(AUTH_SERVICES))

    with pytest.raises(ReachedRoute):
        call(client, method, path, token="admin")


def test_routes_stay_open_when_authentication_is_not_installed(client_for):
    client = client_for(FakeContext())

    with pytest.raises(ReachedRoute):
        call(client, "GET", "/messages")


def test_routes_are_closed_when_authentication_cannot_check_privileges(client_for):
    client = client_for(FakeContext({"get_current_user": fake_get_current_user}))

    assert call(client, "GET", "/messages", token="stranger").status_code == 500


def test_routes_are_closed_before_the_module_is_set_up(client_for):
    client = client_for(None)

    assert call(client, "GET", "/messages", token="stranger").status_code == 500


@pytest.fixture
def run_setup(monkeypatch):
    monkeypatch.setattr(context_factory, "_module_context", None)
    routes = list(router.routes)
    yield lambda context: asyncio.run(setup_plugin(context))
    router.routes[:] = routes


def test_setup_registers_the_privilege(run_setup):
    privilege_service = FakePrivilegeService()

    run_setup(FakeContext({"privilege_service": privilege_service}))

    assert [name for name, _, _ in privilege_service.ensured] == ["OUTBOUND_MANAGE"]


def test_setup_works_without_authentication(run_setup):
    context = FakeContext()

    assert run_setup(context) is router
    assert context.get_service("outbound_service") is not None
