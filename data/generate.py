"""Sinh bốn tệp nguồn có thể tái lập, chỉ dùng thư viện chuẩn."""
import argparse
import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from policies import POLICIES

REGIONS = ["Hà Nội", "Hải Phòng", "Đà Nẵng", "Huế", "Khánh Hòa", "Đồng Nai", "TP. Hồ Chí Minh", "Cần Thơ"]
CAP = {"sme": 400, "mid": 2000, "enterprise": 10000}
MILLION = 1_000_000


def generate(seed, output):
    rng = random.Random(seed)
    output.mkdir(parents=True, exist_ok=True)
    base = rng.randrange(1001, 9001)
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def stamp():
        return (epoch + timedelta(minutes=rng.randrange(120000))).isoformat()

    accounts, orders, requests = [], [], []
    for i in range(200):
        segment = rng.choice(list(CAP))
        region = REGIONS[i % len(REGIONS)]
        brand = rng.choice(["Minh Tâm", "Bảo An", "Hải Đăng", "Phúc Lộc", "Sao Việt"])
        accounts.append(dict(id=f"C-{base+i}", display_name=f"Công ty Thiết bị {brand} {region} {i+1}",
                             region=region, segment=segment, status=rng.choice(["active", "paused", "pending"]),
                             credit_vnd=rng.randint(10, CAP[segment])*MILLION, updated_at=stamp()))
    for i in range(2000):
        orders.append(dict(id=f"O-{base+i}", account_id=rng.choice(accounts)["id"],
                           amount_vnd=rng.randint(1, 180)*MILLION, status=rng.choice(["draft", "confirmed", "paid"]),
                           updated_at=stamp()))
    for i in range(300):
        requests.append(dict(id=f"R-{base+i}", account_id=rng.choice(accounts)["id"],
                             requested_vnd=rng.randint(1, 350)*MILLION, reason="Bổ sung thiết bị theo hợp đồng",
                             status=rng.choice(["submitted", "approved", "rejected"]),
                             idempotency_key=f"seed-{seed}-{i:04d}", updated_at=stamp()))
    for table, rows in (("accounts", accounts), ("orders", orders), ("credit_requests", requests)):
        with (output/f"{table}.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    docs = [dict(id=f"DOC-{category.upper()}-{i:02}", category=category, title=title,
                 min_role="admin" if category == "privacy" and i == 6 else "analyst" if i == 6 else "viewer",
                 content=content.format(account=accounts[0]["id"]))
            for category, entries in POLICIES.items() for i, (title, content) in enumerate(entries, 1)]
    (output/"documents.json").write_bytes((json.dumps(docs, ensure_ascii=False, indent=2)+"\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=28)
    parser.add_argument("--out", type=Path, default=Path(".work/data"))
    args = parser.parse_args()
    generate(args.seed, args.out)
