"""Tests du serveur : imports, études, dossier PDF et demandes refusées."""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

import serveur


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), serveur.Requetes)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        if serveur.base and serveur.base.configuration():
            serveur.base.demarrer(serveur.base.configuration())

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def setUp(self):
        serveur.ouvrir_lieu("quartier")

    def demander(self, adresse, corps=None, hote="localhost", genre="application/json", brut=None):
        c = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=60)
        donnees = brut if brut is not None else None if corps is None else json.dumps(corps)
        c.request("GET" if donnees is None else "POST", adresse, donnees, {"Host": hote, "Content-Type": genre})
        r = c.getresponse()
        contenu = r.read()
        c.close()
        return r.status, json.loads(contenu) if "json" in (r.getheader("Content-Type") or "") else contenu

    def refuse(self, adresse, corps, mot):
        code, r = self.demander(adresse, corps)
        self.assertEqual(code, 400, r)
        self.assertIn(mot, r["erreur"])

    def test_dossier_pdf(self):
        r = self.demander("/api/calcul", {})[1]
        code, pdf = self.demander("/api/dossier", {"calcul": r["calcul"], "scenario": "court"})
        self.assertEqual((code, pdf[:5]), (200, b"%PDF-"))
        self.refuse("/api/dossier", {"calcul": r["calcul"], "scenario": "autre"}, "Scénario")
        self.refuse("/api/dossier", {"calcul": r["calcul"] - 1, "scenario": "court"}, "plus à jour")

    def test_conduites(self):
        avant = self.demander("/api/calcul", {})[1]
        self.assertFalse(avant["conduites_reelles"])
        ligne = {"type": "LineString", "coordinates": [[11.0, 35.4], *([lon, lat] for lat, lon in next(
            t["points"] for t in avant["scenarios"][0]["troncons"] if not t["conduite"]))]}
        self.assertEqual(self.demander("/api/conduites", {"geojson": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {}, "geometry": ligne}]}}), (200, {"conduites": 1}))
        apres = self.demander("/api/calcul", {})[1]
        self.assertTrue(apres["conduites_reelles"])
        self.assertGreater(apres["scenarios"][0]["conduite_m"], 0)
        self.assertEqual(self.demander("/api/conduites/oublier", {})[1], {"conduites": 0})
        self.assertEqual(self.demander("/api/calcul", {})[1]["scenarios"], avant["scenarios"])

    def test_conduites_refusees(self):
        for g in (None, [], {}, {"type": "Point", "coordinates": [11, 35]}, {"type": "LineString", "coordinates": [[1]]},
                  {"type": "LineString", "coordinates": [[650000, 3930000], [650100, 3930000]]},
                  {"type": "FeatureCollection", "features": 3}, {"type": "LineString", "coordinates": [[float("nan"), 1], [2, 3]]}):
            self.refuse("/api/conduites", {"geojson": g}, "Fichier refusé")
        self.refuse("/api/conduites", {"geojson": {"type": "LineString", "coordinates": [[2, 48], [2.1, 48]]}}, "ne longe")
        self.assertEqual(self.demander("/api/zone")[1]["conduites"], 0)

    @unittest.skipUnless(serveur.base and serveur.base.configuration(), "base non installée")
    def test_etudes(self):
        r = self.demander("/api/calcul", {"parametres": {"capacite_pbo": 4, "partage_total": 32}})[1]
        nom = "test automatique, à supprimer"
        code, liste = self.demander("/api/etudes", {"nom": nom, "calcul": r["calcul"]})
        self.assertEqual(code, 200, liste)
        numero = next(e["id"] for e in liste["etudes"] if e["nom"] == nom)
        try:
            self.assertEqual(liste["controle"]["anomalies"], 0)
            self.demander("/api/zone", {"lieu": "mahdia"})
            lue = self.demander("/api/etudes/ouvrir", {"id": numero})[1]
            self.assertEqual(lue["zone"]["lieu"], "quartier")
            self.assertEqual({**lue["resultat"], "calcul": 0}, {**r, "calcul": 0})
            self.assertEqual(self.demander("/api/dossier", {"calcul": lue["resultat"]["calcul"], "scenario": "partage"})[0], 200)
            # Recalculer l'étude ouverte, avec son arrivée, redonne les mêmes chiffres.
            refait = self.demander("/api/calcul", {"parametres": lue["resultat"]["parametres"], "arrivee": lue["resultat"]["arrivee"]})[1]
            self.assertEqual([s["cout_total"] for s in refait["scenarios"]], [s["cout_total"] for s in r["scenarios"]])
        finally:
            self.assertEqual(self.demander("/api/etudes/supprimer", {"id": numero})[0], 200)
        self.refuse("/api/etudes/ouvrir", {"id": numero}, "n'existe plus")
        for faux in (None, "1", True, -1, 2**40):
            self.refuse("/api/etudes/ouvrir", {"id": faux}, "inconnue")
        for faux in ("", "   ", None, "x" * 81):
            self.refuse("/api/etudes", {"nom": faux, "calcul": r["calcul"]}, "Nom")

    def test_demandes_refusees(self):
        self.assertEqual(self.demander("/api/zone", hote="autre-site.example")[0], 403)
        self.assertEqual(self.demander("/api/rien", {})[0], 404)
        self.assertEqual(self.demander("/api/calcul", {}, genre="text/plain")[0], 415)
        self.assertEqual(self.demander("/api/calcul", brut="{")[0], 400)
        self.assertEqual(self.demander("/api/calcul", brut="[1]")[0], 400)
        self.assertEqual(self.demander("/api/calcul", brut=b"x" * (serveur.CORPS_MAX + 100_000))[0], 413)
        self.assertEqual(self.demander("/base.local.json")[0], 404)
        self.assertEqual(self.demander("/../base.local.json")[0], 404)


if __name__ == "__main__":
    unittest.main()
