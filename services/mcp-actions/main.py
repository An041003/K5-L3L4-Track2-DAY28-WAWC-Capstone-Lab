import hashlib
import os
import re
from typing import Annotated

import jwt
import psycopg
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

server = FastMCP(
    "actions",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["localhost:*", "127.0.0.1:*", "mcp-actions:*", "mcp-actions"],
    ),
)
calls = Counter("day28_mcp_tool_calls", "Action requests", ["tool"]).labels(
    "create_credit_request"
)


def submit(account, amount, reason, key):
    if (
        not re.fullmatch(r"C-[0-9]+", account)
        or not 0 < amount <= 5_000_000_000
        or not reason.strip()
        or not 8 <= len(key.strip()) <= 80
    ):
        raise ValueError("Invalid request")
    rid = "R-" + str(int(hashlib.sha256(key.encode()).hexdigest()[:24], 16))
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        if not db.execute(
            "SELECT 1 FROM crm.accounts WHERE id=%s", (account,)
        ).fetchone():
            raise ValueError("Unknown account")
        new = db.execute(
            """INSERT INTO erp.credit_requests(id,account_id,requested_vnd,reason,idempotency_key)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT(idempotency_key) DO NOTHING RETURNING id""",
            (rid, account, amount, reason, key),
        ).fetchone()
        row = db.execute(
            "SELECT id,status,account_id,requested_vnd,reason FROM erp.credit_requests WHERE idempotency_key=%s",
            (key,),
        ).fetchone()
        if row[2:] != (account, amount, reason):
            raise ValueError("Idempotency conflict")
        return {
            "request_id": row[0],
            "status": row[1],
            "created": bool(new),
            "idempotent_replay": not new,
        }


@server.tool()
def create_credit_request(
    ctx: Context,
    account_id: str,
    requested_vnd: Annotated[int, Field(strict=True, gt=0, le=5000000000)],
    reason: Annotated[str, Field(max_length=1000)],
    idempotency_key: str,
) -> dict:
    """Ghi đề xuất đã duyệt cho C-<số>, số VND nguyên dương, lý do và khóa ổn định 8–80 ký tự. Chỉ analyst/admin."""
    calls.inc()
    if ctx.request_context.request.state.role not in ("analyst", "admin"):
        raise PermissionError("Forbidden")
    return submit(account_id, requested_vnd, reason, idempotency_key)


@server.custom_route("/health", methods=["GET"])
async def health(request):
    return JSONResponse({"status": "ok"})


@server.custom_route("/metrics", methods=["GET"])
async def metrics(request):
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


app = server.streamable_http_app()


async def identity(request, call_next):
    if request.url.path.rstrip("/") == "/mcp":
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise ValueError
            c = jwt.decode(
                token,
                os.environ["JWT_SECRET"],
                algorithms=["HS256"],
                issuer="vin-day28",
                options={"require": ["sub", "role", "exp", "iat"]},
            )
            if not c["sub"]:
                raise ValueError
        except (jwt.InvalidTokenError, ValueError):
            return JSONResponse({"detail": "Unauthorized"}, 401)
        if c["role"] not in ("viewer", "analyst", "admin", "research"):
            return JSONResponse({"detail": "Forbidden"}, 403)
        request.state.role = c["role"]
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=identity)
