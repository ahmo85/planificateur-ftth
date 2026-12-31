"""Crée la base PostGIS locale. À lancer une seule fois.

Usage : python installer_base.py <dossier qui contient pgsql/>

Les mots de passe sont tirés au hasard et rangés dans base.local.json, qui ne doit pas être partagé.
La base n'écoute que sur cette machine (127.0.0.1).
"""
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

import base

PORT = 5433


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    dossier = Path(sys.argv[1]).resolve()
    binaires, donnees = dossier / "pgsql" / "bin", dossier / "donnees"
    if not (binaires / "initdb.exe").exists():
        raise SystemExit(f"PostgreSQL est introuvable dans {binaires}")
    if donnees.exists() or base.CONFIG.exists():
        raise SystemExit("La base existe déjà. Rien n'a été modifié.")

    config = {"dossier": dossier.as_posix(), "port": PORT, "base": "ftth", "utilisateur": "ftth",
              "mot_de_passe": secrets.token_urlsafe(18), "mot_de_passe_admin": secrets.token_urlsafe(18)}
    secret = dossier / "admin.tmp"
    secret.write_text(config["mot_de_passe_admin"], encoding="ascii")
    try:
        subprocess.run([binaires / "initdb.exe", "-D", donnees, "-U", "postgres", "-A", "scram-sha-256",
                        f"--pwfile={secret}", "-E", "UTF8", "--locale=C"], check=True, stdout=subprocess.DEVNULL)
    finally:
        os.remove(secret)
    with open(donnees / "postgresql.conf", "a", encoding="utf-8") as f:
        f.write(f"\n# Planificateur FTTH\nport = {PORT}\nlisten_addresses = '127.0.0.1'\n")
    base.CONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")

    base.demarrer(config)
    admin = dict(host="127.0.0.1", port=PORT, user="postgres", password=config["mot_de_passe_admin"], autocommit=True)
    with psycopg.connect(dbname="postgres", **admin) as c:
        c.execute(sql.SQL("CREATE ROLE ftth LOGIN PASSWORD {}").format(sql.Literal(config["mot_de_passe"])))
        c.execute("CREATE DATABASE ftth OWNER ftth")
    with psycopg.connect(dbname="ftth", **admin) as c:
        c.execute("CREATE EXTENSION postgis")
    with base.connexion() as c:
        base.preparer_schema(c)
        print("Base prête :", c.execute("SELECT postgis_lib_version()").fetchone()[0], "(PostGIS)")


if __name__ == "__main__":
    main()
