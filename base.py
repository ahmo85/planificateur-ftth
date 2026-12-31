"""Base de données spatiale (PostgreSQL + PostGIS) : lieux, études enregistrées et contrôles."""
import json
import subprocess
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

ICI = Path(__file__).parent
CONFIG = ICI / "base.local.json"


def configuration():
    return json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else None


def connexion(config=None):
    c = config or configuration()
    return psycopg.connect(host="127.0.0.1", port=c["port"], dbname=c["base"], user=c["utilisateur"],
                           password=c["mot_de_passe"], connect_timeout=5)


def _pg_ctl(config, *ordre):
    dossier = Path(config["dossier"])
    return subprocess.run([dossier / "pgsql" / "bin" / "pg_ctl.exe", *ordre, "-D", dossier / "donnees"],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def demarrer(config):
    """Démarre PostgreSQL s'il ne tourne pas déjà. Renvoie vrai si c'est nous qui l'avons démarré."""
    if _pg_ctl(config, "status") == 0:
        return False
    if _pg_ctl(config, "start", "-w", "-t", "30", "-l", Path(config["dossier"]) / "postgresql.log") != 0:
        raise OSError("PostgreSQL n'a pas démarré, voir postgresql.log")
    return True


def arreter(config):
    _pg_ctl(config, "stop", "-m", "fast")


def preparer_schema(c):
    c.execute((ICI / "schema.sql").read_text(encoding="utf-8"))
    c.commit()


# --- géométries : le reste du programme écrit [latitude, longitude], PostGIS attend longitude latitude

def _coordonnees(points):
    return ",".join(f"{lon!r} {lat!r}" for lat, lon in points)


def _point(p):
    return f"POINT({_coordonnees([p])})"


def _ligne(points):
    return f"LINESTRING({_coordonnees(points)})"


def _polygone(points):
    ferme = points if points[0] == points[-1] else [*points, points[0]]
    return f"POLYGON(({_coordonnees(ferme)}))"


def _lire(geojson):
    c = geojson["coordinates"]
    if geojson["type"] == "Point":
        return [c[1], c[0]]
    return [[lat, lon] for lon, lat in (c[0] if geojson["type"] == "Polygon" else c)]


GEOM = "ST_GeomFromText(%s, 4326)"
JSON = "ST_AsGeoJSON(geom, 9)::json"


# --- lieux

def cle_du_lieu(zone, lieu=None):
    return lieu or ",".join(f"{v:.5f}" for v in zone["zone"])


def enregistrer_lieu(c, zone, lieu=None, nom=None):
    """Ajoute le lieu s'il est nouveau et renvoie son numéro."""
    cle = f"{cle_du_lieu(zone, lieu)} {zone['date_osm']}".strip()
    trouve = c.execute("SELECT id FROM lieu WHERE cle = %s", (cle,)).fetchone()
    if trouve:
        return trouve[0]
    numero = c.execute(
        "INSERT INTO lieu (cle, nom, date_osm, source, limites) VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (cle, nom or "Zone choisie sur la carte", zone["date_osm"], zone["source"],
         [float(v) for v in zone["zone"]])).fetchone()[0]
    with c.cursor() as k:
        k.executemany(f"INSERT INTO batiment VALUES (%s, %s, %s, {GEOM})",
                      [(numero, b["id"], b["type"], _polygone(b["points"])) for b in zone["batiments"]])
        k.executemany(f"INSERT INTO rue VALUES (%s, %s, %s, {GEOM})",
                      [(numero, r["id"], r["type"], _ligne(r["points"])) for r in zone["rues"]])
    return numero


def lire_lieu(c, numero):
    limites, date_osm, source = c.execute(
        "SELECT limites, date_osm, source FROM lieu WHERE id = %s", (numero,)).fetchone()

    def objets(table):
        return [{"id": i, "type": t, "points": _lire(g)} for i, t, g in c.execute(
            f"SELECT osm_id, type, {JSON} FROM {table} WHERE lieu_id = %s ORDER BY osm_id", (numero,))]
    return {"zone": limites, "date_osm": date_osm, "source": source,
            "batiments": objets("batiment"), "rues": objets("rue")}


# --- études

SCENARIO = ("cout_total", "cout_par_logement", "tranchee_m", "conduite_m", "trace_m", "fibre_km",
            "distance_max_km", "distance_moy_km", "ports_gpon")


def enregistrer_etude(c, nom, zone, r, lieu=None, nom_lieu=None):
    """Range toute l'étude dans une seule transaction et renvoie son numéro."""
    with c.transaction(), c.cursor() as k:
        numero_lieu = enregistrer_lieu(c, zone, lieu, nom_lieu)
        e = c.execute(
            "INSERT INTO etude (lieu_id, nom, parametres, exclus, arrivee, logements, remplissage, conseille)"
            f" VALUES (%s, %s, %s, %s, {GEOM}, %s, %s, %s) RETURNING id",
            (numero_lieu, nom, Jsonb(r["parametres"]), Jsonb(r["exclus"]), _point(r["arrivee"]), r["logements"],
             r["remplissage"], r["conseille"])).fetchone()[0]
        k.executemany(f"INSERT INTO conduite VALUES (%s, %s, {GEOM})",
                      [(e, n, _ligne(l)) for n, l in enumerate(zone.get("conduites") or [], 1)])
        k.executemany(f"INSERT INTO sous_repartiteur VALUES (%s, %s, %s, %s, %s, {GEOM})",
                      [(e, n, z["nom"], z["boites"], z["clients"], _point(z["position"]))
                       for n, z in enumerate(r["zones"], 1)])
        k.executemany(f"INSERT INTO boite VALUES (%s, %s, %s, %s, %s, %s, {GEOM})",
                      [(e, n, b["nom"], b["zone"], b["clients"], b["plus_loin_m"], _point(b["position"]))
                       for n, b in enumerate(r["pbos"], 1)])
        k.executemany(f"INSERT INTO client VALUES (%s, %s, %s, %s, %s, {GEOM})",
                      [(e, n, m, l["batiment"], l["cable_m"], _point(l["position"]))
                       for n, b in enumerate(r["pbos"], 1) for m, l in enumerate(b["logements"], 1)])
        for rang, s in enumerate(r["scenarios"], 1):
            o = s["optique"]
            valeurs = (e, s["id"], rang, s["nom"], s["idee"], *(s[v] for v in SCENARIO),
                       o["perte"], o["limite"], o["ok"], o["hors_limite"])
            c.execute(f"INSERT INTO scenario VALUES ({', '.join(['%s'] * len(valeurs))})", valeurs)
            k.executemany(f"INSERT INTO troncon VALUES (%s, %s, %s, %s, %s, %s, {GEOM})",
                          [(e, s["id"], n, t["fibres"], t["cable"], t["conduite"], _ligne(t["points"]))
                           for n, t in enumerate(s["troncons"], 1)])
            k.executemany("INSERT INTO ligne_devis VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                          [(e, s["id"], n, l["article"], l["unite"], l["quantite"], l["prix"], l["total"])
                           for n, l in enumerate(s["devis"], 1)])
    return e


def lister_etudes(c):
    lignes = c.execute(
        "SELECT e.id, e.nom, l.nom, to_char(e.creee_le, 'DD/MM/YYYY HH24:MI'), e.logements, s.nom, s.cout_total"
        " FROM etude e JOIN lieu l ON l.id = e.lieu_id"
        " LEFT JOIN scenario s ON s.etude_id = e.id AND s.code = e.conseille ORDER BY e.id DESC")
    return [dict(zip(("id", "nom", "lieu", "date", "logements", "conseille", "cout"), l)) for l in lignes]


def lire_etude(c, e):
    """Reconstruit l'étude : (zone, résultat, clé du lieu). None si elle n'existe pas."""
    tete = c.execute(
        "SELECT e.lieu_id, split_part(l.cle, ' ', 1), e.parametres, e.exclus, ST_AsGeoJSON(e.arrivee, 9)::json,"
        " e.logements, e.remplissage, e.conseille FROM etude e JOIN lieu l ON l.id = e.lieu_id WHERE e.id = %s",
        (e,)).fetchone()
    if not tete:
        return None
    numero_lieu, cle, parametres, exclus, arrivee, logements, remplissage, conseille = tete
    lignes = lambda requete: c.execute(requete, (e,)).fetchall()
    zone = lire_lieu(c, numero_lieu)
    conduites = [_lire(g) for g, in lignes(f"SELECT {JSON} FROM conduite WHERE etude_id = %s ORDER BY numero")]
    if conduites:
        zone["conduites"] = conduites
    zones = [{"nom": n, "position": _lire(g), "boites": b, "clients": l} for n, g, b, l in lignes(
        f"SELECT nom, {JSON}, boites, logements FROM sous_repartiteur WHERE etude_id = %s ORDER BY numero")]
    pbos = [{"nom": n, "zone": sr, "position": _lire(g), "clients": l, "plus_loin_m": m, "logements": []}
            for n, sr, g, l, m in lignes(
                f"SELECT nom, sr, {JSON}, logements, plus_loin_m FROM boite WHERE etude_id = %s ORDER BY numero")]
    for b, batiment, g, m in lignes(
            f"SELECT boite, batiment, {JSON}, cable_m FROM client WHERE etude_id = %s ORDER BY boite, numero"):
        pbos[b - 1]["logements"].append({"batiment": batiment, "position": _lire(g), "cable_m": m})
    scenarios = {}
    for code, nom, idee, perte, limite, ok, hors, *valeurs in lignes(
            "SELECT code, nom, idee, perte_db, limite_db, signal_ok, hors_limite, " + ", ".join(SCENARIO) +
            " FROM scenario WHERE etude_id = %s ORDER BY rang"):
        scenarios[code] = {"id": code, "nom": nom, "idee": idee, "troncons": [], "devis": [],
                           **dict(zip(SCENARIO, valeurs)),
                           "optique": {"perte": perte, "limite": limite, "ok": ok, "hors_limite": hors}}
    for code, f, cable, conduite, g in lignes(
            f"SELECT scenario, fibres, cable, conduite, {JSON} FROM troncon WHERE etude_id = %s ORDER BY scenario, numero"):
        scenarios[code]["troncons"].append({"points": _lire(g), "fibres": f, "cable": cable, "conduite": conduite})
    for code, *l in lignes("SELECT scenario, article, unite, quantite, prix, total FROM ligne_devis"
                           " WHERE etude_id = %s ORDER BY scenario, numero"):
        scenarios[code]["devis"].append(dict(zip(("article", "unite", "quantite", "prix", "total"), l)))
    resultat = {"parametres": parametres, "scenarios": list(scenarios.values()), "conseille": conseille,
                "arrivee": _lire(arrivee), "zones": zones, "pbos": pbos, "logements": logements, "exclus": exclus,
                "conduites_reelles": bool(conduites), "remplissage": remplissage}
    return zone, resultat, cle


def supprimer_etude(c, e):
    return c.execute("DELETE FROM etude WHERE id = %s", (e,)).rowcount == 1


def controler(c, e):
    """Contrôles faits par PostGIS, indépendamment du moteur."""
    ecart = c.execute("SELECT max(ecart_pourcent) FROM controle_longueurs WHERE etude_id = %s", (e,)).fetchone()[0]
    anomalies = c.execute("SELECT count(*) FROM controle_anomalies WHERE etude_id = %s", (e,)).fetchone()[0]
    return {"ecart_pourcent": float(ecart or 0), "anomalies": anomalies}
