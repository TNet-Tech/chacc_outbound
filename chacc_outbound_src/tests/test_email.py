"""Send emails to a small mail server on this computer, with and without encryption."""

import asyncio
import shutil
import ssl
import subprocess
from contextlib import asynccontextmanager

import aiosmtplib
import pytest

from ..adapters import EmailOutboundAdapter

STARTTLS = "starttls"  # as on port 587
TLS = "tls"  # as on port 465
PLAIN = "plain"

pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl for the certificate")


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    folder = tmp_path_factory.mktemp("certificate")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost", "-addext", "keyUsage=digitalSignature,keyCertSign",
         "-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture
def server_context(certificate, monkeypatch):
    cert, key = certificate
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert, key)
    return context


@asynccontextmanager
async def mail_server(mode, context):
    """Yields the port and a list of (command, encrypted) that the server received."""
    received = []

    async def serve(reader, writer):
        encrypted = mode == TLS

        async def answer(text):
            writer.write(f"{text}\r\n".encode())
            await writer.drain()

        await answer("220 localhost")
        while line := (await reader.readline()).decode().strip():
            command = line.split()[0].upper()
            received.append((command, encrypted))
            if command == "EHLO":
                offer = "STARTTLS" if mode == STARTTLS and not encrypted else "AUTH PLAIN"
                await answer(f"250-localhost\r\n250 {offer}")
            elif command == "STARTTLS":
                await answer("220 ready")
                await writer.start_tls(context)
                encrypted = True
            elif command == "AUTH":
                await answer("235 ok")
            elif command == "DATA":
                await answer("354 go on")
                await reader.readuntil(b"\r\n.\r\n")
                await answer("250 ok")
            elif command == "QUIT":
                await answer("221 bye")
                break
            else:
                await answer("250 ok")
        writer.close()

    server = await asyncio.start_server(serve, "localhost", 0, ssl=context if mode == TLS else None)
    try:
        yield server.sockets[0].getsockname()[1], received
    finally:
        server.close()


def run(mode, context, action, **config):
    async def go():
        async with mail_server(mode, context) as (port, received):
            adapter = EmailOutboundAdapter({"host": "localhost", "port": port, "from_email": "app@example.com", **config})
            try:
                return await asyncio.wait_for(action(adapter), timeout=5), received
            except aiosmtplib.SMTPException as error:
                return error, received

    return asyncio.run(go())


def send(adapter):
    return adapter.send("uuid", "user_1", "ana@example.com", subject="Invite", body="Hello")


def check_health(adapter):
    return adapter.health_check()


ACCOUNT = {"username": "app", "password": "secret"}


@pytest.mark.parametrize("mode, use_tls", [(STARTTLS, False), (TLS, True)])
def test_email_is_sent_encrypted(server_context, mode, use_tls):
    result, received = run(mode, server_context, send, use_tls=use_tls, **ACCOUNT)

    assert getattr(result, "status", result) == "sent"
    assert ("AUTH", True) in received
    assert ("DATA", True) in received


def test_password_is_not_sent_without_encryption(server_context):
    result, received = run(PLAIN, server_context, send, use_tls=False, **ACCOUNT)

    assert isinstance(result, aiosmtplib.SMTPException)
    assert not {"AUTH", "DATA"} & {command for command, _ in received}


def test_local_server_without_account_or_encryption_still_works(server_context):
    result, received = run(PLAIN, server_context, send, use_tls=False)

    assert getattr(result, "status", result) == "sent"
    assert ("DATA", False) in received


@pytest.mark.parametrize("mode, use_tls", [(STARTTLS, False), (TLS, True)])
def test_health_check_reaches_the_server(server_context, mode, use_tls):
    healthy, _ = run(mode, server_context, check_health, use_tls=use_tls, **ACCOUNT)

    assert healthy is True
