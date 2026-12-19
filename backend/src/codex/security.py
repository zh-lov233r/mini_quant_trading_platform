"""Local browser session + Origin checks. Tokens never appear in Codex context."""
import hashlib
import hmac
import os
import secrets
import time
from urllib.parse import urlparse
from fastapi import HTTPException, Request, Response
from src.codex.app_server import profile_home


def origin_check(request):
    origin = os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000")
    hostname = urlparse('http://' + request.headers.get('host', '')).hostname
    peer = request.client.host if request.client else None
    if hostname not in {"localhost", "127.0.0.1", "::1", "testserver"} or peer not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(403, detail="Research controls are local-only")
    if request.headers.get("origin") != origin:
        raise HTTPException(403, detail="Research controls require the configured browser origin")


def secret():
    folder = profile_home().parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "browser-session.key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()
    value = secrets.token_bytes(32)
    with os.fdopen(fd, "wb") as stream: stream.write(value)
    return value


def sign(value):
    return hmac.new(secret(), value.encode(), hashlib.sha256).hexdigest()


def open_session(request: Request, response: Response):
    origin_check(request)
    token = request.cookies.get("quant_research", "")
    if not valid_session(token):
        stamp = str(int(time.time())) + ':' + secrets.token_hex(16)
        token = stamp + ':' + sign(stamp)
    response.set_cookie("quant_research", token, httponly=True, samesite="strict", max_age=43200, path="/api")
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": sign('csrf:' + token)}


def valid_session(token):
    try:
        stamp, signature = token.rsplit(':', 1)
        age = time.time() - int(stamp.split(':')[0])
        valid = 0 <= age <= 43200 and hmac.compare_digest(signature, sign(stamp))
    except ValueError:
        valid = False
    return valid


def require_browser(request: Request):
    origin_check(request)
    token = request.cookies.get("quant_research", "")
    if not valid_session(token):
        raise HTTPException(401, detail="Refresh the local research browser session")
    if request.method not in {"GET", "HEAD"} and not hmac.compare_digest(request.headers.get('x-research-csrf', ''), sign('csrf:' + token)):
        raise HTTPException(403, detail="Research CSRF token required")


def browser_owner(request: Request):
    """Opaque ownership of a validated browser upload; never persist its cookie."""
    require_browser(request)
    return hashlib.sha256(request.cookies["quant_research"].encode()).hexdigest()
