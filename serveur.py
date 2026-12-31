"""Serveur local de la plateforme. Usage : python serveur.py [port]"""
import json
import math
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import BATIMENTS_QUARTIER, DEFAUTS, ErreurParametre, Reseau, calculer
from fetch_data import charger_zone

try:
    import psycopg
    import base
except ImportError:  # la plateforme marche aussi sans base de données
    psycopg = base = None

ICI = Path(__file__).parent
SURFACE_MAX_KM2 = 35
BATIMENTS_MAX = 9000
CORPS_MAX = 20_000_000
LIEUX = {"mahdia": ("mahdia.json", "Mahdia entière"), "quartier": ("zone.json", "Quartier de Mahdia")}
verrou = threading.Lock()  # une seule action à la fois
etat = {"calcul": time.time_ns() // 10**6}  # numéro du dernier calcul, jamais réutilisé après un redémarrage


def ouvrir(zone, lieu=None):
    etat.update(zone=zone, lieu=lieu, memoire={}, resultat=None)


def ouvrir_lieu(lieu):
    if not isinstance(lieu, str) or lieu not in LIEUX:
        raise ErreurParametre("Lieu inconnu.")
    ouvrir(json.loads((ICI / "data" / LIEUX[lieu][0]).read_text(encoding="utf-8")), lieu)


def nombres(valeur, combien, nom):
    try:
        liste = [float(v) for v in valeur]
    except (TypeError, ValueError):
        liste = []
    if len(liste) != combien or not all(map(math.isfinite, liste)):
        raise ErreurParametre(f"{nom} : {combien} nombres attendus.")
    return liste


def texte(valeur, nom, maximum=80):
    propre = " ".join(valeur.split()) if isinstance(valeur, str) else ""
    if not propre or len(propre) > maximum or not propre.isprintable():
        raise ErreurParametre(f"{nom} : écrivez entre 1 et {maximum} caractères.")
    return propre


# --- lieu étudié et calcul

def vue_zone(_=None):
    z = etat["zone"]
    ville = len(z["batiments"]) > BATIMENTS_QUARTIER
    # Pour une ville, le repère A est le central lui-même : rien à ajouter en amont. Les distances sont
    # longues : avec 64 logements par port le signal est trop faible, on part donc de 32.
    defauts = {**DEFAUTS, "distance_central_km": 0, "partage_total": 32} if ville else DEFAUTS
    return {"zone": z["zone"], "lieu": etat["lieu"], "ville": ville, "date_osm": z["date_osm"], "defauts": defauts,
            "conduites": len(z.get("conduites") or []),
            "batiments": [{"id": b["id"], "points": b["points"]} for b in z["batiments"]]}


def changer_zone(corps):
    if "lieu" in corps:
        ouvrir_lieu(corps["lieu"])
        return vue_zone()
    s, o, n, e = nombres(corps.get("zone"), 4, "Zone")
    if not (-85 <= s < n <= 85 and -180 <= o < e <= 180):
        raise ErreurParametre("Zone invalide.")
    surface = (n - s) * 111 * (e - o) * 111.32 * math.cos(math.radians((s + n) / 2))
    if surface > SURFACE_MAX_KM2:
        raise ErreurParametre(
            f"Zone trop grande : {surface:.1f} km² (maximum {SURFACE_MAX_KM2} km²). Zoomez puis réessayez.")
    zone = charger_zone((s, o, n, e))
    if not zone["batiments"] or not zone["rues"]:
        raise ErreurParametre("OpenStreetMap n'a pas de bâtiments ou de rues ici.")
    if len(zone["batiments"]) > BATIMENTS_MAX:
        raise ErreurParametre(f"{len(zone['batiments'])} bâtiments ici (maximum {BATIMENTS_MAX}). Zoomez puis réessayez.")
    Reseau(zone)  # refuse une zone sans rue utilisable avant de remplacer l'actuelle
    ouvrir(zone)
    return vue_zone()


def lancer_calcul(corps):
    arrivee = corps.get("arrivee")
    if arrivee is not None:
        arrivee = nombres(arrivee, 2, "Arrivée")
    return garder(calculer(etat["zone"], corps.get("parametres"), arrivee, etat["memoire"]))


def garder(resultat):
    etat["calcul"] += 1
    etat["resultat"] = resultat
    return {**resultat, "calcul": etat["calcul"]}


def resultat_affiche(corps):
    """Le résultat que l'utilisateur a sous les yeux, pas celui d'un autre onglet."""
    if etat["resultat"] is None or corps.get("calcul") != etat["calcul"]:
        raise ErreurParametre("Ce résultat n'est plus à jour. Relancez le calcul.")
    return etat["resultat"]


# --- conduites réelles

def importer_conduites(corps):
    """Remplace l'hypothèse des grandes rues par les lignes d'un fichier GeoJSON (WGS 84)."""
    lignes = garder_zone(lire_lignes(corps.get("geojson")), etat["zone"]["zone"])
    zone = {**etat["zone"], "conduites": lignes}
    if not lignes or not any(c for v in Reseau(zone).voisins for _, c in v.values()):
        raise ErreurParametre("Aucune de ces conduites ne longe une rue de la zone étudiée.")
    ouvrir(zone, etat["lieu"])
    return {"conduites": len(lignes)}


def oublier_conduites(_):
    ouvrir({c: v for c, v in etat["zone"].items() if c != "conduites"}, etat["lieu"])
    return {"conduites": 0}


def garder_zone(lignes, zone, marge=0.002):
    """Un fichier peut couvrir tout le pays : on ne garde que ce qui touche la zone étudiée."""
    s, o, n, e = zone[0] - marge, zone[1] - marge, zone[2] + marge, zone[3] + marge
    gardees = []
    for ligne in lignes:
        suite = []
        for a, b in zip(ligne, ligne[1:]):
            if max(a[0], b[0]) >= s and min(a[0], b[0]) <= n and max(a[1], b[1]) >= o and min(a[1], b[1]) <= e:
                suite = suite or [a]
                suite.append(b)
            elif suite:
                gardees.append(suite)
                suite = []
        if suite:
            gardees.append(suite)
    return gardees


def lire_lignes(geojson):
    refus = ErreurParametre("Fichier refusé : il faut un GeoJSON de lignes, en longitude et latitude (EPSG:4326).")
    lignes = []

    def geometrie(g):
        genre = g.get("type")
        if genre == "FeatureCollection":
            for f in g["features"]:
                geometrie(f)
        elif genre == "Feature":
            if g.get("geometry"):
                geometrie(g["geometry"])
        elif genre in ("LineString", "MultiLineString"):
            for l in [g["coordinates"]] if genre == "LineString" else g["coordinates"]:
                points = [[float(p[1]), float(p[0])] for p in l]
                if not all(-90 <= a <= 90 and -180 <= b <= 180 for a, b in points):
                    raise refus
                points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
                if len(points) >= 2:
                    lignes.append(points)
    try:
        geometrie(geojson)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, RecursionError):
        raise refus from None
    if not lignes:
        raise refus
    return lignes


# --- études enregistrées

def base_ouverte():
    if base is None or not base.configuration():
        raise ErreurParametre("La base de données n'est pas installée. Voir README.md.")
    try:
        return base.connexion()
    except psycopg.OperationalError:
        raise ErreurParametre("La base de données ne répond pas. Relancez « python serveur.py ».") from None


def etudes(_=None):
    try:
        with base_ouverte() as c:
            return {"base": True, "etudes": base.lister_etudes(c)}
    except ErreurParametre as exc:
        return {"base": False, "raison": str(exc), "etudes": []}


def enregistrer(corps):
    nom, resultat = texte(corps.get("nom"), "Nom de l'étude"), resultat_affiche(corps)
    with base_ouverte() as c:
        numero = base.enregistrer_etude(c, nom, etat["zone"], resultat, etat["lieu"],
                                        LIEUX[etat["lieu"]][1] if etat["lieu"] else None)
        controle = base.controler(c, numero)
    return {**etudes(), "controle": controle}


def numero_etude(corps):
    if type(corps.get("id")) is not int or not 0 < corps["id"] < 2**31:
        raise ErreurParametre("Étude inconnue.")
    return corps["id"]


def ouvrir_etude(corps):
    with base_ouverte() as c:
        lue = base.lire_etude(c, numero_etude(corps))
    if not lue:
        raise ErreurParametre("Cette étude n'existe plus.")
    zone, resultat, cle = lue
    ouvrir(zone, cle if cle in LIEUX else None)
    return {"zone": vue_zone(), "resultat": garder(resultat)}


def supprimer(corps):
    with base_ouverte() as c:
        if not base.supprimer_etude(c, numero_etude(corps)):
            raise ErreurParametre("Cette étude n'existe plus.")
    return etudes()


# --- dossier technique

def dossier_pdf(corps):
    resultat = resultat_affiche(corps)
    if corps.get("scenario") not in [s["id"] for s in resultat["scenarios"]]:
        raise ErreurParametre("Scénario inconnu.")
    try:
        from dossier import produire
    except ImportError:
        raise ErreurParametre("Il manque reportlab : python -m pip install -r requirements.txt") from None
    nom = LIEUX[etat["lieu"]][1] if etat["lieu"] else "Zone choisie sur la carte"
    return produire(etat["zone"], resultat, corps["scenario"], nom)


LECTURES = {"/api/zone": vue_zone, "/api/etudes": etudes}
ACTIONS = {
    "/api/calcul": lancer_calcul, "/api/zone": changer_zone, "/api/conduites": importer_conduites,
    "/api/conduites/oublier": oublier_conduites, "/api/etudes": enregistrer, "/api/etudes/ouvrir": ouvrir_etude,
    "/api/etudes/supprimer": supprimer, "/api/dossier": dossier_pdf,
}


class Requetes(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def __init__(self, *args, **kw):
        super().__init__(*args, directory=str(ICI / "web"), **kw)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def repondre(self, code, contenu):
        pdf = isinstance(contenu, bytes)
        corps = contenu if pdf else json.dumps(contenu, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/pdf" if pdf else "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def parse_request(self):
        """Refuse les demandes qui passent par un autre nom que cette machine."""
        if not super().parse_request():
            return False
        if self.headers.get("Host", "").rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if self.path in LECTURES:
            with verrou:
                reponse = LECTURES[self.path]()
            self.repondre(200, reponse)
        else:
            super().do_GET()

    def do_POST(self):
        taille = self.headers.get("Content-Length", "")
        taille = int(taille) if taille.isdigit() else 0
        if taille > CORPS_MAX:
            # Il faut lire l'envoi avant de répondre, sinon Windows coupe la connexion et le message se perd.
            for _ in range(min(taille, 10 * CORPS_MAX) // 65536):
                self.rfile.read(65536)
            self.close_connection = True
            return self.repondre(413, {"erreur": "Fichier trop gros (20 Mo au maximum)."})
        brut = self.rfile.read(taille)
        action = ACTIONS.get(self.path)
        if not action:
            return self.repondre(404, {"erreur": "Adresse inconnue."})
        if self.headers.get_content_type() != "application/json":
            return self.repondre(415, {"erreur": "JSON attendu."})
        try:
            corps = json.loads(brut)
            if not isinstance(corps, dict):
                raise ErreurParametre("Un objet JSON est attendu.")
            with verrou:
                reponse = action(corps)
            self.repondre(200, reponse)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            self.repondre(400, {"erreur": "JSON illisible."})
        except ErreurParametre as exc:
            self.repondre(400, {"erreur": str(exc)})
        except ConnectionError as exc:
            self.repondre(502, {"erreur": str(exc)})

    def log_message(self, *args):
        pass


def main():
    ouvrir_lieu("mahdia")
    demarree = False
    if base and base.configuration():
        try:
            demarree = base.demarrer(base.configuration())
            with base.connexion() as c:
                base.preparer_schema(c)
            print("Base PostGIS connectée.", flush=True)
        except (OSError, psycopg.Error) as exc:
            print(f"Base PostGIS indisponible, la plateforme continue sans elle : {exc}", flush=True)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    serveur = ThreadingHTTPServer(("127.0.0.1", port), Requetes)
    adresse = f"http://localhost:{port}"
    print(f"Plateforme ouverte sur {adresse}  (Ctrl+C pour arrêter)", flush=True)
    if len(sys.argv) <= 1:
        webbrowser.open(adresse)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if demarree:
            base.arreter(base.configuration())


if __name__ == "__main__":
    main()
