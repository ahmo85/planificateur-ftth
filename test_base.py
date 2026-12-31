"""Tests de la base PostGIS. Ils sont ignorés si la base n'est pas installée. Rien n'y est laissé."""
import json
import unittest
from pathlib import Path

import base
from engine import calculer

DONNEES = Path(__file__).parent / "data"


@unittest.skipUnless(base.configuration(), "base non installée")
class AllerRetour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.demarrer(base.configuration())
        cls.c = base.connexion()

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def tearDown(self):
        self.c.rollback()  # chaque test annule ce qu'il a écrit

    def verifier(self, fichier, reglages, conduites=None):
        zone = json.loads((DONNEES / fichier).read_text(encoding="utf-8"))
        zone["date_osm"] = "test"  # n'utilise pas un lieu déjà enregistré
        if conduites:
            zone["conduites"] = conduites
        r = calculer(zone, reglages)
        with self.c.transaction(force_rollback=True):
            e = base.enregistrer_etude(self.c, "essai", zone, r, "test")
            relue, resultat, cle = base.lire_etude(self.c, e)
            controle = base.controler(self.c, e)
            self.assertIn("essai", [x["nom"] for x in base.lister_etudes(self.c)])
            self.assertTrue(base.supprimer_etude(self.c, e))
            self.assertIsNone(base.lire_etude(self.c, e))
            self.assertEqual(self.c.execute("SELECT count(*) FROM troncon WHERE etude_id = %s", (e,)).fetchone()[0], 0)
        self.assertEqual(cle, "test")
        self.assertEqual(json.loads(json.dumps(r)), json.loads(json.dumps(resultat)))
        self.assertEqual(relue.get("conduites"), zone.get("conduites"))
        for genre in ("batiments", "rues"):
            self.assertEqual({x["id"]: x["points"] for x in relue[genre]}, {x["id"]: x["points"] for x in zone[genre]})
        self.assertEqual(controle["anomalies"], 0)
        self.assertLess(controle["ecart_pourcent"], 0.1)
        # Recalculer à partir de la base redonne la même étude.
        self.assertEqual(json.dumps(calculer(relue, reglages)["scenarios"][0]["devis"]),
                         json.dumps(r["scenarios"][0]["devis"]))
        return controle

    def test_quartier(self):
        self.verifier("zone.json", {})

    def test_quartier_avec_conduites_importees(self):
        self.verifier("zone.json", {"capacite_pbo": 4}, [[[35.5, 11.058], [35.5021, 11.0601], [35.504, 11.0625]]])

    def test_ville(self):
        self.verifier("mahdia.json", {"distance_central_km": 0, "partage_total": 32})


if __name__ == "__main__":
    unittest.main()
