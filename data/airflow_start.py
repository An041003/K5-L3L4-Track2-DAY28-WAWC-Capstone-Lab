"""Start Airflow with a correctly escaped database URL, including on first boot."""

import os
import subprocess
import sys
from urllib.parse import quote

password = quote(os.environ["AIRFLOW_DB_PASSWORD"], safe="")
os.environ["AIRFLOW__DATABASE__SQL_ALCHEMY_CONN"] = (
    f"postgresql+psycopg2://airflow:{password}@postgres/airflow"
)
if sys.argv[1] == "webserver":
    subprocess.run(["airflow", "db", "migrate"], check=True)
    import json

    listed = subprocess.run(
        ["airflow", "users", "list", "--output", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    users = None
    for line in listed.stdout.splitlines():
        try:
            value = json.loads(line)
            if isinstance(value, list):
                users = value
        except ValueError:
            continue
    if users is None:
        raise SystemExit("Cannot read Airflow user list")
    if not any(u.get("username") == "admin" for u in users):
        created = subprocess.run(
            [
                "airflow",
                "users",
                "create",
                "--username",
                "admin",
                "--firstname",
                "Lab",
                "--lastname",
                "Admin",
                "--role",
                "Admin",
                "--email",
                "admin@example.invalid",
                "--password",
                os.environ["AIRFLOW_UI_PASSWORD"],
            ]
        )
        if created.returncode:
            raise SystemExit("Failed to initialize the Airflow UI user")
os.execvp("airflow", ["airflow", *sys.argv[1:]])
