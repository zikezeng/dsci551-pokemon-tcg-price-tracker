#!/usr/bin/env python3
"""Shared MySQL connection helper. Reads config/db.ini (see db.example.ini)."""
import configparser, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG  = os.path.join(ROOT, "config", "db.ini")


def settings():
    if not os.path.exists(CFG):
        sys.exit(f"Missing {CFG}\n"
                 f"  cp config/db.example.ini config/db.ini   then edit the password")
    cp = configparser.ConfigParser()
    cp.read(CFG, encoding="utf-8")
    s = cp["mysql"]
    return dict(host=s.get("host", "127.0.0.1"), port=s.getint("port", 3306),
                user=s.get("user", "root"), password=s.get("password", ""),
                database=s.get("database", "pokemon_tcg"))


def connect(with_db=True, local_infile=False, autocommit=True):
    try:
        import pymysql
    except ImportError:
        sys.exit("Missing dependency. Run:  python3 -m pip install PyMySQL")
    s = settings()
    kw = dict(host=s["host"], port=s["port"], user=s["user"], password=s["password"],
              charset="utf8mb4", autocommit=autocommit, local_infile=local_infile)
    if with_db:
        kw["database"] = s["database"]
    try:
        return pymysql.connect(**kw)
    except Exception as e:
        sys.exit(f"Cannot connect to MySQL: {e}\n"
                 f"  check config/db.ini, and that the server is running "
                 f"(mysql.server start  /  brew services start mysql)")
