"""Moteur de conception FTTH/GPON : regroupe les logements, place les boîtes, trace les câbles, chiffre.

Vocabulaire
  prise : un logement à raccorder
  PBO   : la petite boîte près des maisons (splitter de niveau 2)
  SR    : le sous-répartiteur d'une zone de quelques centaines de logements (splitters de niveau 1)
  arrivée : le central, ou le point où sa fibre entre dans le quartier étudié
"""
import heapq
import math
import random
from collections import defaultdict

RUES_EXCLUES = {"motorway", "motorway_link", "construction", "proposed", "steps"}
# Hypothèse utilisée tant qu'aucune conduite réelle n'est importée : il y en a sous les grandes rues.
RUES_AVEC_CONDUITE = {"primary", "secondary", "tertiary", "primary_link", "secondary_link", "tertiary_link"}
NON_LOGEMENTS = {
    "roof", "mosque", "school", "hospital", "transportation", "warehouse", "train_station",
    "garage", "garages", "shed", "industrial", "ruins", "construction", "university",
}
IMMEUBLES = {"apartments", "residential", "dormitory"}  # comptés pour plusieurs logements
PERTE_SPLITTER = {2: 3.8, 4: 7.4, 8: 10.7, 16: 14.0, 32: 17.3, 64: 20.8}  # dB, ordre de grandeur
TAILLES_CABLE = (12, 24, 48, 96, 144, 288)
PAS = 10.0  # longueur maximale d'un tronçon de rue, en mètres
BATIMENTS_QUARTIER = 1000  # au-delà, l'étude porte sur une ville et part du central lui-même
DETOUR_MAX = 1000.0  # une petite zone est supprimée si ses logements ne s'éloignent pas plus que ça, en mètres
TOLERANCE_CONDUITE = 12.0  # écart accepté, en mètres, entre une conduite importée et l'axe de la rue
CASE = 50.0  # côté des cases qui servent à trouver vite la rue la plus proche

# Les prix sont des exemples, pas des tarifs réels.
DEFAUTS = {
    "capacite_pbo": 8, "partage_total": 64, "distance_max": 100.0, "surface_min": 40.0,
    "distance_central_km": 2.0, "reserve_fibres": 20.0, "logements_par_sr": 512, "logements_par_immeuble": 8,
    "budget_optique": 28.0, "marge_optique": 3.0, "perte_fibre": 0.35,
    "nb_connecteurs": 4, "perte_connecteur": 0.5, "nb_soudures": 6, "perte_soudure": 0.1,
    "prix_tranchee": 60.0, "prix_conduite": 6.0,
    "prix_cable_12": 2.0, "prix_cable_24": 2.8, "prix_cable_48": 4.2,
    "prix_cable_96": 7.0, "prix_cable_144": 9.5, "prix_cable_288": 17.0,
    "prix_pbo": 150.0, "prix_sr": 2500.0, "prix_splitter": 40.0,
    "prix_port_gpon": 300.0, "prix_raccordement": 60.0, "prix_cable_client": 0.8,
}
BORNES = {
    "distance_max": (20, 500), "surface_min": (0, 1000), "distance_central_km": (0, 40),
    "reserve_fibres": (0, 200), "logements_par_sr": (64, 5000), "logements_par_immeuble": (1, 200),
    "budget_optique": (10, 40), "marge_optique": (0, 10),
    "perte_fibre": (0.1, 1), "nb_connecteurs": (0, 20), "perte_connecteur": (0, 2),
    "nb_soudures": (0, 50), "perte_soudure": (0, 1),
}


class ErreurParametre(ValueError):
    """Paramètre refusé : le message est affiché tel quel à l'utilisateur."""


def lire_parametres(recus):
    if recus is not None and not isinstance(recus, dict):
        raise ErreurParametre("Les réglages doivent être un objet JSON.")
    p = dict(DEFAUTS)
    for cle, valeur in (recus or {}).items():
        if cle not in DEFAUTS:
            continue
        try:
            nombre = float(valeur)
        except (TypeError, ValueError):
            raise ErreurParametre(f"« {cle} » doit être un nombre.") from None
        bas, haut = BORNES.get(cle, (0, 1e6))
        if not math.isfinite(nombre) or not bas <= nombre <= haut:
            raise ErreurParametre(f"« {cle} » doit être entre {bas:g} et {haut:g}.")
        p[cle] = nombre
    p["capacite_pbo"], p["partage_total"] = int(p["capacite_pbo"]), int(p["partage_total"])
    p["logements_par_immeuble"] = int(p["logements_par_immeuble"])
    if p["capacite_pbo"] not in (4, 8, 16):
        raise ErreurParametre("La capacité d'une boîte doit être 4, 8 ou 16.")
    if p["partage_total"] not in (32, 64, 128):
        raise ErreurParametre("Le partage total doit être 32, 64 ou 128.")
    return p


def metres_par_degre(latitude):
    """Longueur d'un degré de longitude et de latitude à cet endroit (ellipsoïde WGS 84)."""
    a = math.radians(latitude)
    return (111412.84 * math.cos(a) - 93.5 * math.cos(3 * a) + 0.118 * math.cos(5 * a),
            111132.92 - 559.82 * math.cos(2 * a) + 1.175 * math.cos(4 * a))


class Conduites:
    """Conduites réelles importées : dit si un tronçon de rue en suit une."""

    def __init__(self, lignes):
        self.cases = defaultdict(list)
        for ligne in lignes:
            for a, b in zip(ligne, ligne[1:]):
                parts = max(1, math.ceil(math.dist(a, b) / CASE))
                etapes = [(a[0] + (b[0] - a[0]) * i / parts, a[1] + (b[1] - a[1]) * i / parts) for i in range(parts + 1)]
                for p, q in zip(etapes, etapes[1:]):
                    if p != q:
                        for case in {self._case(p), self._case(q), self._case(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))}:
                            self.cases[case].append((p, q))

    @staticmethod
    def _case(p):
        return int(p[0] // CASE), int(p[1] // CASE)

    def suivie(self, a, b):
        """Vrai si une conduite passe à côté de a et de b, à peu près dans la même direction."""
        i, j = self._case(a)
        proches = [s for di in (-1, 0, 1) for dj in (-1, 0, 1) for s in self.cases.get((i + di, j + dj), ())]
        long = math.dist(a, b)
        for p, q in proches:
            dx, dy = q[0] - p[0], q[1] - p[1]
            carre = dx * dx + dy * dy
            if abs((b[0] - a[0]) * dx + (b[1] - a[1]) * dy) < 0.85 * long * math.sqrt(carre):
                continue  # une rue qui croise la conduite n'est pas une rue qui la suit
            m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            k = max(0.0, min(1.0, ((m[0] - p[0]) * dx + (m[1] - p[1]) * dy) / carre))
            if math.dist(m, (p[0] + k * dx, p[1] + k * dy)) <= TOLERANCE_CONDUITE:
                return True
        return False


class Reseau:
    """Rues et bâtiments d'une zone, en mètres, avec un graphe des rues découpé en petits tronçons."""

    def __init__(self, zone):
        s, o, n, e = zone["zone"]
        self.lat0, self.lon0 = (s + n) / 2, (o + e) / 2
        self.kx, self.ky = metres_par_degre(self.lat0)
        self.noeuds = []             # (x, y)
        self.voisins = []            # {voisin: (longueur, conduite)}
        lignes = zone.get("conduites")
        self.conduites = Conduites([[self.xy(*p) for p in l] for l in lignes]) if lignes else None
        self._construire(zone["rues"], (s, o, n, e))
        self._indexer(range(len(self.noeuds)))
        self.batiments = [self._batiment(b) for b in zone["batiments"]]

    def _indexer(self, utiles):
        self.utiles, self.cases = utiles, defaultdict(list)
        for i in utiles:
            x, y = self.noeuds[i]
            self.cases[int(x // CASE), int(y // CASE)].append(i)

    def xy(self, lat, lon):
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky

    def latlon(self, x, y):
        return round(self.lat0 + y / self.ky, 7), round(self.lon0 + x / self.kx, 7)

    def _construire(self, rues, zone, marge=60):
        x1, y1 = self.xy(zone[0], zone[1])
        x2, y2 = self.xy(zone[2], zone[3])
        dedans = lambda p: x1 - marge <= p[0] <= x2 + marge and y1 - marge <= p[1] <= y2 + marge
        index, pts, adj, grandes = {}, [], [], set()

        def noeud(p):
            cle = (round(p[0], 2), round(p[1], 2))
            if cle not in index:
                index[cle] = len(pts)
                pts.append(p)
                adj.append({})
            return index[cle]

        for rue in rues:
            if rue["type"] in RUES_EXCLUES:
                continue
            conduite = rue["type"] in RUES_AVEC_CONDUITE
            ligne = [self.xy(*p) for p in rue["points"]]
            for a, b in zip(ligne, ligne[1:]):
                long = math.dist(a, b)
                if long < 0.01:
                    continue
                parts = max(1, math.ceil(long / PAS))
                etapes = [a, *((a[0] + (b[0] - a[0]) * i / parts, a[1] + (b[1] - a[1]) * i / parts)
                               for i in range(1, parts)), b]
                for p, q in zip(etapes, etapes[1:]):
                    if dedans(p) and dedans(q):  # une rue longue est coupée au bord de la zone
                        u, v = noeud(p), noeud(q)
                        if u != v:
                            existe = self.conduites.suivie(p, q) if self.conduites else conduite
                            adj[u][v] = adj[v][u] = (long / parts, existe)
                            if conduite:
                                grandes |= {u, v}
        # Seule la plus grande partie connectée est utilisable.
        vus, meilleur = set(), []
        for depart in range(len(pts)):
            if depart in vus:
                continue
            pile, groupe = [depart], []
            vus.add(depart)
            while pile:
                u = pile.pop()
                groupe.append(u)
                for v in adj[u]:
                    if v not in vus:
                        vus.add(v)
                        pile.append(v)
            if len(groupe) > len(meilleur):
                meilleur = groupe
        if not meilleur:
            raise ErreurParametre("Aucune rue utilisable dans cette zone.")
        nouveau = {u: i for i, u in enumerate(sorted(meilleur))}
        self.grandes_rues = {nouveau[u] for u in grandes if u in nouveau}
        self.noeuds = [pts[u] for u in sorted(meilleur)]
        self.voisins = [{nouveau[v]: a for v, a in adj[u].items()} for u in sorted(meilleur)]

    def _batiment(self, b):
        pts = [self.xy(*p) for p in b["points"]]
        aire = cx = cy = 0.0
        for (xa, ya), (xb, yb) in zip(pts, pts[1:] + pts[:1]):
            f = xa * yb - xb * ya
            aire += f
            cx += (xa + xb) * f
            cy += (ya + yb) * f
        if abs(aire) > 1e-6:
            centre = (cx / (3 * aire), cy / (3 * aire))
        else:
            centre = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        return {"id": b["id"], "type": b["type"], "centre": centre, "surface": abs(aire) / 2,
                "points": b["points"]}

    def plus_proche(self, p):
        cx, cy = int(p[0] // CASE), int(p[1] // CASE)
        meilleur, ecart = None, math.inf
        for rayon in range(41):  # au-delà de 2 km, on cherche partout
            for i in range(cx - rayon, cx + rayon + 1):
                for j in range(cy - rayon, cy + rayon + 1):
                    if max(abs(i - cx), abs(j - cy)) != rayon:
                        continue
                    for n in self.cases.get((i, j), ()):
                        d = math.dist(self.noeuds[n], p)
                        if d < ecart or (d == ecart and n < meilleur):
                            meilleur, ecart = n, d
            if ecart <= rayon * CASE:
                return meilleur
        return min(self.utiles, key=lambda i: math.dist(self.noeuds[i], p))

    def points(self, u, v):
        """Les nœuds du tronçon u-v, extrémités comprises."""
        return [u, v]

    def dijkstra(self, sources):
        """Distances le long des rues et prédécesseurs depuis un ou plusieurs nœuds."""
        dist, prec = {u: 0.0 for u in sources}, {}
        tas = [(0.0, u) for u in sources]
        heapq.heapify(tas)
        while tas:
            d, u = heapq.heappop(tas)
            if d > dist[u]:
                continue
            for v, (longueur, _) in self.voisins[u].items():
                nd = d + longueur
                if nd < dist.get(v, math.inf) - 1e-9:
                    dist[v], prec[v] = nd, u
                    heapq.heappush(tas, (nd, v))
        return dist, prec


class ReseauSimplifie(Reseau):
    """Le même réseau sans les points inutiles : on garde les croisements et les nœuds demandés.

    Les numéros de nœuds et les longueurs ne changent pas, mais les calculs sur une ville vont bien plus vite.
    """

    def __init__(self, reseau, gardes):
        self.noeuds, self.lat0, self.lon0 = reseau.noeuds, reseau.lat0, reseau.lon0
        self.kx, self.ky = reseau.kx, reseau.ky
        gardes = set(gardes)
        voisins = [dict(v) for v in reseau.voisins]
        impasses = [u for u, v in enumerate(voisins) if len(v) == 1 and u not in gardes]
        while impasses:  # un bout de rue sans boîte ne sert à rien
            u = impasses.pop()
            for v in voisins[u]:
                del voisins[v][u]
                if len(voisins[v]) == 1 and v not in gardes:
                    impasses.append(v)
            voisins[u] = {}

        def cle(u):
            types = [conduite for _, conduite in voisins[u].values()]
            return u in gardes or len(types) > 2 or len(set(types)) > 1

        self.voisins, self.chaines = {}, {}
        for depart in [u for u in range(len(voisins)) if voisins[u] and cle(u)] or sorted(gardes):
            self.voisins.setdefault(depart, {})
            for suivant, (longueur, conduite) in voisins[depart].items():
                chaine = [depart, suivant]
                metres = [longueur]
                while not cle(chaine[-1]) and chaine[-1] != depart:
                    apres = next(v for v in voisins[chaine[-1]] if v != chaine[-2])
                    metres.append(voisins[chaine[-1]][apres][0])
                    chaine.append(apres)
                if chaine[-1] > depart:  # chaque chaîne est vue des deux côtés, une fois suffit
                    self._relier(chaine, metres, conduite)
        self._indexer(sorted(self.voisins))

    def _relier(self, chaine, metres, conduite):
        a, b = chaine[0], chaine[-1]
        if b in self.voisins.get(a, {}):  # deux rues entre les mêmes croisements : on coupe la plus longue
            if len(chaine) == 2:
                autre = self.chaines.pop((a, b))
                self.chaines.pop((b, a))
                ancien = self.voisins[a].pop(b)
                self.voisins[b].pop(a)
                self._relier(chaine, metres, conduite)
                chaine, conduite = autre, ancien[1]
                metres = [math.dist(self.noeuds[u], self.noeuds[v]) for u, v in zip(chaine, chaine[1:])]
            m = len(chaine) // 2
            self._relier(chaine[:m + 1], metres[:m], conduite)
            self._relier(chaine[m:], metres[m:], conduite)
            return
        lien = (sum(metres), conduite)
        self.voisins.setdefault(a, {})[b] = self.voisins.setdefault(b, {})[a] = lien
        self.chaines[a, b], self.chaines[b, a] = chaine, chaine[::-1]

    def points(self, u, v):
        return self.chaines[u, v]


def regrouper(reseau, prises, racine, capacite, distance_max):
    """Regroupe les prises voisines le long des rues, sans dépasser la capacité ni la distance."""
    dist, prec = reseau.dijkstra([racine])
    enfants, locales = defaultdict(list), defaultdict(list)
    for v, u in prec.items():
        enfants[u].append(v)
    for i, prise in enumerate(prises):
        locales[prise["noeud"]].append(i)

    def fermer(lot):
        lot.sort(key=lambda i: -dist[prises[i]["noeud"]])
        return [lot[k:k + capacite] for k in range(0, len(lot), capacite)]

    groupes, attente = [], {}
    for u in sorted(dist, key=lambda n: -dist[n]):  # des extrémités vers la racine
        lots = [locales[u]] if locales[u] else []
        for v in enfants[u]:
            lot = attente.pop(v, [])
            if not lot:
                continue
            # Trop loin pour attendre encore : on ferme ce lot ici.
            if max(dist[prises[i]["noeud"]] - dist[u] + prises[i]["ecart"] for i in lot) > distance_max:
                groupes += fermer(lot)
            else:
                lots.append(lot)
        courant = []
        for lot in sorted(lots, key=len, reverse=True):
            courant += lot
            while len(courant) >= capacite:
                groupes.append(courant[:capacite])
                courant = courant[capacite:]
        attente[u] = courant
    groupes += [g for lot in attente.values() if lot for g in fermer(lot)]
    return [g for g in groupes if g]


def placer_pbo(reseau, prises, groupe, distance_max):
    """Meilleur nœud pour une boîte : distance totale minimale, sans client trop loin. None si impossible."""
    total, pire = defaultdict(float), defaultdict(float)
    compte = defaultdict(int)
    depuis = {}
    for i in groupe:
        n, ecart = prises[i]["noeud"], prises[i]["ecart"]
        if n not in depuis:
            depuis[n] = _dijkstra_borne(reseau, n, distance_max)
        for v, d in depuis[n].items():
            total[v] += d + ecart
            pire[v] = max(pire[v], d + ecart)
            compte[v] += 1
    possibles = [v for v in total if compte[v] == len(groupe) and pire[v] <= distance_max + 1e-6]
    if not possibles:
        return None
    v = min(possibles, key=lambda n: (round(total[n], 3), n))
    return {"noeud": v, "prises": list(groupe), "longueurs": [depuis[prises[i]["noeud"]][v] + prises[i]["ecart"] for i in groupe]}


def _dijkstra_borne(reseau, source, limite):
    dist, tas = {source: 0.0}, [(0.0, source)]
    while tas:
        d, u = heapq.heappop(tas)
        if d > dist[u]:
            continue
        for v, (longueur, _) in reseau.voisins[u].items():
            nd = d + longueur
            if nd <= limite and nd < dist.get(v, math.inf):
                dist[v] = nd
                heapq.heappush(tas, (nd, v))
    return dist


def creer_pbos(reseau, prises, racine, capacite, distance_max):
    pbos, a_placer = [], regrouper(reseau, prises, racine, capacite, distance_max)
    while a_placer:
        groupe = a_placer.pop()
        pbo = placer_pbo(reseau, prises, groupe, distance_max)
        if pbo:
            pbos.append(pbo)
        else:  # groupe trop étalé : on le coupe en deux
            milieu = len(groupe) // 2
            a_placer += [groupe[:milieu], groupe[milieu:]]
    # Fusionne les boîtes peu remplies quand une seule suffit.
    lieu = lambda b: reseau.noeuds[b["noeud"]]
    pbos.sort(key=lambda b: len(b["prises"]))
    seules = set()  # boîtes sans fusion possible tant que rien ne change autour d'elles
    i = 0
    while i < len(pbos):
        petit, fusion = pbos[i], None
        if id(petit) in seules:
            i += 1
            continue
        candidats = [j for j, b in enumerate(pbos) if j != i
                     and len(b["prises"]) + len(petit["prises"]) <= capacite
                     and math.dist(lieu(b), lieu(petit)) <= 2 * distance_max]
        if candidats:
            proches = _dijkstra_borne(reseau, petit["noeud"], 2 * distance_max)
            candidats = [j for j in candidats if pbos[j]["noeud"] in proches]
        for j in sorted(candidats, key=lambda j: proches[pbos[j]["noeud"]]):
            fusion = placer_pbo(reseau, prises, petit["prises"] + pbos[j]["prises"], distance_max)
            if fusion:
                pbos = [b for k, b in enumerate(pbos) if k not in (i, j)] + [fusion]
                pbos.sort(key=lambda b: len(b["prises"]))
                seules -= {id(b) for b in pbos if math.dist(lieu(b), lieu(fusion)) <= 2 * distance_max}
                i = 0
                break
        if not fusion:
            seules.add(id(petit))
            i += 1
    return pbos


def point_central(reseau, noeuds):
    """Le point de rue dont la distance totale à tous ces nœuds est la plus petite (calcul exact)."""
    total = defaultdict(float)
    for n in noeuds:
        for v, d in reseau.dijkstra([n])[0].items():
            total[v] += d
    return min(total, key=lambda n: (total[n], n))


def point_central_rapide(reseau, noeuds, ici=None, pas_min=25.0):
    """Même but pour une ville : on part de `ici` (ou du milieu) et on avance tant que la distance baisse."""
    buts, connus = set(noeuds), {}

    def total(depart):
        if depart not in connus:
            restants, dist, tas = set(buts), {depart: 0.0}, [(0.0, depart)]
            while restants:
                d, u = heapq.heappop(tas)
                if d > dist[u]:
                    continue
                restants.discard(u)
                for v, (longueur, _) in reseau.voisins[u].items():
                    if d + longueur < dist.get(v, math.inf):
                        dist[v] = d + longueur
                        heapq.heappush(tas, (d + longueur, v))
            connus[depart] = sum(dist[n] for n in noeuds)
        return connus[depart]

    pas = 100.0
    if ici is None:
        xs, ys = zip(*(reseau.noeuds[n] for n in noeuds))
        ici = reseau.plus_proche((sorted(xs)[len(xs) // 2], sorted(ys)[len(ys) // 2]))
        pas = 200.0
    while pas >= pas_min:
        x, y = reseau.noeuds[ici]
        autour = {reseau.plus_proche((x + pas * dx, y + pas * dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        mieux = min(autour | {ici}, key=lambda n: (total(n), n))
        if mieux == ici:
            pas /= 2
        ici = mieux
    return ici


def _repartir(distances, tailles, maximum):
    """Donne chaque boîte à un centre, au plus près, sans dépasser le maximum de logements par centre.

    distances[i][k] : distance de la boîte i au centre k. Renvoie (zones, distance totale par logement).
    """
    attente = []
    for i, d in enumerate(distances):
        ordre = sorted(range(len(d)), key=d.__getitem__)
        attente.append((d[ordre[0]] - d[ordre[1]] if len(d) > 1 else 0, i, ordre))
    zones, remplies, somme = [[] for _ in distances[0]], [0] * len(distances[0]), 0.0
    for _, i, ordre in sorted(attente):  # celles qui perdraient le plus à changer choisissent d'abord
        k = next((k for k in ordre if remplies[k] + tailles[i] <= maximum), min(ordre, key=remplies.__getitem__))
        zones[k].append(i)
        remplies[k] += tailles[i]
        somme += distances[i][k] * tailles[i]
    return zones, somme


def _centres_de_depart(points, tailles, nombre, maximum, essais=10):
    """Bons centres à vol d'oiseau : plusieurs tirages (k-moyennes++), on garde le meilleur."""
    meilleur = None
    for graine in range(essais):
        hasard = random.Random(graine)  # tirages reproductibles : la même étude donne le même résultat
        centres = [hasard.choice(points)]
        while len(centres) < nombre:
            carres = [min(math.dist(p, c) for c in centres) ** 2 for p in points]
            centres.append(hasard.choices(points, carres if any(carres) else None)[0])
        for _ in range(12):
            zones, somme = _repartir([[math.dist(p, c) for c in centres] for p in points], tailles, maximum)
            if meilleur is None or somme < meilleur[0]:
                meilleur = (somme, centres)
            nouveaux = []
            for z, c in zip(zones, centres):
                poids = sum(tailles[i] for i in z)
                nouveaux.append(tuple(sum(points[i][a] * tailles[i] for i in z) / poids for a in (0, 1)) if z else c)
            if nouveaux == centres:
                break
            centres = nouveaux
    return meilleur[1]


def creer_zones(reseau, pbos, max_logements, tours=5):
    """Répartit les boîtes en zones compactes, une par SR, de max_logements logements au plus.

    Renvoie une liste de (nœud du SR, indices des boîtes).
    """
    tailles = [len(b["prises"]) for b in pbos]
    if sum(tailles) <= max_logements:
        return [(point_central(reseau, [b["noeud"] for b in pbos]), list(range(len(pbos))))]

    def repartir(centres):
        par_centre = [reseau.dijkstra([c])[0] for c in centres]
        distances = [[d[b["noeud"]] for d in par_centre] for b in pbos]
        return (*_repartir(distances, tailles, max_logements), distances)

    def milieu(zone, ici, pas):
        return point_central_rapide(reseau, [pbos[i]["noeud"] for i in zone], ici, pas)

    points = [reseau.noeuds[b["noeud"]] for b in pbos]
    nombre = math.ceil(sum(tailles) / (0.85 * max_logements))
    centres = list(dict.fromkeys(
        reseau.plus_proche(c) for c in _centres_de_depart(points, tailles, nombre, max_logements)))
    meilleur = None
    for _ in range(tours):  # on affine avec les vraies distances, le long des rues
        zones, somme, distances = repartir(centres)
        if meilleur is None or somme < meilleur[0]:
            meilleur = (somme, centres, zones, distances)
        nouveaux = [milieu(z, c, 50.0) if z else c for z, c in zip(zones, centres)]
        if nouveaux == centres:
            break
        centres = nouveaux
    _, centres, zones, distances = meilleur
    zones = dict(enumerate(zones))

    # Un SR pour une poignée de logements coûte trop cher : ses boîtes rejoignent les zones voisines.
    total = lambda k: sum(tailles[i] for i in zones[k])
    for k in sorted(zones, key=total):
        if total(k) >= 0.25 * max_logements or len(zones) == 1:
            continue
        place = {v: max_logements - total(v) for v in zones if v != k}
        destin, detour = {}, 0.0
        for i in zones[k]:
            v = min((v for v in place if place[v] >= tailles[i]), key=distances[i].__getitem__, default=None)
            if v is None:
                break
            destin[i] = v
            place[v] -= tailles[i]
            detour += (distances[i][v] - distances[i][k]) * tailles[i]
        if len(destin) == len(zones[k]) and detour <= DETOUR_MAX * total(k):
            for i, v in destin.items():
                zones[v].append(i)
            del zones[k]
    return [(milieu(z, centres[k], 25.0), sorted(z)) for k, z in zones.items() if z]


def arbre_chemins_courts(reseau, racine, terminaux):
    _, prec = reseau.dijkstra([racine])
    arbre = {}
    for t in terminaux:
        while t != racine and t not in arbre:
            arbre[t] = prec[t]
            t = prec[t]
    return arbre


def _takahashi(graphe, depart, terminaux):
    """Un arbre reliant tous les terminaux : on rattache toujours le terminal le moins cher à joindre.

    graphe[u] liste les couples (voisin, coût du tronçon).
    """
    dist, prec, tas = {depart: 0.0}, {}, [(0.0, depart)]
    dans, restants, liens = {depart}, set(terminaux) - {depart}, set()
    while restants:
        d, u = heapq.heappop(tas)
        if d > dist[u]:
            continue
        if u in restants:
            while u not in dans:  # tout le chemin rejoint l'arbre, donc sa distance devient nulle
                dans.add(u)
                restants.discard(u)
                liens.add((prec[u], u))
                dist[u] = 0.0
                heapq.heappush(tas, (0.0, u))
                u = prec[u]
            continue
        for v, cout in graphe[u]:
            nd = d + cout
            if v not in dans and nd < dist.get(v, math.inf) - 1e-9:
                dist[v], prec[v] = nd, u
                heapq.heappush(tas, (nd, v))
    return liens


def arbre_partage(reseau, racine, terminaux, poids, essais=24):
    """Heuristique de Steiner (Takahashi-Matsuyama) lancée depuis plusieurs départs.

    poids(u, v) donne le coût du tronçon entre deux nœuds voisins.
    """
    graphe = {u: [(v, poids(u, v)) for v in reseau.voisins[u]] for u in reseau.utiles}
    cout = lambda liens: sum(poids(a, b) for a, b in sorted(liens))
    points = sorted(set(terminaux) | {racine})
    departs = [racine, *points[::max(1, len(points) // essais)]]
    candidats = [_takahashi(graphe, d, points) for d in departs]
    voisins = defaultdict(list)
    for a, b in min(candidats, key=cout):
        voisins[a].append(b)
        voisins[b].append(a)
    arbre, pile = {}, [racine]
    while pile:
        u = pile.pop()
        for v in voisins[u]:
            if v != racine and v not in arbre:
                arbre[v] = u
                pile.append(v)
    return arbre


def tracer(reseau, zones, pbos, arrivee, arbre_de):
    """Une solution complète : liste de (arbre, racine, {nœud: fibres à y amener}).

    Avec un seul SR, le même arbre porte l'arrivée et les boîtes. Avec plusieurs SR, un premier
    réseau relie le central aux SR, puis chaque SR a le sien. `arbre_de` reçoit la racine, les
    terminaux et les tronçons déjà creusés, qu'on peut réutiliser presque gratuitement.
    """
    def charges(indices):
        c = defaultdict(int)
        for i in indices:
            c[pbos[i]["noeud"]] += 1
        return c

    if len(zones) == 1:
        sr, indices = zones[0]
        c = charges(indices)
        return [(arbre_de(sr, [*c, arrivee], set()), sr, c)]
    srs = [sr for sr, _ in zones]
    transport = arbre_de(arrivee, srs, set())
    creuses = {(min(l), max(l)) for l in transport.items()}
    solution = [(transport, arrivee, {})]
    for sr, indices in zones:
        c = charges(indices)
        arbre = arbre_de(sr, list(c), creuses)
        creuses |= {(min(l), max(l)) for l in arbre.items()}
        solution.append((arbre, sr, c))
    return solution


def distances_arbre(reseau, arbre, racine):
    dist = {racine: 0.0}
    for n in arbre:
        chemin = []
        while n not in dist:
            chemin.append(n)
            n = arbre[n]
        for m in reversed(chemin):
            dist[m] = dist[arbre[m]] + reseau.voisins[m][arbre[m]][0]
    return dist


def evaluer(reseau, solution, zones, arrivee, pbos, prises, p):
    """Fibres par tronçon, longueurs, bilan optique et devis d'un tracé."""
    partage_1 = p["partage_total"] // p["capacite_pbo"]
    ports = [math.ceil(len(indices) / partage_1) for _, indices in zones]
    reserve = 1 + p["reserve_fibres"] / 100
    fibres = defaultdict(int)

    def charger(arbre, racine, noeud, nombre):
        while noeud != racine:
            fibres[min(noeud, arbre[noeud]), max(noeud, arbre[noeud])] += nombre
            noeud = arbre[noeud]

    for arbre, racine, charges in solution:
        for noeud, nombre in charges.items():
            charger(arbre, racine, noeud, nombre)
    distances = [distances_arbre(reseau, arbre, racine) for arbre, racine, _ in solution]
    if len(zones) == 1:
        charger(solution[0][0], solution[0][1], arrivee, ports[0])
        amonts = [distances[0][arrivee]]
    else:
        for (sr, _), nombre in zip(zones, ports):
            charger(solution[0][0], arrivee, sr, nombre)
        amonts = [distances[0][sr] for sr, _ in zones]
        distances = distances[1:]

    tranchee = conduite = fibre_km = 0.0
    cables = defaultdict(float)
    troncons = []
    for (n, pere), utiles in sorted(fibres.items()):
        longueur, existe = reseau.voisins[n][pere]
        besoin = math.ceil(utiles * reserve - 1e-9)
        gros, reste = divmod(besoin, TAILLES_CABLE[-1])
        tailles = [TAILLES_CABLE[-1]] * gros
        if reste:
            tailles.append(next(t for t in TAILLES_CABLE if t >= reste))
        for t in tailles:
            cables[t] += longueur
        if existe:
            conduite += longueur
        else:
            tranchee += longueur
        fibre_km += utiles * longueur / 1000
        troncons.append((n, pere, utiles, sum(tailles), existe))

    fixe = (PERTE_SPLITTER[partage_1] + PERTE_SPLITTER[p["capacite_pbo"]]
            + p["nb_connecteurs"] * p["perte_connecteur"] + p["nb_soudures"] * p["perte_soudure"])
    clients_km = [p["distance_central_km"] + (amont + dist[pbos[i]["noeud"]] + l) / 1000
                  for (_, indices), amont, dist in zip(zones, amonts, distances)
                  for i in indices for l in pbos[i]["longueurs"]]
    pire_km, nb = max(clients_km), len(clients_km)
    perte = fixe + pire_km * p["perte_fibre"]
    limite = p["budget_optique"] - p["marge_optique"]
    hors_limite = sum(fixe + km * p["perte_fibre"] > limite + 1e-9 for km in clients_km)

    cable_client = sum(sum(b["longueurs"]) for b in pbos)
    lignes = [("Tranchée neuve", "m", tranchee, p["prix_tranchee"]),
              ("Passage en conduite existante", "m", conduite, p["prix_conduite"])]
    lignes += [(f"Câble {t} fibres", "m", cables[t], p[f"prix_cable_{t}"]) for t in TAILLES_CABLE if cables[t]]
    lignes += [("Port GPON au central", "u", sum(ports), p["prix_port_gpon"]),
               ("Sous-répartiteur (SR)", "u", len(zones), p["prix_sr"]),
               (f"Splitter 1:{partage_1} au SR", "u", sum(ports), p["prix_splitter"]),
               ("Boîte PBO", "u", len(pbos), p["prix_pbo"]),
               (f"Splitter 1:{p['capacite_pbo']} au PBO", "u", len(pbos), p["prix_splitter"]),
               ("Câble client", "m", cable_client, p["prix_cable_client"]),
               ("Raccordement d'un logement", "u", nb, p["prix_raccordement"])]
    devis = [{"article": a, "unite": u, "quantite": round(q, 1), "prix": pu, "total": round(round(q, 1) * pu, 2)}
             for a, u, q, pu in lignes]
    total = round(sum(l["total"] for l in devis), 2)
    return {
        "troncons": troncons, "devis": devis, "cout_total": total,
        "cout_par_logement": round(total / nb, 2),
        "tranchee_m": round(tranchee, 1), "conduite_m": round(conduite, 1),
        "trace_m": round(tranchee + conduite, 1), "fibre_km": round(fibre_km, 2),
        "distance_max_km": round(pire_km, 3), "distance_moy_km": round(sum(clients_km) / nb, 3),
        "ports_gpon": sum(ports),
        "optique": {"perte": round(perte, 2), "limite": round(limite, 2), "ok": not hors_limite, "hors_limite": hors_limite},
    }


def arrivee_par_defaut(reseau):
    """Point de départ plausible, à déplacer sur la carte.

    Quartier : bout d'une grande rue, au bord. Ville : grande rue la plus proche du milieu des bâtiments.
    """
    grands = [i for i, v in enumerate(reseau.voisins) if i in reseau.grandes_rues] or range(len(reseau.noeuds))
    if len(reseau.batiments) <= BATIMENTS_QUARTIER:
        return max(grands, key=lambda i: math.hypot(*reseau.noeuds[i]))
    xs, ys = zip(*(b["centre"] for b in reseau.batiments))
    milieu = sorted(xs)[len(xs) // 2], sorted(ys)[len(ys) // 2]
    return min(grands, key=lambda i: math.dist(reseau.noeuds[i], milieu))


def preparer(zone, p, arrivee):
    """Tout ce qui ne dépend pas des prix : prises, boîtes et zones de SR."""
    reseau = Reseau(zone)
    entree = arrivee_par_defaut(reseau) if arrivee is None else reseau.plus_proche(reseau.xy(*arrivee))

    prises, exclus = [], {"petits": 0, "non_logements": 0, "trop_loin": 0}
    for b in reseau.batiments:
        if b["type"] in NON_LOGEMENTS:
            exclus["non_logements"] += 1
            continue
        if b["surface"] < p["surface_min"]:
            exclus["petits"] += 1
            continue
        n = reseau.plus_proche(b["centre"])
        ecart = math.dist(reseau.noeuds[n], b["centre"])
        if ecart > p["distance_max"]:
            exclus["trop_loin"] += 1
            continue
        nombre = p["logements_par_immeuble"] if b["type"] in IMMEUBLES else 1
        prises += [{"batiment": b["id"], "noeud": n, "ecart": ecart, "centre": b["centre"]}] * nombre
    if not prises:
        raise ErreurParametre("Aucun logement à raccorder avec ces réglages.")

    pbos = creer_pbos(reseau, prises, entree, p["capacite_pbo"], p["distance_max"])
    pbos.sort(key=lambda b: (-reseau.noeuds[b["noeud"]][1], reseau.noeuds[b["noeud"]][0]))
    if len(prises) > p["logements_par_sr"]:
        reseau = ReseauSimplifie(reseau, [entree, *(b["noeud"] for b in pbos)])
    zones = creer_zones(reseau, pbos, p["logements_par_sr"])
    zones.sort(key=lambda z: (-reseau.noeuds[z[0]][1], reseau.noeuds[z[0]][0]))
    return reseau, entree, prises, exclus, pbos, zones


def calculer(zone, recus=None, arrivee=None, memoire=None):
    """L'étude complète. `memoire` (un dict gardé par l'appelant) évite de refaire boîtes et zones."""
    p = lire_parametres(recus)
    memoire = {} if memoire is None else memoire
    cle = (p["capacite_pbo"], p["distance_max"], p["surface_min"], p["logements_par_sr"], p["logements_par_immeuble"],
           tuple(arrivee) if arrivee else None)
    if cle not in memoire:
        if len(memoire) >= 4:
            memoire.clear()
        memoire[cle] = preparer(zone, p, arrivee)
    reseau, entree, prises, exclus, pbos, zones = memoire[cle]
    zone_de = {i: k for k, (_, indices) in enumerate(zones, 1) for i in indices}

    metre = lambda u, v: reseau.voisins[u][v][0]
    # Un mètre de tracé coûte la pose (tranchée ou conduite) et au moins un petit câble.
    cable = p["prix_cable_12"] + 1e-3
    dinar = lambda u, v: metre(u, v) * (cable + p["prix_conduite" if reseau.voisins[u][v][1] else "prix_tranchee"])

    def partager(poids, deja):
        """deja : coût d'un mètre déjà creusé pour un autre câble (la pose est payée, pas le câble)."""
        essais = 24 if len(zones) == 1 else 6

        def arbre_de(racine, terminaux, creuses):
            cout = lambda u, v: metre(u, v) * deja if (min(u, v), max(u, v)) in creuses else poids(u, v)
            return arbre_partage(reseau, racine, terminaux, cout if creuses else poids, essais)
        return arbre_de

    essai = {
        "court": tracer(reseau, zones, pbos, entree, lambda racine, t, _: arbre_chemins_courts(reseau, racine, t)),
        "partage": tracer(reseau, zones, pbos, entree, partager(metre, 0.05)),
        "conduites": tracer(reseau, zones, pbos, entree, partager(dinar, cable)),
    }
    bilans = {cle: evaluer(reseau, s, zones, entree, pbos, prises, p) for cle, s in essai.items()}
    # Chaque scénario garde le meilleur tracé trouvé pour son objectif, d'où qu'il vienne.
    choisis = {"court": "court", "partage": min(essai, key=lambda c: bilans[c]["trace_m"]),
               "conduites": min(("conduites", "court", "partage"), key=lambda c: bilans[c]["cout_total"])}
    noms = {
        "court": ("Chemins directs", "Chaque boîte prend le chemin le plus court vers le SR."),
        "partage": ("Tracé partagé", "Les câbles partagent les mêmes rues : c'est le réseau le plus court."),
        "conduites": ("Conduites existantes", "Le tracé cherche le coût le plus bas et passe d'abord par les conduites déjà posées."),
    }
    scenarios = []
    for cle, choisi in choisis.items():
        s = dict(bilans[choisi])
        s["troncons"] = [{"points": [reseau.latlon(*reseau.noeuds[n]) for n in reseau.points(a, b)],
                          "fibres": f, "cable": c, "conduite": e} for a, b, f, c, e in s["troncons"]]
        scenarios.append({"id": cle, "nom": noms[cle][0], "idee": noms[cle][1], **s})
    # On conseille le moins cher parmi ceux dont le signal arrive jusqu'au dernier client.
    valides = [s for s in scenarios if s["optique"]["ok"]]
    conseille = min(valides, key=lambda s: s["cout_total"])["id"] if valides else None

    return {
        "parametres": p, "scenarios": scenarios, "conseille": conseille,
        "arrivee": reseau.latlon(*reseau.noeuds[entree]),
        "zones": [{"nom": f"SR-{k:02d}", "position": reseau.latlon(*reseau.noeuds[sr]), "boites": len(indices),
                   "clients": sum(len(pbos[i]["prises"]) for i in indices)}
                  for k, (sr, indices) in enumerate(zones, 1)],
        "pbos": [{"nom": f"PBO-{k:03d}", "zone": zone_de[k - 1], "position": reseau.latlon(*reseau.noeuds[b["noeud"]]),
                  "clients": len(b["prises"]), "plus_loin_m": round(max(b["longueurs"]), 1),
                  "logements": [{"batiment": prises[i]["batiment"], "position": reseau.latlon(*prises[i]["centre"]),
                                 "cable_m": round(l, 1)} for i, l in zip(b["prises"], b["longueurs"])]}
                 for k, b in enumerate(pbos, 1)],
        "logements": len(prises), "exclus": exclus, "conduites_reelles": bool(zone.get("conduites")),
        "remplissage": round(100 * len(prises) / (len(pbos) * p["capacite_pbo"]), 1),
    }
