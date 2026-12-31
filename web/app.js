"use strict";
const $ = (id) => document.getElementById(id);
const nb = (n, d = 0) => n.toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const TEINTES = ["#f0b35a", "#7fb7a3", "#c79bd0", "#8fb3dd", "#e39a94", "#b9c26a", "#a9a29a"];
const GRIS = { weight: 1, color: "#8c969d", fillColor: "#cfd6da", fillOpacity: .8, interactive: false };
const LIBELLES = {
  logements_par_sr: "Logements max. par sous-répartiteur", logements_par_immeuble: "Logements par immeuble",
  surface_min: "Surface min. d'un logement (m²)", reserve_fibres: "Fibres de réserve (%)",
  budget_optique: "Budget optique (dB)", marge_optique: "Marge de sécurité (dB)",
  perte_fibre: "Perte de la fibre (dB/km)", nb_connecteurs: "Nombre de connecteurs",
  perte_connecteur: "Perte par connecteur (dB)", nb_soudures: "Nombre de soudures",
  perte_soudure: "Perte par soudure (dB)", prix_cable_12: "Câble 12 fibres (DT/m)",
  prix_cable_24: "Câble 24 fibres (DT/m)", prix_cable_48: "Câble 48 fibres (DT/m)",
  prix_cable_96: "Câble 96 fibres (DT/m)", prix_cable_144: "Câble 144 fibres (DT/m)",
  prix_cable_288: "Câble 288 fibres (DT/m)", prix_pbo: "Boîte PBO (DT)",
  prix_sr: "Sous-répartiteur (DT)", prix_splitter: "Splitter (DT)",
  prix_port_gpon: "Port GPON au central (DT)", prix_raccordement: "Raccordement (DT)", prix_cable_client: "Câble client (DT/m)",
};

let resultat, choix, arrivee = null, demande = 0, aCadrer = false, ville = false, detail = null, baseOuverte = false;
const carte = L.map("carte", { preferCanvas: true, zoomControl: false, zoomSnap: .25 });
L.control.zoom({ position: "bottomright" }).addTo(carte);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: "© contributeurs OpenStreetMap",
}).addTo(carte);
const couches = {
  batiments: L.layerGroup().addTo(carte), clients: L.layerGroup().addTo(carte), cables: L.layerGroup().addTo(carte),
  boites: L.layerGroup().addTo(carte), reperes: L.layerGroup().addTo(carte),
};
const contours = new Map();  // identifiant du bâtiment -> ses points

async function api(adresse, corps) {
  let rep;
  try {
    rep = await fetch(adresse, corps && {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps),
    });
  } catch {
    throw new Error("Le serveur ne répond pas. Relancez « python serveur.py ».");
  }
  if (rep.headers.get("Content-Type") === "application/pdf") return rep.blob();
  const contenu = await rep.json();
  if (!rep.ok) {
    throw new Error(contenu.erreur.replace(/« (\w+) »/, (tout, nom) =>
      `« ${$("reglages").elements[nom]?.closest("label").firstChild.textContent.trim() ?? nom} »`));
  }
  return contenu;
}

function el(balise, texte, classe) {
  const e = document.createElement(balise);
  if (texte != null) e.textContent = texte;
  if (classe) e.className = classe;
  return e;
}

function preparerFormulaire(defauts) {
  for (const [nom, libelle] of Object.entries(LIBELLES)) {
    const label = el("label", libelle), champ = el("input");
    Object.assign(champ, { name: nom, type: "number", min: 0, step: "any" });
    label.append(champ);
    $("autres").append(label);
  }
  remplirFormulaire(defauts);
}

function remplirFormulaire(valeurs) {
  for (const [nom, valeur] of Object.entries(valeurs)) $("reglages").elements[nom].value = valeur;
}

function afficherZone(z) {
  arrivee = resultat = null;
  aCadrer = true;
  ville = z.ville;
  for (const nom of ["distance_central_km", "partage_total"]) $("reglages").elements[nom].value = z.defauts[nom];
  $("resultats").hidden = $("enregistrer").hidden = true;
  afficherConduites(z.conduites);
  $("nom-arrivee").textContent = ville ? "Central supposé, à déplacer" : "Arrivée de la fibre, à déplacer";
  document.querySelectorAll("[data-lieu]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.lieu === z.lieu));
  contours.clear();
  z.batiments.forEach((b) => contours.set(b.id, b.points));
  Object.values(couches).forEach((c) => c.clearLayers());
  L.polygon(z.batiments.map((b) => [b.points]), GRIS).addTo(couches.batiments);
  const [s, o, n, e] = z.zone;
  carte.fitBounds([[s, o], [n, e]]);
}

function afficherConduites(nombre) {
  $("etat-conduites").textContent = nombre
    ? `${nb(nombre)} conduites importées. Le calcul s'en sert à la place de l'hypothèse.`
    : "Aucune conduite importée. Le calcul en suppose sous les rues principales.";
  $("nom-conduite").textContent = nombre ? "Conduite existante" : "Conduite supposée";
  $("oublier-conduites").hidden = !nombre;
}

/* Deux groupes voisins n'ont pas la même couleur. */
function teintes(groupes) {
  const prises = [], k = Math.cos(groupes[0].position[0] * Math.PI / 180);
  groupes.forEach((b, i) => {
    const proches = groupes.slice(0, i)
      .map((a, j) => [Math.hypot(a.position[0] - b.position[0], (a.position[1] - b.position[1]) * k), prises[j]])
      .sort((x, y) => x[0] - y[0]).slice(0, TEINTES.length - 1).map((x) => x[1]);
    prises.push(TEINTES.findIndex((_, t) => !proches.includes(t)));
  });
  return prises;
}

/* De loin, une couleur par zone de SR. De près, une couleur par boîte, avec les câbles des clients. */
function dessinerBatiments() {
  const pres = resultat.zones.length === 1 || carte.getZoom() >= 16;
  if (pres === detail) return;
  detail = pres;
  ["batiments", "clients", "boites"].forEach((c) => couches[c].clearLayers());
  const couleurs = teintes(pres ? resultat.pbos : resultat.zones);
  const parTeinte = TEINTES.map(() => []), restants = new Set(contours.keys()), liens = [];
  resultat.pbos.forEach((b, i) => {
    for (const l of b.logements) {
      // Un immeuble revient pour chacun de ses logements : on ne le dessine qu'une fois.
      if (restants.delete(l.batiment)) parTeinte[couleurs[pres ? i : b.zone - 1]].push([contours.get(l.batiment)]);
      liens.push([b.position, l.position]);
    }
  });
  L.polygon([...restants].map((id) => [contours.get(id)]), GRIS).addTo(couches.batiments);
  parTeinte.forEach((formes, t) => formes.length && L.polygon(formes, {
    ...GRIS, weight: pres ? 1 : .5, color: "#5d666c", fillColor: TEINTES[t],
  }).addTo(couches.batiments));
  if (!pres) return;
  L.polyline(liens, { color: "#5d666c", weight: 1, opacity: .55, interactive: false }).addTo(couches.clients);
  for (const b of resultat.pbos) {
    L.circleMarker(b.position, { radius: 6, weight: 3, color: "#16232e", fillColor: "#fff", fillOpacity: 1 })
      .bindPopup(() => bulle(b.nom, `${b.clients} logements sur ${resultat.parametres.capacite_pbo}`,
        `Le plus loin : ${nb(b.plus_loin_m)} m`, `Reliée à ${resultat.zones[b.zone - 1].nom}`))
      .addTo(couches.boites);
  }
}

function bulle(titre, ...lignes) {
  const info = el("div");
  info.append(el("strong", titre), ...lignes.flatMap((l) => [el("br"), l]));
  return info;
}

function dessinerPlan() {
  detail = null;
  dessinerBatiments();
  couches.reperes.clearLayers();
  const repere = (position, classe, texte, titre, options) => L.marker(position, {
    icon: L.divIcon({ className: `repere ${classe}`, html: texte, iconSize: [34, 26] }), title: titre, alt: titre, ...options,
  }).addTo(couches.reperes);
  for (const z of resultat.zones) {
    repere(z.position, "sr", "SR", z.nom).bindPopup(bulle(z.nom, `${nb(z.clients)} logements`, `${z.boites} boîtes`));
  }
  repere(resultat.arrivee, "arrivee", "A", $("nom-arrivee").textContent, { draggable: true, zIndexOffset: 500 })
    .on("dragend", (ev) => {
      const p = ev.target.getLatLng();
      arrivee = [p.lat, p.lng];
      calculer();
    });
}

function afficherScenario() {
  const s = resultat.scenarios.find((x) => x.id === choix);
  couches.cables.clearLayers();
  const traits = new Map();  // un seul tracé par couleur et par épaisseur
  for (const t of s.troncons) {
    const cle = `${t.conduite ? "#1f5fbf" : "#c8421a"} ${Math.round(2 * (2.5 + Math.min(5, Math.sqrt(t.fibres) * .7))) / 2}`;
    if (!traits.has(cle)) traits.set(cle, []);
    traits.get(cle).push(t.points);
  }
  for (const [cle, points] of traits) {
    const [color, weight] = cle.split(" ");
    L.polyline(points, { color, weight: Number(weight), interactive: false }).addTo(couches.cables);
  }
  const { perte, limite, ok, hors_limite } = s.optique, max = Math.max(perte, limite) * 1.12;
  const jauge = el("div", null, "jauge"), barre = el("span"), repere = el("i");
  barre.style.cssText = `width:${100 * perte / max}%;background:${ok ? "var(--ok)" : "var(--non)"}`;
  repere.style.left = `${100 * limite / max}%`;
  jauge.append(barre, repere);
  const ecart = nb(Math.abs(limite - perte), 2);
  $("optique").replaceChildren(jauge, el("p",
    `Perte ${nb(perte, 2)} dB, limite ${nb(limite, 2)} dB, client à ${nb(s.distance_max_km, 2)} km. ` +
    (ok ? `Il reste ${ecart} dB.` : `Il manque ${ecart} dB : signal trop faible pour ${nb(hors_limite)} logements.`), ok ? "bon" : "mauvais"));
  $("devis").tBodies[0].replaceChildren(...s.devis.map((l) => {
    const tr = el("tr");
    tr.append(el("td", l.article), el("td", `${nb(l.quantite)} ${l.unite}`), el("td", nb(l.total)));
    return tr;
  }));
  $("total").textContent = nb(s.cout_total);
}

function afficherResultat() {
  const r = resultat;
  $("resume").textContent = `${nb(r.logements)} logements, ${r.zones.length} SR, ${nb(r.pbos.length)} boîtes remplies à ` +
    `${nb(r.remplissage)} %, ${r.scenarios[0].ports_gpon} ports GPON. ` +
    `${nb(Object.values(r.exclus).reduce((a, b) => a + b))} bâtiments écartés.`;
  if (!r.scenarios.some((s) => s.id === choix)) choix = null;
  choix = r.conseille ?? choix ?? r.scenarios[0].id;
  $("scenarios").replaceChildren(...r.scenarios.map((s) => {
    const label = el("label", null, "scenario"), radio = el("input");
    Object.assign(radio, { type: "radio", name: "scenario", value: s.id, checked: s.id === choix });
    radio.addEventListener("change", () => { choix = s.id; afficherScenario(); });
    label.append(radio, el("strong", s.nom), el("span", `${nb(s.cout_total)} DT`, "prix"),
      el("small", `${nb(s.tranchee_m)} m à creuser, ${nb(s.cout_par_logement)} DT par logement`),
      el("small", s.optique.ok ? "Signal bon" : "Signal faible", `signal ${s.optique.ok ? "bon" : "mauvais"}`));
    label.title = s.idee;
    return label;
  }));
  const conseil = r.scenarios.find((s) => s.id === r.conseille);
  $("avis").textContent = conseil
    ? `Conseillé : ${conseil.nom}, le moins cher parmi ceux dont le signal est bon.`
    : "Aucun tracé ne passe. Baissez le nombre de logements par port GPON, ou augmentez le budget optique (matériel plus puissant).";
  $("resultats").hidden = false;
  $("enregistrer").hidden = !baseOuverte;
  $("retour-dossier").textContent = "";
  dessinerPlan();
  afficherScenario();
  if (aCadrer) {
    const points = r.scenarios.flatMap((s) => s.troncons.flatMap((t) => t.points));
    carte.fitBounds(L.latLngBounds(points), { padding: [30, 30] });
    aCadrer = false;
  }
}

function boutonCalcul(occupe) {
  $("calculer").disabled = occupe;
  $("calculer").textContent = !occupe ? "Calculer" : ville ? "Calcul de la ville, 20 secondes au plus…" : "Calcul…";
}

async function calculer() {
  const numero = ++demande;
  $("message").textContent = "";
  boutonCalcul(true);
  try {
    const parametres = Object.fromEntries(new FormData($("reglages")));
    const r = await api("/api/calcul", { parametres, arrivee });
    if (numero !== demande) return;
    resultat = r;
    afficherResultat();
  } catch (exc) {
    if (numero === demande) $("message").textContent = exc.message;
  } finally {
    if (numero === demande) boutonCalcul(false);
  }
}

$("reglages").addEventListener("submit", (ev) => { ev.preventDefault(); calculer(); });

/* Bloque les boutons qui changent l'étude pendant une action, et montre l'erreur au bon endroit. */
async function occuper(bouton, retour, texteOccupe, action) {
  const texte = bouton.textContent;
  const boutons = document.querySelectorAll("#autre-zone, #lieux button, #dossier, #enregistrer button, #etudes button, [id$=-conduites], #import-prix");
  boutons.forEach((b) => { b.disabled = true; });
  bouton.textContent = texteOccupe;
  retour.textContent = "";
  retour.classList.remove("mauvais");
  try {
    await action(() => { bouton.textContent = texte; });
  } catch (exc) {
    retour.textContent = exc.message;
    retour.classList.add("mauvais");
    retour.scrollIntoView({ block: "nearest" });
  } finally {
    bouton.textContent = texte;
    boutons.forEach((b) => { b.disabled = false; });
  }
}

const changerZone = (bouton, corps) => occuper(bouton, $("message"), "Chargement…", async (charge) => {
  afficherZone(await api("/api/zone", corps));
  charge();
  $("resume").textContent = "Calcul en cours…";
  await calculer();
});
$("autre-zone").addEventListener("click", (ev) => {
  const b = carte.getBounds();
  changerZone(ev.currentTarget, { zone: [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()] });
});
document.querySelectorAll("[data-lieu]").forEach((b) =>
  b.addEventListener("click", () => changerZone(b, { lieu: b.dataset.lieu })));
carte.on("zoomend", () => { if (resultat) dessinerBatiments(); });

function telecharger(nom, contenu, type) {
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([contenu], { type }));
  a.download = nom;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
/* Excel en français attend « ; », une virgule décimale et un BOM. */
const csv = (lignes) => "\ufeff" + lignes.map((l) =>
  l.map((v) => typeof v === "number" ? String(v).replace(".", ",") : `"${String(v).replaceAll('"', '""')}"`).join(";")).join("\r\n");
const scenario = () => resultat.scenarios.find((s) => s.id === choix);

$("export-devis").addEventListener("click", () => {
  const s = scenario();
  telecharger(`devis-${s.id}.csv`, csv([["Article", "Unité", "Quantité", "Prix unitaire (DT)", "Total (DT)"],
    ...s.devis.map((l) => [l.article, l.unite, l.quantite, l.prix, l.total]), ["Total", "", "", "", s.cout_total]]), "text/csv");
});
$("export-boites").addEventListener("click", () => {
  telecharger("boites.csv", csv([["Boîte", "SR", "Latitude", "Longitude", "Logements", "Bâtiment OSM", "Câble client (m)"],
    ...resultat.pbos.flatMap((b) => b.logements.map((l) =>
      [b.nom, resultat.zones[b.zone - 1].nom, ...b.position, b.clients, String(l.batiment), l.cable_m]))]), "text/csv");
});
$("export-plan").addEventListener("click", () => {
  const s = scenario(), xy = ([lat, lon]) => [lon, lat];
  const objet = (type, coordinates, properties) => ({ type: "Feature", geometry: { type, coordinates }, properties });
  telecharger(`plan-${s.id}.geojson`, JSON.stringify({ type: "FeatureCollection", features: [
    ...s.troncons.map((t) => objet("LineString", t.points.map(xy),
      { objet: "cable", fibres_utiles: t.fibres, fibres_posees: t.cable, pose: t.conduite ? "conduite" : "tranchee" })),
    ...resultat.pbos.flatMap((b) => [
      objet("Point", xy(b.position), { objet: "PBO", nom: b.nom, sr: resultat.zones[b.zone - 1].nom, logements: b.clients }),
      ...b.logements.map((l) => objet("LineString", [xy(b.position), xy(l.position)],
        { objet: "cable_client", boite: b.nom, longueur_m: l.cable_m }))]),
    ...resultat.zones.map((z) => objet("Point", xy(z.position), { objet: "SR", nom: z.nom, logements: z.clients })), objet("Point", xy(resultat.arrivee), { objet: "arrivee" }),
  ] }), "application/geo+json");
});

$("dossier").addEventListener("click", (ev) => occuper(ev.currentTarget, $("retour-dossier"), "Préparation du PDF…", async () => {
  const pdf = await api("/api/dossier", { calcul: resultat.calcul, scenario: choix });
  telecharger(`dossier-${choix}.pdf`, pdf, "application/pdf");
}));

/* --- Données réelles --- */
$("import-conduites").addEventListener("click", () => $("fichier-conduites").click());
$("import-prix").addEventListener("click", () => $("fichier-prix").click());

$("fichier-conduites").addEventListener("change", (ev) => {
  const fichier = ev.target.files[0];
  if (fichier) occuper($("import-conduites"), $("retour-donnees"), "Import…", async (charge) => {
    if (fichier.size > 19e6) throw new Error("Fichier trop gros (19 Mo au maximum). Découpez-le autour de la zone.");
    let geojson;
    try {
      geojson = JSON.parse(await fichier.text());
    } catch {
      throw new Error("Ce fichier n'est pas un GeoJSON lisible.");
    }
    afficherConduites((await api("/api/conduites", { geojson })).conduites);
    charge();
    await calculer();
  });
  ev.target.value = "";
});
$("oublier-conduites").addEventListener("click", (ev) => occuper(ev.currentTarget, $("retour-donnees"), "Retrait…", async (charge) => {
  afficherConduites((await api("/api/conduites/oublier", {})).conduites);
  charge();
  await calculer();
}));

const champsPrix = () => [...$("reglages").elements].filter((c) => c.name.startsWith("prix_"));
const libelle = (champ) => champ.closest("label").firstChild.textContent.trim();
$("export-prix").addEventListener("click", () => telecharger("prix.csv",
  csv([["Code", "Article", "Prix"], ...champsPrix().map((c) => [c.name, libelle(c), Number(c.value)])]), "text/csv"));

/* Lit « code ; article ; prix ». Rien n'est changé si une ligne est fausse. */
function lirePrix(texte) {
  const prix = new Map(), connus = new Set(champsPrix().map((c) => c.name));
  for (const ligne of texte.replace(/^\ufeff/, "").split(/\r?\n/)) {
    const cases = ligne.split(ligne.includes(";") ? ";" : ligne.includes("\t") ? "\t" : ",").map((v) => v.trim().replace(/^"|"$/g, ""));
    const [code] = cases, valeur = cases.at(-1).replace(/\s/g, "").replace(",", ".");
    if (!code || code.toLowerCase() === "code") continue;
    if (!connus.has(code)) throw new Error(`Prix refusés : le code « ${code} » est inconnu. Partez du modèle.`);
    if (!/^\d+(\.\d+)?$/.test(valeur)) throw new Error(`Prix refusés : la valeur de « ${code} » n'est pas un nombre.`);
    prix.set(code, valeur);
  }
  if (!prix.size) throw new Error("Aucun prix dans ce fichier. Partez du modèle.");
  return prix;
}
$("fichier-prix").addEventListener("change", (ev) => {
  const fichier = ev.target.files[0];
  if (fichier) occuper($("import-prix"), $("retour-donnees"), "Import…", async (charge) => {
    const prix = lirePrix(await fichier.text());
    remplirFormulaire(Object.fromEntries(prix));
    $("retour-donnees").textContent = `${prix.size} prix importés.`;
    charge();
    await calculer();
  });
  ev.target.value = "";
});

/* --- Études enregistrées dans PostGIS --- */
function afficherEtudes(r) {
  baseOuverte = r.base;
  $("enregistrer").hidden = !r.base || !resultat;
  if (!r.base) $("retour-etudes").textContent = r.raison;
  $("etudes").replaceChildren(...r.etudes.map((e) => {
    const li = el("li"), ouvrir = el("button", "Ouvrir"), supprimer = el("button", "Supprimer");
    ouvrir.type = supprimer.type = "button";
    ouvrir.addEventListener("click", () => occuper(ouvrir, $("retour-etudes"), "Ouverture…", async () => {
      const lue = await api("/api/etudes/ouvrir", { id: e.id });
      demande++;  // un calcul encore en route ne doit pas remplacer l'étude ouverte
      afficherZone(lue.zone);
      boutonCalcul(false);
      remplirFormulaire(lue.resultat.parametres);
      resultat = lue.resultat;
      arrivee = resultat.arrivee;
      afficherResultat();
      $("enregistrer").elements.nom.value = e.nom;
      $("retour-etudes").textContent = `« ${e.nom} » est ouverte.`;
    }));
    supprimer.addEventListener("click", () => {
      if (!supprimer.classList.contains("danger")) {
        supprimer.classList.add("danger");
        supprimer.textContent = "Confirmer";
        setTimeout(() => {
          if (supprimer.disabled) return;
          supprimer.classList.remove("danger");
          supprimer.textContent = "Supprimer";
        }, 4000);
        return;
      }
      occuper(supprimer, $("retour-etudes"), "Suppression…", async () => {
        afficherEtudes(await api("/api/etudes/supprimer", { id: e.id }));
        $("retour-etudes").textContent = `« ${e.nom} » est supprimée.`;
      });
    });
    li.append(el("strong", e.nom), ouvrir, supprimer, el("small", `${e.lieu}, ${e.date}. ${nb(e.logements)} logements, ` +
      (e.conseille ? `${nb(e.cout)} DT` : "signal trop faible")));
    return li;
  }));
}
$("enregistrer").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const nom = ev.target.elements.nom.value;
  occuper(ev.submitter ?? ev.target.querySelector("button"), $("retour-etudes"), "Enregistrement…", async () => {
    const r = await api("/api/etudes", { nom, calcul: resultat.calcul });
    afficherEtudes(r);
    $("retour-etudes").textContent = `Étude enregistrée. Contrôle PostGIS : écart de longueur ${nb(r.controle.ecart_pourcent, 3)} %, ` +
      (r.controle.anomalies ? `${nb(r.controle.anomalies)} anomalies.` : "aucune anomalie.");
  });
});

(async () => {
  try {
    api("/api/etudes").then(afficherEtudes, () => {});
    const z = await api("/api/zone");
    preparerFormulaire(z.defauts);
    afficherZone(z);
    $("resume").textContent = "Calcul en cours…";
    await calculer();
  } catch (exc) {
    $("resume").textContent = exc.message;
  }
})();
