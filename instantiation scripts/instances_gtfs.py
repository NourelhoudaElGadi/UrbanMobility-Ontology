# -*- coding: utf-8 -*-
"""
Instanciation de l'ontologie GTFS à partir de tables Excel.

Objectif
--------
Transformer les données de transport public (GTFS : General Transit Feed
Specification) et les points d'arrêt DRT en individus RDF. Les tracés
(Shapes) sont des entités spatiales distinctes de leurs géométries GeoSPARQL.
Ce script constitue la première étape de la chaîne d'instanciation.

Entrées
-------
- GTFS_sans_instances.rdf : modèle GTFS (RDF/XML) contenant les classes,
  propriétés et imports nécessaires à l'instanciation.
- Un dossier contenant agency.xlsx, routes.xlsx, trips.xlsx, calendar.xlsx,
  stops.xlsx, stop_times.xlsx, calendar_dates.xlsx, larochelle_NODES(1).xlsx
  et shapes.xlsx. Les noms .csv dans GTFS_FILES sont des clés de mapping ;
  le chargement effectif porte sur les fichiers .xlsx.
- Facultatif : un DRT_instances.rdf existant, pour nettoyer d'anciennes
  assertions géométriques via l'option --drt.

Sorties
-------
GTFS_instances.rdf dans ONTOLOGY_DIR/instances. Si le fichier existe, une
copie .bak horodatée est conservée. Le mode --drt peut aussi modifier le RDF
DRT indiqué, sauf en --dry-run.

Prérequis et exécution
----------------------
Python 3.9+ ; dépendances : pandas, openpyxl (lecture .xlsx), rdflib.
Adapter ONTOLOGY_DIR et DATA_DIR avant l'exécution : les valeurs par défaut
sont des chemins locaux Windows. Les sorties doivent rester dans instances/.
Exemples (après configuration des chemins) :
    python instances_gtfs_documente.py --help
    python instances_gtfs_documente.py --dry-run
    python instances_gtfs_documente.py --repair-existing --dry-run
Puis relancer sans --dry-run pour écrire les résultats.
Les options --gtfs, --data-dir, --output et --drt acceptent des chemins
explicites. --repair-existing contrôle les instances/Shapes existantes
sans recharger les tables Excel.


"""

from datetime import datetime
from pathlib import Path
from urllib.parse import quote
import math
import re
import argparse
import shutil
import os
import tempfile
import xml.etree.ElementTree as ET
import pandas as pd
from rdflib import Graph, Literal, Namespace, URIRef, RDF, RDFS, OWL, XSD
# 1. Chemins et namespaces ---------------------------------------------------
# Configuration locale : adapter le dossier des ontologies à la machine.
# La fonction proteger_sortie impose ensuite le sous-dossier instances/.
ONTOLOGY_DIR = Path(r"C:\Users\nelgad01\Desktop\Ontologie_data_model")
MODEL_DIR = ONTOLOGY_DIR / "instances"
SOURCE_FILE = ONTOLOGY_DIR / "GTFS_sans_instances.rdf"
ONTOLOGY_FILE = MODEL_DIR / "GTFS_instances.rdf"

def proteger_sortie(path):
    """N’autorise les écritures que dans le sous-dossier instances."""
    root = Path(ONTOLOGY_DIR).resolve()
    folder = (root / "instances").resolve()
    target = Path(path).resolve()
    if folder != root / "instances" or not target.is_relative_to(folder) or target == folder:
        raise ValueError(f"Sortie interdite hors du dossier instances : {target}")
    return target

DATA_DIR = Path(
    r"C:\Users\nelgad01\Desktop\Thèse Nourelhouda\DATA\GTFS-20240717_20240717-20241231_FUSION"
)
GTFS = Namespace("https://w3id.org/urbanmobility/gtfs#")
GEO = Namespace("http://www.opengis.net/ont/geosparql#")
SF = Namespace("http://www.opengis.net/ont/sf#")
# Réutilisation de la propriété GeoSPARQL importée.
HAS_GEOMETRY = GEO.hasGeometry
LEGACY_GEOMETRY = URIRef(str(GTFS) + "hasGeometrie")  # contrôle historique uniquement
GEO_ONTOLOGY = URIRef("http://www.opengis.net/ont/geosparql")
# Préfixes des individus : les URI des relations utilisent les mêmes conventions
# que les URI créées à partir des tables. Ne pas modifier sans migrer les références.
PREFIXES = {
    "agency": "agency_",
    "route": "route_",
    "trip": "trip_",
    "service": "service_",
    "stop": "stop_",
    "stop_time": "stop_time_",
    "shape": "shape_",
    "geometry": "geometry_",
    "calendar_date": "calendar_date_",
    "stop_DRT": "stop_DRT_",
}
INTEGER_COLUMNS = {
    "route_type", "direction_id", "location_type", "stop_sequence",
    "exception_type", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
}
FLOAT_COLUMNS = {
    "stop_lat",
    "stop_lon",
    "latitude",
    "longitude"
}
DATE_COLUMNS = {"start_date", "end_date", "date"}
# 2. Mappings existants : inchangés sur le fond -----------------------------
# Correspondance déclarative : chaque table indique la classe, le modèle d'URI,
# les colonnes d'attributs et les éventuelles clés étrangères (relations).
GTFS_FILES = {
    "agency.csv": {
        "rdf_class": GTFS.Agency, "kind": "agency", "uri_template": "{agency_id}",
        "properties": {
            GTFS.Agency_id: "agency_id", GTFS.agency_name: "agency_name",
            GTFS.agency_url: "agency_url", GTFS.agency_timezone: "agency_timezone",
            GTFS.agency_lang: "agency_lang", GTFS.agency_phone: "agency_phone",
        },
    },
    "routes.csv": {
        "rdf_class": GTFS.Routes, "kind": "route", "uri_template": "{route_id}",
        "properties": {
            GTFS.route_id: "route_id", GTFS.route_short_name: "route_short_name",
            GTFS.route_long_name: "route_long_name", GTFS.route_desc: "route_desc",
            GTFS.route_type: "route_type", GTFS.route_color: "route_color",
            GTFS.route_text_color: "route_text_color", GTFS.route_url: "route_url",
        },
        "relations": {GTFS.hasAgency: ("agency_id", "agency")},
    },
    "trips.csv": {
        "rdf_class": GTFS.Trips, "kind": "trip", "uri_template": "{trip_id}",
        "properties": {
            GTFS.trip_id: "trip_id", GTFS.trip_headsign: "trip_headsign",
            GTFS.direction_id: "direction_id", GTFS.block_id: "block_id",
        },
        "relations": {
            GTFS.hasRoute: ("route_id", "route"),
            GTFS.usesService: ("service_id", "service"),
            GTFS.followsShape: ("shape_id", "shape"),
        },
    },
    "calendar.csv": {
        "rdf_class": GTFS.Calendar, "kind": "service", "uri_template": "{service_id}",
        "properties": {
            GTFS.service_id: "service_id", GTFS.monday: "monday",
            GTFS.tuesday: "tuesday", GTFS.wednesday: "wednesday",
            GTFS.thursday: "thursday", GTFS.friday: "friday",
            GTFS.saturday: "saturday", GTFS.sunday: "sunday",
            GTFS.start_date: "start_date", GTFS.end_date: "end_date",
        },
    },
    "stops.csv": {
        "rdf_class": GTFS.Stops, "kind": "stop", "uri_template": "{stop_id}",
        "properties": {
            GTFS.stop_id: "stop_id", GTFS.stop_name: "stop_name",
            GTFS.stop_lat: "stop_lat", GTFS.stop_lon: "stop_lon",
            GTFS.location_type: "location_type", GTFS.parent_station: "parent_station",
        },
        "relations": {GTFS.hasParentStation: ("parent_station", "stop")},
    },
    "stop_times.csv": {
        "rdf_class": GTFS.StopTimes, "kind": "stop_time",
        "uri_template": "{trip_id}_stop_{stop_sequence}",
        "properties": {
            GTFS.arrival_time: "arrival_time", GTFS.departure_time: "departure_time",
            GTFS.stop_sequence: "stop_sequence",
        },
        "relations": {
            GTFS.belongsToTrip: ("trip_id", "trip"),
            GTFS.servesStop: ("stop_id", "stop"),
        },
    },
    "larochelle_NODES(1).csv": {
        "rdf_class": GTFS.Stops, "kind": "stop_DRT", "uri_template": "{index}",
        "properties": {
            GTFS.address: "address", GTFS.stop_id: "index",
            GTFS.stop_lat: "latitude",
            GTFS.stop_lon: "longitude",
            GTFS.stop_name:"name"
        },
    },
    "calendar_dates.csv": {
        "rdf_class": GTFS.CalendarDates, "kind": "calendar_date",
        "uri_template": "{service_id}_{date}",
        "properties": {GTFS.date: "date", GTFS.exception_type: "exception_type"},
        "relations": {GTFS.hasException: ("service_id", "service")},
    },
}
# 3. Utilitaires -------------------------------------------------------------


def make_uri(kind, identifier):
    """Construit une URI GTFS stable à partir d'un type (PREFIXES) et d'un identifiant.
    Lève ValueError pour un identifiant vide ; le type doit figurer dans PREFIXES.
    """
    identifier = str(identifier).strip()
    if not identifier:
        raise ValueError(f"ID vide pour {kind}")
    return URIRef(str(GTFS) + PREFIXES[kind] + quote(identifier.replace(" ", "_"), safe=""))


def read_excel(path):
    """Lit un classeur Excel en conservant les valeurs sous forme de chaînes.
    Nettoie espaces et BOM des en-têtes ; évite d'interpréter les champs vides comme NaN.
    """
    df = pd.read_excel(path, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip().replace("\ufeff", "") for c in df.columns]
    for col in df.columns:
        df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else str(v))
    return df


def to_literal(value, column):
    """Convertit une valeur textuelle de colonne en littéral RDF typé.
    Dates : xsd:date ; nombres : entier ou double ; autres : xsd:string.
    Les valeurs numériques/dates incorrectes lèvent ValueError.
    """
    if column in DATE_COLUMNS:
        try:
            fmt = "%Y%m%d" if re.fullmatch(r"\d{8}", value) else "%Y-%m-%d"
            return Literal(datetime.strptime(value, fmt).date().isoformat(), datatype=XSD.date)
        except ValueError as exc:
            raise ValueError(f"Date incorrecte : {column}={value!r}") from exc
    if column in INTEGER_COLUMNS:
        try:
            return Literal(int(value), datatype=XSD.nonNegativeInteger if column == "stop_sequence" else XSD.integer)
        except ValueError as exc:
            raise ValueError(f"Entier incorrect : {column}={value!r}") from exc
    if column in FLOAT_COLUMNS:
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            return Literal(number, datatype=XSD.double)
        except ValueError as exc:
            raise ValueError(f"Coordonnée incorrecte : {column}={value!r}") from exc
    # Les identifiants et les horaires GTFS restent des chaînes.
    return Literal(value, datatype=XSD.string)


def migrate_legacy_geometry(g):
    """Migre les liens existants, retire la définition locale de l'ancien prédicat."""
    links = list(g.triples((None, LEGACY_GEOMETRY, None)))
    for subject, _, target in links:
        if not isinstance(target, URIRef):
            raise ValueError(f"Ancien lien géométrique non nommé : {subject} -> {target}")
        g.add((subject, HAS_GEOMETRY, target))
        g.remove((subject, LEGACY_GEOMETRY, target))
    # Ne jamais transférer le domaine spécifique Shapes à geo:hasGeometry :
    # cela classerait les autres objets urbains comme Shapes.
    for triple in list(g.triples((LEGACY_GEOMETRY, None, None))):
        g.remove(triple)
    for prop in (OWL.equivalentProperty, RDFS.subPropertyOf, OWL.inverseOf):
        g.remove((HAS_GEOMETRY, prop, LEGACY_GEOMETRY))
    # Si une règle SWRL, restriction OWL, etc. utilise encore ce prédicat,
    # demander une adaptation explicite plutôt que modifier sa sémantique.
    refs = list(g.triples((None, None, LEGACY_GEOMETRY)))
    if refs:
        raise ValueError(f"Références résiduelles à gtfs:hasGeometrie : {refs[:5]}. "
                         "Adaptez-les à geo:hasGeometry avant la sauvegarde.")
    return len(links)


def correct_shape_schema(g):
    """Shapes décrit un tracé (Feature), distinct de sa Geometry."""
    for parent in (GEO.Geometry, OWL.Thing, SF.LineString):
        g.remove((GTFS.Shapes, RDFS.subClassOf, parent))
    g.add((GTFS.Shapes, RDF.type, OWL.Class))
    g.add((GTFS.Shapes, RDFS.subClassOf, GEO.Feature))
    # Nettoyage ciblé si une ancienne version avait restreint la propriété
    # standard à Shapes. Conserver les autres axiomes GeoSPARQL.
    g.remove((HAS_GEOMETRY, RDFS.domain, GTFS.Shapes))
    return migrate_legacy_geometry(g)


def declare_geosparql_properties(g):
    """Utilise la propriété objet GeoSPARQL et préserve son import OWL."""
    migrated = correct_shape_schema(g)
    roots = set(g.subjects(RDF.type, OWL.Ontology))
    if not roots:
        raise ValueError("Déclaration owl:Ontology absente du fichier GTFS.")
    if not any((root, OWL.imports, GEO_ONTOLOGY) in g for root in roots):
        expected = URIRef(str(GTFS).rstrip("#"))
        if expected in roots:
            root = expected
        elif len(roots) == 1:
            root = next(iter(roots))
        else:
            raise ValueError("Plusieurs ontologies locales : import GeoSPARQL ambigu.")
        g.add((root, OWL.imports, GEO_ONTOLOGY))
    # Réutilisation des IRI standards ; aucune propriété GTFS créée.
    g.remove((HAS_GEOMETRY, RDF.type, OWL.AnnotationProperty))
    g.remove((HAS_GEOMETRY, RDF.type, OWL.DatatypeProperty))
    g.remove((GEO.asWKT, RDF.type, OWL.AnnotationProperty))
    g.remove((GEO.asWKT, RDF.type, OWL.ObjectProperty))
    g.add((GEO.asWKT, RDF.type, OWL.DatatypeProperty))
    g.add((GEO.asWKT, RDFS.domain, GEO.Geometry))
    g.add((GEO.asWKT, RDFS.range, GEO.wktLiteral))
    g.add((GEO.wktLiteral, RDF.type, RDFS.Datatype))
    g.add((GEO.Geometry, RDF.type, OWL.Class))
    g.add((SF.LineString, RDF.type, OWL.Class))
    g.add((SF.LineString, RDFS.subClassOf, GEO.Geometry))
    print(f"Anciens liens gtfs:hasGeometrie migrés : {migrated}")


def repair_stop_coordinates(g):
    """Contrôle les bornes des coordonnées des Stops et les convertit en xsd:double.
    Ajuste aussi le range des deux propriétés ; modifie g en place.
    """
    for stop in set(g.subjects(RDF.type, GTFS.Stops)):
        for prop, limit in ((GTFS.stop_lat, 90), (GTFS.stop_lon, 180)):
            for old in list(g.objects(stop, prop)):
                number = float(str(old).replace(",", "."))
                if not math.isfinite(number) or abs(number) > limit:
                    raise ValueError(f"Coordonnée invalide : {stop} {prop} {old}")
                if old.datatype != XSD.double:
                    g.remove((stop, prop, old))
                    g.add((stop, prop, Literal(number, datatype=XSD.double)))
    for prop in (GTFS.stop_lat, GTFS.stop_lon):
        g.set((prop, RDFS.range, XSD.double))

def repair_existing_shapes(g):
    """Conserve les individus et leurs WKT ; contrôle les liens migrés."""
    shapes = set(g.subjects(RDF.type, GTFS.Shapes))
    for shape in shapes:
        for cls in (GEO.Geometry, SF.LineString):
            g.remove((shape, RDF.type, cls))
        targets = set(g.objects(shape, HAS_GEOMETRY))
        if len(targets) != 1:
            raise ValueError(f"{shape}: géométrie absente ou ambiguë; aucune sauvegarde.")
    return len(shapes)


def remove_existing_instances(g):
    """Réinstancie les classes GTFS, sans toucher au schéma de l'ontologie."""
    classes = {m["rdf_class"] for m in GTFS_FILES.values()} | {GTFS.Shapes}
    subjects = {s for cls in classes for s in g.subjects(RDF.type, cls)}
    old_geometries = {
        geo
        for shape in g.subjects(RDF.type, GTFS.Shapes)
        for prop in (HAS_GEOMETRY,)
        for geo in g.objects(shape, prop)
        if isinstance(geo, URIRef)
    }
    booking_routes = {r for r in g.subjects(RDF.type, GTFS.Routes)
                      if (r, URIRef("https://w3id.org/urbanmobility/drt#buslineCode"), None) in g
                      and not (r, GTFS.route_id, None) in g}
    subjects -= booking_routes
    for subject in subjects:
        g.remove((subject, None, None))
        g.remove((None, None, subject))
    # Nettoyer uniquement les géométries générées précédemment par ce script,
    # sans supprimer les géométries étrangères utilisées ailleurs.
    geometry_prefix = str(GTFS) + PREFIXES["geometry"]
    for geometry in old_geometries:
        if str(geometry).startswith(geometry_prefix) and not any(g.triples((None, None, geometry))):
            g.remove((geometry, None, None))
    return len(subjects)


def add_table(g, df, config, filename):
    """Instancie les lignes d'une table selon sa configuration GTFS_FILES.
    :param g: Graphe RDF modifié en place.
    :param df: DataFrame aux valeurs textuelles.
    :param config: Classe RDF, type d'URI, modèle d'identifiant, attributs et relations.
    :param filename: Nom de table utilisé dans les messages de diagnostic.
    :return: Nombre de lignes instanciées (pas nécessairement d'URI distinctes).
    Les champs d'identifiant obligatoires sont vérifiés avant création.
    """
    if config["kind"] == "stop_DRT" and "index" not in df.columns:
        df = df.copy()
        df["index"] = [str(i) for i in range(len(df))]
    keys = set(re.findall(r"\{([^{}]+)\}", config["uri_template"]))
    missing = keys - set(df.columns)
    if missing:
        raise ValueError(f"{filename} : colonnes manquantes {sorted(missing)}")
    count = 0
    for row_num, row in enumerate(df.to_dict("records"), start=2):
        # Les lignes sans les identifiants nécessaires ne produisent aucun individu.
        if any(not str(row[key]).strip() for key in keys):
            print(f"⚠ {filename}, ligne {row_num} : identifiant incomplet")
            continue
        uri = make_uri(config["kind"], config["uri_template"].format(**row))
        g.add((uri, RDF.type, config["rdf_class"]))
        count += 1
        for prop, column in config["properties"].items():
            value = row.get(column, "")
            if value:
                try:
                    g.add((uri, prop, to_literal(value, column)))
                except ValueError as exc:
                    print(f"⚠ {filename}, ligne {row_num} : {exc}")
        for prop, (column, target_kind) in config.get("relations", {}).items():
            # Pour GTFS.hasException, le sujet est le service et l'objet l'exception de calendrier.
            if row.get(column, ""):
                target = make_uri(target_kind, row[column])
                g.add((target, prop, uri) if prop == GTFS.hasException else (uri, prop, target))
    print(f"✓ {filename} : {count} instances")
    return count
# 4. Une Shape → une Geometry → une propriété de données asWKT ------------


def add_shapes(g, df):
    """Construit les Shapes et leurs Geometry distinctes à partir de points ordonnés.
    Regroupe df par shape_id, contrôle les séquences et coordonnées, puis crée
    un LINESTRING lon/lat pour chaque groupe d'au moins deux points valides.
    Retourne le nombre de Shapes créées ; modifie le graphe en place.
    """
    needed = {"shape_id", "shape_pt_sequence", "shape_pt_lon", "shape_pt_lat"}
    missing = needed - set(df.columns)
    if missing:
        raise ValueError(f"shapes.xlsx : colonnes manquantes {sorted(missing)}")
    count = 0
    for shape_id, rows in df.groupby("shape_id", sort=False):
        shape_id = str(shape_id).strip()
        if not shape_id:
            continue
        rows = rows.copy()
        rows["_seq"] = pd.to_numeric(rows["shape_pt_sequence"], errors="coerce")
        # Le tri stable conserve l'ordre des points de séquence identique (doublons filtrés ensuite).
        rows = rows.sort_values("_seq", kind="stable")
        coords = []
        used_sequences = set()
        for _, row in rows.iterrows():
            try:
                sequence = float(row["_seq"])
                if not math.isfinite(sequence) or not sequence.is_integer() or sequence < 0:
                    raise ValueError("séquence invalide")
                if int(sequence) in used_sequences:
                    raise ValueError("séquence dupliquée")
                lon, lat = float(row["shape_pt_lon"]), float(row["shape_pt_lat"])
                if not (math.isfinite(lon) and math.isfinite(lat)
                        and -180 <= lon <= 180 and -90 <= lat <= 90):
                    raise ValueError("coordonnées invalides")
                coords.append(f"{lon:.15g} {lat:.15g}")
                used_sequences.add(int(sequence))
            except (ValueError, TypeError) as exc:
                print(f"⚠ Shape {shape_id}, séquence {row['shape_pt_sequence']!r} : {exc}")
        # Un WKT linéaire exige au moins deux points valides ; aucune trajectoire n'est inventée.
        if len(coords) < 2:
            print(f"⚠ Shape {shape_id} ignorée : LINESTRING nécessite au moins 2 points valides")
            continue
        shape_uri = make_uri("shape", shape_id)
        geometry_uri = make_uri("geometry", shape_id)
        wkt = "LINESTRING (" + ", ".join(coords) + ")"
        # Instance 1 : Shape
        g.add((shape_uri, RDF.type, GTFS.Shapes))
        g.add((shape_uri, GTFS.shape_id, Literal(shape_id, datatype=XSD.string)))
        g.add((shape_uri, HAS_GEOMETRY, geometry_uri))  # OBJECT PROPERTY
        # Instance 2 : Géométrie de la Shape
        g.add((geometry_uri, RDF.type, GEO.Geometry))
        g.add((geometry_uri, RDF.type, SF.LineString))
        g.add((geometry_uri, GEO.asWKT, Literal(wkt, datatype=GEO.wktLiteral)))  # DATA PROPERTY
        count += 1
    print(f"✓ shapes.xlsx : {count} Shapes, {count} Geometries/LINESTRING")
    return count
# 5. Contrôles et sauvegarde --------------------------------------------------


def validate_shapes(g, count_shapes):
    """Vérifie le nombre de Shapes, la hiérarchie, l'import et les liens géométriques.
    Contrôle une Geometry nommée distincte et un seul WKT typé par Shape.
    Lève ValueError si une contrainte locale n'est pas satisfaite.
    """
    shapes = set(g.subjects(RDF.type, GTFS.Shapes))
    if len(shapes) != count_shapes:
        raise ValueError("Nombre de Shapes inattendu.")
    for parent in (GEO.Geometry, SF.LineString):
        if (GTFS.Shapes, RDFS.subClassOf, parent) in g:
            raise ValueError(f"Héritage incompatible : {parent}")
    if (GTFS.Shapes, RDFS.subClassOf, GEO.Feature) not in g:
        raise ValueError("Shapes doit être sous-classe de Feature.")
    if (None, OWL.imports, GEO_ONTOLOGY) not in g:
        raise ValueError("Import GeoSPARQL manquant.")
    if any(g.triples((LEGACY_GEOMETRY, None, None))) or any(g.triples((None, LEGACY_GEOMETRY, None))) or any(g.triples((None, None, LEGACY_GEOMETRY))):
        raise ValueError("Ancienne propriété GTFS encore présente.")
    if (HAS_GEOMETRY, RDFS.domain, GTFS.Shapes) in g:
        raise ValueError("Ne pas restreindre geo:hasGeometry aux Shapes.")
    seen = set()
    for shape in shapes:
        if any((shape, RDF.type, cls) in g for cls in
               (GEO.Geometry, SF.LineString)):
            raise ValueError(f"{shape}: typage géométrique direct incompatible.")
        targets = list(g.objects(shape, HAS_GEOMETRY))
        if len(targets) != 1 or not isinstance(targets[0], URIRef):
            raise ValueError(f"{shape}: une seule Geometry nommée est attendue.")
        geometry = targets[0]
        if geometry == shape or geometry in shapes or geometry in seen:
            raise ValueError(f"{shape}: Geometry non distincte.")
        seen.add(geometry)
        if (geometry, RDF.type, GEO.Geometry) not in g:
            raise ValueError(f"{geometry}: type Geometry manquant.")
        wkts = list(g.objects(geometry, GEO.asWKT))
        if len(wkts) != 1 or not isinstance(wkts[0], Literal) or wkts[0].datatype != GEO.wktLiteral:
            raise ValueError(f"{geometry}: WKT unique typé geo:wktLiteral attendu.")
        if list(g.objects(shape, GEO.asWKT)):
            raise ValueError(f"{shape}: WKT direct inattendu.")
    print(f"Contrôle OK : {len(shapes)} Shapes et {len(seen)} Geometries distinctes.")




def save_safely(g, output):
    """Sérialise puis vérifie le XML avant remplacement; garde une sauvegarde."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=".rdf", dir=output.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        g.serialize(destination=str(tmp), format="xml")
        # Contrôle XML en flux, sans charger un second graphe GTFS volumineux.
        stack = []
        for event, elem in ET.iterparse(tmp, events=("start", "end")):
            if event == "start":
                stack.append(elem)
            else:
                stack.pop()
                if len(stack) == 1:
                    stack[0].remove(elem)
        if output.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            backup = output.with_name(output.name + "." + stamp + ".bak")
            shutil.copy2(output, backup)
            print(f"Sauvegarde de sécurité : {backup}")
        os.replace(tmp, output)
        print(f"Fichier enregistré : {output}")
    finally:
        if tmp.exists():
            tmp.unlink()




def repair_drt(path):
    """Retire les anciennes copies locales incompatibles et migre les liens éventuels."""
    g = Graph().parse(str(path), format="xml")
    before = set(g)
    for parent in (GEO.Geometry, SF.LineString):
        g.remove((GTFS.Shapes, RDFS.subClassOf, parent))
    g.remove((HAS_GEOMETRY, RDFS.domain, GTFS.Shapes))
    for shape in set(g.subjects(RDF.type, GTFS.Shapes)):
        for cls in (GEO.Geometry, SF.LineString):
            g.remove((shape, RDF.type, cls))
    migrated = migrate_legacy_geometry(g)
    after = set(g)
    if before != after:
        save_safely(g, path)
    print(f"DRT : {len(before - after)} triplet(s) retiré(s), "
          f"{len(after - before)} ajouté(s), {migrated} lien(s) migré(s).")


def main():
    """Orchestre les arguments CLI, les entrées, l'instanciation et les validations.
    En mode réparation, réutilise les Shapes existantes. En dry-run, ne sauvegarde
    ni le GTFS ni l'éventuel RDF DRT. N'exécute pas de raisonneur OWL.
    """
    parser = argparse.ArgumentParser(description="Instanciation GTFS : Shapes sous-classe de Feature et geo:hasGeometry.")
    parser.add_argument("--gtfs", type=Path, default=None, help="Source GTFS ; par défaut le modèle sans instances (ou les instances en mode réparation).")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--repair-existing", action="store_true",
                        help="Corrige le RDF existant sans réimporter les fichiers Excel.")
    parser.add_argument("--drt", type=Path, default=None,
                        help="Corrige aussi les axiomes locaux de Shapes dans ce RDF DRT.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    source = args.gtfs or (ONTOLOGY_FILE if args.repair_existing else SOURCE_FILE)
    output = proteger_sortie(args.output or ONTOLOGY_FILE)
    if args.drt is not None:
        proteger_sortie(args.drt)
    if not source.is_file():
        raise FileNotFoundError(f"Ontologie introuvable : {source}")
    if args.drt is not None:
        if not args.drt.is_file():
            raise FileNotFoundError(f"DRT introuvable : {args.drt}")
        if args.drt.resolve() in {source.resolve(), output.resolve()}:
            raise ValueError("Le fichier DRT doit être distinct du GTFS.")
    if not args.repair_existing:
        # Les clés historiques .csv servent au mapping ; l'entrée concrète est .xlsx.
        paths = {name: args.data_dir / name.replace(".csv", ".xlsx") for name in GTFS_FILES}
        paths["shapes.csv"] = args.data_dir / "shapes.xlsx"
        missing = [str(path) for path in paths.values() if not path.is_file()]
        if missing:
            raise FileNotFoundError("Fichiers manquants :\n" + "\n".join(missing))
        tables = {name: read_excel(path) for name, path in paths.items()}
    # Le graphe est chargé localement ; les imports déclarés sont mémorisés pour validation.
    g = Graph().parse(str(source), format="xml")
    existing_imports = set(g.subject_objects(OWL.imports))
    g.bind("gtfs", GTFS)
    g.bind("geo", GEO)
    g.bind("sf", SF)
    # Le modèle doit déjà déclarer Shapes comme Feature : ici aucune migration
    # complète du schéma GTFS n'est appelée automatiquement.
    if (GTFS.Shapes, RDFS.subClassOf, GEO.Feature) not in g:
        raise ValueError("Schéma GTFS incompatible")
    if args.repair_existing:
        count_shapes = repair_existing_shapes(g)
    else:
        deleted = remove_existing_instances(g)
        print(f"{deleted} instances GTFS précédentes supprimées")
        count_shapes = add_shapes(g, tables["shapes.csv"])
        for name, config in GTFS_FILES.items():
            add_table(g, tables[name], config, name)
    # Avant sauvegarde, vérifier la structure des Shapes et la conservation des imports.
    validate_shapes(g, count_shapes)
    if not existing_imports.issubset(set(g.subject_objects(OWL.imports))):
        raise ValueError("Un import OWL existant a été supprimé.")
    if args.dry_run:
        print("Mode test : aucune sauvegarde"); return
    save_safely(g, output)
    del g
    if args.drt is not None:
        repair_drt(args.drt)
    print("Terminé. Contrôles RDF locaux OK ; relancer Pellet dans Protégé.")


if __name__ == "__main__":
    main()
