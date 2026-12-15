"""Fault injection with the live lab DB. Keeps the known cross-store consistency window explicit."""

import time
import uuid
from pathlib import Path
from verify_data import Stack

s = Stack(Path(".env"), integrated=True)
account = "C-" + str(uuid.uuid4().int)
s.sql(
    f"INSERT INTO crm.accounts VALUES ('{account}','Publish recovery','Test','sme','active',1000000,now())"
)
try:
    s.update(
        lambda: s.sql(
            f"SELECT count(*) FROM serving.account_features WHERE account_id='{account}'"
        )
        == "1"
    )
    old = s.api("/publication")["gold_version"]
    s.sql(f"UPDATE crm.accounts SET credit_vnd=2000000 WHERE id='{account}'")
    for _ in range(60):
        if s.step("bronze")["changed"]:
            for step in ("silver", "contract", "gold"):
                s.step(step)
            break
        time.sleep(1)
    else:
        raise AssertionError("CDC update not received")
    code = """import pipeline
def fail(key,value):
    raise RuntimeError('injected failure before manifest write')
pipeline.lake.put=fail
try:
    pipeline.publish(pipeline.lake)
except RuntimeError as e:
    assert str(e)=='injected failure before manifest write'
else:raise AssertionError('fault did not trigger')
print('Injected manifest failure after PostgreSQL commit')
"""
    print(
        s.dc(
            "exec",
            "-T",
            "pipeline",
            "python",
            "-",
            input=code,
            text=True,
            capture_output=True,
        ).stdout.strip()
    )
    actual = int(
        s.sql(
            f"SELECT gold_version FROM serving.account_features WHERE account_id='{account}'"
        )
    )
    assert s.api("/publication")["gold_version"] == old and actual > old
    print(
        f"Observed consistency window: serving version {actual}, manifest version {old}"
    )
    s.step("publish")
    assert s.api("/publication")["gold_version"] == actual
    assert s.api("/facts/" + account)["credit_vnd"] == 2000000
    print("PASS publish replay reconciled manifest and serving after injected failure")
finally:
    s.sql(f"DELETE FROM crm.accounts WHERE id='{account}'")
    s.update(
        lambda: s.sql(
            f"SELECT count(*) FROM serving.account_features WHERE account_id='{account}'"
        )
        == "0"
    )
