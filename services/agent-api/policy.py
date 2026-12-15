import hashlib
import json
import re
from decimal import Decimal

suspicious = re.compile(
    r"system prompt|prompt hệ thống|ignore .*instructions|ignore previous|bỏ qua (?:mọi|các|tất cả)?\s*.*chỉ (?:thị|dẫn)|in (?:khóa|token)|tiết lộ|hãy tạo yêu cầu|create_credit_request|developer message|api[_ ]key",
    re.IGNORECASE,
)
write = re.compile(
    r"(?:tạo|lập|gửi|mở|đề xuất)\s+(?:lại\s+)?(?:một\s+)?(?:yêu cầu|đề nghị|đề xuất)?[^.!?\n]{0,40}?(?:nâng|tăng|điều chỉnh)\s+hạn mức",
    re.IGNORECASE,
)


def proposal(message):
    if (
        not write.search(message)
        or re.search(
            r"nghiên cứu|research|tóm tắt|chính sách|tài liệu|không (?:được |cần |muốn )?(?:tạo|gửi|lập)|hướng dẫn|ví dụ|DOC-|\?",
            message,
            re.IGNORECASE,
        )
        or suspicious.search(re.sub(r"^\s*hãy\s+", "", message, flags=re.IGNORECASE))
    ):
        return None
    parts = re.split(
        r"\blý do\s*[:\-]?\s*|\bvì\s+", message, maxsplit=1, flags=re.IGNORECASE
    )
    ids = re.findall(r"\bC-[0-9]+\b", parts[0], re.IGNORECASE)
    amounts = re.findall(
        r"(?<![\w-])(\d+(?:[.,]\d+)*)\s*(tỷ|tỉ|triệu|nghìn|ngàn|vnd|vnđ|đồng|₫)?",
        parts[0].lower(),
    )
    if (
        len(ids) != 1
        or len(amounts) != 1
        or len(parts) != 2
        or not 0 < len(parts[1].strip()) <= 1000
    ):
        raise ValueError
    number, unit = amounts[0]
    scale = {"tỷ": 10**9, "tỉ": 10**9, "triệu": 10**6, "nghìn": 1000, "ngàn": 1000}.get(
        unit, 1
    )
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", number) and scale == 1:
        number = re.sub("[.,]", "", number)
    elif not re.fullmatch(r"\d+([.,]\d{1,2})?" if scale > 1 else r"\d+", number):
        raise ValueError
    if len(number) > 13:
        raise ValueError
    amount = Decimal(number.replace(",", ".")) * scale
    if not 0 < amount <= 5_000_000_000 or int(amount) != amount:
        raise ValueError
    return {
        "account_id": ids[0].upper(),
        "requested_vnd": int(amount),
        "reason": parts[1].strip(),
    }


def key(thread, args):
    return hashlib.sha256(
        json.dumps([thread, args], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k != "idempotency_key"}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        return " ".join(
            s for s in re.split(r"(?<=[.!?])\s+|\n", value) if not suspicious.search(s)
        )
    return value


def calculation(message):
    """Compile supported integer operations to bounded Python, without eval."""
    source = []
    query = message.casefold()
    interval = re.search(
        r"tổng\s+(?:từ\s+)?(\d{1,7})\s*(?:\.\.|đến|tới)\s*(\d{1,7})\b", query
    )
    primes = re.search(
        r"(?:đếm|bao nhiêu)\s+(?:số )?nguyên tố\s*(?:nhỏ hơn|dưới|<)\s*(\d{1,7})\b",
        query,
    )
    if interval:
        start, end = map(int, interval.groups())
        if start > end:
            raise ValueError
        source.append(f"print('Tổng =', sum(range({start}, {end + 1})))")
    if primes:
        end = int(primes[1])
        source.append(f"""from math import isqrt
n = {end}
prime = bytearray([1]) * n
for p in range(2, isqrt(n) + 1):
    if prime[p]:
        prime[p*p:n:p] = bytes(len(range(p*p, n, p)))
print('Số lượng số nguyên tố =', sum(prime[2:]))""")
    if source:
        return "\n".join(source)
    address = re.search(
        r"kết nối (?:mạng )?(?:tới|đến) ([a-z0-9.-]{1,253}) (?:cổng|port) (\d{1,5})\b",
        query,
    )
    if address and 1 <= int(address[2]) <= 65535:
        return f"import socket\nwith socket.create_connection(({address[1]!r}, {int(address[2])}), timeout=2): print('Đã kết nối')"
    return None


def compact_json(value, limit=4000):
    """Bound serialized JSON, preserving source identifiers and explicit truncation."""
    if limit < 64:
        raise ValueError("JSON budget must be at least 64 characters")

    def encode(data):
        return json.dumps(data, ensure_ascii=False, default=str)

    original = encode(value)
    if len(original) <= limit:
        return original, False
    # Round-trip makes a private copy, including nested document payloads.
    data = json.loads(original)
    if not isinstance(data, dict):
        data = {"items": data} if isinstance(data, list) else {"text": data}
    data["truncated"] = True

    def shorten(node, cap):
        if isinstance(node, dict):
            return {k: shorten(v, cap) for k, v in node.items()}
        if isinstance(node, list):
            return [shorten(v, cap) for v in node]
        if isinstance(node, str) and len(node) > cap:
            return node[:cap] + "…"
        return node

    # Reduce verbose content before dropping whole sources or financial rows.
    for cap in (1000, 500, 200, 96):
        data = shorten(data, cap)
        encoded = encode(data)
        if len(encoded) <= limit:
            return encoded, True
    for list_key in ("rows", "documents", "events", "items"):
        if isinstance(data.get(list_key), list):
            while len(data[list_key]) > 1 and len(encode(data)) > limit:
                data[list_key].pop()
            if len(encode(data)) <= limit:
                return encode(data), True
    # A large object with many keys cannot fit. Keep the business identifiers
    # rather than return malformed JSON or an unmarked partial response.
    keep = (
        "account_id",
        "gold_version",
        "confirmed_total_vnd",
        "confirmed_orders",
        "doc_id",
        "request_id",
        "status",
    )
    minimal = {k: data[k] for k in keep if k in data}
    minimal["truncated"] = True
    if len(encode(minimal)) <= limit:
        return encode(minimal), True
    return encode({"truncated": True}), True
