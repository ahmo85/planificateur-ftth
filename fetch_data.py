"""Récupère les bâtiments et les rues d'une zone depuis OpenStreetMap.

Usage : python fetch_data.py    (met à jour Mahdia entière et le quartier d'exemple)
"""
import json
import urllib.parse
import urllib.request
from pathlib import Path

ZONES = {  # sud, ouest, nord, est
    "mahdia.json": (35.480, 11.022, 35.526, 11.085),
    "zone.json": (35.5003, 11.0578, 35.5040, 11.0625),
}
SERVEURS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
DOSSIER = Path(__file__).parent / "data"


def telecharger(zone):
    s, o, n, e = zone
    bbox = f"{s},{o},{n},{e}"
    requete = (
        f'[out:json][timeout:60];(way["building"]({bbox});way["highway"]({bbox}););out geom tags;'
    )
    corps = urllib.parse.urlencode({"data": requete}).encode()
    erreur = None
    for serveur in SERVEURS:
        try:
            req = urllib.request.Request(
                serveur, data=corps, headers={"User-Agent": "ftth-student-prototype/0.1"}
            )
            with urllib.request.urlopen(req, timeout=90) as rep:
                return json.load(rep)
        except OSError as exc:
            erreur = exc
    raise ConnectionError(f"OpenStreetMap ne répond pas : {erreur}")


def charger_zone(zone):
    """Télécharge une zone (sud, ouest, nord, est) et la met au format du moteur."""
    brut = telecharger(zone)
    batiments, rues = [], []
    for el in brut["elements"]:
        tags = el.get("tags", {})
        points = [[round(p["lat"], 7), round(p["lon"], 7)] for p in el["geometry"]]
        if "building" in tags:
            batiments.append({"id": el["id"], "type": tags["building"], "points": points})
        else:
            rues.append({"id": el["id"], "type": tags["highway"], "points": points})
    return {
        "zone": list(zone),
        "date_osm": brut.get("osm3s", {}).get("timestamp_osm_base", ""),
        "source": "© contributeurs OpenStreetMap (ODbL)",
        "batiments": batiments, "rues": rues,
    }


def main():
    DOSSIER.mkdir(exist_ok=True)
    for nom, zone in ZONES.items():
        donnees = charger_zone(zone)
        (DOSSIER / nom).write_text(json.dumps(donnees, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{nom} : {len(donnees['batiments'])} bâtiments et {len(donnees['rues'])} rues")


if __name__ == "__main__":
    main()
