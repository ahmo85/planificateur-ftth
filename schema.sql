-- Base spatiale du planificateur FTTH. Toutes les géométries sont en WGS 84 (EPSG:4326).
-- Ce script peut être relancé sans risque.

CREATE TABLE IF NOT EXISTS lieu (
    id        integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cle       text NOT NULL UNIQUE,              -- « mahdia », « quartier » ou les limites de la zone
    nom       text NOT NULL,
    date_osm  text NOT NULL DEFAULT '',
    source    text NOT NULL DEFAULT '',
    limites   double precision[] NOT NULL CHECK (cardinality(limites) = 4),  -- sud, ouest, nord, est
    importe_le timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS batiment (
    lieu_id integer NOT NULL REFERENCES lieu ON DELETE CASCADE,
    osm_id  bigint  NOT NULL,
    type    text    NOT NULL,
    geom    geometry(Polygon, 4326) NOT NULL,
    PRIMARY KEY (lieu_id, osm_id)
);
CREATE INDEX IF NOT EXISTS batiment_geom ON batiment USING gist (geom);

CREATE TABLE IF NOT EXISTS rue (
    lieu_id integer NOT NULL REFERENCES lieu ON DELETE CASCADE,
    osm_id  bigint  NOT NULL,
    type    text    NOT NULL,
    geom    geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (lieu_id, osm_id)
);
CREATE INDEX IF NOT EXISTS rue_geom ON rue USING gist (geom);

-- Une étude garde tout ce qui l'a produite : réglages, prix, arrivée et conduites importées.
CREATE TABLE IF NOT EXISTS etude (
    id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lieu_id     integer NOT NULL REFERENCES lieu,
    nom         text NOT NULL CHECK (nom <> ''),
    creee_le    timestamptz NOT NULL DEFAULT now(),
    parametres  jsonb NOT NULL,
    exclus      jsonb NOT NULL,
    arrivee     geometry(Point, 4326) NOT NULL,
    logements   integer NOT NULL CHECK (logements > 0),
    remplissage double precision NOT NULL,
    conseille   text
);

CREATE TABLE IF NOT EXISTS conduite (
    etude_id integer NOT NULL REFERENCES etude ON DELETE CASCADE,
    numero   integer NOT NULL,
    geom     geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (etude_id, numero)
);
CREATE INDEX IF NOT EXISTS conduite_geom ON conduite USING gist (geom);

CREATE TABLE IF NOT EXISTS sous_repartiteur (
    etude_id  integer NOT NULL REFERENCES etude ON DELETE CASCADE,
    numero    integer NOT NULL,
    nom       text    NOT NULL,
    boites    integer NOT NULL,
    logements integer NOT NULL,
    geom      geometry(Point, 4326) NOT NULL,
    PRIMARY KEY (etude_id, numero)
);

CREATE TABLE IF NOT EXISTS boite (
    etude_id    integer NOT NULL REFERENCES etude ON DELETE CASCADE,
    numero      integer NOT NULL,
    nom         text    NOT NULL,
    sr          integer NOT NULL,
    logements   integer NOT NULL,
    plus_loin_m double precision NOT NULL,
    geom        geometry(Point, 4326) NOT NULL,
    PRIMARY KEY (etude_id, numero),
    FOREIGN KEY (etude_id, sr) REFERENCES sous_repartiteur ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS boite_geom ON boite USING gist (geom);

CREATE TABLE IF NOT EXISTS client (
    etude_id integer NOT NULL,
    boite    integer NOT NULL,
    numero   integer NOT NULL,
    batiment bigint  NOT NULL,
    cable_m  double precision NOT NULL,
    geom     geometry(Point, 4326) NOT NULL,
    PRIMARY KEY (etude_id, boite, numero),
    FOREIGN KEY (etude_id, boite) REFERENCES boite ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS client_geom ON client USING gist (geom);

CREATE TABLE IF NOT EXISTS scenario (
    etude_id integer NOT NULL REFERENCES etude ON DELETE CASCADE,
    code     text    NOT NULL,
    rang     integer NOT NULL,
    nom      text    NOT NULL,
    idee     text    NOT NULL,
    cout_total         double precision NOT NULL,
    cout_par_logement  double precision NOT NULL,
    tranchee_m         double precision NOT NULL,
    conduite_m         double precision NOT NULL,
    trace_m            double precision NOT NULL,
    fibre_km           double precision NOT NULL,
    distance_max_km    double precision NOT NULL,
    distance_moy_km    double precision NOT NULL,
    ports_gpon         integer NOT NULL,
    perte_db           double precision NOT NULL,
    limite_db          double precision NOT NULL,
    signal_ok          boolean NOT NULL,
    hors_limite        integer NOT NULL,
    PRIMARY KEY (etude_id, code)
);

CREATE TABLE IF NOT EXISTS troncon (
    etude_id integer NOT NULL,
    scenario text    NOT NULL,
    numero   integer NOT NULL,
    fibres   integer NOT NULL CHECK (fibres > 0),
    cable    integer NOT NULL CHECK (cable >= fibres),
    conduite boolean NOT NULL,
    geom     geometry(LineString, 4326) NOT NULL,
    PRIMARY KEY (etude_id, scenario, numero),
    FOREIGN KEY (etude_id, scenario) REFERENCES scenario ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS troncon_geom ON troncon USING gist (geom);

CREATE TABLE IF NOT EXISTS ligne_devis (
    etude_id integer NOT NULL,
    scenario text    NOT NULL,
    numero   integer NOT NULL,
    article  text    NOT NULL,
    unite    text    NOT NULL,
    quantite double precision NOT NULL,
    prix     double precision NOT NULL,
    total    double precision NOT NULL,
    PRIMARY KEY (etude_id, scenario, numero),
    FOREIGN KEY (etude_id, scenario) REFERENCES scenario ON DELETE CASCADE
);

-- Contrôle indépendant : PostGIS remesure chaque tracé et le compare au calcul du moteur.
CREATE OR REPLACE VIEW controle_longueurs AS
SELECT s.etude_id, s.code AS scenario, s.trace_m AS moteur_m,
       round(sum(ST_Length(t.geom::geography))::numeric, 1) AS postgis_m,
       round((100 * abs(sum(ST_Length(t.geom::geography)) - s.trace_m) / nullif(s.trace_m, 0))::numeric, 3) AS ecart_pourcent
FROM scenario s JOIN troncon t ON t.etude_id = s.etude_id AND t.scenario = s.code
GROUP BY s.etude_id, s.code, s.trace_m;

-- Contrôle : boîtes trop pleines, clients trop loin, boîtes posées loin de toute rue. Doit rester vide.
CREATE OR REPLACE VIEW controle_anomalies AS
SELECT b.etude_id, b.nom, 'boîte trop pleine' AS anomalie
FROM boite b JOIN etude e ON e.id = b.etude_id
WHERE b.logements > (e.parametres->>'capacite_pbo')::int
UNION ALL
SELECT b.etude_id, b.nom, 'client trop loin'
FROM boite b JOIN etude e ON e.id = b.etude_id
WHERE b.plus_loin_m > (e.parametres->>'distance_max')::float + 0.1
UNION ALL
SELECT b.etude_id, b.nom, 'boîte loin de la rue'
FROM boite b JOIN etude e ON e.id = b.etude_id
WHERE NOT EXISTS (SELECT 1 FROM rue r WHERE r.lieu_id = e.lieu_id
                  AND r.geom && ST_Expand(b.geom, 0.001) AND ST_DWithin(r.geom::geography, b.geom::geography, 1));
