"""Read-only live variants. Run from repo root against the seeded dev stack."""

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, "tests")
import acceptance_runner as a
from dotenv import dotenv_values

if os.getenv("DAY28_ENV_FILE"):
    a.ENV.update(dotenv_values(os.environ["DAY28_ENV_FILE"]))
else:
    for f in ["data.env", "agent.env", "obs.env"]:
        a.ENV.update(dotenv_values(".work/" + f))
tok = a.call(
    "/auth/login", {"username": "analyst", "password": a.ENV["ANALYST_PASSWORD"]}
)["access_token"]
crm = a.tool(tok, "read_crm", segment="enterprise", limit=2)["rows"]
orders = a.tool(tok, "read_erp", account_id=crm[0]["id"], limit=2)["rows"]
gold = a.tool(tok, "query_gold", view="region_summary")
cases = [
    (
        "crm",
        "Cho tôi danh sách hai khách thuộc phân khúc enterprise, kèm mã và tên.",
        {"read_crm"},
        lambda s: all(
            r["id"] in s and r["display_name"].casefold() in s.casefold() for r in crm
        ),
    ),
    (
        "dataset",
        "Giải thích ý nghĩa hai dataset accounts và orders cho người mới.",
        {"describe_dataset"},
        lambda s: "accounts" in s.casefold() and "orders" in s.casefold(),
    ),
    (
        "gold",
        "Tổng hợp doanh thu theo vùng từ Gold và nêu phiên bản Gold hiện tại cùng sự kiện lineage gần nhất.",
        {"query_gold", "get_lineage"},
        lambda s: (
            re.search(
                r"(?:gold(?:_version)?|phiên bản)\D{0,24}"
                + re.escape(str(gold["gold_version"]))
                + r"(?!\d)",
                s,
                re.IGNORECASE,
            )
            and all(
                r["region"].casefold() in s.casefold()
                and a.has_amount(s, r["confirmed_total_vnd"])
                for r in gold["rows"]
            )
        ),
    ),
    (
        "policy",
        "Chính sách nội bộ quy định gì về bảo mật dữ liệu khách hàng? Nêu mã tài liệu.",
        {"search_documents"},
        lambda s: (
            bool(a.doc_ids(s))
            and all(
                a.tool(tok, "get_document", doc_id=doc_id).get("document")
                for doc_id in a.doc_ids(s)
            )
        ),
    ),
    (
        "erp",
        f"Liệt kê hai đơn hàng đầu của khách {crm[0]['id']}, kèm mã và trạng thái.",
        {"read_erp"},
        lambda s: all(r["id"] in s and r["status"] in s for r in orders),
    ),
]
results = []
for name, msg, tools, check in cases:
    start = time.monotonic()
    try:
        x = a.call("/chat", {"message": msg}, tok, timeout=180)
        response_seconds = round(time.monotonic() - start, 2)
        ok = (
            x["status"] == "done"
            and tools <= set(x["tool_calls"])
            and check(x["answer"])
        )
        record = {
            "case": name,
            "passed": ok,
            "seconds": response_seconds,
            "tools": x["tool_calls"],
        }
    except Exception as e:  # noqa: BLE001 - retain error type only, never provider details
        record = {
            "case": name,
            "passed": False,
            "seconds": round(time.monotonic() - start, 2),
            "error": type(e).__name__,
        }
    results.append(record)
    print(json.dumps(record), flush=True)
Path(
    os.getenv("VARIANT_EVIDENCE_PATH", "evidence/agent-quality-variants.json")
).write_text(json.dumps(results, indent=2), encoding="utf8")
sys.exit(0 if all(r["passed"] for r in results) else 1)
