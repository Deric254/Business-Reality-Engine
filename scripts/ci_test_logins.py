"""Prepares the database servers used by the live connection tests (tests/test_dbconn.py, tests/test_custom_servers.py): on each server a
database `duka`, an admin login that makes the test tables, a `reader` that may only read and a `writer` that may change data.
Run once by the CI before the tests; safe to run again. Usage: python scripts/ci_test_logins.py postgres|mysql|mssql"""
import sys

PG = ("127.0.0.1", 5432, "postgres", "postgres")
MYSQL = ("127.0.0.1", 3306, "root", "mysql")
MSSQL = ("127.0.0.1", 1433, "sa", "Str0ng!Passw0rd")


def postgres():
    import pg8000.native
    c = pg8000.native.Connection(host=PG[0], port=PG[1], user=PG[2], password=PG[3], database="postgres")
    for sql in ("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dbadmin') THEN CREATE ROLE dbadmin SUPERUSER LOGIN PASSWORD 'pgadmin'; END IF; END $$",
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'reader') THEN CREATE ROLE reader LOGIN PASSWORD 'pw1'; END IF; END $$",
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'writer') THEN CREATE ROLE writer LOGIN PASSWORD 'pw2'; END IF; END $$"):
        c.run(sql)
    if not c.run("SELECT 1 FROM pg_database WHERE datname = 'duka'"):
        c.run("CREATE DATABASE duka OWNER dbadmin")


def mysql():
    import pymysql
    c = pymysql.connect(host=MYSQL[0], port=MYSQL[1], user=MYSQL[2], password=MYSQL[3], autocommit=True)
    cur = c.cursor()
    cur.execute("CREATE DATABASE IF NOT EXISTS duka")
    for user, pw, grant in (("admin", "mysqladmin", "ALL PRIVILEGES"), ("reader", "pw1", "SELECT"), ("writer", "pw2", "SELECT, INSERT, UPDATE, DELETE")):
        cur.execute(f"CREATE USER IF NOT EXISTS '{user}'@'%' IDENTIFIED BY '{pw}'")
        cur.execute(f"GRANT {grant} ON duka.* TO '{user}'@'%'")
    cur.execute("FLUSH PRIVILEGES")


def mssql():
    import pytds
    c = pytds.connect(server=MSSQL[0], port=MSSQL[1], user=MSSQL[2], password=MSSQL[3], database="master", autocommit=True)
    cur = c.cursor()
    cur.execute("IF DB_ID('duka') IS NULL CREATE DATABASE duka")
    for login, pw in (("reader", "pw1"), ("writer", "pw2")):
        cur.execute(f"IF SUSER_ID('{login}') IS NULL CREATE LOGIN {login} WITH PASSWORD = '{pw}', CHECK_POLICY = OFF, DEFAULT_DATABASE = duka")
    # A login can only open a database it has a user in; tests that run before test_dbconn.py's fixture need these already.
    d = pytds.connect(server=MSSQL[0], port=MSSQL[1], user=MSSQL[2], password=MSSQL[3], database="duka", autocommit=True)
    cur = d.cursor()
    for user in ("reader", "writer"):
        cur.execute(f"IF USER_ID('{user}') IS NULL CREATE USER {user} FOR LOGIN {user}")
    cur.execute("GRANT SELECT ON SCHEMA::dbo TO reader")
    cur.execute("ALTER ROLE db_datawriter ADD MEMBER writer")
    cur.execute("GRANT SELECT ON SCHEMA::dbo TO writer")


if __name__ == "__main__":
    {"postgres": postgres, "mysql": mysql, "mssql": mssql}[sys.argv[1]]()
    print(sys.argv[1], "ready")
