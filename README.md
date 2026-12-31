# Planificateur FTTH/GPON

Prototype web qui conçoit un réseau fibre jusqu'au logement : il place les boîtes et les sous-répartiteurs,
trace les câbles le long des rues, vérifie le bilan optique, chiffre trois scénarios et produit un dossier
technique en PDF. Essayé sur la ville de Mahdia (Tunisie) avec des données OpenStreetMap.

*English: a web prototype that plans an FTTH/GPON network from OpenStreetMap data. It places distribution boxes
and street cabinets, routes the cables, checks the optical budget, prices three scenarios and exports a PDF
report. The interface and documentation are in French.*

![Mahdia entière : 16 sous-répartiteurs et le scénario conseillé](docs/ville.png)

## Ce que fait la plateforme

- Étudie Mahdia entière (6 635 logements, 1 019 boîtes, 16 sous-répartiteurs), un quartier, ou une autre zone
- Compare trois tracés : chemins directs, tracé partagé, conduites existantes
- Calcule la perte optique jusqu'au client le plus loin et écarte les scénarios dont le signal est trop faible
- Importe de vraies conduites (GeoJSON) et de vrais prix (CSV)
- Garde les études dans une base PostGIS, qui remesure les tracés pour contrôler le calcul
- Produit un dossier PDF avec des plans à l'échelle ([exemple](exemples/dossier-mahdia.pdf)), un devis et un plan GeoJSON

| Un quartier | Un plan du dossier PDF |
|---|---|
| ![Boîtes, câbles et maisons d'un quartier](docs/quartier.png) | ![Plan d'une zone à l'échelle 1/5000](docs/plan-zone.png) |

> **Prototype.** Les prix, l'emplacement du central et les conduites affichés ici sont des exemples, pas des
> données d'opérateur. Voir [les hypothèses](#hypothèses-à-remplacer-par-de-vraies-données).

## Lancer

Python 3.10 ou plus. Essayé sous Windows 11.

    python -m pip install -r requirements.txt
    python serveur.py

La page s'ouvre sur http://localhost:8765. Internet est nécessaire pour la carte et pour étudier une autre zone.

### Base de données (facultative)

Sans elle, tout marche sauf les études enregistrées. Sous Windows, sans droits d'administrateur :

1. Décompresser les [binaires de PostgreSQL 17](https://www.enterprisedb.com/download-postgresql-binaries) dans un
   dossier, puis y ajouter ceux de [PostGIS](https://download.osgeo.org/postgis/windows/).
2. `python installer_base.py <ce dossier>`

La base n'écoute que sur la machine (port 5433) et démarre avec le serveur. Les mots de passe sont tirés au hasard
dans `base.local.json`, que Git ignore.

## Fichiers

| Fichier | Rôle |
|---|---|
| `fetch_data.py` | Télécharge bâtiments et rues depuis OpenStreetMap |
| `engine.py` | Le calcul : boîtes, zones, tracés, signal, devis (Python seul, sans bibliothèque) |
| `schema.sql`, `base.py` | La base spatiale : tables, études, contrôles |
| `dossier.py` | Le dossier technique en PDF |
| `serveur.py`, `web/` | Serveur local, carte Leaflet et formulaire |
| `installer_base.py` | Crée la base, une seule fois |
| `test_*.py` | Les 26 tests : `python -m unittest` |

## Importer de vraies données

- **Conduites** : un GeoJSON de lignes en longitude et latitude (EPSG:4326). Une rue est « en conduite » si une
  ligne la longe à moins de 12 m. Depuis QGIS : *Exporter → GeoJSON*, SCR EPSG:4326.
- **Prix** : télécharger le modèle CSV, remplir la dernière colonne, le réimporter.

## Comment le calcul marche

1. Les rues deviennent un graphe découpé tous les 10 m.
2. Chaque bâtiment est relié au point de rue le plus proche.
3. Les logements voisins sont groupés par boîte (4, 8 ou 16), sans dépasser la distance maximale.
4. Chaque boîte va au point qui demande le moins de câble client.
5. Les boîtes sont réparties en zones de 512 logements au plus. Chaque zone a son sous-répartiteur (SR),
   placé au point le plus central. Un quartier n'en a qu'un, Mahdia en a 16.
   Pour une ville, les rues sont d'abord réduites aux croisements : mêmes distances, calcul bien plus rapide.
6. Trois tracés sont comparés : plus courts chemins (Dijkstra), tracé partagé (heuristique de Steiner,
   Takahashi-Matsuyama) et tracé le moins cher, qui préfère les conduites existantes. Avec plusieurs SR, un réseau relie
   d'abord le central aux SR, puis chaque SR à ses boîtes. Une tranchée commune n'est payée qu'une fois.
7. Le bilan optique additionne fibre, splitters, connecteurs et soudures jusqu'au client le plus loin.
8. Le scénario conseillé est le moins cher parmi ceux dont le signal est bon.

## Hypothèses à remplacer par de vraies données

- **OpenStreetMap est incomplet.** Des rues de Mahdia n'ont aucun bâtiment dessiné : la ville est sous-estimée.
- **Le central est supposé** au milieu des bâtiments. Déplacez le repère A à sa vraie place.
- **Un bâtiment = un logement, un immeuble = 8.** Le chiffre se règle. OpenStreetMap ne signale que
  60 immeubles à Mahdia, donc les logements restent sous-estimés.
- **Les conduites sont supposées** sous les rues principales tant qu'aucune n'est importée.
- **Tous les prix sont des exemples.**
- Les pertes optiques sont des ordres de grandeur ; prendre celles des fiches techniques du matériel.
- Pour un quartier seul, le câble qui vient du central n'est pas dans le devis.
- Les tracés sont de bonnes solutions, pas des optimums prouvés.

## Développement

Projet personnel, développé avec un assistant IA (Claude Code).

## Données

`data/`, les captures et l'exemple PDF contiennent des données © [contributeurs OpenStreetMap](https://www.openstreetmap.org/copyright),
disponibles sous licence [ODbL](https://opendatacommons.org/licenses/odbl/).
