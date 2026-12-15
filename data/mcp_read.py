"""Hai MCP server chỉ đọc, chạy ở hai process với hai bộ thông tin kết nối."""
import hmac
import os
import sys
from typing import Annotated, Any, Literal

import httpx
import jwt
import psycopg
import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from psycopg.rows import dict_row
from pydantic import Field
from starlette.responses import JSONResponse, Response

from vector_api import document_filter, embeddings, qdrant

Role = Literal["viewer", "analyst", "admin", "research"]
Category = Literal["credit", "order", "data", "ops", "privacy", "agent", "vendor"]
Account = Annotated[str, Field(pattern=r"^C-[0-9]+$", max_length=64)]
Limit = Annotated[int, Field(ge=1, le=100)]
FilterText = Annotated[str, Field(min_length=1, max_length=100)]
HUMAN = {"viewer", "analyst", "admin"}
ALL = HUMAN | {"research"}
ROLES = {"describe_dataset": ALL, "read_crm": HUMAN, "read_erp": {"admin", "analyst"},
         "query_gold": HUMAN, "get_lineage": HUMAN, "get_document": ALL, "search_documents": ALL}
CALLS = Counter("day28_mcp_calls", "Read tool invocations", ["tool", "role", "outcome"])


class Identity:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") in ("/mcp", "/metrics"):
            auth = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            metrics_token=os.environ.get('METRICS_TOKEN')
            if scope['path'].rstrip('/')=='/metrics' and metrics_token and hmac.compare_digest(auth.encode(),('Bearer '+metrics_token).encode()):
                await self.app(scope,receive,send)
                return
            try:
                scheme, token = auth.split()
                if scheme.lower() != "bearer":
                    raise ValueError("scheme")
                claims = jwt.decode(token, os.environ["JWT_SECRET"], algorithms=["HS256"], issuer="vin-day28",
                                    options={"require": ["iss", "sub", "role", "iat", "exp"]})
                if not isinstance(claims.get("sub"), str) or not claims["sub"]:
                    raise ValueError("subject")
            except (jwt.InvalidTokenError, ValueError):
                await JSONResponse({"detail": "Invalid bearer"}, 401)(scope, receive, send)
                return
            if claims.get("role") not in ("viewer", "analyst", "admin", "research"):
                await JSONResponse({"detail": "Unknown role"}, 403)(scope, receive, send)
                return
            scope.setdefault("state", {})["role"] = claims["role"]
        await self.app(scope, receive, send)


def authorize(ctx, name):
    role = ctx.request_context.request.state.role
    if role not in ROLES[name]:
        CALLS.labels(name, role, "denied").inc()
        raise PermissionError("Forbidden")
    CALLS.labels(name, role, "allowed").inc()
    return role


DESCRIPTIONS = {
    "accounts": "CRM • tên, vùng, phân khúc và hạn mức hiện tại (VND).",
    "orders": "ERP • đơn hàng và trạng thái thanh toán.",
    "credit_requests": "ERP • đề xuất hạn mức và trạng thái duyệt.",
    "account_facts": "Gold • hạn mức, số đơn confirmed + paid, tổng VND và số yêu cầu submitted theo khách.",
    "region_summary": "Gold • tổng hợp account_facts theo vùng cùng lần công bố.",
    "documents": "Chính sách tiếng Việt, lọc min_role trước khi tìm kiếm."
}


def select_rows(table, filters, limit):
    # Identifiers only originate from the fixed tool implementations. All values are parameters.
    clauses = [f"{name} = %s" for name, value in filters.items() if value is not None]
    params = [value for value in filters.values() if value is not None]
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    with psycopg.connect(host=os.environ["PGHOST"], dbname="capstone", user="data_reader",
                         password=os.environ["DATA_READER_PASSWORD"], row_factory=dict_row) as conn:
        return conn.execute(f"SELECT * FROM {table}{where} ORDER BY id LIMIT %s", [*params, limit]).fetchall()


def pipeline(path, **params):
    r = httpx.get(os.environ["PIPELINE_URL"]+path, params=params, timeout=20,
                  headers={"Authorization": "Bearer "+os.environ["PIPELINE_TOKEN"]})
    if r.status_code == 404:
        raise ValueError("Account or publication not found")
    r.raise_for_status()
    return r.json()


def data_tools(server):
    @server.tool()
    def describe_dataset(ctx: Context, name: FilterText | None = None) -> dict[str, Any]:
        """Xem ý nghĩa dataset theo tên hoặc liệt kê toàn bộ danh mục. Mọi vai trò."""
        authorize(ctx, "describe_dataset")
        if name and name not in DESCRIPTIONS:
            raise ValueError("Unknown dataset")
        return {name: DESCRIPTIONS[name]} if name else DESCRIPTIONS

    @server.tool()
    def read_crm(ctx: Context, account_id: Account | None = None, region: FilterText | None = None,
                 segment: Literal["sme", "mid", "enterprise"] | None = None, limit: Limit = 20) -> dict[str, Any]:
        """Tra hạn mức, tên và vùng của khách từ CRM, tối đa 100 dòng. Viewer, analyst, admin."""
        authorize(ctx, "read_crm")
        return {"rows": select_rows("crm.accounts", dict(id=account_id, region=region, segment=segment), limit)}

    @server.tool()
    def read_erp(ctx: Context, account_id: Account | None = None,
                 kind: Literal["orders", "credit_requests"] = "orders", status: FilterText | None = None,
                 limit: Limit = 20) -> dict[str, Any]:
        """Tra đơn hoặc yêu cầu hạn mức theo khách, trạng thái và giới hạn dòng. Analyst, admin."""
        authorize(ctx, "read_erp")
        return {"rows": select_rows("erp."+kind, dict(account_id=account_id, status=status), limit)}

    @server.tool()
    def query_gold(ctx: Context, view: Literal["account_facts", "region_summary"] = "account_facts",
                   account_id: Account | None = None) -> dict[str, Any]:
        """Lấy doanh thu đã công bố và gold_version theo khách hoặc vùng. Viewer, analyst, admin."""
        authorize(ctx, "query_gold")
        if account_id and view != "account_facts":
            raise ValueError("account_id applies to account_facts")
        return pipeline("/facts/"+account_id) if account_id else pipeline("/gold/"+view)

    @server.tool()
    def get_lineage(ctx: Context, limit: Limit = 10) -> dict[str, Any]:
        """Tra các lần chạy pipeline gần nhất để giải thích nguồn gốc số liệu. Viewer, analyst, admin."""
        authorize(ctx, "get_lineage")
        return pipeline("/lineage/events", limit=limit)


def knowledge_tools(server):
    @server.tool()
    def search_documents(ctx: Context, query: Annotated[str, Field(min_length=1, max_length=2000)],
                         top_k: Annotated[int, Field(ge=1, le=20)] = 4, category: Category | None = None) -> dict[str, Any]:
        """Tìm chính sách tiếng Việt theo ngữ nghĩa, trả doc_id, nội dung, điểm và lọc category nếu có. Mọi vai trò."""
        role = authorize(ctx, "search_documents")
        result = qdrant("POST", "/collections/docs/points/query",
                        dict(query=embeddings([query])[0], filter=document_filter(role, category=category),
                             limit=top_k, with_payload=True))
        return {"documents": [{**p["payload"], "score": p["score"]} for p in result["points"]]}

    @server.tool()
    def get_document(ctx: Context, doc_id: Annotated[str, Field(pattern=r"^DOC-[A-Z]+-[0-9]{2,}$", max_length=100)]) -> dict[str, Any]:
        """Đọc chính sách theo mã DOC để trích dẫn. Mọi vai trò, chỉ trong phạm vi tài liệu được xem."""
        role = authorize(ctx, "get_document")
        result = qdrant("POST", "/collections/docs/points/scroll", dict(filter=document_filter(role, doc_id=doc_id),
                        limit=1, with_payload=True, with_vector=False))
        return {"document": result["points"][0]["payload"] if result["points"] else None}


def create_app(kind):
    hosts = ["localhost:*", "127.0.0.1:*", f"mcp-{kind}:*", f"mcp-{kind}"]
    server = FastMCP("mcp-"+kind, stateless_http=True, json_response=True,
                     transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts))
    (data_tools if kind == "data" else knowledge_tools)(server)

    @server.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"status": "ok"})

    @server.custom_route("/metrics", methods=["GET"])
    async def metrics(request):
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    app = server.streamable_http_app()
    app.add_middleware(Identity)
    return app


if __name__ == "__main__":
    uvicorn.run(create_app(sys.argv[1]), host="0.0.0.0", port=8000)
