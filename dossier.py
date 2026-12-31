"""Dossier technique en PDF : synthèse, plans à l'échelle, bilan optique, devis et nomenclature."""
import io
import math
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from engine import PERTE_SPLITTER, metres_par_degre

ENCRE, DOUX, TRAIT = colors.HexColor("#16232e"), colors.HexColor("#566572"), colors.HexColor("#c9d1d7")
ACTION, CREUX = colors.HexColor("#0b5c66"), colors.HexColor("#f2f5f6")
TRANCHEE, CONDUITE = colors.HexColor("#c8421a"), colors.HexColor("#1f5fbf")
OK, NON = colors.HexColor("#1d7044"), colors.HexColor("#b3261e")
BATI, RUE = colors.HexColor("#d5dbdf"), colors.HexColor("#e9edef")
TEINTES = [colors.HexColor(c) for c in
           ("#f0b35a", "#7fb7a3", "#c79bd0", "#8fb3dd", "#e39a94", "#b9c26a", "#a9a29a")]
ECHELLES = (250, 500, 750, 1000, 1250, 1500, 2000, 2500, 3000, 4000, 5000, 6000, 7500,
            10000, 12500, 15000, 20000, 25000, 30000, 40000, 50000)
MARGE = 15 * mm


def nb(n, d=0):
    return f"{n:,.{d}f}".replace(",", " ").replace(".", ",")


def jour_fr(iso):
    """« 2026-12-31T… » devient « 31/12/2026 »."""
    morceaux = iso[:10].split("-")
    return "/".join(reversed(morceaux)) if len(morceaux) == 3 else "jour de l'import"


class Dossier:
    def __init__(self, zone, resultat, scenario, lieu):
        self.zone, self.r, self.lieu = zone, resultat, lieu
        self.s = next(s for s in resultat["scenarios"] if s["id"] == scenario)
        self.p = resultat["parametres"]
        self.jour = date.today().strftime("%d/%m/%Y")
        self.kx, self.ky = metres_par_degre((zone["zone"][0] + zone["zone"][2]) / 2)
        self.contours = {b["id"]: b["points"] for b in zone["batiments"]}
        self.sortie, self.numero = io.BytesIO(), 0
        self.c = canvas.Canvas(self.sortie, pagesize=A4)
        self.c.setTitle(f"Dossier FTTH - {lieu}")
        self.c.setSubject(self.s["nom"])

    def produire(self):
        self.synthese()
        self.scenarios_et_signal()
        self.devis()
        plusieurs = len(self.r["zones"]) > 1
        self.plan_general(detaille=not plusieurs)
        if plusieurs:
            for k in range(1, len(self.r["zones"]) + 1):
                self.plan_zone(k)
        self.nomenclature()
        self.c.save()
        return self.sortie.getvalue()

    # --- mise en page

    def page(self, titre, taille=A4):
        if self.numero:
            self.c.showPage()
        self.numero += 1
        self.c.setPageSize(taille)
        self.l, self.h = taille
        self.c.bookmarkPage(f"p{self.numero}")
        self.c.addOutlineEntry(titre, f"p{self.numero}")
        self.texte(MARGE, 8 * mm, f"Dossier FTTH, {self.lieu}, {self.jour}", 8, DOUX)
        self.c.setFont("Helvetica", 8)
        self.c.drawRightString(self.l - MARGE, 8 * mm, f"Page {self.numero}")
        self.y = self.h - MARGE

    def titre(self, texte, taille=18):
        self.y -= taille
        self.texte(MARGE, self.y, texte, taille, ENCRE, gras=True)
        self.y -= taille * 0.7

    def texte(self, x, y, texte, taille=10, couleur=ENCRE, gras=False):
        self.c.setFillColor(couleur)
        self.c.setFont("Helvetica-Bold" if gras else "Helvetica", taille)
        self.c.drawString(x, y, texte)

    def paragraphe(self, texte, taille=10, couleur=ENCRE, puce=False):
        largeur, x = self.l - 2 * MARGE, MARGE
        if puce:
            self.c.setFillColor(ACTION)
            self.c.circle(MARGE + 2, self.y - taille * 0.72, 1.5, stroke=0, fill=1)
            largeur, x = largeur - 10, MARGE + 10
        ligne = ""
        for mot in [*texte.split(), None]:
            essai = f"{ligne} {mot}".strip()
            if mot is None or self.c.stringWidth(essai, "Helvetica", taille) > largeur:
                self.y -= taille
                self.texte(x, self.y, ligne, taille, couleur)
                self.y -= taille * 0.38
                ligne = mot or ""
            else:
                ligne = essai
        self.y -= taille * 0.35

    def tableau(self, lignes, largeurs, droite=(), styles=(), taille=9):
        t = Table(lignes, colWidths=largeurs, repeatRows=1)
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), "Helvetica", taille), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", taille),
            ("TEXTCOLOR", (0, 0), (-1, -1), ENCRE), ("BACKGROUND", (0, 0), (-1, 0), CREUX),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, TRAIT), ("TOPPADDING", (0, 0), (-1, -1), 3.2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2), ("LEFTPADDING", (0, 0), (-1, -1), 5),
            *[("ALIGN", (k, 0), (k, -1), "RIGHT") for k in droite], *styles]))
        _, haut = t.wrap(sum(largeurs), self.y)
        t.drawOn(self.c, MARGE, self.y - haut)
        self.y -= haut + 6 * mm

    # --- pages de texte

    def synthese(self):
        r, s = self.r, self.s
        self.page("Synthèse")
        self.y -= 6 * mm
        self.texte(MARGE, self.y, "DOSSIER TECHNIQUE FTTH / GPON", 10, ACTION, gras=True)
        self.y -= 4 * mm
        self.titre(self.lieu, 26)
        self.paragraphe(f"Scénario retenu : {s['nom']}. {s['idee']}", 11, DOUX)
        self.y -= 4 * mm
        ok = s["optique"]["ok"]
        self.tableau([
            ["Chiffres clés", ""],
            ["Logements à raccorder", nb(r["logements"])],
            ["Sous-répartiteurs (SR)", nb(len(r["zones"]))],
            ["Boîtes (PBO)", f"{nb(len(r['pbos']))}, remplies à {nb(r['remplissage'])} %"],
            ["Ports GPON au central", nb(s["ports_gpon"])],
            ["Tranchée neuve", f"{nb(s['tranchee_m'])} m"],
            ["Passage en conduite existante", f"{nb(s['conduite_m'])} m"],
            ["Coût total estimé", f"{nb(s['cout_total'])} DT"],
            ["Coût par logement", f"{nb(s['cout_par_logement'])} DT"],
            ["Signal au client le plus loin", "Bon" if ok else f"Trop faible pour {nb(s['optique']['hors_limite'])} logements"],
        ], [90 * mm, 90 * mm], droite=(1,), taille=10.5,
            styles=[("TEXTCOLOR", (1, -1), (1, -1), OK if ok else NON), ("FONT", (1, -1), (1, -1), "Helvetica-Bold", 10.5)])
        self.titre("Hypothèses et limites", 13)
        self.paragraphe("Ce dossier est une étude préliminaire. Une visite sur le terrain reste nécessaire avant les travaux.")
        conduites = ("Les conduites existantes viennent du fichier importé." if r.get("conduites_reelles") else
                     "Les conduites existantes sont supposées sous les rues principales. Aucune donnée d'opérateur n'a été importée.")
        depart = ("Le repère A est l'emplacement choisi pour le central. Il est à confirmer." if self.p["distance_central_km"] == 0 else
                  f"Le central est supposé à {nb(self.p['distance_central_km'], 1)} km du point d'arrivée A. Ce câble n'est pas dans le devis.")
        for phrase in (
            conduites, "Les prix sont ceux saisis dans la plateforme. Les valeurs proposées au départ sont des exemples.", depart,
            f"Un bâtiment compte pour un logement, un immeuble pour {self.p['logements_par_immeuble']}. "
            "Les bâtiments absents d'OpenStreetMap ne sont pas comptés.",
            f"{nb(sum(r['exclus'].values()))} bâtiments sont écartés : trop petits, trop loin d'une rue ou sans logement.",
            f"Fond de plan et bâtiments : © contributeurs OpenStreetMap (ODbL), état du {jour_fr(self.zone['date_osm'])}.",
        ):
            self.paragraphe(phrase, puce=True)

    def scenarios_et_signal(self):
        self.page("Scénarios et bilan optique")
        self.titre("Comparaison des scénarios")
        lignes = [["Scénario", "Tranchée (m)", "Conduite (m)", "Coût (DT)", "DT/logement", "Signal"]]
        styles = []
        for i, s in enumerate(self.r["scenarios"], 1):
            lignes.append([s["nom"], nb(s["tranchee_m"]), nb(s["conduite_m"]), nb(s["cout_total"]),
                           nb(s["cout_par_logement"]), "Bon" if s["optique"]["ok"] else "Trop faible"])
            styles.append(("TEXTCOLOR", (5, i), (5, i), OK if s["optique"]["ok"] else NON))
            if s["id"] == self.s["id"]:
                styles.append(("FONT", (0, i), (-1, i), "Helvetica-Bold", 9))
        self.tableau(lignes, [44 * mm, 27 * mm, 27 * mm, 30 * mm, 27 * mm, 25 * mm], (1, 2, 3, 4), styles)
        conseil = next((s["nom"] for s in self.r["scenarios"] if s["id"] == self.r["conseille"]), None)
        self.paragraphe(f"Scénario conseillé : {conseil}, le moins cher parmi ceux dont le signal est bon." if conseil
                        else "Aucun scénario ne respecte le budget optique avec ces réglages.")
        self.y -= 4 * mm

        p, o, km = self.p, self.s["optique"], self.s["distance_max_km"]
        n2 = p["capacite_pbo"]
        n1 = p["partage_total"] // n2
        self.titre("Bilan optique du client le plus loin")
        self.tableau([
            ["Élément", "Calcul", "Perte (dB)"],
            ["Fibre", f"{nb(km, 3)} km x {nb(p['perte_fibre'], 2)} dB/km", nb(km * p["perte_fibre"], 2)],
            [f"Splitter 1:{n1} au SR", "valeur type", nb(PERTE_SPLITTER[n1], 2)],
            [f"Splitter 1:{n2} au PBO", "valeur type", nb(PERTE_SPLITTER[n2], 2)],
            ["Connecteurs", f"{nb(p['nb_connecteurs'])} x {nb(p['perte_connecteur'], 2)} dB",
             nb(p["nb_connecteurs"] * p["perte_connecteur"], 2)],
            ["Soudures", f"{nb(p['nb_soudures'])} x {nb(p['perte_soudure'], 2)} dB", nb(p["nb_soudures"] * p["perte_soudure"], 2)],
            ["Perte totale", "", nb(o["perte"], 2)],
            ["Limite", f"budget {nb(p['budget_optique'], 1)} dB, moins {nb(p['marge_optique'], 1)} dB de marge", nb(o["limite"], 2)],
            ["Marge restante", "Conforme" if o["ok"] else "Non conforme", nb(o["limite"] - o["perte"], 2)],
        ], [55 * mm, 90 * mm, 35 * mm], (2,), [
            ("FONT", (0, 6), (-1, 6), "Helvetica-Bold", 9), ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9),
            ("TEXTCOLOR", (1, -1), (-1, -1), OK if o["ok"] else NON)])
        self.paragraphe("Les pertes des splitters sont des ordres de grandeur. Prendre celles des fiches techniques du matériel choisi.",
                        9, DOUX)

    def devis(self):
        self.page("Devis")
        self.titre(f"Devis, scénario « {self.s['nom']} »")
        lignes = [["Article", "Unité", "Quantité", "Prix (DT)", "Total (DT)"]]
        lignes += [[l["article"], l["unite"], nb(l["quantite"], 0 if l["unite"] == "u" else 1), nb(l["prix"], 2),
                    nb(l["total"], 2)] for l in self.s["devis"]]
        lignes.append(["Total", "", "", "", nb(self.s["cout_total"], 2)])
        self.tableau(lignes, [80 * mm, 15 * mm, 27 * mm, 25 * mm, 33 * mm], (2, 3, 4),
                     [("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 10)])
        self.paragraphe("Une tranchée utilisée par plusieurs câbles n'est comptée qu'une fois. "
                        f"Les câbles gardent {nb(self.p['reserve_fibres'])} % de fibres en réserve.", 9, DOUX)

    # --- plans

    def metres(self, p):
        return p[1] * self.kx, p[0] * self.ky

    def cadre(self, points, titre):
        """Prépare une page de plan. Renvoie la fonction qui place un point [lat, lon] sur la page."""
        self.page(titre, landscape(A4))
        x0, y0, large, haut = 10 * mm, 14 * mm, self.l - 72 * mm, self.h - 24 * mm
        xs, ys = zip(*map(self.metres, points))
        besoin = max((max(xs) - min(xs)) / (large / mm), (max(ys) - min(ys)) / (haut / mm)) * 1000 * 1.06
        echelle = next((e for e in ECHELLES if e >= besoin), math.ceil(besoin / 10000) * 10000)
        k = 1000 * mm / echelle
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

        def placer(p):
            x, y = self.metres(p)
            return x0 + large / 2 + (x - cx) * k, y0 + haut / 2 + (y - cy) * k
        self.cartouche(x0 + large + 4 * mm, y0, 48 * mm, haut, titre, echelle, k)
        self.c.saveState()
        cadre = self.c.beginPath()
        cadre.rect(x0, y0, large, haut)
        self.c.clipPath(cadre, stroke=0, fill=0)
        self.visible = (x0, y0, x0 + large, y0 + haut)
        return placer

    def fin_cadre(self):
        self.c.restoreState()
        x0, y0, x1, y1 = self.visible
        self.c.setStrokeColor(ENCRE)
        self.c.setLineWidth(0.8)
        self.c.rect(x0, y0, x1 - x0, y1 - y0, stroke=1, fill=0)

    def cartouche(self, x, y, l, h, titre, echelle, k):
        c = self.c
        c.setStrokeColor(ENCRE)
        c.setLineWidth(0.8)
        c.rect(x, y, l, h, stroke=1, fill=0)
        bas = y + h - 8 * mm
        nord = x + l - 8 * mm
        fleche = c.beginPath()
        fleche.moveTo(nord, bas + 4 * mm)
        fleche.lineTo(nord - 2 * mm, bas - 4 * mm)
        fleche.lineTo(nord, bas - 2.4 * mm)
        fleche.lineTo(nord + 2 * mm, bas - 4 * mm)
        fleche.close()
        c.setFillColor(ENCRE)
        c.drawPath(fleche, stroke=0, fill=1)
        self.texte(nord - 1.2 * mm, bas - 7.5 * mm, "N", 8, gras=True)
        x += 4 * mm
        for ligne, taille, gras in ((titre, 13, True), (self.lieu, 9, False), (self.s["nom"], 9, False), (self.jour, 9, False)):
            self.texte(x, bas, ligne, taille, ENCRE if gras else DOUX, gras)
            bas -= 6.5 * mm if gras else 5 * mm
        bas -= 5 * mm
        self.texte(x, bas, f"Échelle 1 / {nb(echelle)}", 10, gras=True)
        metres = next(m for m in (2000, 1000, 500, 200, 100, 50, 20, 10, 5) if m * k <= l - 14 * mm)
        bas -= 6 * mm
        c.setLineWidth(0.8)
        c.rect(x, bas, metres * k / 2, 1.6 * mm, stroke=1, fill=1)
        c.rect(x + metres * k / 2, bas, metres * k / 2, 1.6 * mm, stroke=1, fill=0)
        self.texte(x, bas - 4 * mm, "0", 7, DOUX)
        self.texte(x + metres * k - 2 * mm, bas - 4 * mm, f"{nb(metres)} m", 7, DOUX)
        bas -= 14 * mm
        self.texte(x, bas, "Légende", 10, gras=True)
        for couleur, nom in ((TRANCHEE, "Tranchée neuve"), (CONDUITE, "Conduite existante" if self.r.get("conduites_reelles")
                                                            else "Conduite supposée")):
            bas -= 6 * mm
            c.setStrokeColor(couleur)
            c.setLineWidth(2)
            c.line(x, bas + 1 * mm, x + 7 * mm, bas + 1 * mm)
            self.texte(x + 10 * mm, bas, nom, 8.5)
        bas -= 6 * mm
        self.rond(x + 3.5 * mm, bas + 1 * mm, 1.4 * mm)
        self.texte(x + 10 * mm, bas, "Boîte (PBO)", 8.5)
        for etiquette, fond, nom in (("SR", ENCRE, "Sous-répartiteur"), ("A", ACTION, "Central, arrivée")):
            bas -= 6 * mm
            self.etiquette(x + 3.5 * mm, bas + 1 * mm, etiquette, fond, 6)
            self.texte(x + 10 * mm, bas, nom, 8.5)
        self.texte(x, y + 3 * mm, "Fond : © OpenStreetMap", 6.5, DOUX)

    def rond(self, x, y, rayon):
        self.c.setStrokeColor(ENCRE)
        self.c.setFillColor(colors.white)
        self.c.setLineWidth(rayon * 0.45)
        self.c.circle(x, y, rayon, stroke=1, fill=1)

    def etiquette(self, x, y, texte, fond, taille):
        l = self.c.stringWidth(texte, "Helvetica-Bold", taille) + taille * 0.9
        self.c.setFillColor(fond)
        self.c.setStrokeColor(colors.white)
        self.c.setLineWidth(0.6)
        self.c.roundRect(x - l / 2, y - taille * 0.75, l, taille * 1.5, taille * 0.3, stroke=1, fill=1)
        self.c.setFillColor(colors.white)
        self.c.setFont("Helvetica-Bold", taille)
        self.c.drawCentredString(x, y - taille * 0.35, texte)

    def visibles(self, points):
        x0, y0, x1, y1 = self.visible
        xs, ys = zip(*points)
        return max(xs) >= x0 and min(xs) <= x1 and max(ys) >= y0 and min(ys) <= y1

    def polygones(self, placer, contours, fond, bord=None):
        chemin, vide = self.c.beginPath(), True
        for contour in contours:
            points = [placer(p) for p in contour]
            if self.visibles(points):
                vide = False
                chemin.moveTo(*points[0])
                for p in points[1:]:
                    chemin.lineTo(*p)
                chemin.close()
        if not vide:
            self.c.setFillColor(fond)
            self.c.setStrokeColor(bord or fond)
            self.c.setLineWidth(0.15)
            self.c.drawPath(chemin, stroke=1 if bord else 0, fill=1)

    def lignes(self, placer, lignes, couleur, epaisseur):
        chemin, vide = self.c.beginPath(), True
        for ligne in lignes:
            points = [placer(p) for p in ligne]
            if self.visibles(points):
                vide = False
                chemin.moveTo(*points[0])
                for p in points[1:]:
                    chemin.lineTo(*p)
        if not vide:
            self.c.setStrokeColor(couleur)
            self.c.setLineWidth(epaisseur)
            self.c.setLineCap(1)
            self.c.setLineJoin(1)
            self.c.drawPath(chemin, stroke=1, fill=0)

    def fond(self, placer, groupes):
        """Rues, bâtiments en gris, puis un groupe de logements par couleur."""
        self.lignes(placer, [r["points"] for r in self.zone["rues"]], RUE, 2.2)
        colores = {l["batiment"] for g in groupes for l in g}
        self.polygones(placer, [c for i, c in self.contours.items() if i not in colores], BATI)
        par_teinte = [[] for _ in TEINTES]
        for g, t in zip(groupes, teintes([g[0]["position"] for g in groupes])):
            par_teinte[t] += [self.contours[i] for i in dict.fromkeys(l["batiment"] for l in g)]
        for contours, couleur in zip(par_teinte, TEINTES):
            self.polygones(placer, contours, couleur, DOUX)

    def cables(self, placer, finesse=1.0):
        traits = {}
        for t in self.s["troncons"]:
            epaisseur = round((0.9 + min(2.2, math.sqrt(t["fibres"]) * 0.25)) * finesse, 1)
            traits.setdefault((t["conduite"], epaisseur), []).append(t["points"])
        for (conduite, epaisseur), lignes in sorted(traits.items()):
            self.lignes(placer, lignes, CONDUITE if conduite else TRANCHEE, epaisseur)

    def reperes(self, placer, noms):
        for z in self.r["zones"]:
            x, y = placer(z["position"])
            if self.visibles([(x, y)]):
                self.etiquette(x, y, z["nom"] if noms else "SR", ENCRE, 6)
        x, y = placer(self.r["arrivee"])
        if self.visibles([(x, y)]):
            self.etiquette(x, y, "A", ACTION, 7)

    def boites(self, placer, boites):
        for b in boites:
            self.lignes(placer, [[b["position"], l["position"]] for l in b["logements"]], DOUX, 0.2)
        for b in boites:
            x, y = placer(b["position"])
            self.rond(x, y, 1.1 * mm)
            nom = b["nom"].removeprefix("PBO-")
            for mode, couleur in ((2, colors.white), (0, ENCRE)):  # contour blanc, puis le numéro
                self.c.saveState()  # le mode du texte ne doit pas déborder sur la suite
                self.c.setStrokeColor(colors.white)
                self.c.setFillColor(couleur)
                self.c.setLineWidth(1.2)
                t = self.c.beginText(x + 1.6 * mm, y + 0.6 * mm)
                t.setFont("Helvetica-Bold", 5)
                t.setTextRenderMode(mode)
                t.textOut(nom)
                self.c.drawText(t)
                self.c.restoreState()

    def plan_general(self, detaille):
        points = [p for t in self.s["troncons"] for p in t["points"]]
        points += [l["position"] for b in self.r["pbos"] for l in b["logements"]]
        placer = self.cadre(points, "Plan général")
        if detaille:
            self.fond(placer, [b["logements"] for b in self.r["pbos"]])
            self.cables(placer)
            self.boites(placer, self.r["pbos"])
        else:
            self.fond(placer, [[l for b in self.r["pbos"] if b["zone"] == k for l in b["logements"]]
                               for k in range(1, len(self.r["zones"]) + 1)])
            self.cables(placer, 0.7)
        self.reperes(placer, noms=not detaille)
        self.fin_cadre()

    def plan_zone(self, k):
        boites = [b for b in self.r["pbos"] if b["zone"] == k]
        z = self.r["zones"][k - 1]
        points = [z["position"], *(b["position"] for b in boites), *(l["position"] for b in boites for l in b["logements"])]
        placer = self.cadre(points, f"Zone {z['nom']}")
        self.fond(placer, [b["logements"] for b in boites])
        self.cables(placer)
        self.boites(placer, boites)
        self.reperes(placer, noms=True)
        self.fin_cadre()

    # --- annexe

    def nomenclature(self):
        self.page("Nomenclature")
        self.titre("Sous-répartiteurs")
        largeurs = [28 * mm, 38 * mm, 38 * mm, 25 * mm, 32 * mm]
        entete = ["Nom", "Latitude", "Longitude", "Boîtes", "Logements"]
        lignes = [[z["nom"], f"{z['position'][0]:.6f}", f"{z['position'][1]:.6f}", nb(z["boites"]), nb(z["clients"])]
                  for z in self.r["zones"]]
        self.tableau([entete, *lignes[:36]], largeurs, (1, 2, 3, 4))
        for i in range(36, len(lignes), 40):
            self.page("Nomenclature (suite)")
            self.tableau([entete, *lignes[i:i + 40]], largeurs, (1, 2, 3, 4))
        entete = ["Boîte", "SR", "Latitude", "Longitude", "Logements", "Le plus loin (m)"]
        largeurs = [28 * mm, 22 * mm, 36 * mm, 36 * mm, 26 * mm, 32 * mm]
        lignes = [[b["nom"], self.r["zones"][b["zone"] - 1]["nom"], f"{b['position'][0]:.6f}", f"{b['position'][1]:.6f}",
                   nb(b["clients"]), nb(b["plus_loin_m"], 1)] for b in sorted(self.r["pbos"], key=lambda b: (b["zone"], b["nom"]))]
        for i in range(0, len(lignes), 42):
            self.page("Boîtes" if i == 0 else "Boîtes (suite)")
            self.titre("Boîtes (PBO)" if i == 0 else "Boîtes (PBO), suite", 13)
            self.tableau([entete, *lignes[i:i + 42]], largeurs, (2, 3, 4, 5), taille=8.5)


def teintes(positions):
    """Une couleur par groupe, différente de celle des groupes voisins."""
    prises = []
    for i, p in enumerate(positions):
        proches = sorted(range(i), key=lambda j: (positions[j][0] - p[0]) ** 2 + (positions[j][1] - p[1]) ** 2)
        occupees = {prises[j] for j in proches[:len(TEINTES) - 1]}
        prises.append(next(t for t in range(len(TEINTES)) if t not in occupees))
    return prises


def produire(zone, resultat, scenario, lieu):
    return Dossier(zone, resultat, scenario, lieu).produire()
