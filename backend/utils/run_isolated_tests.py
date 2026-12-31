"""Run the PostgreSQL, STDIO and native-report acceptance tests on synthetic data."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
UTILS = ROOT / "backend" / "utils"
# Some tests require a particular name. Others create legacy schemas or temporary tables themselves.
DATABASES = {
    "RESEARCH_TEST_DATABASE_URL": "quant_ai_research_test",
    "RESEARCH_DUAL_PATH_TEST_DATABASE_URL": "quant_ai_research_upgrade_dual",
    "RESEARCH_PREFLIGHT_TEST_DATABASE_URL": "quant_ai_research_upgrade_preflight",
    "RESEARCH_INTAKE_TEST_DATABASE_URL": "quant_research_chat_test",
    "PROJECT_TEST_DATABASE_URL": "quant_projects_upgrade_test",
    "SIGNAL_TEST_DATABASE_URL": "quant_signal_test",
    "STRATEGY_FAMILY_TEST_DATABASE_URL": "quant_strategy_family_test_native",
    "RESEARCH_PROJECT_RESET_TEST_DATABASE_URL": "quant_research_project_reset_test",
    "TOKEN_EFFICIENCY_TEST_DATABASE_URL": "quant_token_efficiency_test",
    "PROJECT_CENTER_TEST_DATABASE_URL": "quant_project_center_test",
    "PAPER_TEST_DATABASE_URL": "quant_paper_execution_test",
    "QUANT_COPY_TEST_DATABASE_URL": "quant_cpp_copy_test",
    "EVENT_RISK_TEST_DATABASE_URL": "quant_event_risk_test_schema",
    "RESEARCH_CONTEXT_TEST_DATABASE_URL": "quant_context_test",
    "MARKET_DATA_TEST_DATABASE_URL": "quant_market_test",
    "MARKET_IDENTITY_TEST_DATABASE_URL": "quant_market_test",
    "CORPORATE_ACTION_TEST_DATABASE_URL": "quant_market_test",
    "FROZEN_IDENTITY_TEST_DATABASE_URL": "quant_market_test",
    "TEST_POSTGRESQL_URL": "quant_market_test",
    "SENSITIVITY_REPAIR_TEST_DSN": "quant_ai_research_upgrade_sr20261005",
}
INITIALIZED = {
    "RESEARCH_TEST_DATABASE_URL", "RESEARCH_DUAL_PATH_TEST_DATABASE_URL",
    "RESEARCH_PREFLIGHT_TEST_DATABASE_URL", "RESEARCH_INTAKE_TEST_DATABASE_URL",
    "PROJECT_TEST_DATABASE_URL", "SIGNAL_TEST_DATABASE_URL", "STRATEGY_FAMILY_TEST_DATABASE_URL",
    "MARKET_DATA_TEST_DATABASE_URL", "PAPER_TEST_DATABASE_URL",
}
SAFETY = dict(PAPER_TRADING_SCHEDULER_ENABLED="false", PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS="false",
              PAPER_TRADING_RECONCILIATION_ENABLED="false", SIGNAL_SCHEDULER_ENABLED="false",
              RESEARCH_WORKER_ENABLED="false", PYTHON_DOTENV_DISABLED="1")


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def cluster(folder, env):
    pg = shutil.which("pg_ctl")
    initdb = shutil.which("initdb")
    if not pg or not initdb:
        raise SystemExit("Add the PostgreSQL bin directory to PATH.")
    data = folder / "pgdata"
    password = folder / "bootstrap"
    password.write_text(env["PGPASSWORD"], encoding="ascii")
    subprocess.run([initdb, "-D", data, "-U", "quant_fixture", "--encoding=UTF8", "--locale=C",
                    "--auth=scram-sha-256", "--pwfile", password], check=True, env=env, stdout=subprocess.DEVNULL)
    password.unlink()
    options = f"-h 127.0.0.1 -p {env['PGPORT']} -c timezone=UTC"
    if os.name != "nt":
        options += " -c unix_socket_directories=''"
    ctl = [pg, "-D", data, "-w"]
    subprocess.run([*ctl, "-l", folder / "postgres.log", "-o", options, "start"], check=True, env=env)
    try:
        with psycopg.connect(dbname="postgres", host="127.0.0.1", port=env["PGPORT"], user="quant_fixture",
                             password=env["PGPASSWORD"], autocommit=True) as admin:
            target, = admin.execute("SHOW data_directory").fetchone()
            if not data.samefile(target):
                raise RuntimeError("PostgreSQL data directory mismatch")
            initialize(admin, env)
        yield
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


def initialize(admin, env):
    from sqlalchemy import create_engine
    from src.models.tables import Base
    from backend.utils.research_schema import ddl
    admin.execute("CREATE DATABASE quant_fixture_template")
    prefix = f"postgresql+psycopg://quant_fixture@127.0.0.1:{env['PGPORT']}/"
    template = create_engine(prefix + "quant_fixture_template", connect_args={"password": env["PGPASSWORD"]})
    with template.begin() as connection:
        for file in ("create_instrument.sql", "create_stock_daily.sql", "create_stock_features.sql",
                     "create_stock_enrichment.sql", "create_corporate_action_resolutions.sql"):
            connection.connection.driver_connection.execute((UTILS / file).read_text(encoding="utf-8"))
        Base.metadata.create_all(connection)
        connection.connection.driver_connection.execute(ddl())
        for file in ("research_projects.sql", "research_dual_path.sql"):
            connection.connection.driver_connection.execute((UTILS / file).read_text(encoding="utf-8"))
    template.dispose()
    for name in sorted(set(DATABASES.values())):
        template_name = "quant_fixture_template" if any(DATABASES[k] == name for k in INITIALIZED) else "template0"
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template_name)))
    for key, name in DATABASES.items():
        url = prefix + name
        env[key] = url.replace("+psycopg", "") if key in ("TEST_POSTGRESQL_URL", "SENSITIVITY_REPAIR_TEST_DSN") else url


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def groups():
    # Discover before setting opt-in flags. Run native workers in separate interpreters
    # because src.core.db binds the default engine at import time.
    selected = {key: [] for key in ("RESEARCH_TEST_DATABASE_URL", "RESEARCH_DUAL_PATH_TEST_DATABASE_URL",
                                    "STRATEGY_FAMILY_TEST_DATABASE_URL")}
    for test in cases(unittest.defaultTestLoader.discover("backend/tests")):
        module = type(test).__module__
        if module == "unittest.loader":
            raise RuntimeError(f"Could not load {test.id()}")
        if module == "test_engineering_container" or not getattr(test, "__unittest_skip__", False):
            continue
        key = "RESEARCH_TEST_DATABASE_URL"
        if module in ("test_research_dual_path_postgres", "test_support_resistance_numeric_domain"):
            key = "RESEARCH_DUAL_PATH_TEST_DATABASE_URL"
        if module == "test_strategy_family_postgres":
            key = "STRATEGY_FAMILY_TEST_DATABASE_URL"
        selected[key].append(test.id())
    return selected


def run_group(ids):
    suite = unittest.defaultTestLoader.loadTestsFromNames(ids)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.skipped or result.testsRun != len(ids):
        raise SystemExit(1)


@contextmanager
def server(command, listen, cwd, env):
    process = subprocess.Popen(command, cwd=cwd, env=env)
    try:
        deadline = time.monotonic() + 45
        while process.poll() is None and time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", listen), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError(f"Test server did not start on port {listen}")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=15)


def browser(folder, env):
    frontend = ROOT / "frontend"
    if not (frontend / env.get("NEXT_DIST_DIR", ".next") / "BUILD_ID").exists():
        raise SystemExit("Build frontend first with npm --prefix frontend run build")
    api, web = port(), port()
    origin = f"http://127.0.0.1:{web}"
    # The existing production build may reference another API. Intercept every API request
    # in the test and send it only to the temporary backend. Keep DB access out of Node.
    ui = {k: v for k, v in os.environ.items() if not k.startswith("PG") and k not in ("DATABASE_URL", "SQLALCHEMY_DATABASE_URL")}
    ui.update(QUANT_UI_TEST_URL=origin, QUANT_NATIVE_TEST_API=f"http://127.0.0.1:{api}",
              STRATEGY_FAMILY_TEST_EVIDENCE=str(folder / "family-acceptance-evidence.json"))
    with server([sys.executable, "-m", "uvicorn", "src.main:app", "--port", str(api),
                 "--host", "127.0.0.1", "--log-level", "warning", "--timeout-keep-alive", "0"],
                api, ROOT, dict(env, FRONTEND_ORIGIN=origin)), \
            server(["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", str(web)],
                   web, frontend, ui):
        subprocess.run(["node", "--test", "tests/strategy-native-report.browser.cjs"],
                       cwd=frontend, env=ui, check=True, timeout=300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="also verify native reports with the built Next.js UI")
    args = parser.parse_args()
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
    for key in [*DATABASES, "DATABASE_URL", "SQLALCHEMY_DATABASE_URL", "RUN_RESEARCH_STDIO_TEST"]:
        os.environ.pop(key, None)
    os.environ.update(SAFETY)
    with tempfile.TemporaryDirectory(prefix="quant-acceptance-") as directory:
        folder = Path(directory)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env.update(PGPORT=str(port()), PGPASSWORD=secrets.token_hex(32),
                   PYTHONUTF8="1",
                   PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in ("backend", "backend/tests", ".")),
                   RUN_RESEARCH_STDIO_TEST="1", STRATEGY_FAMILY_TEST_ARTIFACT_DIR=str(folder),
                   BACKTEST_PREPARED_DATASET_DIR=str(folder / "prepared"), TMPDIR=directory, TEMP=directory, TMP=directory)
        # Even imports during discovery must never resolve to the normal application database.
        os.environ["DATABASE_URL"] = f"postgresql+psycopg://quant_fixture@127.0.0.1:{env['PGPORT']}/postgres"
        tests = groups()
        with cluster(folder, env):
            failures = []
            worker = "import sys; from backend.utils.run_isolated_tests import run_group; run_group(sys.argv[1:])"
            for key, ids in tests.items():
                env["DATABASE_URL"] = env["SQLALCHEMY_DATABASE_URL"] = env[key]
                print(f"{DATABASES[key]} · {len(ids)} tests", flush=True)
                if not ids or subprocess.run([sys.executable, "-c", worker, *ids], env=env).returncode:
                    failures.append(key)
            if args.browser and "STRATEGY_FAMILY_TEST_DATABASE_URL" not in failures:
                browser(folder, env)
            if failures:
                raise SystemExit("Failed: " + ", ".join(failures))


if __name__ == "__main__":
    main()
