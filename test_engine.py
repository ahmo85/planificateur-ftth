"""python -m unittest -v"""
import json
import math
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from engine import DEFAUTS, IMMEUBLES, ErreurParametre, Reseau, ReseauSimplifie, calculer, metres_par_degre

MAHDIA = json.loads((Path(__file__).parent / "data" / "zone.json").read_text(encoding="utf-8"))
LAT, LON = 35.5, 11.06
KX, KY = metres_par_degre(LAT)


def point(x, y):
    return [LAT + y / KY, LON + x / KX]


def maison(i, x, y, cote=10):
    d = cote / 2
    return {"id": i, "type": "house", "points": [point(x + a, y + b) for a, b in
            ((-d, -d), (d, -d), (d, d), (-d, d), (-d, -d))]}


def quartier(rues, maisons, demi=300):
    a, b = point(-demi, -demi), point(demi, demi)
    return {"zone": [*a, *b], "rues": rues, "batiments": maisons}


def rue(i, *pts, genre="residential"):
    return {"id": i, "type": genre, "points": [point(*p) for p in pts]}


class RueDroite(unittest.TestCase):
    """Une rue de 100 m, 8 maisons à 10 m de l'axe : tout se vérifie à la main."""

    def setUp(self):
        maisons = [maison(i, x, y) for i, (x, y) in enumerate(
            (x, y) for x in (20, 40, 60, 80) for y in (10, -10))]
        self.zone = quartier([rue(1, (0, 0), (100, 0))], maisons)
        self.r = calculer(self.zone, {"distance_central_km": 1}, point(0, 0))

    def test_une_seule_boite_au_milieu(self):
        self.assertEqual(len(self.r["pbos"]), 1)
        x = (self.r["pbos"][0]["position"][1] - LON) * KX
        self.assertTrue(39.9 <= x <= 60.1, x)
        # distances le long de la rue : 2*(20+0+20+40)=160 m, plus 8 fois 10 m
        self.assertAlmostEqual(sum(l["cable_m"] for l in self.r["pbos"][0]["logements"]), 240, delta=0.5)

    def test_devis(self):
        s = self.r["scenarios"][0]
        x = (self.r["pbos"][0]["position"][1] - LON) * KX
        attendu = (x * (60 + 2.0) + 300 + 2500 + 40 + 150 + 40 + 240 * 0.8 + 8 * 60)
        self.assertAlmostEqual(s["cout_total"], attendu, delta=5)

    def test_bilan_optique(self):
        s = self.r["scenarios"][0]
        x = (self.r["pbos"][0]["position"][1] - LON) * KX
        loin = max(x - 20, 80 - x) + 10
        km = 1 + (x + loin) / 1000
        self.assertAlmostEqual(s["distance_max_km"], km, places=2)
        self.assertAlmostEqual(s["optique"]["perte"], km * 0.35 + 10.7 + 10.7 + 4 * 0.5 + 6 * 0.1, places=1)


class Traces(unittest.TestCase):
    def test_conduite_preferee_au_detour(self):
        # Deux chemins entre l'arrivée et les maisons : 200 m à creuser, ou 300 m de conduite.
        rues = [rue(1, (0, 0), (200, 0)),
                rue(2, (0, 0), (0, 50), (200, 50), (200, 0), genre="tertiary")]
        zone = quartier(rues, [maison(i, 200 + 0.1 * i, -20 - 12 * i) for i in range(4)])
        r = calculer(zone, {}, point(0, 0))
        s = {x["id"]: x for x in r["scenarios"]}
        self.assertAlmostEqual(s["court"]["tranchee_m"], 200, delta=1)
        self.assertAlmostEqual(s["conduites"]["conduite_m"], 300, delta=1)
        self.assertEqual(s["conduites"]["tranchee_m"], 0)
        self.assertLess(s["conduites"]["cout_total"], s["court"]["cout_total"])

    def test_scenario_sans_signal_jamais_conseille(self):
        r = calculer(MAHDIA)
        bons = [s for s in r["scenarios"] if s["optique"]["ok"]]
        self.assertTrue(bons)
        self.assertEqual(r["conseille"], min(bons, key=lambda s: s["cout_total"])["id"])
        self.assertIsNone(calculer(MAHDIA, {"distance_central_km": 30})["conseille"])


class QuartierReel(unittest.TestCase):
    memoire = {}

    def test_rues_coupees_au_bord(self):
        reseau = Reseau(MAHDIA)
        s, o, n, e = MAHDIA["zone"]
        (x1, y1), (x2, y2) = reseau.xy(s, o), reseau.xy(n, e)
        for x, y in reseau.noeuds:
            self.assertTrue(x1 - 60 <= x <= x2 + 60 and y1 - 60 <= y <= y2 + 60)

    def test_regles_respectees_pour_tous_les_reglages(self):
        reseau = Reseau(MAHDIA)
        for capacite in (4, 8, 16):
            for partage in (32, 64, 128):
                for dmax in (40, 100, 250):
                    with self.subTest(capacite=capacite, partage=partage, dmax=dmax):
                        self.verifier(reseau, capacite, partage, dmax)

    def verifier(self, reseau, capacite, partage, dmax):
        r = calculer(MAHDIA, {"capacite_pbo": capacite, "partage_total": partage, "distance_max": dmax}, None, self.memoire)
        raccordes = [l["batiment"] for b in r["pbos"] for l in b["logements"]]
        self.assertEqual(len(raccordes), len(set(raccordes)))
        self.assertEqual(len(raccordes), r["logements"])
        self.assertEqual(r["logements"] + sum(r["exclus"].values()), len(MAHDIA["batiments"]))
        for b in r["pbos"]:
            self.assertLessEqual(b["clients"], capacite)
            self.assertLessEqual(b["plus_loin_m"], dmax + 0.1)
        self.verifier_promesses(r)
        ports = math.ceil(len(r["pbos"]) / (partage // capacite))
        for s in r["scenarios"]:
            self.assertEqual(s["ports_gpon"], ports)
            self.assertAlmostEqual(sum(l["total"] for l in s["devis"]), s["cout_total"], places=1)
            self.verifier_arbre(r, s)

    def verifier_promesses(self, r):
        """Le tracé partagé est le plus court, le tracé en conduites est le moins cher."""
        s = {x["id"]: x for x in r["scenarios"]}
        for x in s.values():
            self.assertLessEqual(s["partage"]["trace_m"], x["trace_m"])
            self.assertLessEqual(s["conduites"]["cout_total"], x["cout_total"])

    def test_promesses_selon_l_arrivee(self):
        s, o, n, e = MAHDIA["zone"]
        for i in range(4):
            for j in range(4):
                lieu = [s + (n - s) * i / 3, o + (e - o) * j / 3]
                with self.subTest(lieu=lieu):
                    self.verifier_promesses(calculer(MAHDIA, {}, lieu))

    def verifier_arbre(self, r, s):
        """Avec un seul SR : le tracé relie tout, sans boucle, avec assez de fibres."""
        self.assertEqual(len(r["zones"]), 1)
        sr = tuple(r["zones"][0]["position"])
        vus = self.verifier_connexion(r, s)
        self.assertEqual(len(s["troncons"]), len(vus) - 1)
        au_sr = sum(t["fibres"] for t in s["troncons"] if sr in (tuple(t["points"][0]), tuple(t["points"][-1])))
        sur_place = sum(tuple(b["position"]) == sr for b in r["pbos"])
        self.assertEqual(au_sr + sur_place, len(r["pbos"]) + s["ports_gpon"])

    def verifier_connexion(self, r, s):
        liens = {}
        for t in s["troncons"]:
            a, b = tuple(t["points"][0]), tuple(t["points"][-1])
            liens.setdefault(a, []).append(b)
            liens.setdefault(b, []).append(a)
            self.assertGreaterEqual(t["cable"], t["fibres"] * (1 + DEFAUTS["reserve_fibres"] / 100) - 1e-6)
            self.assertGreater(t["fibres"], 0)
        depart = tuple(r["arrivee"])
        vus, pile = {depart}, [depart]
        while pile:
            for v in liens.get(pile.pop(), []):
                if v not in vus:
                    vus.add(v)
                    pile.append(v)
        for p in [z["position"] for z in r["zones"]] + [b["position"] for b in r["pbos"]]:
            self.assertIn(tuple(p), vus)
        return vus


class VilleEntiere(QuartierReel):
    """Mahdia entière, avec plusieurs SR."""
    test_rues_coupees_au_bord = test_regles_respectees_pour_tous_les_reglages = test_promesses_selon_l_arrivee = None

    @classmethod
    def setUpClass(cls):
        cls.zone = json.loads((Path(__file__).parent / "data" / "mahdia.json").read_text(encoding="utf-8"))
        cls.memoire = {}
        cls.r = calculer(cls.zone, {"distance_central_km": 0}, None, cls.memoire)

    def test_chaque_logement_une_fois(self):
        ids = [l["batiment"] for b in self.r["pbos"] for l in b["logements"]]
        self.assertEqual(len(ids), self.r["logements"])
        self.assertEqual(len(set(ids)) + sum(self.r["exclus"].values()), len(self.zone["batiments"]))
        types = {b["id"]: b["type"] for b in self.zone["batiments"]}
        for batiment, nombre in Counter(ids).items():
            self.assertEqual(nombre, DEFAUTS["logements_par_immeuble"] if types[batiment] in IMMEUBLES else 1)

    def test_zones_dans_la_limite(self):
        self.assertGreater(len(self.r["zones"]), 1)
        for k, z in enumerate(self.r["zones"], 1):
            dedans = [b for b in self.r["pbos"] if b["zone"] == k]
            self.assertEqual((z["boites"], z["clients"]), (len(dedans), sum(b["clients"] for b in dedans)))
            self.assertLessEqual(z["clients"], DEFAUTS["logements_par_sr"])
        self.assertEqual(sum(z["clients"] for z in self.r["zones"]), self.r["logements"])

    def test_tout_est_relie_au_central(self):
        ports = sum(math.ceil(z["boites"] / 8) for z in self.r["zones"])
        for s in self.r["scenarios"]:
            self.verifier_connexion(self.r, s)
            self.assertEqual(s["ports_gpon"], ports)
            self.assertAlmostEqual(sum(l["total"] for l in s["devis"]), s["cout_total"], places=1)
        self.verifier_promesses(self.r)

    def test_changer_un_prix_garde_les_boites(self):
        r = calculer(self.zone, {"distance_central_km": 0, "prix_tranchee": 30}, None, self.memoire)
        self.assertEqual(r["pbos"], self.r["pbos"])
        self.assertLess(r["scenarios"][0]["cout_total"], self.r["scenarios"][0]["cout_total"])


class PetitesZones(unittest.TestCase):
    def test_une_petite_zone_rejoint_ses_voisines(self):
        zone = json.loads((Path(__file__).parent / "data" / "mahdia.json").read_text(encoding="utf-8"))
        tailles = {}
        for detour in (0, 2000):
            with mock.patch("engine.DETOUR_MAX", detour):
                zones = calculer(zone, {"distance_central_km": 0})["zones"]
            tailles[detour] = [z["clients"] for z in zones]
            self.assertLessEqual(max(tailles[detour]), DEFAUTS["logements_par_sr"])
        self.assertEqual(sum(tailles[0]), sum(tailles[2000]))
        self.assertLess(min(tailles[0]), 128)  # il y avait une zone trop petite
        self.assertGreaterEqual(min(tailles[2000]), 128)


class ConduitesReelles(unittest.TestCase):
    """Une rue de 200 m croisée par une autre. La conduite importée longe la première, à 5 m de l'axe."""

    def calculer(self, conduites):
        rues = [rue(1, (0, 0), (100, 0)), rue(2, (100, 0), (200, 0)), rue(3, (100, -100), (100, 0)),
                rue(4, (100, 0), (100, 100))]
        zone = quartier(rues, [maison(1, 200, 12), maison(2, 100, 112)])
        zone["conduites"] = conduites
        return calculer(zone, {"distance_max": 30}, point(0, 0))["scenarios"][0]

    def test_seule_la_rue_longee_est_en_conduite(self):
        s = self.calculer([[point(-20, 5), point(220, 5)]])
        self.assertAlmostEqual(s["conduite_m"], 200, delta=21)
        self.assertAlmostEqual(s["tranchee_m"], 100, delta=21)

    def test_sans_import_on_garde_l_hypothese(self):
        self.assertEqual(self.calculer([])["conduite_m"], 0)


class Simplification(unittest.TestCase):
    def test_memes_distances(self):
        complet = Reseau(MAHDIA)
        gardes = list(range(0, len(complet.noeuds), 7))
        simple = ReseauSimplifie(complet, gardes)
        self.assertLess(len(simple.voisins), len(complet.noeuds))
        for s in gardes[:20]:
            a, b = complet.dijkstra([s])[0], simple.dijkstra([s])[0]
            for n in gardes:
                self.assertAlmostEqual(a[n], b[n], places=6)

    def test_deux_rues_entre_les_memes_croisements(self):
        rues = [rue(1, (-50, 0), (0, 0)), rue(2, (0, 0), (100, 0)), rue(3, (100, 0), (150, 0)),
                rue(4, (0, 0), (0, 40), (100, 40), (100, 0), genre="tertiary")]
        complet = Reseau(quartier(rues, []))
        bouts = [complet.plus_proche(p) for p in ((-50, 0), (150, 0), (50, 40))]
        simple = ReseauSimplifie(complet, bouts[:2])
        types = {c for v in simple.voisins.values() for _, c in v.values()}
        self.assertEqual(types, {True, False})  # la conduite n'est pas perdue
        self.assertAlmostEqual(simple.dijkstra([bouts[0]])[0][bouts[1]], 200, places=6)
        total = sum(l for v in simple.voisins.values() for l, _ in v.values()) / 2
        self.assertAlmostEqual(total, 380, places=6)


class Parametres(unittest.TestCase):
    def test_refus(self):
        for mauvais in ({"distance_max": "abc"}, {"distance_max": "nan"}, {"capacite_pbo": 7},
                        {"partage_total": 100}, {"prix_tranchee": -1}, {"surface_min": 1000}, [1]):
            with self.subTest(mauvais), self.assertRaises(ErreurParametre):
                calculer(MAHDIA, mauvais)


if __name__ == "__main__":
    unittest.main()
