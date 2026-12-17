# -*- coding: utf-8 -*-
"""
Instanciation multiscalaire de l'infrastructure urbaine (OSM + GeoJSON).

Objectif
--------
Enrichir l'ontologie Urban Infrastructure à partir d'OpenStreetMap (OSM),
de zones administratives et infra-communales et des arrêts GTFS.
Le script associe les entités urbaines à trois niveaux de granularité :
Macro (communes), Meso (quartiers, zones d'intérêt et zones industrielles),
Micro (segments, intersections, équipements, bâtiments, arrêts, etc.).

Entrées
-------
- zone_etude.osm : export XML OSM avec nodes, ways et éventuellement
  relations multipolygon. Les coordonnées sont stockées (latitude,
  longitude) dans les calculs, et en (longitude, latitude) dans les WKT.
- communes.geojson : FeatureCollection avec code_insee, nom et, si
  disponibles, centre_lat/centre_lon.
- meso_zones.geojson : FeatureCollection avec commune_code, meso_id,
  toponyme_meso, nature_meso et géométries. Ces deux fichiers doivent
  être préparés au préalable (le générateur cité dans le code n'est
  pas inclus dans les quatre scripts fournis).
- Urban_Infrastructure.rdf (ou le RDF de sortie existant), geo.rdf
  et instances/GTFS_instances.rdf déjà instancié.

Sorties
-------
Urban_Infrastructure_instances.rdf, qui contient les individus urbains,
leurs géométries, les assertions spatiales et les liens vers GTFS.
Les ontologies GTFS et GeoSPARQL sont importées, et non sauvegardées.
Le RDF existant reçoit une sauvegarde .bak horodatée avant remplacement.
Un CSV de diagnostic des arrêts est facultatif (SAVE_DIAGNOSTIC_CSV).

Prérequis et exécution
----------------------
Python 3.9+ ; owlready2, rdflib et shapely 2.x (STRtree.query avec
predicate et indices). Configurer les chemins ONTOLOGY_DIR, OSM_PATH
et MULTISCALE_DIR ou les options --osm, --communes, --meso, --urban,
--gtfs, --geo, --output. ONTOLOGY_DIR reste configuré dans le code.
Exemples (après configuration) :
    python instances_osm_multiscale_documente.py --help
    python instances_osm_multiscale_documente.py --dry-run
    python instances_osm_multiscale_documente.py --no-extra-osm --dry-run
Les écritures sont limitées à ONTOLOGY_DIR/instances. --dry-run arrête
le script avant la sérialisation RDF et le diagnostic final.
--no-extra-osm désactive la création des entités OSMX supplémentaires
et conserve les anciennes instances OSMX lors de la purge.
Ce fichier exécute ses traitements au niveau du module : l'utiliser en
ligne de commande, et non comme module à importer sans préparation.

Étapes principales
------------------
1. Charger les ontologies et retrouver les classes/propriétés attendues.
2. Lire l'OSM ; filtrer et récupérer les portions routières exploitables.
3. Purger les anciennes instances générées, puis créer communes/quartiers.
4. Détecter les intersections, découper les rues en segments directionnels,
   calculer les métriques et instancier ronds-points et signalisation.
5. Conserver le GPS des arrêts GTFS et produire une géométrie projetée
   sur un segment proche distincte de la géométrie GPS par défaut.
6. Instancier les objets OSM supplémentaires (zones, bâtiments, parkings,
   équipements, marquages et capteurs), si les données le permettent.
7. Attribuer les niveaux de granularité et les relations de localisation.
8. Valider le RDF/XML sérialisé avant remplacement, puis afficher le bilan.

"""

import os, math, json, csv
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter
from owlready2 import *
from pathlib import Path
import argparse

# Spatial predicates for Macro/Meso instantiation
try:
    from shapely.geometry import shape as shapely_shape, Point as ShapelyPoint, LineString as ShapelyLineString
    from shapely import wkt as shapely_wkt
except ImportError as e:
    raise RuntimeError(
        "Le script multiechelle necessite Shapely. "
        "Installez-le avec: pip install shapely"
    ) from e

# ==============================
# Options
# ==============================
# Paramètres de reconstruction : distances en mètres, angles en degrés.
# CLEAN_PURGE autorise le nettoyage ciblé avant réinstanciation ; il ne s'agit
# pas d'une suppression globale de l'ontologie.
CLEAN_PURGE = True
TURN_THRESHOLD_DEG   = 45.0
ALMOST_STRAIGHT_DEG  = 160.0
R_INTERSECTION = 12.0    # m
R_SEGMENT      = 25      # m
R_STOP_INTERIOR = 2      # m
RIGHT_HAND_TRAFFIC = True  # France = True
SEG_TO_STREET = {}  # seg-individual -> street-individual

# --- Options d’inclusion réseau (pour combler des manques)
INCLUDE_TRACK_AND_ROAD = True        # inclure highway=track et highway=road
KEEP_PRIVATE_ACCESS    = True        # ne pas exclure access=private/no
ALLOW_SERVICE_DRIVEWAY = True        # garder service=driveway

# Types de voies DRIVABLE + filtres

INCLUDE_HIGHWAYS = {
    "motorway","trunk","primary","secondary","tertiary",
    "unclassified","residential","living_street",
    "motorway_link","trunk_link","primary_link",
    "secondary_link","tertiary_link",
    "service",
    "track",
    "road"
}

DRIVABLE = INCLUDE_HIGHWAYS.copy()
if INCLUDE_TRACK_AND_ROAD:
    INCLUDE_HIGHWAYS |= {"road"}

BAD_SERVICE = {"driveway","parking_aisle","emergency_access"}
if ALLOW_SERVICE_DRIVEWAY:
    BAD_SERVICE.discard("driveway")

SKIP_HW_NODES_FOR_INTER = {"mini_roundabout","turning_circle","turning_loop"}

# ==============================
# Chemins (à adapter)
# ==============================
OSM_PATH    = r"C:\Users\nelgad01\Desktop\Simulation 8 communes\zone_etude.osm"
# Les nouvelles instances et assertions sont conservées UNIQUEMENT
# dans Urban_Infrastructure_instances.rdf (OUTPUT_PATH). Les autres ontologies sont chargées
# comme références mais ne sont PAS sauvegardées par ce script.
ONTOLOGY_DIR = r"C:\Users\nelgad01\Desktop\Ontologie_data_model"
MODEL_DIR = os.path.join(ONTOLOGY_DIR, "instances")
GEO_PATH = os.path.join(ONTOLOGY_DIR, "geo.rdf")
if not os.path.isfile(GEO_PATH):
    GEO_PATH = os.path.join(ONTOLOGY_DIR, "geo(20261128-195528).rdf")
GTFS_PATH = os.path.join(MODEL_DIR, "GTFS_instances.rdf")
MOB_PATH = os.path.join(ONTOLOGY_DIR, "Urban_Infrastructure.rdf")
if not os.path.isfile(MOB_PATH):
    MOB_PATH = os.path.join(ONTOLOGY_DIR, "Urban_Infrastructure(20261128-195530).rdf")
OUTPUT_PATH = os.path.join(MODEL_DIR, "Urban_Infrastructure_instances.rdf")

def proteger_sortie(path):
    """N’autorise les écritures que dans le sous-dossier instances."""
    root = Path(ONTOLOGY_DIR).resolve()
    folder = (root / "instances").resolve()
    target = Path(path).resolve()
    if folder != root / "instances" or not target.is_relative_to(folder) or target == folder:
        raise ValueError(f"Sortie interdite hors du dossier instances : {target}")
    return target

# False : aucun fichier CSV annexe. La synthèse reste affichée à l'écran.
SAVE_DIAGNOSTIC_CSV = False


# Données Macro/Meso produites par 01_prepare_multiscale_zones.py
MULTISCALE_DIR = r"C:\Users\nelgad01\Desktop\code\multiscale_zones"
COMMUNES_GEOJSON_PATH = os.path.join(MULTISCALE_DIR, "communes.geojson")
NEIGHBORHOODS_GEOJSON_PATH = os.path.join(MULTISCALE_DIR, "meso_zones.geojson")

# Si True, locatedInNeighborhood n'est ajouté que si la géométrie micro est
# entièrement à l'intérieur du polygone Neighborhood.
# C'est cohérent avec locatedInNeighborhood subPropertyOf geo:sfWithin.
STRICT_NEIGHBORHOOD_WITHIN = True

# Classification générique des niveaux de granularité.
# - Macro : commune
# - Meso  : zone infra-communale / zone d'intérêt
# - Micro : toute autre instance de UrbanEntity
#
# Ces listes sont volontairement courtes : les sous-classes sont prises
# automatiquement en compte (p. ex. CampusArea sous AreaOfInterest).
MESO_ROOT_CLASS_NAMES = (
    "Neighborhood",
    "AreaOfInterest",
    "Industrial_Zone",
)
MACRO_ROOT_CLASS_NAMES = (
    "Municipalities",
    "Municipality",
)

# Classes autorisées comme sujets de locatedInNeighborhood dans le modèle
# actuel. Les sous-classes sont prises automatiquement en compte.
LOCATABLE_IN_NEIGHBORHOOD_ROOT_NAMES = (
    "Building",
    "Charging_station",
    "Intersection",
    "Parking",
    "Road_markings",
    "Road_segment",
    "Roundabout",
    "Sensor",
    "Sidewalk",
    "Traffic_control",
)

# Interface CLI : la résolution des arguments et les calculs sont exécutés
# dès le chargement du fichier, sans bloc main séparé.
parser = argparse.ArgumentParser()
parser.add_argument("--osm", default=OSM_PATH)
parser.add_argument("--communes", default=COMMUNES_GEOJSON_PATH)
parser.add_argument("--meso", default=NEIGHBORHOODS_GEOJSON_PATH)
parser.add_argument("--urban", default=None, help="Ontologie urbaine source ; par défaut la sortie existante si présente, sinon le modèle source")
parser.add_argument("--output", default=OUTPUT_PATH, help="Ontologie urbaine instanciée")
parser.add_argument("--gtfs", default=GTFS_PATH)
parser.add_argument("--geo", default=GEO_PATH)
parser.add_argument("--dry-run", action="store_true", help="Calcul complet sans écrire de RDF")
parser.add_argument("--no-extra-osm", action="store_true", help="Désactiver les nouveaux modules OSM (les anciennes instances OSMX restent conservées)")
args = parser.parse_args()
OSM_PATH, COMMUNES_GEOJSON_PATH, NEIGHBORHOODS_GEOJSON_PATH = args.osm, args.communes, args.meso
OUTPUT_PATH = str(proteger_sortie(args.output))
MOB_PATH = args.urban or (OUTPUT_PATH if os.path.isfile(OUTPUT_PATH) else MOB_PATH)
GTFS_PATH, GEO_PATH = args.gtfs, args.geo
if Path(OUTPUT_PATH).resolve() in {Path(p).resolve() for p in (os.path.join(ONTOLOGY_DIR, 'Urban_Infrastructure.rdf'), os.path.join(ONTOLOGY_DIR, 'Urban_Infrastructure(20261128-195530).rdf'))}:
    raise ValueError('Le modèle source ne doit pas être écrasé.')
for path in (MOB_PATH, GTFS_PATH, GEO_PATH):
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
if Path(OUTPUT_PATH).resolve() in {Path(p).resolve() for p in (GTFS_PATH, GEO_PATH)}:
    raise ValueError("La sortie Urban doit être distincte des ontologies importées.")
# Associer les IRI d'import aux fichiers locaux pour charger les versions
# attendues de GTFS et GeoSPARQL via Owlready2.
for iri, path in [("http://www.opengis.net/ont/geosparql", GEO_PATH), ("https://w3id.org/urbanmobility/gtfs", GTFS_PATH)]:
    PREDEFINED_ONTOLOGIES[iri] = os.path.abspath(path)
    PREDEFINED_ONTOLOGIES[iri + "/1.1.0"] = os.path.abspath(path)
# ==============================
# Chargement ontologies
# ==============================
PREDEFINED_ONTOLOGIES["https://w3id.org/urbanmobility/infrastructure"] = os.path.abspath(MOB_PATH)
world = World()
print("Chargement des ontologies...")
geo            = world.get_ontology("http://www.opengis.net/ont/geosparql").load()
gtfs           = world.get_ontology("https://w3id.org/urbanmobility/gtfs").load()
infrastructure = world.get_ontology("https://w3id.org/urbanmobility/infrastructure").load()

# IMPORTANT : charger geo.rdf ne suffit PAS à l'importer dans Urban_Infrastructure.
# Ce lien OWL doit exister dans l'ontologie urbaine elle-même pour survivre
# à la sauvegarde et au rechargement dans Protégé.
with infrastructure:
    if geo not in infrastructure.imported_ontologies:
        infrastructure.imported_ontologies.append(geo)
        print(f"Import GeoSPARQL ajouté : {geo.base_iri}")
    else:
        print(f"Import GeoSPARQL déjà déclaré : {geo.base_iri}")

with infrastructure:
    if gtfs not in infrastructure.imported_ontologies:
        infrastructure.imported_ontologies.append(gtfs)
print("Ontologies chargées.")
ALL_ONTOS = [infrastructure, gtfs, geo]

# ==============================
# Helpers récup/classes/props
# ==============================
# Les utilitaires require_* échouent lorsqu'un terme obligatoire manque ;
# les variantes safe_require_* permettent de traiter des attributs optionnels.
def require_class_any(*names):
    """Recherche la première classe OWL correspondant aux noms fournis dans ALL_ONTOS.
    Lève RuntimeError si aucune classe compatible n'existe.
    """
    for nm in names:
        for O in ALL_ONTOS:
            c = getattr(O, nm, None)
            if isinstance(c, ThingClass):
                return c
    raise RuntimeError(f"Classe introuvable parmi {names}.")

def safe_require_class_any(*names):
    """Variante optionnelle de require_class_any : retourne None si la classe manque."""
    try:
        return require_class_any(*names)
    except RuntimeError:
        return None

def require_dataprop_any(*names):
    """Recherche une propriété de données OWL dans les ontologies chargées.
    Refuse une propriété d'annotation à la place d'une DataProperty.
    """
    last_seen_ap = None
    for nm in names:
        for O in ALL_ONTOS:
            p = getattr(O, nm, None)
            if isinstance(p, DataPropertyClass):
                return p
            if isinstance(p, AnnotationPropertyClass):
                last_seen_ap = f"{nm} (AnnotationProperty dans {getattr(O,'base_iri','?')})"
    if last_seen_ap:
        raise RuntimeError(f"{last_seen_ap} — la propriété doit être DataProperty.")
    raise RuntimeError(f"DataProperty introuvable parmi {names}.")

def require_objprop_any(*names):
    """Recherche une propriété objet OWL ; lève RuntimeError si aucun alias ne convient."""
    for nm in names:
        for O in ALL_ONTOS:
            p = getattr(O, nm, None)
            if isinstance(p, ObjectPropertyClass):
                return p
    raise RuntimeError(f"ObjectProperty introuvable parmi {names}.")

def safe_require_dataprop_any(*names):
    """Retourne une propriété de données disponible ou None en cas d'absence/incompatibilité."""
    try:
        return require_dataprop_any(*names)
    except RuntimeError:
        return None

def safe_require_objprop_any(*names):
    """Retourne une propriété objet disponible ou None si aucun alias ne convient."""
    try:
        return require_objprop_any(*names)
    except RuntimeError:
        return None

def require_individual_any(*names):
    """Récupère un individu nommé dans l'une des ontologies chargées."""
    for nm in names:
        for O in ALL_ONTOS:
            ind = getattr(O, nm, None)
            if ind is not None and isinstance(ind, Thing):
                return ind
    raise RuntimeError(f"Individu introuvable parmi {names}.")

def set_op_safe(op, subj, values, op_name="(unknown)"):
    """Remplace les objets de la propriété op pour subj par la liste values.
    Une propriété/un sujet absent est ignoré ; les exceptions sont journalisées.
    """
    if op is None or subj is None:
        return
    try:
        op[subj] = list(values)
    except Exception as e:
        print(f"[WARN] Échec affectation OP {op_name} sur {getattr(subj,'name',subj)} : {e}")

def add_op_safe(op, subj, obj, op_name="(unknown)"):
    """Ajoute obj à la propriété objet op de subj, sans dupliquer une valeur existante.
    Les valeurs absentes ou les erreurs sont ignorées/journalisées.
    """
    if op is None or subj is None or obj is None:
        return
    try:
        current = set(op[subj])
        if obj not in current:
            op[subj].append(obj)
    except Exception as e:
        print(f"[WARN] Échec ajout OP {op_name} sur {getattr(subj,'name',subj)} : {e}")

def sanitize_id(x: str) -> str:
    """Remplace certains caractères séparateurs par _ pour former les noms d'individus."""
    return str(x).replace("-", "_").replace("#", "_").replace(":", "_").replace("/", "_").replace(" ", "_")

def local(tag: str) -> str:
    """Retire l'éventuel namespace XML du nom de balise."""
    return tag.split('}', 1)[1] if tag and '}' in tag else tag

def get_attr_any_ending(elem, suffix: str):
    """Recherche une valeur d'attribut XML par suffixe de nom, sans distinction de casse."""
    suffix = suffix.lower()
    for k, v in elem.attrib.items():
        kl = k.lower()
        if kl == suffix or kl.endswith("}" + suffix) or kl.endswith(suffix):
            return v
    return None

def get_child_text_any_ending(elem, suffix: str):
    """Recherche le premier texte enfant non vide par suffixe du nom de balise."""
    suffix = suffix.lower()
    for ch in list(elem):
        nm = local(ch.tag).lower()
        if nm == suffix or nm.endswith(suffix):
            if ch.text and ch.text.strip():
                return ch.text.strip()
    return None

def get_nd_ref(nd_elem):
    """Extrait la référence de nœud d'un élément OSM nd (attribut ou texte enfant)."""
    return get_attr_any_ending(nd_elem, "ref") or get_child_text_any_ending(nd_elem, "ref")

def get_tag_kv(tag_elem):
    """Extrait le couple (clé, valeur) d'un tag OSM XML, avec alias k/key et v/value."""
    k = (get_attr_any_ending(tag_elem, "k") or get_attr_any_ending(tag_elem, "key") or
         get_child_text_any_ending(tag_elem, "k") or get_child_text_any_ending(tag_elem, "key"))
    v = (get_attr_any_ending(tag_elem, "v") or get_attr_any_ending(tag_elem, "value") or
         get_child_text_any_ending(tag_elem, "v") or get_child_text_any_ending(tag_elem, "value"))
    return (k.strip() if k else None), v

def new_instance(cls, eid):
    """Un individu = une IRI dans Urban_Infrastructure, même si sa classe est importée."""
    try:
        return cls(eid, namespace=infrastructure)
    except Exception as e:
        print(f"[WARN] Impossible de créer {cls}('{eid}') dans Urban_Infrastructure : {e}")
        return None


def is_urban_instance(ind):
    """Ne sélectionner que les individus réellement hébergés dans Urban_Infrastructure."""
    if ind is None:
        return False
    ns = getattr(ind, "namespace", None)
    return (ns is infrastructure or
            getattr(ns, "ontology", None) is infrastructure or
            str(getattr(ind, "iri", "")).startswith(infrastructure.base_iri))


# Préfixes propres aux instances construites par CE script.
GENERATED_PREFIXES = (
    "OSM_way_", "OSM_seg_", "OSM_node_", "RBT_way_",
    "TL_node_", "OSM_sign_", "MUNIC_", "MESO_", "OSMX_",
)


def is_script_generated(ind):
    """Identifie les individus urbains dont le nom correspond aux préfixes générés
    par ce script ou à une géométrie d'arrêt GPS/projetée.
    """
    if not is_urban_instance(ind):
        return False
    name = str(getattr(ind, "name", ""))
    return (name.startswith(GENERATED_PREFIXES) or
            (name.startswith("stop_") and
             (name.endswith("_geom_stop") or name.endswith("_geom_snap"))))

def set_dp_safe(dp, subj, values, dp_name="(unknown)"):
    """Écrit des littéraux RDF typés selon le range déclaré de la propriété dp.
    Modifie le graphe dans le contexte infrastructure et remplace les valeurs
    existantes du sujet ; signale les erreurs plutôt que d'interrompre le script.
    """
    if dp is None or subj is None:
        return
    try:
        from rdflib.namespace import RDFS, XSD
        from decimal import Decimal
        ranges = list(g.objects(URIRef(dp.iri), RDFS.range))
        if len(ranges) != 1:
            raise ValueError(f"Range absent ou ambigu : {dp.iri}")
        datatype = ranges[0]
        with infrastructure:
            for triple in list(g.triples((URIRef(subj.iri), URIRef(dp.iri), None))):
                g.remove(triple)
            for value in values:
                if datatype == XSD.decimal: value = Decimal(str(value))
                elif datatype in (XSD.int, XSD.integer): value = int(value)
                g.add((URIRef(subj.iri), URIRef(dp.iri), Literal(value, datatype=datatype)))
    except Exception as e:
        print(f"[WARN] Échec affectation DP {dp_name} sur {getattr(subj,'name',subj)} : {e}")

# ==============================
# Géométrie & métriques
# ==============================
def haversine(lat1, lon1, lat2, lon2):
    """Calcule la distance sphérique (m) entre deux points latitude/longitude en degrés."""
    R = 6371000.0
    φ1, φ2 = math.radians(lat1), math.radians(lat2)
    dφ = math.radians(lat2 - lat1)
    dλ = math.radians(lon2 - lon1)
    a = math.sin(dφ/2)**2 + math.cos(φ1)*math.cos(φ2)*math.sin(dλ/2)**2
    return 2*R*math.atan2(math.sqrt(a), math.sqrt(1-a))

def polyline_length(coords):
    """Additionne les distances de Haversine des arêtes successives, en mètres."""
    return sum(
        haversine(coords[i][0], coords[i][1], coords[i+1][0], coords[i+1][1])
        for i in range(len(coords)-1)
    )

def bearing_deg(lat1, lon1, lat2, lon2):
    """Calcule l'azimut initial en degrés (0 = nord ; sens horaire), dans [0, 360[."""
    φ1, φ2 = math.radians(lat1), math.radians(lat2)
    Δλ = math.radians(lon2 - lon1)
    y = math.sin(Δλ) * math.cos(φ2)
    x = math.cos(φ1)*math.sin(φ2) - math.sin(φ1)*math.cos(φ2)*math.cos(Δλ)
    θ = math.degrees(math.atan2(y, x))
    return (θ + 360.0) % 360.0

def turn_count_from_coords(coords, threshold_deg=45.0):
    """Compte les sommets dont la variation de cap atteint threshold_deg (degrés)."""
    if len(coords) < 3:
        return 0

    def norm_angle(d):
        """Ramène la valeur absolue d'un écart de cap dans l'intervalle [0, 180]."""
        return abs((d + 180.0) % 360.0 - 180.0)

    cnt = 0
    for i in range(1, len(coords)-1):
        b1 = bearing_deg(coords[i-1][0], coords[i-1][1], coords[i][0],   coords[i][1])
        b2 = bearing_deg(coords[i][0],   coords[i][1],   coords[i+1][0], coords[i+1][1])
        if norm_angle(b2 - b1) >= threshold_deg:
            cnt += 1
    return cnt

# ==============================
# Parsing utilitaire OSM
# ==============================
def parse_speed_kmh(raw):
    """Interprète une vitesse OSM, en km/h (conversion mph possible).
    Pour une liste séparée par ;, conserve la première vitesse convertible.
    Retourne None si la valeur ne peut pas être interprétée.
    """
    if not raw:
        return None
    s = str(raw).strip().lower().replace(" ", "")
    if ";" in s:
        for part in s.split(";"):
            v = parse_speed_kmh(part)
            if v is not None:
                return v
        return None
    if s.endswith("mph"):
        try:
            return float(s[:-3]) * 1.60934
        except:
            return None
    if s.endswith("km/h") or s.endswith("kph"):
        try:
            return float(s.split("k")[0])
        except:
            return None
    try:
        return float(s)
    except:
        return None

def _int_try(x):
    """Convertit la première composante séparée par ; en entier ou retourne None."""
    try:
        return int(str(x).split(';')[0].strip())
    except:
        return None

def parse_lanes(tags):
    """Retourne lanes si convertible, sinon la somme des lanes:forward/backward
    convertibles ; None si aucun nombre de voies n'est disponible.
    """
    if not tags:
        return None
    if "lanes" in tags:
        try:
            return int(str(tags["lanes"]).split(";")[0].strip())
        except:
            pass
    tot, ok = 0, False
    for k in ("lanes:forward","lanes:backward"):
        if k in tags:
            try:
                tot += int(str(tags[k]).split(";")[0].strip())
                ok = True
            except:
                pass
    return tot if ok else None

def parse_width_value(raw):
    """
    Conversion/normalisation d'une valeur OSM.
    Ce n'est PAS une estimation : on ne fait que convertir les unités.
    """
    if not raw:
        return None
    s = str(raw).strip().lower().replace(",", ".")
    if ";" in s:
        vals = [parse_width_value(p) for p in s.split(";") if p.strip()]
        vals = [v for v in vals if v is not None]
        return (sum(vals)/len(vals)) if vals else None

    if s.endswith(" ft"):
        try:
            return float(s[:-3].strip()) * 0.3048
        except:
            return None
    if s.endswith("'") and s.count("'")==1 and '"' not in s:
        try:
            return float(s[:-1].strip()) * 0.3048
        except:
            return None
    if "'" in s and '"' in s:
        try:
            feet   = float(s.split("'")[0].strip())
            inches = float(s.split("'")[1].replace('"','').strip())
            return feet*0.3048 + inches*0.0254
        except:
            return None

    if s.endswith(" m"):
        s = s[:-2].strip()

    try:
        return float(s)
    except:
        return None

def extract_explicit_width(tags):
    """
    EXTRACTION STRICTE largeur OSM.
    On ne prend que les tags donnant une largeur globale explicitement.
    """
    for k in ("width", "width:carriageway"):
        if k in tags:
            v = parse_width_value(tags[k])
            if v is not None:
                return v
    return None

def _norm_angle_deg(d):
    """Normalise un écart angulaire signé dans [-180, 180[ degrés."""
    return (d + 180.0) % 360.0 - 180.0

def _bearing_deg_pt(a,b):
    """Calcule le cap entre deux couples (latitude, longitude)."""
    return bearing_deg(a[0], a[1], b[0], b[1])

def curvature_series(coords):
    """Calcule une courbure discrète aux sommets d'une polyligne.
    La courbure (rad/m) est la variation absolue de cap divisée par la longueur
    moyenne des côtés adjacents. Retourne (courbures, statistiques, longueurs
    d'arêtes en m). total_abs est la variation angulaire cumulée en radians.
    """
    n = len(coords)
    if n < 3:
        seg_len = [haversine(coords[i][0], coords[i][1], coords[i+1][0], coords[i+1][1]) for i in range(n-1)]
        return [0.0]*n, {"mean_abs": 0.0, "max_abs": 0.0, "total_abs": 0.0}, seg_len

    seg_len = [haversine(coords[i][0], coords[i][1], coords[i+1][0], coords[i+1][1]) for i in range(n-1)]
    kappas = [0.0]*n
    k_abs_vals = []

    for i in range(1,n-1):
        L_prev, L_next = seg_len[i-1], seg_len[i]
        if L_prev <= 0.0 or L_next <= 0.0:
            kappas[i] = 0.0
            k_abs_vals.append(0.0)
            continue
        b1 = _bearing_deg_pt(coords[i-1], coords[i])
        b2 = _bearing_deg_pt(coords[i], coords[i+1])
        dtheta_rad = math.radians(abs(_norm_angle_deg(b2 - b1)))
        s = 0.5*(L_prev + L_next)
        k = dtheta_rad / s
        kappas[i] = k
        k_abs_vals.append(abs(k))

    mean_abs = (sum(k_abs_vals)/len(k_abs_vals)) if k_abs_vals else 0.0
    max_abs  = max(k_abs_vals) if k_abs_vals else 0.0

    total_abs = 0.0
    for i in range(1,n-1):
        s = 0.5*(seg_len[i-1] + seg_len[i])
        total_abs += abs(kappas[i]) * s

    return kappas, {"mean_abs": mean_abs, "max_abs": max_abs, "total_abs": total_abs}, seg_len

def centroid_latlon(coords):
    """Retourne la moyenne arithmétique des latitudes et longitudes, ou None.
    Ce n'est pas le centroïde surfacique d'un polygone.
    """
    if not coords:
        return None
    return (sum(p[0] for p in coords)/len(coords), sum(p[1] for p in coords)/len(coords))

# ==============================
# GeoSPARQL / WKT via rdflib
# ==============================
from rdflib import Literal, URIRef

GEO_WKT = URIRef("http://www.opengis.net/ont/geosparql#wktLiteral")
# Graphe RDF de travail. Les écritures se font avec `with infrastructure:`
# pour que les assertions appartiennent au bon graphe d'ontologie.
g = world.as_rdflib_graph()
asWKT = getattr(geo, "asWKT", None)
if not isinstance(asWKT, DataPropertyClass):
    raise RuntimeError("geo:asWKT introuvable comme DataProperty.")

def set_wkt_literal(subject, data_prop, wkt_text):
    """Assertion WKT au datatype geo:wktLiteral, enregistrée en Urban_Infrastructure."""
    if (subject is None) or (data_prop is None):
        return
    s = URIRef(subject.iri)
    p = URIRef(data_prop.iri)
    # Le sujet est généré dans Urban_Infrastructure ; ne pas toucher à une
    # éventuelle assertion présente dans un fichier source externe.
    with infrastructure:
        if is_urban_instance(subject):
            for _, _, o in list(g.triples((s, p, None))):
                g.remove((s, p, o))
        g.add((s, p, Literal(wkt_text, datatype=GEO_WKT)))

Geometry_cls = getattr(geo, "Geometry", None)
hasGeometry_op = getattr(geo, "hasGeometry", None)
hasDefaultGeometry_op = getattr(geo, "hasDefaultGeometry", None)
if not isinstance(Geometry_cls, ThingClass):
    raise RuntimeError("geo:Geometry introuvable.")
if not isinstance(hasGeometry_op, ObjectPropertyClass):
    raise RuntimeError("geo:hasGeometry introuvable.")

def remove_prop(subject, data_prop):
    """Ne nettoie que les anciens WKT directs des individus de CETTE ontologie."""
    if subject is None or data_prop is None or not is_script_generated(subject):
        return
    s = URIRef(subject.iri)
    p = URIRef(data_prop.iri)
    with infrastructure:
        for _, _, o in list(g.triples((s, p, None))):
            g.remove((s, p, o))

def attach_geometry_wkt(feature_ind, wkt_text, suffix="geom", make_default=True):
    """Crée une Geometry nommée liée à feature_ind et stocke son WKT typé.
    Le suffixe permet de distinguer plusieurs géométries d'une même entité.
    make_default commande l'ajout de hasDefaultGeometry si disponible.
    Retourne l'individu Geometry (ou None en cas d'entité/création absente).
    """
    if feature_ind is None:
        return None

    # Nettoyage seulement pour nos instances urbaines, pas pour les GTFS Stops
    # qui peuvent exister dans une autre ontologie.
    if is_script_generated(feature_ind):
        remove_prop(feature_ind, asWKT)

    geom_eid = sanitize_id(f"{feature_ind.name}_{suffix}")
    geom_ind = new_instance(Geometry_cls, geom_eid)
    set_wkt_literal(geom_ind, asWKT, wkt_text)

    try:
        if geom_ind not in set(hasGeometry_op[feature_ind]):
            hasGeometry_op[feature_ind].append(geom_ind)
    except Exception:
        pass

    if make_default and isinstance(hasDefaultGeometry_op, ObjectPropertyClass):
        try:
            if geom_ind not in set(hasDefaultGeometry_op[feature_ind]):
                hasDefaultGeometry_op[feature_ind].append(geom_ind)
        except Exception:
            pass

    return geom_ind

# ==============================
# Lecture OSM
# ==============================
print(f"Lecture du réseau OSM depuis {OSM_PATH}...")
if not os.path.exists(OSM_PATH):
    raise FileNotFoundError(f"Fichier OSM introuvable : {OSM_PATH}")

tree = ET.parse(OSM_PATH)
root = tree.getroot()

# Index OSM en mémoire : coordonnées (lat, lon), tags et ensembles spécialisés
# pour distinguer passages piétons, feux et panneaux.
nodes = {}
node_tags = {}
crossing_nodes = set()
traffic_signal_nodes = set()
stop_nodes = set()
give_way_nodes = set()
traffic_sign_nodes = {}
skip_node_as_intersection = set()

for n in root.findall(".//node"):
    nid = n.attrib.get("id")
    lat = n.attrib.get("lat")
    lon = n.attrib.get("lon")
    if nid and lat and lon:
        try:
            nodes[nid] = (float(lat), float(lon))
        except:
            pass

    t = {}
    for ch in list(n):
        if local(ch.tag).lower() == "tag":
            k, v = get_tag_kv(ch)
            if k:
                t[k.lower()] = (v or "")
    node_tags[nid] = t

    if (t.get("highway","").lower() == "crossing") or ("crossing" in t):
        crossing_nodes.add(nid)

    hw = t.get("highway","").lower()
    if hw in SKIP_HW_NODES_FOR_INTER:
        skip_node_as_intersection.add(nid)
    if hw == "traffic_signals":
        traffic_signal_nodes.add(nid)
    elif hw == "stop":
        stop_nodes.add(nid)
    elif hw == "give_way":
        give_way_nodes.add(nid)

    if "traffic_sign" in t:
        traffic_sign_nodes[nid] = t["traffic_sign"]

ways = []
has_any_tag = False

for w in root.findall(".//way"):
    wid = w.attrib.get("id") or get_attr_any_ending(w, "id")
    node_ids, tags = [], {}

    for ch in list(w):
        lname = local(ch.tag).lower()
        if lname == "nd":
            ref = get_nd_ref(ch)
            if ref:
                node_ids.append(ref)
        elif lname == "tag":
            k, v = get_tag_kv(ch)
            if k:
                has_any_tag = True
                tags[k.lower()] = v or ""

    ways.append({"id": wid, "node_ids": node_ids, "tags": tags})

print(f"Ways total : {len(ways)} | Tags présents : {'OUI' if has_any_tag else 'NON'}")

# Stats types highway bruts
hw_raw = Counter((w["tags"].get("highway","").lower() for w in ways if "tags" in w))
print("Types highway (brut) :", dict(hw_raw.most_common(8)))

def is_way_included(tags):
    """Applique les filtres highway, service et access configurés en début de script.
    Retourne True si la voie est admissible pour le réseau routier construit.
    """
    h = (tags.get("highway") or "").lower()
    if h not in INCLUDE_HIGHWAYS:
        return False
    if h == "service":
        if (tags.get("service","").lower() or "") in BAD_SERVICE:
            return False
    if h in {"construction","proposed"}:
        return False
    if not KEEP_PRIVATE_ACCESS:
        if (tags.get("access","").lower() in {"no","private"}) and \
           (tags.get("bus","").lower() not in {"yes","designated"}) and \
           (tags.get("psv","").lower() not in {"yes","designated"}):
            return False
    return True

# Conserver la totalité des objets OSM, y compris les membres de multipolygones.
all_ways = ways

def recover_road_ways(source_ways, node_coords):
    """Conserver les suites de noeuds OSM consécutifs disponibles (>= 2).
    Ne jamais joindre deux noeuds séparés par une référence manquante.
    Une voie complète ou à une seule portion conserve son identifiant.
    Les portions supplémentaires ont un identifiant local distinct.
    Les objets OSM sources restent intacts pour les autres modules.
    """
    result = []
    stats = Counter()
    for w in source_ways:
        if not w['id'] or 'highway' not in w['tags'] or not is_way_included(w['tags']):
            continue
        stats['eligible'] += 1
        refs = w['node_ids']
        missing = sum(n not in node_coords for n in refs)
        if not missing:
            if len(refs) >= 2:
                result.append(w)
                stats['complete'] += 1
            else:
                stats['unusable'] += 1
            continue
        stats['incomplete'] += 1
        stats['missing_refs'] += missing
        portions, run = [], []
        for n in refs:
            if n in node_coords:
                run.append(n)
            else:
                if len(run) >= 2:
                    portions.append(run)
                run = []
        if len(run) >= 2:
            portions.append(run)
        if not portions:
            stats['unusable'] += 1
            continue
        stats['recovered'] += 1
        stats['portions'] += len(portions)
        for k, portion in enumerate(portions, 1):
            wid = str(w['id'])
            result.append(dict(w,
                id=wid if k == 1 else f'{wid}_part_{k}',
                node_ids=portion,
                source_way_id=wid,
                partial_way=True,
                source_node_count=len(refs),
                missing_node_count=missing,
                part_number=k,
                part_count=len(portions)))
    return result, stats

# Les voies incomplètes sont découpées en portions contiguës, non interpolées.
ways, road_recovery_stats = recover_road_ways(all_ways, nodes)
print('=== Couverture des voies routières OSM ===')
print(f"Voies éligibles : {road_recovery_stats['eligible']}")
print(f"Voies complètes : {road_recovery_stats['complete']}")
print(f"Voies incomplètes : {road_recovery_stats['incomplete']}")
print(f"Voies récupérées : {road_recovery_stats['recovered']}")
print(f"Portions récupérées : {road_recovery_stats['portions']}")
print(f"Voies non exploitables : {road_recovery_stats['unusable']}")
print(f"Références de noeuds manquantes : {road_recovery_stats['missing_refs']}")
if not ways:
    print('[WARN] Aucune portion routière exploitable ; les autres entités seront néanmoins traitées.')

print(f"Rues retenues (après filtre) : {len(ways)}")

hw_kept = Counter((w["tags"].get("highway","").lower() for w in ways))
print("Types highway (retenus) :", dict(hw_kept.most_common(8)))

node_to_wayids = defaultdict(set)
for w in ways:
    wid = w["id"]
    for nid in w["node_ids"]:
        node_to_wayids[nid].add(wid)

# ==============================
# Récup classes / props
# ==============================
# Résolution des termes du modèle : les variantes de noms acceptées facilitent
# la compatibilité avec plusieurs exports locaux de l'ontologie.
Streets         = require_class_any("Streets")
RoadSegment     = require_class_any("Road_segment", "RoadSegment")
Intersection    = require_class_any("Intersection")
RondAbout       = require_class_any("Roundabout")
Traffic_control = require_class_any("Traffic_control")
Traffic_light   = require_class_any("Traffic_light")
Traffic_signs   = require_class_any("Traffic_signs")

# Classes multiechelles
Neighborhood    = require_class_any("Neighborhood")
Municipalities  = require_class_any("Municipalities", "Municipality")
GranularityLevel = require_class_any("GranularityLevel")
UrbanEntity      = require_class_any("UrbanEntity")

# Les niveaux sont des INDIVIDUS de GranularityLevel dans l'ontologie
Micro_level = require_individual_any("Micro", "micro")
Meso_level  = require_individual_any("Meso", "meso")
Macro_level = require_individual_any("Macro", "macro")

try:
    GTFS_Stop = gtfs.Stops
    if not isinstance(GTFS_Stop, ThingClass):
        raise RuntimeError("Classe GTFS Stops introuvable")
except RuntimeError:
    GTFS_Stop = None

# Seuls les arrêts effectivement déclarés dans le fichier GTFS sont admissibles.
# Le fichier est volumineux : lecture XML en flux, sans dupliquer le graphe.
from urllib.parse import urljoin
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_STOP_IRI = "https://w3id.org/urbanmobility/gtfs#Stops"
_stop_iris = set()
_stack = []
for _action, _element in ET.iterparse(GTFS_PATH, events=("start", "end")):
    if _action == "start":
        _base = urljoin(_stack[-1][1] if _stack else __import__('pathlib').Path(GTFS_PATH).resolve().as_uri(), _element.get("{http://www.w3.org/XML/1998/namespace}base", ""))
        _stack.append((_element, _base))
        continue
    if len(_stack) == 2:
        _base = _stack[-1][1]
        _about = _element.get(_RDF + "about")
        if _about is not None and (_element.tag == "{" + _STOP_IRI.rsplit("#", 1)[0] + "#}Stops" or any(c.tag == _RDF + "type" and urljoin(_base, c.get(_RDF + "resource", "")) == _STOP_IRI for c in _element)):
            _stop_iris.add(urljoin(_base, _about))
        _stack[0][0].remove(_element)
        _element.clear()
    _stack.pop()
if not _stop_iris:
    raise RuntimeError("Aucun arrêt canonique trouvé dans le RDF GTFS")
def canonical_stops():
    """Filtre les instances GTFS Stops à partir des URI déclarées dans le RDF source."""
    return [s for s in GTFS_Stop.instances() if s.iri in _stop_iris] if GTFS_Stop else []

# Streets DPs
Nom_rue       = require_dataprop_any("Nom_rue")
Id_rue        = require_dataprop_any("Id_rue")
Longueur_dp   = require_dataprop_any("Longueur")
Surface_dp    = require_dataprop_any("Surface")
Largeur_dp    = require_dataprop_any("Largeur")
RoadType_dp   = require_dataprop_any("RoadType")
MaxSpeed_dp   = safe_require_dataprop_any("maxSpeed")
Nbr_lane_dp   = safe_require_dataprop_any("Nbr_lane")
coordBeg_dp   = require_dataprop_any("coordBegin")
coordEnd_dp   = require_dataprop_any("coordEnd")
Orient_dp     = require_dataprop_any("OrientationDeg")
Sinuos_dp     = require_dataprop_any("Sinuosity")
SinuositySeg_dp = require_dataprop_any("segmentSinuosity")
Turns_dp      = safe_require_dataprop_any("numberOfTurns")
PedXing_dp    = safe_require_dataprop_any("numberOfPedestrianCrossings")
Roundabouts_dp= safe_require_dataprop_any("numberOfRoundabouts")
PointsGPS_dp  = safe_require_dataprop_any("PointsGPS")
SlopeSeg_dp   = safe_require_dataprop_any("SlopeSegment", "penteSegment", "Slope_seg", "Slope")

# Courbure
CurvatureMean_dp  = safe_require_dataprop_any("curvaturemean","courbureMoyenne","CourbureMoyenne")
CurvatureMax_dp   = safe_require_dataprop_any("courburemax","CourbureMax","curvatureMax")
CurvatureTot_dp   = safe_require_dataprop_any("CurvatureTotal","courbureTotale","CourbureTotale")
CurvatureSeg_dp   = safe_require_dataprop_any("CurvatureSegment","courbureSegment","CourbureSegment")

# Road_segment DPs
Id_Segment_dp       = require_dataprop_any("Id_Segment","IdSegment","idSegment")
Longeursegment_dp   = require_dataprop_any("Longeursegment","LongueurSegment","Longueursegment","longueurSegment")
# On récupère la DP si elle existe, mais on NE L'UTILISE PAS.
LargeurSegment_dp   = safe_require_dataprop_any("LargeurSegment","largeurSegment")
ONEWAY_dp           = safe_require_dataprop_any("oneway","isOneway","OneWay","IsOneway")
DIR_dp              = safe_require_dataprop_any("Direction","direction","dir")
LanesFwd_dp         = safe_require_dataprop_any("LanesForward","lanesForward","lanes_forward")
LanesBwd_dp         = safe_require_dataprop_any("LanesBackward","lanesBackward","lanes_backward")

# Rond-point DPs
IdRondAbout_dp = safe_require_dataprop_any("IdRoundabout")
Nom_rondP_dp   = safe_require_dataprop_any("Nom_rondP")
LatitudeR_dp   = safe_require_dataprop_any("LatitudeR")
LongitudeR_dp  = safe_require_dataprop_any("LongitudeR")
Perimetre_dp   = safe_require_dataprop_any("Perimetre","Périmetre")
Rayon_dp       = safe_require_dataprop_any("Rayon")
# DataProperty pour le nombre de voies du rond-point (adapter le 1er nom au nom exact dans l'ontologie)
NbrVoieRbt_dp  = safe_require_dataprop_any("nbr_voies", "nbr_voie", "Nbr_voie", "NbrVoie", "NbrVoies", "nbr_voie_rbt")

# Intersection DPs
IdIntersection_dp = require_dataprop_any("IdIntersection")
LatitudeI_dp      = safe_require_dataprop_any("Latitude_I","LatitudeI")
LongitudeI_dp     = safe_require_dataprop_any("Longitude_I","LongitudeI")

# Traffic lights / signs DPs
Lat_light_dp = safe_require_dataprop_any("Latitude_Feu")
Lon_light_dp = safe_require_dataprop_any("Longitude_Feu")
Lat_sign_dp  = safe_require_dataprop_any("Latitude_pan")
Lon_sign_dp  = safe_require_dataprop_any("Longitude_pan")

# GTFS stop lat/lon
Stop_lat_dp = safe_require_dataprop_any("stop_lat","Latitude_Stop","LatitudeArret","latitude","lat")
Stop_lon_dp = safe_require_dataprop_any("stop_lon","Longitude_Stop","LongitudeArret","longitude","lon")

# Macro / Meso DPs
Nom_C_dp       = safe_require_dataprop_any("Nom_C")
Latitude_C_dp  = safe_require_dataprop_any("Latitude_C")
Longitude_C_dp = safe_require_dataprop_any("Longitude_C")
Nom_Q_dp       = safe_require_dataprop_any("Nom_Q")
Latitude_Q_dp  = safe_require_dataprop_any("Latitude_Q")
Longitude_Q_dp = safe_require_dataprop_any("Longitude_Q")

# ObjectProperties
HasSegment_op        = require_objprop_any("HasSegment","HasSegments","hasSegment","hasSegments")
IsPartOfStreet_op    = safe_require_objprop_any("IsPartOfStreet","isPartOfStreet","partOfStreet")
EquippedBy_seg_op    = require_objprop_any("EquippedBy")
#Equipped_by_inter_op = require_objprop_any("Equipped_by")
EquippedBy_rbt_op    = require_objprop_any("RoundaboutEquippedBy")

# Relations multiechelles définies dans Urban_infrastructure.rdf
HasGranularityLevel_op    = require_objprop_any("hasGranularityLevel")
LocatedInNeighborhood_op  = require_objprop_any("locatedInNeighborhood")
IsPartOfMunicipalities_op = require_objprop_any(
    "isPartOfMunicipalities", "isPartOfMunicipality"
)
ConnectedToIntersection_op = safe_require_objprop_any("connectedToIntersection")
AdjacentNeighborhood_op = safe_require_objprop_any("adjacentNeighborhoodTo")
AdjacentMunicipality_op = safe_require_objprop_any("adjacentMunicipalityTo")

sfTouches_op    = safe_require_objprop_any("sfTouches","geo:sfTouches","touches")
sfCrosses_op    = safe_require_objprop_any("sfCrosses","geo:sfCrosses","crosses")
sfIntersects_op = safe_require_objprop_any("sfIntersects","geo:sfIntersects","intersects")

# ============================================================
# Macro / Meso : chargement GeoJSON + instanciation
# ============================================================

# Caches de communes et de polygones pour les rattachements spatiaux ultérieurs.
MUNICIPALITY_BY_CODE = {}
MUNICIPALITY_SPATIAL = []   # [(shapely_geom, owl_individual)]
NEIGHBORHOOD_SPATIAL = []   # [(shapely_geom, owl_individual)]

def _load_geojson_features(path):
    """Lit un fichier GeoJSON FeatureCollection et retourne sa liste de features.
    Lève une erreur si le fichier manque ou si son type racine est incompatible.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Fichier multiechelle introuvable : {path}\n"
            "Exécutez d'abord 01_prepare_multiscale_zones.py "
            "ou adaptez MULTISCALE_DIR."
        )
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") != "FeatureCollection":
        raise RuntimeError(f"GeoJSON attendu (FeatureCollection) : {path}")
    return data.get("features") or []

def _set_label(ind, label):
    """Ajoute/remplace le libellé de l'individu lorsque le texte est renseigné."""
    if ind is None or not label:
        return
    try:
        ind.label = [str(label)]
    except Exception:
        pass

def _set_comment(ind, comment):
    """Ajoute/remplace le commentaire de l'individu pour documenter sa provenance."""
    if ind is None or not comment:
        return
    try:
        ind.comment = [str(comment)]
    except Exception:
        pass

def _assign_granularity(ind, level_ind):
    """Affecte un niveau de granularité nommé à un individu via hasGranularityLevel."""
    set_op_safe(
        HasGranularityLevel_op,
        ind,
        [level_ind],
        "hasGranularityLevel"
    )

def instantiate_macro_meso():
    """Instancie les communes (Macro) et les Neighborhoods (Meso) des GeoJSON.
    Construit des géométries, des identifiants et des caches spatiaux ; rattache
    les quartiers à leur commune par le code et crée les liens d'adjacence
    bidirectionnels seulement quand les polygones se touchent.
    """
    global MUNICIPALITY_BY_CODE, MUNICIPALITY_SPATIAL, NEIGHBORHOOD_SPATIAL

    MUNICIPALITY_BY_CODE = {}
    MUNICIPALITY_SPATIAL = []
    NEIGHBORHOOD_SPATIAL = []

    communes_features = _load_geojson_features(COMMUNES_GEOJSON_PATH)
    meso_features = _load_geojson_features(NEIGHBORHOODS_GEOJSON_PATH)

    print("=== Instanciation multiechelle Macro / Meso ===")

    # ------------------------------
    # MACRO : Municipalities
    # ------------------------------
    for feat in communes_features:
        props = feat.get("properties") or {}
        geom_json = feat.get("geometry")
        if not geom_json:
            continue

        code = str(props.get("code_insee") or "").strip()
        nom = str(props.get("nom") or code or "Municipality").strip()
        if not code:
            print(f"[WARN] Commune sans code INSEE ignorée : {nom}")
            continue

        geom = shapely_shape(geom_json)
        if geom.is_empty:
            continue

        # Préfixe MUNIC_ pour éviter les collisions avec un Neighborhood
        # qui porte le même toponyme que la commune.
        eid = sanitize_id(f"MUNIC_{code}_{nom}")
        muni = new_instance(Municipalities, eid)
        if muni is None:
            continue

        _set_label(muni, nom)
        set_dp_safe(Nom_C_dp, muni, [nom], "Nom_C")

        centre_lat = props.get("centre_lat")
        centre_lon = props.get("centre_lon")
        if centre_lat is None or centre_lon is None:
            c = geom.centroid
            centre_lon, centre_lat = c.x, c.y

        set_dp_safe(Latitude_C_dp, muni, [float(centre_lat)], "Latitude_C")
        set_dp_safe(Longitude_C_dp, muni, [float(centre_lon)], "Longitude_C")

        attach_geometry_wkt(muni, geom.wkt, "geom", make_default=True)
        _assign_granularity(muni, Macro_level)

        MUNICIPALITY_BY_CODE[code] = muni
        MUNICIPALITY_SPATIAL.append((geom, muni))

    # ------------------------------
    # MESO : Neighborhood
    # Les objets IGN "Lieu-dit habité" sont instanciés comme Neighborhood
    # au sens générique retenu dans votre modèle.
    # ------------------------------
    for feat in meso_features:
        props = feat.get("properties") or {}
        geom_json = feat.get("geometry")
        if not geom_json:
            continue

        meso_id = str(props.get("meso_id") or "").strip()
        nom = str(props.get("toponyme_meso") or meso_id or "Neighborhood").strip()
        nature = str(props.get("nature_meso") or "").strip()
        code = str(props.get("commune_code") or "").strip()

        geom = shapely_shape(geom_json)
        if geom.is_empty:
            continue

        if not meso_id:
            meso_id = sanitize_id(f"MESO_{code}_{nom}")

        neigh = new_instance(Neighborhood, sanitize_id(meso_id if meso_id.startswith("MESO_") else f"MESO_{meso_id}"))
        if neigh is None:
            continue

        _set_label(neigh, nom)
        _set_comment(
            neigh,
            f"Source: IGN BD TOPO; catégorie source: {nature or 'Zone d habitation'}"
        )
        set_dp_safe(Nom_Q_dp, neigh, [nom], "Nom_Q")

        c = geom.centroid
        set_dp_safe(Latitude_Q_dp, neigh, [float(c.y)], "Latitude_Q")
        set_dp_safe(Longitude_Q_dp, neigh, [float(c.x)], "Longitude_Q")

        attach_geometry_wkt(neigh, geom.wkt, "geom", make_default=True)
        _assign_granularity(neigh, Meso_level)

        parent_muni = MUNICIPALITY_BY_CODE.get(code)
        if parent_muni is not None:
            set_op_safe(
                IsPartOfMunicipalities_op,
                neigh,
                [parent_muni],
                "isPartOfMunicipalities"
            )
        else:
            print(
                f"[WARN] Municipality parent introuvable pour Neighborhood "
                f"{nom} (code {code})"
            )

        NEIGHBORHOOD_SPATIAL.append((geom, neigh))

    # ------------------------------------------------------------
    # Adjacence spatiale stricte Macro / Meso
    # ------------------------------------------------------------
    # Important : adjacentNeighborhoodTo et adjacentMunicipalityTo sont ici
    # interprétées comme relations topologiques (polygones qui se touchent).
    # On ne les utilise PAS pour représenter une simple connectivité routière.
    municipality_adj_pairs = 0
    neighborhood_adj_pairs = 0

    if AdjacentMunicipality_op is not None:
        for i in range(len(MUNICIPALITY_SPATIAL)):
            g1, a = MUNICIPALITY_SPATIAL[i]
            for j in range(i + 1, len(MUNICIPALITY_SPATIAL)):
                g2, b = MUNICIPALITY_SPATIAL[j]
                try:
                    if g1.touches(g2):
                        add_op_safe(AdjacentMunicipality_op, a, b, "adjacentMunicipalityTo")
                        add_op_safe(AdjacentMunicipality_op, b, a, "adjacentMunicipalityTo")
                        municipality_adj_pairs += 1
                except Exception:
                    pass

    if AdjacentNeighborhood_op is not None:
        for i in range(len(NEIGHBORHOOD_SPATIAL)):
            g1, a = NEIGHBORHOOD_SPATIAL[i]
            for j in range(i + 1, len(NEIGHBORHOOD_SPATIAL)):
                g2, b = NEIGHBORHOOD_SPATIAL[j]
                try:
                    if g1.touches(g2):
                        add_op_safe(AdjacentNeighborhood_op, a, b, "adjacentNeighborhoodTo")
                        add_op_safe(AdjacentNeighborhood_op, b, a, "adjacentNeighborhoodTo")
                        neighborhood_adj_pairs += 1
                except Exception:
                    pass

    print(f"Municipalities créées / mises à jour : {len(MUNICIPALITY_SPATIAL)}")
    print(f"Neighborhoods créés / mis à jour   : {len(NEIGHBORHOOD_SPATIAL)}")
    print(f"Paires de communes adjacentes       : {municipality_adj_pairs}")
    print(f"Paires de Neighborhood adjacents    : {neighborhood_adj_pairs}")
    if NEIGHBORHOOD_SPATIAL and neighborhood_adj_pairs == 0:
        print(
            "[INFO] Aucun Neighborhood IGN ne se touche géométriquement. "
            "C'est possible pour des lieux-dits habités séparés. "
            "Ne pas confondre adjacence spatiale et connectivité routière."
        )

def _owl_feature_geometry(ind):
    """Lit la géométrie GeoSPARQL d'un individu et retourne une géométrie Shapely."""
    if ind is None:
        return None
    try:
        geoms = []
        if isinstance(hasDefaultGeometry_op, ObjectPropertyClass):
            geoms = list(hasDefaultGeometry_op[ind])
        if not geoms and isinstance(hasGeometry_op, ObjectPropertyClass):
            geoms = list(hasGeometry_op[ind])
        for geom_ind in geoms:
            lit = g.value(URIRef(geom_ind.iri), URIRef(asWKT.iri))
            if lit:
                raw = str(lit).strip()
                # Compatible avec un éventuel préfixe CRS GeoSPARQL: <...> WKT
                if raw.startswith("<") and ">" in raw:
                    raw = raw.split(">", 1)[1].strip()
                return shapely_wkt.loads(raw)
    except Exception:
        pass
    return None

def _find_containing_neighborhood(geom):
    """
    Retourne le Neighborhood le plus spécifique contenant geom.
    Si plusieurs polygones contiennent la géométrie, on prend le plus petit.
    """
    if geom is None or geom.is_empty:
        return None, 0

    matches = []
    for neigh_geom, neigh in NEIGHBORHOOD_SPATIAL:
        try:
            ok = geom.within(neigh_geom)
            if (not STRICT_NEIGHBORHOOD_WITHIN) and (not ok):
                ok = geom.intersects(neigh_geom)
            if ok:
                matches.append((neigh_geom.area, neigh))
        except Exception:
            continue

    if not matches:
        return None, 0

    matches.sort(key=lambda x: x[0])
    return matches[0][1], len(matches)

def _all_instances_of_root(root_cls):
    """Retourne les instances d'une classe et de toutes ses sous-classes."""
    if root_cls is None:
        return set()
    out = set()
    try:
        classes = set(root_cls.descendants())
    except Exception:
        classes = {root_cls}
    classes.add(root_cls)
    for cls in classes:
        if not isinstance(cls, ThingClass):
            continue
        try:
            out.update(cls.instances())
        except Exception:
            pass
    return out

def _resolve_root_classes(names):
    """Résout les noms de classes racines existantes et déduplique les résultats."""
    roots = []
    seen = set()
    for nm in names:
        cls = safe_require_class_any(nm)
        if cls is not None and cls not in seen:
            roots.append(cls)
            seen.add(cls)
    return roots

def enforce_granularity_levels():
    """
    Garantit une assertion hasGranularityLevel pour toutes les UrbanEntity.

    Priorité : Macro > Meso > Micro.
    - Municipalities (et sous-classes) -> Macro
    - Neighborhood / AreaOfInterest / Industrial_Zone (et sous-classes) -> Meso
    - toutes les autres UrbanEntity -> Micro
    - GTFS Stop -> Micro même si la classe importée n'est pas sous UrbanEntity
    """
    macro_roots = _resolve_root_classes(MACRO_ROOT_CLASS_NAMES)
    meso_roots = _resolve_root_classes(MESO_ROOT_CLASS_NAMES)

    macro_inds = set()
    for cls in macro_roots:
        macro_inds.update(ind for ind in _all_instances_of_root(cls)
                          if is_urban_instance(ind))

    meso_inds = set()
    for cls in meso_roots:
        meso_inds.update(ind for ind in _all_instances_of_root(cls)
                         if is_urban_instance(ind))
    meso_inds.difference_update(macro_inds)

    urban_inds = {ind for ind in _all_instances_of_root(UrbanEntity)
                  if is_urban_instance(ind)}
    micro_inds = urban_inds - macro_inds - meso_inds

    # Les Stops GTFS peuvent être importés depuis une ontologie distincte et
    # ne pas être sous UrbanEntity : on les traite explicitement comme Micro.
    if GTFS_Stop is not None:
        try:
            micro_inds.update(canonical_stops())
        except Exception:
            pass

    for ind in macro_inds:
        _assign_granularity(ind, Macro_level)
    for ind in meso_inds:
        _assign_granularity(ind, Meso_level)
    for ind in micro_inds:
        _assign_granularity(ind, Micro_level)

    # Audit : toute UrbanEntity doit maintenant avoir exactement un niveau
    # explicite selon cette politique de classification.
    missing = []
    for ind in urban_inds:
        try:
            if not list(HasGranularityLevel_op[ind]):
                missing.append(ind)
        except Exception:
            missing.append(ind)

    print("=== Granularité explicite ===")
    print(f"Macro : {len(macro_inds)} instance(s)")
    print(f"Meso  : {len(meso_inds)} instance(s)")
    print(f"Micro : {len(micro_inds)} instance(s) (Stops GTFS inclus si disponibles)")
    if missing:
        print(f"[WARN] UrbanEntity sans hasGranularityLevel : {len(missing)}")
        for ind in missing[:20]:
            print(f"  - {getattr(ind, 'name', ind)}")
    else:
        print("Toutes les UrbanEntity ont un hasGranularityLevel explicite.")

def assign_micro_to_neighborhoods():
    """
    Ajoute locatedInNeighborhood à toutes les instances Micro compatibles
    avec le domaine actuel de cette propriété et possédant une géométrie.

    Le rattachement est strict : par défaut la géométrie doit être entièrement
    dans le polygone du Neighborhood, conformément à la modélisation
    locatedInNeighborhood subPropertyOf geo:sfWithin.
    """
    if not NEIGHBORHOOD_SPATIAL:
        print("[WARN] Aucun Neighborhood spatial : rattachement micro→meso sauté.")
        return

    locatable_roots = _resolve_root_classes(LOCATABLE_IN_NEIGHBORHOOD_ROOT_NAMES)
    candidates = set()
    class_of_candidate = {}
    for root in locatable_roots:
        inds = _all_instances_of_root(root)
        for ind in inds:
            if not is_urban_instance(ind):
                continue
            candidates.add(ind)
            class_of_candidate.setdefault(ind, root.name)

    total = linked = ambiguous = no_match = no_geometry = 0
    by_class = defaultdict(lambda: [0, 0, 0, 0])  # total, linked, no_zone, no_geom

    for ind in candidates:
        root_name = class_of_candidate.get(ind, "UrbanEntity")
        geom = _owl_feature_geometry(ind)
        if geom is None or geom.is_empty:
            no_geometry += 1
            by_class[root_name][3] += 1
            continue

        total += 1
        by_class[root_name][0] += 1

        neigh, n_matches = _find_containing_neighborhood(geom)
        if neigh is None:
            no_match += 1
            by_class[root_name][2] += 1
            continue

        set_op_safe(
            LocatedInNeighborhood_op,
            ind,
            [neigh],
            "locatedInNeighborhood"
        )
        linked += 1
        by_class[root_name][1] += 1
        if n_matches > 1:
            ambiguous += 1

    print("=== Rattachement Micro → Neighborhood ===")
    print(
        f"Entités géométriques testées={total} | liées={linked} | "
        f"sans Neighborhood={no_match} | sans géométrie={no_geometry} | "
        f"multi-match={ambiguous}"
    )
    for cls_name in sorted(by_class):
        ct, cl, cn, cg = by_class[cls_name]
        print(
            f"  - {cls_name}: testées={ct}, liées={cl}, "
            f"sans_zone={cn}, sans_geom={cg}"
        )

    if no_match:
        print(
            "[INFO] Des entités restent sans Neighborhood. C'est attendu si "
            "les zones IGN 'Lieu-dit habité' ne couvrent pas tout le territoire. "
            "Aucune affectation au plus proche n'est inventée."
        )

# Purge ciblée : ne jamais détruire des individus d'une autre ontologie
# (DRT_small, GTFS, geo, etc.) ni les individus manuels de Urban_Infrastructure.
if CLEAN_PURGE:
    print("Purge des anciennes instances générées dans Urban_Infrastructure...")
    generated_classes = (
        RoadSegment, Intersection, Streets, Geometry_cls, RondAbout,
        Traffic_light, Traffic_signs, Municipalities, Neighborhood,
    )
    if not args.no_extra_osm:
        generated_classes += tuple(c for c in (safe_require_class_any(n) for n in (
            'AreaOfInterest', 'Industrial_Zone', 'Building', 'School', 'Hospital',
            'Parking', 'Charging_station', 'Sidewalk', 'Obstacles', 'Road_markings',
            'Pedestrian_crossing', 'Arrow_markings', 'Bicycle_lane_marking', 'Parking_markings',
            'Sensor', 'Radar_sensor', 'Weather_sensor', 'Lidar_sensor')) if c is not None)
    to_destroy = set()
    for cls in generated_classes:
        for ind in list(cls.instances()):
            if is_script_generated(ind) and not (args.no_extra_osm and ind.name.startswith('OSMX_')):
                to_destroy.add(ind)
    with infrastructure:
        for ind in sorted(to_destroy, key=lambda x: x.iri):
            destroy_entity(ind)
    print(f"Instances de ce script supprimées : {len(to_destroy)}")

# Les géométries précédentes ont maintenant été purgées :
# on peut créer proprement les instances Macro/Meso.
with infrastructure:
    instantiate_macro_meso()

# ==============================
# Intersections (détection)
# ==============================
# Graphe topologique : chaque arête routière alimente les voisinages dans les
# deux sens pour détecter les intersections, indépendamment du sens de circulation.
node_neighbors = defaultdict(list)
node_waypairs  = defaultdict(set)

for w in ways:
    wid = w["id"]
    nds = w["node_ids"]
    for i in range(len(nds)-1):
        a, b = nds[i], nds[i+1]
        if a in nodes and b in nodes:
            node_neighbors[a].append((b, wid))
            node_neighbors[b].append((a, wid))
            node_waypairs[a].add(wid)
            node_waypairs[b].add(wid)

def bearing_deg_node(nid_from, nid_to):
    """Calcule l'azimut de deux nœuds OSM référencés dans nodes (en degrés)."""
    (lat1, lon1) = nodes[nid_from]
    (lat2, lon2) = nodes[nid_to]
    φ1, φ2 = math.radians(lat1), math.radians(lat2)
    Δλ = math.radians(lon2 - lon1)
    y = math.sin(Δλ) * math.cos(φ2)
    x = math.cos(φ1)*math.sin(φ2) - math.sin(φ1)*math.cos(φ2)*math.cos(Δλ)
    θ = math.degrees(math.atan2(y, x))
    return (θ + 360.0) % 360.0

def angle_between(a,b):
    """Retourne le plus petit angle absolu entre deux caps (0 à 180 degrés)."""
    d = abs(a-b) % 360.0
    return d if d <= 180.0 else 360.0 - d

def node_has_drivable(nid):
    """Teste si au moins une voie incidente au nœud est de type DRIVABLE."""
    wids = node_waypairs.get(nid, set())
    if not wids:
        return False
    for w in ways:
        if w["id"] in wids:
            if w["tags"].get("highway","").lower() in DRIVABLE:
                return True
    return False

def is_true_intersection(nid):
    """Détecte un nœud de branchement : degré >= 3, ou deux voies distinctes
    formant un angle inférieur à ALMOST_STRAIGHT_DEG.
    """
    neigh = node_neighbors.get(nid, [])
    deg = len(neigh)
    if deg >= 3:
        return True
    if deg < 2:
        return False
    (n1, w1), (n2, w2) = neigh[0], neigh[1]
    if w1 == w2:
        return False
    b1 = bearing_deg_node(nid, n1)
    b2 = bearing_deg_node(nid, n2)
    ang = angle_between(b1, b2)
    return ang < ALMOST_STRAIGHT_DEG

created_intersections = 0
kept_intersection_nids = []

with infrastructure:
    for nid in nodes.keys():
        if nid in SKIP_HW_NODES_FOR_INTER:
            continue
        if not is_true_intersection(nid):
            continue
        if not node_has_drivable(nid):
            continue

        lat, lon = nodes[nid]
        inter_eid = sanitize_id(f"OSM_node_{nid}")
        inter = new_instance(Intersection, inter_eid)
        _assign_granularity(inter, Micro_level)

        set_dp_safe(IdIntersection_dp, inter, [str(nid)], "IdIntersection")
        set_dp_safe(LatitudeI_dp,      inter, [float(lat)], "LatitudeI")
        set_dp_safe(LongitudeI_dp,     inter, [float(lon)], "LongitudeI")

        attach_geometry_wkt(inter, f"POINT ({lon} {lat})", "geom")

        created_intersections += 1
        kept_intersection_nids.append(nid)

print(f"Intersections créées (filtrées): {created_intersections}")

inter_by_nid = {}
for nid in kept_intersection_nids:
    try:
        inter_by_nid[nid] = infrastructure[sanitize_id(f"OSM_node_{nid}")]
    except KeyError:
        pass

# ==============================
# Helpers découpage inter→inter
# ==============================
def split_way_into_inter_segments(refs, inter_nids, nodes):
    """Découpe une chaîne de références OSM entre extrémités et intersections.
    Retourne une liste de dictionnaires chain/coords ; refuse toute référence
    de nœud manquante pour ne pas fabriquer de continuité.
    """
    if any(nid not in nodes for nid in refs):
        raise ValueError("Portion routière invalide : référence OSM manquante.")
    if len(refs) < 2:
        return []
    breaks = set([refs[0], refs[-1]]) | (set(refs) & set(inter_nids))
    out, i = [], 0
    while i < len(refs)-1:
        start = i
        j = i + 1
        while j < len(refs)-1 and refs[j] not in breaks:
            j += 1
        chain = refs[start:j+1]
        coords = [(nodes[n][0], nodes[n][1]) for n in chain]
        if len(coords) >= 2:
            out.append({"chain": chain, "coords": coords})
        i = j
    return out

def meters_xy(lat_ref, lat, lon):
    """Convertit lat/lon en coordonnées planes approximatives en mètres.
    lat_ref fixe le facteur cosinus de la longitude pour les calculs locaux.
    """
    R = 6371000.0
    x = math.radians(lon) * math.cos(math.radians(lat_ref)) * R
    y = math.radians(lat) * R
    return x, y

def nearest_edge_with_sign(point_latlon, coords, eps_m=0.01):
    """Projette un point (lat, lon) sur l'arête la plus proche d'une polyligne.
    Retourne (distance_m, indice d'arête, t dans [0,1], produit vectoriel signé)
    ou None si aucune arête exploitable. Le signe indique le côté de la ligne orientée.
    """
    (pl, pn) = point_latlon
    best = (float("inf"), None, None, None)

    for i in range(len(coords)-1):
        A = coords[i]
        B = coords[i+1]

        if haversine(A[0], A[1], B[0], B[1]) < eps_m:
            continue

        lat_ref = (A[0] + B[0]) / 2.0
        px, py = meters_xy(lat_ref, pl, pn)
        ax, ay = meters_xy(lat_ref, A[0], A[1])
        bx, by = meters_xy(lat_ref, B[0], B[1])

        vx, vy = bx - ax, by - ay
        wx, wy = px - ax, py - ay
        L2 = vx*vx + vy*vy
        if L2 == 0.0:
            continue

        t = max(0.0, min(1.0, (wx*vx + wy*vy) / L2))
        cx, cy = ax + t*vx, ay + t*vy
        dist = math.hypot(px - cx, py - cy)
        side_sign = (vx*(py - ay) - vy*(px - ax))

        if dist < best[0]:
            best = (dist, i, t, side_sign)

    return None if best[1] is None else best

def infer_direction_and_lanes(tags):
    """Direction OSM et nombre de voies : aucune valeur numérique inventée."""
    oneway_tag = str(tags.get('oneway', '')).lower()
    hwy = str(tags.get('highway', '')).lower()
    lf, lb, total = (_int_try(tags.get(k)) for k in ('lanes:forward', 'lanes:backward', 'lanes'))
    if oneway_tag in {'-1', 'reverse'}:
        return {'mode': 'oneway_rev', 'fwd': 0, 'bwd': lb if lb is not None else total}
    if oneway_tag in {'yes', 'true', '1'} or (not oneway_tag and (tags.get('junction') == 'roundabout' or hwy == 'motorway')):
        return {'mode': 'oneway_fwd', 'fwd': lf if lf is not None else total, 'bwd': 0}
    # Pour une voie bidirectionnelle, ne déduire une répartition que si le total
    # et l'autre sens sont explicites, et qu'aucune voie centrale n'est indiquée.
    if total is not None and not tags.get('lanes:both_ways'):
        if lf is None and lb is not None and total >= lb:
            lf = total - lb
        elif lb is None and lf is not None and total >= lf:
            lb = total - lf
    return {'mode': 'two_way', 'fwd': lf, 'bwd': lb}

# ==============================
# Streets + Segments + Roundabouts
# ==============================
# Les index sont remplis à la création des segments et utilisés pour relier
# leurs extrémités, leurs équipements et les arrêts GTFS.
created_streets = created_segments = created_roundabouts = 0
segments_by_node = defaultdict(list)
seg_end_nodes = {}
roundabout_circles = []
SEG_COORDS = {}
SEG_TO_OSM_NODES = {}

with infrastructure:
    for w in ways:
        wid   = w["id"]
        refs  = w["node_ids"]
        coords = [(nodes[n][0], nodes[n][1]) for n in refs if n in nodes]
        if len(coords) < 2:
            continue

        tags = w["tags"]

        # ========== Street ==========
        eid_street = sanitize_id(f"OSM_way_{wid}")
        street = new_instance(Streets, eid_street)
        _assign_granularity(street, Micro_level)

        name = (tags.get("name") if has_any_tag else None) or f"way_{wid}"
        set_dp_safe(Nom_rue, street, [name], "Nom_rue")
        set_dp_safe(Id_rue,  street, [str(wid)], "Id_rue")
        if w.get('partial_way'):
            _set_comment(street,
                f"Source OSM way {w['source_way_id']}; géométrie partielle : "
                f"portion {w['part_number']}/{w['part_count']}, "
                f"{len(refs)} noeuds consécutifs disponibles, "
                f"{w['missing_node_count']} références absentes sur {w['source_node_count']}.")

        L = polyline_length(coords)
        set_dp_safe(Longueur_dp, street, [float(L)], "Longueur")

        if has_any_tag:
            rt = tags.get("highway")
            if rt:
                set_dp_safe(RoadType_dp, street, [str(rt)], "RoadType")

            lanes_val = parse_lanes(tags)
            if (Nbr_lane_dp is not None) and (lanes_val is not None):
                set_dp_safe(Nbr_lane_dp, street, [int(lanes_val)], "Nbr_lane")

            # ✅ LARGEUR STRICTE OSM (pas d'estimation)
            width_val = extract_explicit_width(tags)
            if Largeur_dp is not None and width_val is not None:
                set_dp_safe(Largeur_dp, street, [float(width_val)], "Largeur")
                if Surface_dp is not None:
                    set_dp_safe(Surface_dp, street, [float(L * width_val)], "Surface")

            # maxspeed
            if MaxSpeed_dp is not None:
                vmax = parse_speed_kmh(tags.get("maxspeed"))
                if vmax is not None and math.isfinite(vmax) and vmax.is_integer():
                    set_dp_safe(MaxSpeed_dp, street, [int(vmax)], "maxSpeed")

        # begin/end/orientation/sinuosity
        lat_beg, lon_beg = coords[0]
        lat_end, lon_end = coords[-1]
        set_wkt_literal(street, coordBeg_dp, f"POINT ({lon_beg} {lat_beg})")
        set_wkt_literal(street, coordEnd_dp, f"POINT ({lon_end} {lat_end})")

        set_dp_safe(Orient_dp, street, [bearing_deg(lat_beg, lon_beg, lat_end, lon_end)], "OrientationDeg")
        d_straight = haversine(lat_beg, lon_beg, lat_end, lon_end)
        if d_straight > 0:
            set_dp_safe(Sinuos_dp, street, [float(L / d_straight)], "Sinuosity")

        # courbure rue
        _, k_stats, _ = curvature_series(coords)
        if CurvatureMean_dp is not None:
            set_dp_safe(CurvatureMean_dp, street, [float(k_stats["mean_abs"])], "curvaturemean")
        if CurvatureMax_dp  is not None:
            set_dp_safe(CurvatureMax_dp,  street, [float(k_stats["max_abs"])],  "courburemax")
        if CurvatureTot_dp  is not None:
            set_dp_safe(CurvatureTot_dp,  street, [float(k_stats["total_abs"])], "CurvatureTotal")

        if PointsGPS_dp is not None:
            pts_json = json.dumps([{"lat": lat, "lon": lon} for (lat, lon) in coords], ensure_ascii=False)
            set_dp_safe(PointsGPS_dp, street, [pts_json], "PointsGPS")

        wkt_line = "LINESTRING (" + ", ".join(f"{lon} {lat}" for (lat, lon) in coords) + ")"
        attach_geometry_wkt(street, wkt_line, "geom")

        if Turns_dp is not None:
            set_dp_safe(Turns_dp, street, [int(turn_count_from_coords(coords, threshold_deg=TURN_THRESHOLD_DEG))], "numberOfTurns")
        if PedXing_dp is not None:
            set_dp_safe(PedXing_dp, street, [int(sum(1 for nid in refs if nid in crossing_nodes))], "numberOfPedestrianCrossings")
        if Roundabouts_dp is not None:
            set_dp_safe(Roundabouts_dp, street, [1 if (tags.get("junction","").lower() == "roundabout") else 0], "numberOfRoundabouts")

        created_streets += 1

        # ========== Segments directionnels ==========
        chains = split_way_into_inter_segments(refs, kept_intersection_nids, nodes)
        dirinfo = infer_direction_and_lanes(tags)

        seg_counter = 1
        segments_created = []

        def make_seg(counter_value, name_suffix, coords_for_dir, direction_label,
                     lanes_fwd_val, lanes_bwd_val, oneway_bool, start_nid, end_nid):
            """Crée un segment directionnel de la rue courante, ses métriques et sa Geometry.
            Les paramètres définissent le sens, les voies et les nœuds de début/fin.
            Utilise aussi les variables de la voie courante (wid, chain, street).
            Met à jour les index de coordonnées/nœuds et les relations de connectivité.
            """
            seg_len = polyline_length(coords_for_dir)
            seg_name = sanitize_id(f"OSM_seg_{wid}_{counter_value}_{name_suffix}")
            seg = new_instance(RoadSegment, seg_name)
            _assign_granularity(seg, Micro_level)

            set_dp_safe(Id_Segment_dp,     seg, [f"{wid}_{counter_value}_{name_suffix}"], "Id_Segment")
            set_dp_safe(Longeursegment_dp, seg, [float(seg_len)], "LongueurSegment")

            # Géométrie
            wkt_seg = "LINESTRING (" + ", ".join(f"{lon} {lat}" for (lat, lon) in coords_for_dir) + ")"
            attach_geometry_wkt(seg, wkt_seg, "geom")

            # Cache coords
            SEG_COORDS[seg_name] = list(coords_for_dir)
            SEG_TO_OSM_NODES[seg] = set(chain)

            # Sinuosité segment
            if SinuositySeg_dp is not None:
                lat_b, lon_b = coords_for_dir[0]
                lat_e, lon_e = coords_for_dir[-1]
                d_st = haversine(lat_b, lon_b, lat_e, lon_e)
                sinu = float(seg_len / d_st) if d_st > 0 else 1.0
                set_dp_safe(SinuositySeg_dp, seg, [sinu], "SinuositySegment")

            # Courbure segment
            if CurvatureSeg_dp is not None:
                kappas, _, _ = curvature_series(coords_for_dir)
                k_seg = max((abs(k) for k in kappas), default=0.0)
                set_dp_safe(CurvatureSeg_dp, seg, [float(k_seg)], "CourbureSegment")

            # Part-of Street
            if IsPartOfStreet_op is not None and street is not None:
                try:
                    IsPartOfStreet_op[seg] = [street]
                    SEG_TO_STREET[seg] = street
                except Exception as e:
                    print(f"[WARN] IsPartOfStreet_op sur {getattr(seg,'name','?')}: {e}")

            # DPs directionnelles
            if ONEWAY_dp is not None:
                set_dp_safe(ONEWAY_dp, seg, [bool(oneway_bool)], "oneway")
            if DIR_dp is not None:
                set_dp_safe(DIR_dp, seg, [direction_label], "direction")
            if LanesFwd_dp is not None and lanes_fwd_val is not None:
                set_dp_safe(LanesFwd_dp, seg, [int(lanes_fwd_val)], "LanesForward")
            if LanesBwd_dp is not None and lanes_bwd_val is not None:
                set_dp_safe(LanesBwd_dp, seg, [int(lanes_bwd_val)], "LanesBackward")

            # Index topologique / extrémités
            segments_by_node[start_nid].append(seg)
            segments_by_node[end_nid].append(seg)
            seg_end_nodes[seg] = (start_nid, end_nid)

            # sfTouches seg↔inter aux extrémités
            if sfTouches_op is not None:
                for end_nid2 in (start_nid, end_nid):
                    inter = inter_by_nid.get(end_nid2)
                    if inter is not None:
                        # Relation métier de connectivité routière
                        add_op_safe(
                            ConnectedToIntersection_op,
                            seg,
                            inter,
                            "connectedToIntersection"
                        )
                        # On conserve aussi le triplet GeoSPARQL matérialisé,
                        # même si connectedToIntersection est une sous-propriété.
                        try:
                            if inter not in set(sfTouches_op[seg]):
                                sfTouches_op[seg].append(inter)
                        except Exception:
                            pass

            return seg

        # Une section bidirectionnelle produit deux individus (F et B) ; la géométrie
        # du sens inverse est ordonnée à l'envers du sens OSM.
        for seginfo in chains:
            chain       = seginfo["chain"]
            base_coords = seginfo["coords"]
            mode = dirinfo["mode"]
            idx = seg_counter

            # Les branches monodirectionnelles n'instancient que le sens autorisé par le tag.
            if mode == "oneway_fwd":
                seg = make_seg(idx, "F", base_coords, "FWD",
                               dirinfo["fwd"], 0, True, chain[0], chain[-1])
                segments_created.append(seg)
                created_segments += 1

            elif mode == "oneway_rev":
                rev_coords = list(reversed(base_coords))
                seg = make_seg(idx, "B", rev_coords, "BWD",
                               0, dirinfo["bwd"], True, chain[-1], chain[0])
                segments_created.append(seg)
                created_segments += 1

            else:
                segF = make_seg(idx, "F", base_coords, "FWD",
                                dirinfo["fwd"], dirinfo["bwd"], False, chain[0], chain[-1])
                segments_created.append(segF)
                created_segments += 1

                segB = make_seg(idx, "B", list(reversed(base_coords)), "BWD",
                                dirinfo["fwd"], dirinfo["bwd"], False, chain[-1], chain[0])
                segments_created.append(segB)
                created_segments += 1

            seg_counter += 1

        if segments_created and street is not None:
            try:
                HasSegment_op[street] = segments_created
            except Exception as e:
                print(f"[WARN] HasSegment_op sur {street}: {e}")

        # ========== Ronds-points ==========
        if tags.get("junction","").lower() == "roundabout":
            rb_eid = sanitize_id(f"RBT_way_{wid}")
            rb = new_instance(RondAbout, rb_eid)
            _assign_granularity(rb, Micro_level)

            set_dp_safe(IdRondAbout_dp, rb, [str(wid)], "IdRoundabout")
            if tags.get("name"):
                set_dp_safe(Nom_rondP_dp, rb, [str(tags["name"])], "Nom_rondP")

            # Nombre de voies du rond-point depuis OSM (lanes / lanes:*)
            if NbrVoieRbt_dp is not None:
                lanes_rbt = parse_lanes(tags)
                if lanes_rbt is not None:
                    set_dp_safe(NbrVoieRbt_dp, rb, [int(lanes_rbt)], "nbr_voies")

            if w.get('partial_way'):
                _set_comment(rb, f"Source OSM way {w['source_way_id']}; "
                    "géométrie partielle. Périmètre, rayon et centre non calculés.")
            else:
                perimetre = float(L)
                rayon = float(perimetre / (2.0 * math.pi)) if perimetre > 0 else 0.0
                set_dp_safe(Perimetre_dp, rb, [perimetre], "Perimetre")
                set_dp_safe(Rayon_dp, rb, [rayon], "Rayon")

                c = centroid_latlon(coords)
                if c:
                    set_dp_safe(LatitudeR_dp,  rb, [float(c[0])], "LatitudeR")
                    set_dp_safe(LongitudeR_dp, rb, [float(c[1])], "LongitudeR")
                    roundabout_circles.append((float(c[0]), float(c[1]), float(rayon)))

            try:
                attach_geometry_wkt(rb, wkt_line, "geom")
            except Exception:
                pass

            created_roundabouts += 1

print(f"Rues créées       : {created_streets}")
print(f"Segments créés    : {created_segments}")
print(f"Ronds-points créés: {created_roundabouts}")

# ==============================
# FIX continuité : Intersections techniques aux extrémités partagées
# ==============================
created_continuity_inters = 0
with infrastructure:
    for nid, segs in segments_by_node.items():
        if nid in inter_by_nid:
            continue
        if len(segs) >= 2 and nid in nodes:
            lat, lon = nodes[nid]
            inter_eid = sanitize_id(f"OSM_node_{nid}")
            inter = new_instance(Intersection, inter_eid)
            if inter is not None:
                _assign_granularity(inter, Micro_level)
                set_dp_safe(IdIntersection_dp, inter, [str(nid)], "IdIntersection")
                set_dp_safe(LatitudeI_dp,      inter, [float(lat)], "LatitudeI")
                set_dp_safe(LongitudeI_dp,     inter, [float(lon)], "LongitudeI")
                attach_geometry_wkt(inter, f"POINT ({lon} {lat})", "geom")

                inter_by_nid[nid] = inter
                kept_intersection_nids.append(nid)
                created_continuity_inters += 1

                if sfTouches_op is not None:
                    for seg in segs:
                        add_op_safe(
                            ConnectedToIntersection_op,
                            seg,
                            inter,
                            "connectedToIntersection"
                        )
                        try:
                            if inter not in set(sfTouches_op[seg]):
                                sfTouches_op[seg].append(inter)
                        except Exception:
                            pass

print(f"Intersections de continuité ajoutées : {created_continuity_inters}")

# ==============================
# Traffic_lights & Traffic_signs
# ==============================
created_lights = 0
with infrastructure:
    for nid in traffic_signal_nodes:
        if nid not in nodes:
            continue
        lat, lon = nodes[nid]
        tl = new_instance(Traffic_light, sanitize_id(f"TL_node_{nid}"))
        _assign_granularity(tl, Micro_level)
        set_dp_safe(Lat_light_dp, tl, [float(lat)], "Latitude_Feu")
        set_dp_safe(Lon_light_dp, tl, [float(lon)], "Longitude_Feu")
        if tl is not None:
            set_dp_safe(safe_require_dataprop_any('Id_Feux'), tl, [int(nid)], 'Id_Feux')
            orientation = node_tags[nid].get('traffic_signals:direction') or node_tags[nid].get('direction')
            if orientation:
                set_dp_safe(safe_require_dataprop_any('lightOrientation'), tl, [orientation], 'lightOrientation')
            attach_geometry_wkt(tl, f"POINT ({lon} {lat})", "geom")
            _set_comment(tl, f'Source: https://www.openstreetmap.org/node/{nid}')
            created_lights += 1

created_signs = 0
sign_nodes_all = set().union(stop_nodes, give_way_nodes, set(traffic_sign_nodes.keys()))
with infrastructure:
    for nid in sign_nodes_all:
        if nid not in nodes:
            continue
        lat, lon = nodes[nid]
        sg = new_instance(Traffic_signs, sanitize_id(f"OSM_sign_{nid}"))
        _assign_granularity(sg, Micro_level)
        set_dp_safe(Lat_sign_dp, sg, [float(lat)], "Latitude_pan")
        set_dp_safe(Lon_sign_dp, sg, [float(lon)], "Longitude_pan")
        if sg is not None:
            set_dp_safe(safe_require_dataprop_any('Id_pan'), sg, [int(nid)], 'Id_pan')
            tags = node_tags[nid]
            code = tags.get('traffic_sign')
            if code:
                set_dp_safe(safe_require_dataprop_any('signCode'), sg, [code], 'signCode')
            if tags.get('highway') in {'stop', 'give_way'}:
                set_dp_safe(safe_require_dataprop_any('Type_pan'), sg, [tags['highway']], 'Type_pan')
            if tags.get('direction'):
                set_dp_safe(safe_require_dataprop_any('signOrientation'), sg, [tags['direction']], 'signOrientation')
            attach_geometry_wkt(sg, f"POINT ({lon} {lat})", "geom")
            _set_comment(sg, f'Source: https://www.openstreetmap.org/node/{nid}')
            created_signs += 1

print(f"Feux créés        : {created_lights}")
print(f"Panneaux créés    : {created_signs}")
# Relations d'équipement pour les feux sur les nœuds du réseau.
# Les panneaux STOP / cédez-le-passage peuvent ne concerner qu'une approche ;
# sans direction explicite, aucun EquippedBy n'est ajouté automatiquement.
with infrastructure:
    has_traffic_control = safe_require_objprop_any('hasTrafficControl')
    for nid in traffic_signal_nodes:
        tl = infrastructure[sanitize_id(f'TL_node_{nid}')]
        if tl is None:
            continue
        inter = inter_by_nid.get(nid)
        if inter is not None:
            add_op_safe(has_traffic_control, inter, tl, 'hasTrafficControl')
    for nid in sign_nodes_all:
        sg = infrastructure[sanitize_id(f'OSM_sign_{nid}')]
        inter = inter_by_nid.get(nid)
        if sg is not None and inter is not None:
            add_op_safe(has_traffic_control, inter, sg, 'hasTrafficControl')

# ==============================
# Index géométriques (robuste)
# ==============================
def build_segment_index():
    """Construit une liste (coordonnées lat/lon, individu segment), en préférant
    le cache SEG_COORDS puis, si possible, la lecture de la géométrie WKT.
    """
    out = []
    for seg in RoadSegment.instances():
        if not is_urban_instance(seg):
            continue
        # 1) priorité au cache mémoire
        coords = SEG_COORDS.get(seg.name)
        if coords and len(coords) >= 2:
            out.append((coords, seg))
            continue

        # 2) fallback : lecture WKT via rdflib
        try:
            geoms = []
            if isinstance(hasDefaultGeometry_op, ObjectPropertyClass) and seg in hasDefaultGeometry_op:
                geoms = list(hasDefaultGeometry_op[seg])
            if not geoms and seg in hasGeometry_op:
                geoms = list(hasGeometry_op[seg])

            if geoms:
                wkt_lit = g.value(URIRef(geoms[0].iri), URIRef(asWKT.iri))
                if wkt_lit:
                    wkt = str(wkt_lit).strip()
                    if wkt.upper().startswith("LINESTRING"):
                        inside = wkt[wkt.find("(")+1 : wkt.rfind(")")]
                        pts = [p.strip() for p in inside.split(",") if p.strip()]
                        coords2 = []
                        for p in pts:
                            parts = p.split()
                            if len(parts) >= 2:
                                lon = float(parts[0])
                                lat = float(parts[1])
                                coords2.append((lat, lon))
                        if len(coords2) >= 2:
                            out.append((coords2, seg))
        except Exception:
            pass

    return out

segment_index = build_segment_index()
print("DEBUG segment_index length:", len(segment_index))
if not segment_index:
    print("DEBUG RoadSegment.instances():", sum(1 for s in RoadSegment.instances() if is_urban_instance(s)))

# ==============================
# sfCrosses
# ==============================
def point_segment_distance_m(lat, lon, A, B):
    """Calcule la distance minimale approximative en mètres d'un point à une arête."""
    lat_ref = (A[0] + B[0]) / 2.0
    px, py = meters_xy(lat_ref, lat,  lon)
    ax, ay = meters_xy(lat_ref, A[0], A[1])
    bx, by = meters_xy(lat_ref, B[0], B[1])
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    L2 = vx*vx + vy*vy
    if L2 == 0:
        return math.hypot(px-ax, py-ay)
    t = (wx*vx + wy*vy) / L2
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t*vx, ay + t*vy
    return math.hypot(px - cx, py - cy)

def point_polyline_distance_m(lat, lon, poly_coords):
    """Retourne la plus petite distance point-arête d'une polyligne, en mètres."""
    best = float("inf")
    for i in range(len(poly_coords)-1):
        d = point_segment_distance_m(lat, lon, poly_coords[i], poly_coords[i+1])
        if d < best:
            best = d
    return best

# Un point ne "crosses" pas une ligne selon les relations Simple Features.
# Les intersections intérieures éventuelles sont liées uniquement si le nœud OSM
# est partagé et si les géométries s'intersectent effectivement.
interior_links = 0
with infrastructure:
    for coords, seg in segment_index:
        line = ShapelyLineString([(lon, lat) for lat, lon in coords])
        for nid in SEG_TO_OSM_NODES.get(seg, ()):
            inter = inter_by_nid.get(nid)
            if inter is None or nid in seg_end_nodes.get(seg, ()) or nid not in nodes:
                continue
            lat, lon = nodes[nid]
            if line.intersects(ShapelyPoint(lon, lat)) and sfIntersects_op is not None:
                add_op_safe(sfIntersects_op, seg, inter, 'sfIntersects')
                interior_links += 1
print(f'Intersections intérieures exactes : {interior_links}')

# ==============================
# Stops → SNAP sur segments directionnels
# ==============================
# Géométrie observée et projetée restent distinctes : on ne remplace jamais
# le point GPS de référence par le calcul d'accrochage au réseau.
GTFS_PROJECTED_SEGMENTS = {}
GTFS_GEOMETRY_LINKS = []  # (stop, segment, point GPS, point snap, géométrie segment)


def insert_snap_vertices(coords, snaps):
    """Insérer les projections dans la ligne en conservant les sommets OSM.
    Les mêmes flottants sont sérialisés pour le point et la ligne : GEOS peut
    sinon refuser intersects sur un point interpolé à cause des arrondis.
    snaps = [(indice du sous-segment, t, (lat, lon)), ...].
    """
    by_edge = defaultdict(list)
    for i, t, pt in snaps:
        by_edge[i].append((t, pt))
    result = [coords[0]]
    for i in range(len(coords)-1):
        for _, pt in sorted(by_edge[i]):
            if pt != result[-1] and pt != coords[i+1]:
                result.append(pt)
        result.append(coords[i+1])
    return result


def _best_segment_projection(slat, slon):
    """Sélectionne une projection d'arrêt parmi les segments à moins de R_SEGMENT m.
    Le score pénalise le côté non conforme à RIGHT_HAND_TRAFFIC de 25 m ;
    les égalités sont départagées par l'IRI du segment. Retourne le tuple
    (score, segment, coords, indice, t, distance) ou None.
    """
    best = None
    for coords, seg in segment_index:
        d = point_polyline_distance_m(slat, slon, coords)
        if d > R_SEGMENT:
            continue
        res = nearest_edge_with_sign((slat, slon), coords)
        if res is None:
            continue
        d, i, t, side_sign = res
        if d > R_SEGMENT:
            continue
        is_right = side_sign is not None and side_sign < 0
        score = d + (25.0 if is_right != RIGHT_HAND_TRAFFIC else 0.0)
        # Départager de manière reproductible les égalités de score.
        candidate = (score, seg, coords, i, t, d)
        if best is None or (score, seg.iri) < (best[0], best[1].iri):
            best = candidate
    return best


def _geometry_assert(subject, prop, obj):
    # Même pour un sujet GTFS, écrire l'assertion dans le RDF urbain.
    """Ajoute un triplet objet RDF dans infrastructure, même si le sujet est GTFS."""
    with infrastructure:
        g.add((URIRef(subject.iri), URIRef(prop.iri), URIRef(obj.iri)))


def _check_gtfs_geometry_links(graph):
    """Contrôler les triplets et WKT du graphe réellement destiné à l'export."""
    hg = URIRef(hasGeometry_op.iri)
    hd = URIRef(hasDefaultGeometry_op.iri)
    inter = URIRef(sfIntersects_op.iri)
    wkt = URIRef(asWKT.iri)
    for stop, seg, observed, snap, line in GTFS_GEOMETRY_LINKS:
        st, rs, og, pg, lg = (URIRef(x.iri) for x in (stop, seg, observed, snap, line))
        expected = [(st, hg, og), (st, hd, og), (st, hg, pg), (rs, hg, lg), (lg, inter, pg)]
        if any(triple not in graph for triple in expected) or (st, hd, pg) in graph:
            raise RuntimeError(f"Assertion GTFS géométrique manquante/incorrecte : {stop.iri}")
        if any((rs, URIRef(p.iri), st) in graph or (st, URIRef(p.iri), rs) in graph
               for p in (sfIntersects_op, sfTouches_op) if p is not None):
            raise RuntimeError(f"Ancien lien topologique direct GTFS : {stop.iri}")
        values = [list(graph.objects(x, wkt)) for x in (og, pg, lg)]
        if any(len(v) != 1 or v[0].datatype != GEO_WKT for v in values):
            raise RuntimeError(f"WKT GTFS absent, multiple ou mal typé : {stop.iri}")
        real, point, road = [shapely_wkt.loads(str(v[0])) for v in values]
        if real.geom_type != 'Point' or point.geom_type != 'Point' or road.geom_type != 'LineString' or not road.intersects(point):
            raise RuntimeError(f"Intersection géométrique non vérifiée : {stop.iri}")
        if sfTouches_op is not None:
            touch = (lg, URIRef(sfTouches_op.iri), pg) in graph
            if touch != road.touches(point):
                raise RuntimeError(f"sfTouches incorrect : {stop.iri}")


if GTFS_Stop is not None and Stop_lat_dp is not None and Stop_lon_dp is not None:
    if sfIntersects_op is None or not isinstance(hasDefaultGeometry_op, ObjectPropertyClass):
        raise RuntimeError('GeoSPARQL sfIntersects / hasDefaultGeometry requis pour GTFS.')
    # D'abord choisir toutes les projections, puis modifier chaque ligne en une
    # seule passe ; les projections intermédiaires ne biaisent donc pas le choix suivant.
    print('GTFS : projection directionnelle et sfIntersects entre géométries.')
    pending = defaultdict(list)
    skipped_cnt = 0
    invalid_cnt = 0
    with infrastructure:
        for s in sorted(canonical_stops(), key=lambda x: x.iri):
            if not s.name.lower().startswith('stop_'):
                continue
            try:
                slat, slon = float(Stop_lat_dp[s][0]), float(Stop_lon_dp[s][0])
                if not (math.isfinite(slat) and math.isfinite(slon) and -90 <= slat <= 90 and -180 <= slon <= 180):
                    raise ValueError('Coordonnées hors limites')
            except Exception:
                invalid_cnt += 1
                continue
            observed = attach_geometry_wkt(s, f'POINT ({slon} {slat})', 'geom_stop', make_default=True)
            if observed is None:
                raise RuntimeError(f'Géométrie GPS absente : {s.iri}')
            _geometry_assert(s, hasGeometry_op, observed)
            _geometry_assert(s, hasDefaultGeometry_op, observed)
            _assign_granularity(s, Micro_level)
            best = _best_segment_projection(slat, slon)
            if best is None:
                skipped_cnt += 1
                continue
            _, seg, coords, i, t, dist = best
            A, B = coords[i], coords[i+1]
            pt = A if t == 0.0 else B if t == 1.0 else (A[0] + (B[0]-A[0])*t, A[1] + (B[1]-A[1])*t)
            pending[seg].append((i, t, pt, s, observed, dist))

        # Insérer tous les points d'un segment en une seule passe, sans changer
        # le choix directionnel des autres arrêts. Aucun découpage ici.
        touched_cnt = 0
        for coords, seg in segment_index:
            entries = pending.get(seg)
            if not entries:
                continue
            new_coords = insert_snap_vertices(coords, [(i,t,pt) for i,t,pt,*_ in entries])
            original = ShapelyLineString([(lon,lat) for lat,lon in coords])
            new_wkt = 'LINESTRING (' + ', '.join(f'{lon} {lat}' for lat,lon in new_coords) + ')'
            road = shapely_wkt.loads(new_wkt)
            # Le seuil ne sert PAS à déclarer intersects : seulement à vérifier
            # que l'insertion de sommets n'a pas déformé la ligne d'origine.
            if original.hausdorff_distance(road) > 1e-12:
                raise RuntimeError(f'Déformation inattendue du segment {seg.iri}')
            line_geom = attach_geometry_wkt(seg, new_wkt, 'geom', make_default=True)
            _geometry_assert(seg, hasGeometry_op, line_geom)
            SEG_COORDS[seg.name] = new_coords
            for i,t,(latp,lonp),stop,observed,dist in entries:
                snap_wkt = f'POINT ({lonp} {latp})'
                point = shapely_wkt.loads(snap_wkt)
                if not road.intersects(point):
                    raise RuntimeError(f'Projection non incidente après sérialisation : {stop.iri}')
                snap = attach_geometry_wkt(stop, snap_wkt, 'geom_snap', make_default=False)
                _geometry_assert(stop, hasGeometry_op, snap)
                _set_comment(snap, f'Projection calculée sur {seg.iri}; géométrie non observée, distance={dist:.3f} m')
                _geometry_assert(line_geom, sfIntersects_op, snap)
                if sfTouches_op is not None and road.touches(point):
                    _geometry_assert(line_geom, sfTouches_op, snap)
                    touched_cnt += 1
                GTFS_PROJECTED_SEGMENTS[stop] = seg
                GTFS_GEOMETRY_LINKS.append((stop, seg, observed, snap, line_geom))
        segment_index = [(SEG_COORDS.get(seg.name, coords), seg) for coords,seg in segment_index]
        _check_gtfs_geometry_links(g)
    print(f'GTFS : intersections géométriques={len(GTFS_GEOMETRY_LINKS)} | touches exactes={touched_cnt} | hors rayon={skipped_cnt} | GPS invalides={invalid_cnt}')
else:
    print('[INFO] Aucun GTFS Stop exploitable (classe ou coordonnées manquantes).')

# Extension des classes statiques OSM avant le rattachement aux Neighborhood.
# =====================================================================
# Extension OSM : zones, bâtiments, équipements, marquages et capteurs
# =====================================================================
from shapely.geometry import Polygon, MultiPolygon, MultiLineString
from shapely.ops import polygonize_full, unary_union, linemerge
from shapely.strtree import STRtree
from rdflib.namespace import RDFS as RDF_RDFS

# Classes supplémentaires possibles : elles doivent déjà exister dans le modèle ;
# aucun nouveau vocabulaire OWL n'est généré par ces règles de correspondance.
EXTRA_CLASSES = (
    'AreaOfInterest', 'Industrial_Zone', 'Building', 'School', 'Hospital',
    'Parking', 'Charging_station', 'Sidewalk', 'Obstacles', 'Road_markings',
    'Pedestrian_crossing', 'Arrow_markings', 'Bicycle_lane_marking',
    'Parking_markings', 'Sensor', 'Radar_sensor', 'Weather_sensor', 'Lidar_sensor',
)
MARKING_CLASSES = {'Road_markings', 'Pedestrian_crossing', 'Arrow_markings',
                   'Bicycle_lane_marking', 'Parking_markings'}
SENSOR_CLASSES = {'Sensor', 'Radar_sensor', 'Weather_sensor', 'Lidar_sensor'}
AOI_LANDUSE = {'commercial', 'retail', 'residential', 'education', 'recreation_ground'}
AOI_AMENITY = {'school', 'university', 'college', 'kindergarten', 'hospital', 'marketplace'}
AOI_LEISURE = {'park', 'sports_centre', 'stadium', 'recreation_ground'}
BARRIERS = {'bollard', 'block', 'gate', 'lift_gate', 'swing_gate', 'chain', 'cycle_barrier',
            'jersey_barrier', 'bus_trap', 'sump_buster', 'planter'}
POSITIVE_MARKINGS = {'yes', 'single', 'area'}


def osm_extra_rules(tags, kind):
    """Retourne des couples (classe, catégorie source), sans supposer de géométrie.
    Les valeurs technologiques sont des indices explicites facultatifs, pas une
    correspondance OSM standard universelle. Les candidats ambigus sont audités.
    """
    t = {k: str(v).strip().lower() for k, v in tags.items()}
    out = []
    building = t.get('building', '')
    is_building = building not in {'', 'no', 'construction', 'proposed', 'demolished', 'ruins', 'abandoned', 'roof'}
    amenity = t.get('amenity', '')
    landuse = t.get('landuse', '')
    leisure = t.get('leisure', '')
    highway = t.get('highway', '')
    if is_building:
        usage = t.get('building:use', '')
        # building=school/hospital décrit la vocation de construction, pas
        # nécessairement l'usage actuel. Ne spécialiser que si non contredit.
        specific = {'school': 'School', 'hospital': 'Hospital'}
        if usage:
            cls = specific.get(usage, 'Building')
        elif amenity in specific:
            cls = specific[amenity]
        elif not amenity and t.get('disused') != 'yes' and t.get('abandoned') != 'yes':
            cls = specific.get(building, 'Building')
        else:
            cls = 'Building'
        out.append((cls, 'building=' + building))
    # Un bâtiment n'est pas assimilé à l'ensemble du site fonctionnel.
    if not is_building and kind != 'node':
        if landuse == 'industrial':
            out.append(('Industrial_Zone', 'landuse=industrial'))
        elif amenity in AOI_AMENITY:
            out.append(('AreaOfInterest', 'amenity=' + amenity))
        elif landuse in AOI_LANDUSE:
            out.append(('AreaOfInterest', 'landuse=' + landuse))
        elif leisure in AOI_LEISURE:
            out.append(('AreaOfInterest', 'leisure=' + leisure))
    if amenity in {'parking', 'parking_space'} and t.get('parking_space') != 'charging':
        out.append(('Parking', 'amenity=' + amenity))
    if amenity == 'charging_station':
        out.append(('Charging_station', 'amenity=charging_station'))
    if highway == 'footway' and t.get('footway') == 'sidewalk' and kind != 'node':
        out.append(('Sidewalk', 'footway=sidewalk'))
    if t.get('barrier') in BARRIERS:
        out.append(('Obstacles', 'barrier=' + t['barrier']))

    pedestrian = highway == 'crossing' or (highway in {'footway', 'path'} and
                 (t.get('footway') == 'crossing' or t.get('path') == 'crossing'))
    marking = t.get('road_marking', '')
    cm = t.get('crossing:markings', t.get('crossing:marking', ''))
    zebra = cm == 'zebra' or cm.startswith('zebra:') or (
        not cm and (t.get('crossing_ref') == 'zebra' or t.get('crossing') == 'zebra'))
    if pedestrian and zebra and t.get('crossing') != 'unmarked' and t.get('foot') != 'no':
        out.append(('Pedestrian_crossing', 'crossing:markings=zebra'))
    elif marking == 'arrow':
        out.append(('Arrow_markings', 'road_marking=arrow'))
    elif marking == 'symbol' and t.get('symbol') == 'bicycle':
        out.append(('Bicycle_lane_marking', 'road_marking=symbol;symbol=bicycle'))
    elif marking not in {'', 'no', 'none', 'yes', 'unknown'}:
        out.append(('Road_markings', 'road_marking=' + marking))
    elif pedestrian and (cm in {'yes', 'ladder', 'lines', 'dots', 'pictograms', 'surface', 'dashes'} or
                          (not cm and t.get('crossing') == 'marked')):
        out.append(('Road_markings', 'crossing:markings=' + (cm or 'marked')))
    if amenity in {'parking', 'parking_space'} and t.get('markings') in POSITIVE_MARKINGS:
        out = [(c, v) for c, v in out if c != 'Road_markings']
        out.append(('Parking_markings', 'markings=' + t['markings']))

    station = t.get('man_made') == 'monitoring_station'
    traffic = (station and t.get('monitoring:traffic') == 'yes') or highway == 'speed_camera'
    if station and t.get('monitoring:weather') == 'yes':
        out.append(('Weather_sensor', 'monitoring:weather=yes'))
    if traffic:
        tech = next((t[k] for k in ('sensor:type', 'monitoring:technology', 'technology') if t.get(k)), '')
        cls = {'radar': 'Radar_sensor', 'lidar': 'Lidar_sensor'}.get(tech, 'Sensor')
        # Une station multifonction = un individu par rôle seulement si les rôles
        # sont distincts dans la source ; ici priorité au type météo, sinon trafic.
        if not any(c == 'Weather_sensor' for c, _ in out):
            out.append((cls, ('highway=speed_camera' if highway == 'speed_camera' else 'monitoring:traffic=yes') +
                        (';technology=' + tech if tech else '')))
    return out


def osm_way_line(refs, node_coords):
    """Ne jamais raccorder artificiellement des nœuds manquants."""
    if len(refs) < 2 or any(n not in node_coords for n in refs):
        return None
    line = ShapelyLineString([(node_coords[n][1], node_coords[n][0]) for n in refs])
    return line if not line.is_empty and line.length > 0 else None


def osm_polygon_from_members(outer_refs, inner_refs, ways_by_id, node_coords):
    """Multipolygones OSM : fermeture des anneaux par leurs extrémités, trous conservés.
    Pas de réparation automatique d'une relation incomplète ou invalide.
    """
    def rings(ids):
        """Construit des anneaux fermés à partir des ways membres ou retourne None
        si des segments manquent, pendent ou forment une géométrie invalide.
        """
        if not ids:
            return []
        lines = []
        for wid in ids:
            w = ways_by_id.get(wid)
            line = osm_way_line(w['node_ids'], node_coords) if w else None
            if line is None:
                return None
            lines.append(line)
        polys, cuts, dangles, invalid = polygonize_full(lines)
        if not (cuts.is_empty and dangles.is_empty and invalid.is_empty):
            return None
        # polygonize peut produire des faces imbriquées ; conserver les anneaux
        # extérieurs uniquement à ce stade. Les trous viennent des membres inner.
        result = [Polygon(p.exterior) for p in polys.geoms]
        return result if all(p.is_valid and p.area > 0 for p in result) else None
    outers, inners = rings(outer_refs), rings(inner_refs)
    if not outers or inners is None:
        return None
    holes = [[] for _ in outers]
    for inner in inners:
        candidates = [i for i, outer in enumerate(outers) if outer.contains(inner)]
        if not candidates:
            return None
        i = min(candidates, key=lambda j: outers[j].area)
        holes[i].append(list(inner.exterior.coords))
    parts = [Polygon(p.exterior.coords, holes[i]) for i, p in enumerate(outers)]
    geom = parts[0] if len(parts) == 1 else MultiPolygon(parts)
    return geom if geom.is_valid and not geom.is_empty and geom.area > 0 else None


def osm_extra_geometry(kind, obj, cls, ways_by_id, node_coords):
    """Construit la géométrie Shapely compatible avec le type OSM et la classe OWL.
    Utilise les points, lignes, polygones fermés ou multipolygones disponibles.
    Retourne None lorsque les données ne permettent pas la géométrie attendue.
    """
    tags = obj['tags']
    polygon_required = cls in {'AreaOfInterest', 'Industrial_Zone', 'Building', 'School', 'Hospital'}
    if kind == 'node':
        if polygon_required or obj['id'] not in node_coords:
            return None
        lat, lon = node_coords[obj['id']]
        return ShapelyPoint(lon, lat)
    if kind == 'relation':
        if tags.get('type') != 'multipolygon':
            return None
        return osm_polygon_from_members(obj['outer'], obj['inner'], ways_by_id, node_coords)
    line = osm_way_line(obj['node_ids'], node_coords)
    if line is None:
        return None
    closed = obj['node_ids'][0] == obj['node_ids'][-1] and len(obj['node_ids']) >= 4
    area = polygon_required or cls in {'Parking', 'Charging_station'} or tags.get('area') == 'yes'
    if area and closed and tags.get('area') != 'no':
        poly = Polygon(line.coords)
        if poly.is_valid and poly.area > 0:
            return poly
        return None
    if polygon_required or tags.get('area') == 'yes':
        return None
    # Un parking ouvert n'est pas une surface fiable ; station linéaire idem.
    if cls in {'Parking', 'Charging_station'}:
        return None
    return line if line.is_valid else None


def osm_extra_relations(osm_root):
    """Relations multipolygon et membres explicites. Les relations imbriquées
    ou rôles non reconnus sont signalés et ignorés (pas de polygone inventé)."""
    for rel in osm_root.findall('./relation'):
        tags = {}
        for child in rel.findall('tag'):
            k, v = get_tag_kv(child)
            if k:
                tags[k.lower()] = v or ''
        if tags.get('type') != 'multipolygon':
            continue
        rid = rel.get('id')
        if not rid:
            continue
        outer, inner = [], []
        complete = True
        for m in rel.findall('member'):
            role = m.get('role', '')
            if m.get('type') != 'way' or role not in {'outer', 'inner', ''} or not m.get('ref'):
                complete = False
                break
            (inner if role == 'inner' else outer).append(m.get('ref'))
        yield {'id': rid, 'tags': tags, 'outer': outer, 'inner': inner, 'complete': complete}


def instantiate_extra_osm():
    """Instanciation stricte d'après les classes déjà présentes dans le RDF."""
    # Le module réutilise tous les objets OSM (pas seulement les voies routières)
    # et les géométries de segments calculées pour établir des liens vérifiés.
    counts, skipped, hints, links = Counter(), Counter(), Counter(), Counter()
    classes = {name: safe_require_class_any(name) for name in EXTRA_CLASSES}
    dp_cache = {name: safe_require_dataprop_any(name) for name in (
        'Nom_poi', 'Category_poi', 'IdSecteur', 'NomSecteur', 'activityType',
        'NomBat', 'AdressBat', 'TypeBat', 'Nom_zon', 'Nom_rech', 'TypeObs',
        'IdMarquage', 'Typemarquage', 'ID_Capteur', 'Type_Capt')}
    way_map = {w['id']: w for w in all_ways if w['id']}
    # Index des segments directionnels existants ; les deux sens sont conservés.
    seg_geoms, seg_inds = [], []
    for coords, seg in segment_index:
        line = ShapelyLineString([(lon, lat) for lat, lon in coords])
        if line.is_valid and line.length > 0:
            seg_geoms.append(line)
            seg_inds.append(seg)
    seg_tree = STRtree(seg_geoms) if seg_geoms else None
    linked_marking = safe_require_objprop_any('LocatedOnStreet')
    blocks = safe_require_objprop_any('Blocks')
    sensor_op = safe_require_objprop_any('hasSensor')
    # Suppression de doublons relation/way et passage piéton node/way :
    # uniquement pour la même classe et une géométrie cohérente.
    covered_members = defaultdict(list)
    crossing_way_nodes = set()
    seen = set()

    def dp(ind, name, value):
        """Écrit une propriété de données connue via le cache, si la valeur est renseignée."""
        if value is not None and value != '':
            set_dp_safe(dp_cache.get(name), ind, [value], name)

    def materialize(kind, obj, cls, category, geom):
        """Crée un individu OSMX, ses annotations, sa géométrie et les liens justifiés.
        L'IRI encode classe, type OSM et identifiant source. Retourne True si un
        individu a été matérialisé, sinon False ; actualise les compteurs d'audit.
        """
        if classes.get(cls) is None:
            skipped['classe absente: ' + cls] += 1
            return False
        oid, tags = obj['id'], obj['tags']
        # URI unique, stable, même si les IDs numériques OSM se recoupent entre types.
        eid = sanitize_id(f'OSMX_{cls}_{kind}_{oid}')
        if eid in seen:
            return False
        ind = new_instance(classes[cls], eid)
        if ind is None:
            skipped['création impossible: ' + cls] += 1
            return False
        seen.add(eid)
        _set_label(ind, tags.get('name') or eid)
        # Provenance via annotations existantes, sans nouvelle propriété OWL.
        geom_note = ('; géométrie = support cartographié OSM, pas nécessairement les contours de peinture'
                     if cls in MARKING_CLASSES else '')
        _set_comment(ind, 'Source: https://www.openstreetmap.org/' + kind + '/' + str(oid) +
                     '; règle: ' + category + geom_note + '; tags OSM: ' + json.dumps(tags, ensure_ascii=False, sort_keys=True))
        attach_geometry_wkt(ind, geom.wkt)
        _assign_granularity(ind, Meso_level if cls in {'AreaOfInterest', 'Industrial_Zone'} else Micro_level)
        name = tags.get('name')
        # IDs locaux stables et séparés par type OSM ; la source brute est dans l'IRI.
        try:
            raw = int(oid)
            numeric_id = (2 * abs(raw) + (raw < 0)) * 3 + {'node': 0, 'way': 1, 'relation': 2}[kind]
        except (ValueError, TypeError):
            numeric_id = None
        if cls == 'AreaOfInterest':
            dp(ind, 'Nom_poi', name)
            dp(ind, 'Category_poi', category)
        elif cls == 'Industrial_Zone':
            dp(ind, 'NomSecteur', name)
            dp(ind, 'IdSecteur', numeric_id)
            dp(ind, 'activityType', tags.get('industrial') or tags.get('industry'))
        elif cls in {'Building', 'School', 'Hospital'}:
            dp(ind, 'NomBat', name)
            dp(ind, 'TypeBat', tags.get('building'))
            addr = tags.get('addr:full') or ', '.join(filter(None, [
                ' '.join(filter(None, [tags.get('addr:housenumber'), tags.get('addr:street') or tags.get('addr:place')])),
                ' '.join(filter(None, [tags.get('addr:postcode'), tags.get('addr:city')]))]))
            dp(ind, 'AdressBat', addr)
        elif cls == 'Parking':
            dp(ind, 'Nom_zon', name)
        elif cls == 'Charging_station':
            dp(ind, 'Nom_rech', name)
        elif cls == 'Obstacles':
            dp(ind, 'TypeObs', tags.get('barrier'))
        elif cls in MARKING_CLASSES:
            dp(ind, 'IdMarquage', numeric_id)
            dp(ind, 'Typemarquage', category)
        elif cls in SENSOR_CLASSES:
            dp(ind, 'ID_Capteur', numeric_id)
            dp(ind, 'Type_Capt', category)
        # Relations fonctionnelles prudentes : seulement un lien de marquage
        # sur un segment réellement intersecté ET appuyé par un nœud OSM partagé.
        # Une ligne distincte (flèche hors axe, trottoir, parking) reste sans lien
        # fonctionnel plutôt que d'inventer une association au segment le plus proche.
        if seg_tree is not None and cls in MARKING_CLASSES and kind in {'node', 'way'}:
            obj_refs = {oid} if kind == 'node' else set(obj['node_ids'])
            for i in seg_tree.query(geom, predicate='intersects'):
                seg = seg_inds[int(i)]
                if obj_refs.intersection(SEG_TO_OSM_NODES.get(seg, ())):
                    add_op_safe(linked_marking, ind, seg, 'LocatedOnStreet')
                    links['LocatedOnStreet'] += 1
        # Un obstacle peut ralentir sans bloquer ; Blocks seulement pour un bloc
        # fixe ou une borne fixe, sur un nœud de la chaussée, sans accès motorisé explicite.
        if seg_tree is not None and cls == 'Obstacles' and kind == 'node':
            fixed = tags.get('barrier') == 'block' or (tags.get('barrier') == 'bollard' and tags.get('bollard') == 'fixed')
            prohibited = tags.get('motor_vehicle') == 'no' or (tags.get('access') == 'no' and not tags.get('motor_vehicle'))
            exceptions = any(k in tags and tags[k] not in {'no', 'private'} for k in ('motorcar', 'bus', 'psv', 'emergency', 'vehicle', 'motor_vehicle'))
            if fixed and prohibited and not exceptions:
                for i in seg_tree.query(geom, predicate='intersects'):
                    seg = seg_inds[int(i)]
                    if oid in SEG_TO_OSM_NODES.get(seg, ()):
                        add_op_safe(blocks, ind, seg, 'Blocks')
                        links['Blocks'] += 1
        if cls in SENSOR_CLASSES and kind == 'node' and oid in inter_by_nid:
            add_op_safe(sensor_op, inter_by_nid[oid], ind, 'hasSensor')
            links['hasSensor'] += 1
        counts[cls] += 1
        return True

    def process(kind, obj):
        """Traite un objet OSM : filtrage, classification, géométrie et déduplication.
        Les candidats non matérialisables sont comptabilisés pour le diagnostic.
        """
        tags = obj['tags']
        if tags.get('disused') == 'yes' or tags.get('abandoned') == 'yes':
            skipped['objet déclaré désaffecté'] += 1
            return
        if kind == 'node' and (tags.get('amenity') in AOI_AMENITY or tags.get('landuse') in AOI_LANDUSE or tags.get('landuse') == 'industrial'):
            hints['zone indiquée par un point (pas de surface)'] += 1
        if kind == 'way' and tags.get('highway') in INCLUDE_HIGHWAYS:
            if any(k.startswith('turn:lanes') for k in tags):
                hints['turn:lanes sans position de flèche'] += 1
            if any(k.startswith('cycleway') and v in {'lane', 'opposite_lane', 'shared_lane'} for k, v in tags.items()):
                hints['bande cyclable sans géométrie de marquage'] += 1
            if any(k.startswith('parking:') and k.endswith(':markings') and v in POSITIVE_MARKINGS for k, v in tags.items()):
                hints['marquage parking sans géométrie indépendante'] += 1
            if any(k in {'sidewalk', 'sidewalk:left', 'sidewalk:right', 'sidewalk:both'} and v in {'yes', 'left', 'right', 'both'} for k, v in tags.items()):
                hints['trottoir sans géométrie indépendante'] += 1
        for cls, category in osm_extra_rules(tags, kind):
            if kind == 'relation' and not obj['complete']:
                skipped[cls + ': relation incomplète'] += 1
                continue
            geom = osm_extra_geometry(kind, obj, cls, way_map, nodes)
            if geom is None or geom.is_empty or not geom.is_valid:
                skipped[cls + ': géométrie absente/invalide'] += 1
                continue
            if kind == 'way' and any(c == cls and parent.equals(geom) for c, parent in covered_members[obj['id']]):
                skipped[cls + ': doublon exact relation/way'] += 1
                continue
            if kind == 'node' and cls == 'Pedestrian_crossing' and obj['id'] in crossing_way_nodes:
                skipped[cls + ': nœud déjà représenté par way zébré'] += 1
                continue
            if materialize(kind, obj, cls, category, geom):
                if kind == 'relation':
                    for wid in obj['outer']:
                        covered_members[wid].append((cls, geom))
                if kind == 'way' and cls == 'Pedestrian_crossing':
                    crossing_way_nodes.update(obj['node_ids'])

    for obj in osm_extra_relations(root):
        process('relation', obj)
    for obj in all_ways:
        if obj['id']:
            process('way', obj)
    for nid, tags in node_tags.items():
        if nid and tags:
            process('node', {'id': nid, 'tags': tags})
    print('=== Nouvelles classes OSM : bilan des instances ===')
    for cls in EXTRA_CLASSES:
        print(f'  {cls}: {counts[cls]}')
    for title, counter in [('Relations', links), ('Objets non instanciés', skipped), ('Indices à géométrie insuffisante', hints)]:
        print('--- ' + title + ' ---')
        for label, count in sorted(counter.items()):
            print(f'  {label}: {count}')
    print('Total des nouvelles instances (hors Geometry):', sum(counts.values()))
    return counts


EXTRA_OSM_COUNTS = Counter()
if not args.no_extra_osm:
    with infrastructure:
        EXTRA_OSM_COUNTS = instantiate_extra_osm()
        sf_within = safe_require_objprop_any('sfWithin')
        for cname in ('AreaOfInterest', 'Industrial_Zone'):
            cls = safe_require_class_any(cname)
            for ind in _all_instances_of_root(cls):
                if not is_urban_instance(ind) or not ind.name.startswith('OSMX_'):
                    continue
                geom = _owl_feature_geometry(ind)
                if geom is None:
                    continue
                for muni_geom, muni in MUNICIPALITY_SPATIAL:
                    if geom.within(muni_geom):
                        add_op_safe(sf_within, ind, muni, 'sfWithin')
                neigh, _ = _find_containing_neighborhood(geom)
                if neigh is not None and STRICT_NEIGHBORHOOD_WITHIN:
                    add_op_safe(sf_within, ind, neigh, 'sfWithin')

# ==============================
# Finalisation multiechelle
# ==============================
# 1) On garantit hasGranularityLevel pour TOUTES les UrbanEntity
#    (y compris les instances qui existaient déjà dans les ontologies chargées).
# 2) On rattache spatialement au Neighborhood les entités Micro compatibles
#    avec le domaine de locatedInNeighborhood et possédant une géométrie.
with infrastructure:
    enforce_granularity_levels()
    assign_micro_to_neighborhoods()

# ==============================
# Sauvegarde
# ==============================
# Sauvegarde atomique dans le fichier de sortie Urban_Infrastructure_instances.rdf.
# On n'appelle jamais .save() sur les autres ontologies.
import tempfile
_tmp_path = None
try:
    # Le test à blanc quitte avant la création du fichier RDF temporaire.
    if args.dry_run:
        print("Mode test : aucune sauvegarde")
        raise SystemExit(0)
    _folder = os.path.dirname(os.path.abspath(OUTPUT_PATH))
    os.makedirs(_folder, exist_ok=True)
    _fd, _tmp_path = tempfile.mkstemp(prefix=".urban_infra_", suffix=".rdf", dir=_folder)
    os.close(_fd)
    infrastructure.save(file=_tmp_path, format="rdfxml")
    if not os.path.getsize(_tmp_path):
        raise RuntimeError("La sérialisation RDF/XML a produit un fichier vide.")

    # Vérifier AVANT de remplacer le fichier existant que l'importation
    # est effectivement présente dans le RDF/XML sérialisé.
    from rdflib import Graph as RDFGraph
    from rdflib.namespace import OWL as RDF_OWL
    _verification = RDFGraph()
    _verification.parse(_tmp_path, format="xml")
    if GTFS_GEOMETRY_LINKS:
        _check_gtfs_geometry_links(_verification)
        print(f"Validation RDF GTFS : {len(GTFS_GEOMETRY_LINKS)} liens géométriques contrôlés.")
    _urban_iri = str(infrastructure.base_iri).rstrip("#")
    _imports = {
        str(obj)
        for subj, obj in _verification.subject_objects(RDF_OWL.imports)
        if str(subj).rstrip("#") == _urban_iri
    }
    _expected_geo_iri = str(geo.base_iri).rstrip("#")
    if not any(iri.rstrip("#") == _expected_geo_iri for iri in _imports):
        raise RuntimeError(
            "Import GeoSPARQL ABSENT du RDF/XML généré. "
            f"Attendu : {_expected_geo_iri} ; trouvés : {sorted(_imports)}. "
            "Le fichier existant n'a pas été remplacé."
        )
    print(f"✓ Import GeoSPARQL vérifié dans le RDF/XML : {_expected_geo_iri}")
    if not any(iri.rstrip("#") == str(gtfs.base_iri).rstrip("#") for iri in _imports):
        raise RuntimeError("Import GTFS absent du RDF sauvegardé.")

    # Contrôle des nouvelles instances dans le fichier sérialisé, pas seulement
    # en mémoire. Aucun remplacement du RDF existant si une assertion manque.
    from rdflib.namespace import RDF as RDF_NS
    _errors = []
    _checked = 0
    _new_types = {URIRef(c.iri): name for name in EXTRA_CLASSES
                  for c in [safe_require_class_any(name)] if c is not None}
    _prefix = infrastructure.base_iri + 'OSMX_'
    _gran = URIRef(HasGranularityLevel_op.iri)
    _geometry = URIRef(hasGeometry_op.iri)
    for _subject, _class in _verification.subject_objects(RDF_NS.type):
        if _class not in _new_types or not str(_subject).startswith(_prefix):
            continue
        _checked += 1
        _name = _new_types[_class]
        _expected = URIRef((Meso_level if _name in {'AreaOfInterest', 'Industrial_Zone'} else Micro_level).iri)
        if set(_verification.objects(_subject, _gran)) != {_expected}:
            _errors.append(f'{_subject}: niveau de granularité absent/incorrect')
        _geoms = list(_verification.objects(_subject, _geometry))
        if not _geoms:
            _errors.append(f'{_subject}: géométrie absente')
        elif not any(any(lit.datatype == GEO_WKT and str(lit).strip()
                         for lit in _verification.objects(_geom, URIRef(asWKT.iri))
                         if isinstance(lit, Literal)) for _geom in _geoms):
            _errors.append(f'{_subject}: WKT typé absent')
    if not args.no_extra_osm and _checked != sum(EXTRA_OSM_COUNTS.values()):
        _errors.append(f'Nombre de types OSMX sérialisés : {_checked}, attendu : {sum(EXTRA_OSM_COUNTS.values())}')
    if _errors:
        raise RuntimeError('Validation OSMX échouée, fichier existant préservé :\n' + '\n'.join(_errors[:20]))
    print(f'Validation RDF : {_checked} nouvelles instances OSMX contrôlées.')
    import shutil
    from datetime import datetime
    if os.path.exists(OUTPUT_PATH):
        shutil.copy2(OUTPUT_PATH, OUTPUT_PATH + "." + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".bak")
    os.replace(_tmp_path, OUTPUT_PATH)
    _tmp_path = None
    print(f"Ontologie URBAINE enrichie sauvegardée : {OUTPUT_PATH}")
    print("Aucun autre fichier RDF n'a été sauvegardé.")
except Exception:
    if _tmp_path and os.path.exists(_tmp_path):
        os.remove(_tmp_path)
    raise

# ==============================
# DIAGNOSTIC : stops isolés
# ==============================
# Diagnostic post-sauvegarde : classe les arrêts selon le résultat de la
# projection ; il ne crée aucun nouveau raccordement.
CSV_DIAG_PATH = str(proteger_sortie(Path(OUTPUT_PATH).with_name(Path(OUTPUT_PATH).stem + "_stop_diagnostics.csv")))

def _stop_incident_segments(stop_ind):
    # Le dictionnaire est alimenté uniquement après vérification géométrique.
    """Retourne le segment projeté validé pour cet arrêt, ou une liste vide."""
    seg = GTFS_PROJECTED_SEGMENTS.get(stop_ind)
    return [seg] if seg is not None else []

def _nearest_segment_info(lat, lon):
    """Recherche le segment le plus proche pour le diagnostic d'un arrêt non lié.
    Retourne distance_m, segment, coordonnées, indice de projection, t, puis
    les distances aux deux extrémités (ou None selon les informations disponibles).
    """
    best = (float("inf"), None, None, None, None, None, None)
    for coords, seg in segment_index:
        d = point_polyline_distance_m(lat, lon, coords)
        proj = nearest_edge_with_sign((lat, lon), coords)
        if proj is None:
            if d < best[0]:
                best = (d, seg, coords, None, None, None, None)
            continue
        _, i, t, _ = proj
        A, B = coords[0], coords[-1]
        dA = haversine(lat, lon, A[0], A[1])
        dB = haversine(lat, lon, B[0], B[1])
        if d < best[0]:
            best = (d, seg, coords, i, t, dA, dB)
    return best

diag_rows = []
reason_counts = {}

if GTFS_Stop is not None and (Stop_lat_dp is not None) and (Stop_lon_dp is not None):
    print("=== DIAGNOSTIC des stops ===")
    for s in canonical_stops():
        sname = getattr(s, "name", "")
        if not sname.lower().startswith("stop_"):
            continue

        try:
            slat = float(Stop_lat_dp[s][0])
            slon = float(Stop_lon_dp[s][0])
        except Exception:
            reason = "NO_LATLON"
            diag_rows.append({"stop": sname, "reason": reason})
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            continue

        inc = _stop_incident_segments(s)
        if inc:
            reason = "CONNECTED"
            diag_rows.append({"stop": sname, "reason": reason, "deg": len(inc)})
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            continue

        dist_m, seg, coords, i, t, dA, dB = _nearest_segment_info(slat, slon)
        near_seg_name = getattr(seg, "name", "") if seg else None
        near_street = None
        try:
            st = SEG_TO_STREET.get(seg)
            if st is not None:
                near_street = getattr(st, "name", None)
        except Exception:
            pass

        if seg is None or dist_m > R_SEGMENT:
            reason = "NO_NEAR_SEG"
            diag_rows.append({
                "stop": sname, "reason": reason,
                "dist_m": round(dist_m, 2),
                "near_seg": near_seg_name, "near_street": near_street
            })
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            continue

        if i is None or t is None:
            reason = "PROJ_FAIL"
            diag_rows.append({"stop": sname, "reason": reason, "near_seg": near_seg_name, "dist_m": round(dist_m,2)})
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            continue

        at_end = min(dA or 1e9, dB or 1e9) <= R_STOP_INTERIOR
        if at_end:
            nidA, nidB = seg_end_nodes.get(seg, (None, None))
            has_interA = (nidA in inter_by_nid) if nidA is not None else False
            has_interB = (nidB in inter_by_nid) if nidB is not None else False
            reason = "END_WITHOUT_INTERSECTION" if not (has_interA or has_interB) else "END_CLOSE_BUT_NOT_LINKED"
        else:
            reason = "INTERIOR_NOT_SPLIT"

        diag_rows.append({
            "stop": sname,
            "reason": reason,
            "near_seg": near_seg_name,
            "near_street": near_street,
            "dist_m": round(dist_m, 2),
            "d_end_min_m": round(min(dA, dB), 2) if (dA is not None and dB is not None) else None,
            "proj_edge_index": i,
            "proj_t_0_1": round(float(t), 4) if isinstance(t,(int,float)) else None,
        })
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    print("=== RÉSUMÉ STOPS ===")
    for k, v in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  - {k}: {v}")

    if SAVE_DIAGNOSTIC_CSV:
        fieldnames = sorted(set().union(*(row.keys() for row in diag_rows))) if diag_rows else ["stop","reason"]
        with open(CSV_DIAG_PATH, "w", newline="", encoding="utf-8") as f:
            wri = csv.DictWriter(f, fieldnames=fieldnames)
            wri.writeheader()
            for row in diag_rows:
                wri.writerow(row)
        print(f"[DIAG] Fichier CSV écrit : {CSV_DIAG_PATH}")

else:
    print("[DIAG] Classe Stop / lat-lon indisponibles — diagnostic sauté.")
