# -*- coding: utf-8 -*-
"""
Instanciation des réservations réelles de transport à la demande (DRT).

Objectif
--------
Convertir des réservations provenant d'un classeur Excel en individus et
relations RDF décrivant notamment Reservation, Trips, Ride, Customer,
Passenger et Driver. Réutiliser les arrêts GTFS canoniques, conserver les
navettes dans l'ontologie d'infrastructure et les lignes dans GTFS.
Les assertions utilisant des propriétés propres au DRT restent dans DRT,
même si leur sujet appartient à une ontologie importée.

Entrées
-------
- DRT_sans_instances.rdf (ou un RDF DRT existant en --repair-existing).
- instances/GTFS_instances.rdf, comprenant les arrêts stop_DRT_<id>.
- instances/Urban_Infrastructure_instances.rdf.
- Classeur Excel de réservations, feuille "Stats" par défaut.
  Booking ID et User ID sont nécessaires pour traiter une ligne ; les
  colonnes Pickup ID, Dropoff ID, Ride ID, Busline id et les autres champs
  sont lus selon les correspondances explicites de import_rows().

Sorties
-------
Les trois graphes DRT, Urban Infrastructure et GTFS sont mis à jour en
RDF/XML dans ONTOLOGY_DIR/instances. Les fichiers existants sont sauvegardés
avec un suffixe .bak horodaté avant leur remplacement.
Les trois fichiers sont préparés avant écriture mais les remplacements
successifs ne constituent pas une transaction globale.

Prérequis et exécution
----------------------
Python 3.9+ ; pandas, openpyxl et rdflib ; base de fuseaux IANA disponible
(installer tzdata si nécessaire). Configurer ONTOLOGY_DIR et EXCEL_PATH.
Les scripts GTFS et OSM doivent idéalement avoir été exécutés auparavant,
ou leurs RDF d'instances compatibles doivent déjà être disponibles.
Exemples (après configuration des chemins) :
    python instances_bookings_drt_documente.py --help
    python instances_bookings_drt_documente.py --dry-run
    python instances_bookings_drt_documente.py --repair-existing --dry-run
Les options --drt, --urban, --gtfs, --excel, --output permettent de préciser
les chemins. --repair-existing harmonise les graphes sans lecture Excel.
Relancer sans --dry-run uniquement après examen des contrôles.

"""

import pandas as pd
from rdflib import Graph, Namespace, URIRef, Literal
from rdflib.namespace import RDF, RDFS, XSD, OWL
from urllib.parse import quote
from datetime import datetime
from zoneinfo import ZoneInfo
import argparse, os, shutil, tempfile, re
from collections import Counter
from pathlib import Path
from collections import defaultdict

# =========================
# CONFIG
# =========================
# Adapter les chemins avant utilisation sur une autre machine ; les sorties
# DRT, Urban et GTFS sont toutes contrôlées par proteger_sortie().
ONTOLOGY_DIR = Path(r"C:\Users\nelgad01\Desktop\Ontologie_data_model")
MODEL_DIR = ONTOLOGY_DIR / "instances"
DRT_SOURCE = ONTOLOGY_DIR / "DRT_sans_instances.rdf"
DRT_PATH = MODEL_DIR / "DRT_instances.rdf"

def proteger_sortie(path):
    """N’autorise les écritures que dans le sous-dossier instances."""
    root = Path(ONTOLOGY_DIR).resolve()
    folder = (root / "instances").resolve()
    target = Path(path).resolve()
    if folder != root / "instances" or not target.is_relative_to(folder) or target == folder:
        raise ValueError(f"Sortie interdite hors du dossier instances : {target}")
    return target

URBAN_PATH = MODEL_DIR / "Urban_Infrastructure_instances.rdf"
GTFS_PATH = MODEL_DIR / "GTFS_instances.rdf"
EXCEL_PATH   = r"C:\Users\nelgad01\Downloads\larochelle_BOOKINGS(10)_CLEANED.xlsx"   # <- adapter
EXCEL_SHEET  = "Stats"

# =========================
# NAMESPACES
# =========================
# Vocabulaire RDF : DRT porte la demande et les autres namespaces les entités
# référencées (arrêts, lignes, véhicules et géométries).
DRT  = Namespace("https://w3id.org/urbanmobility/drt#")
Infrastructure  = Namespace("https://w3id.org/urbanmobility/infrastructure#")
GTFS = Namespace("https://w3id.org/urbanmobility/gtfs#")
geos  = Namespace("http://www.opengis.net/ont/geosparql#")

# =========================
# OUTILS
# =========================
PARIS = ZoneInfo("Europe/Paris")

def local_time(value):
    """Convertit un datetime vers Europe/Paris ; rejette les heures locales ambiguës/inexistantes."""
    if value.tzinfo is not None and value.utcoffset() is not None:
        return value.astimezone(PARIS)
    a, b = value.replace(tzinfo=PARIS, fold=0), value.replace(tzinfo=PARIS, fold=1)
    if a.utcoffset() != b.utcoffset():
        raise ValueError(f"Heure locale ambiguë ou inexistante : {value}")
    return a

def parse_date(value):
    """Interprète les dates datetime, ISO ou jour-mois-année avec heures/minutes.
    Renvoie un datetime zoné Europe/Paris, ou None si la valeur est vide/illisible.
    Une heure locale ambiguë ou inexistante peut lever ValueError.
    """
    if value is None or pd.isna(value): return None
    if isinstance(value, datetime): return local_time(value)
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M"):
            try: parsed = datetime.strptime(text, fmt)
            except ValueError: continue
            break
        else: return None
    return local_time(parsed)

def safe_int(val):
    """Convertit une cellule en entier via float, ou renvoie None en cas d'échec.
    Attention : les valeurs fractionnaires sont tronquées, pas arrondies.
    """
    try:
        if pd.isna(val):
            return None
        return int(float(str(val).strip()))
    except Exception:
        return None

def safe_float(val):
    """Convertit une cellule en flottant (virgule décimale acceptée), sinon None."""
    try:
        if pd.isna(val):
            return None
        return float(str(val).replace(",", ".").strip())
    except Exception:
        return None

def safe_bool(val):
    """Reconnaît les booléens et les variantes textuelles oui/non, true/false, 1/0.
    Retourne None si la valeur est absente ou non reconnue.
    """
    if pd.isna(val):
        return None
    if isinstance(val, bool):
        return val

    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "y", "oui"}:
        return True
    if s in {"0", "false", "no", "n", "non"}:
        return False
    return None

def make_uri(ns, suffix):
    """Concatène le namespace ns et le suffixe encodé pour construire une URI RDF."""
    return URIRef(str(ns) + quote(str(suffix).strip().replace(" ", "_"), safe=""))

def is_canceled(status_value) -> bool:
    """Teste si le statut normalisé appartient à la liste des libellés d'annulation."""
    s = str(status_value or "").strip().lower()
    return s in {
        "canceled", "cancelled", "annulé", "annule", "annulée", "annulee",
        "annuler", "cancellation", "cancel"
    }

# Les classes et propriétés sont celles de l'ontologie existante. Aucun TBox externe recopié.
TIME = Namespace("http://www.w3.org/2006/time#")
SEM = Namespace("http://semanticweb.cs.vu.nl/2009/11/sem/")

def identifier(value):
    """Normalise un identifiant d'arrêt Excel sans supprimer les zéros initiaux.
    Les valeurs absentes/UNKP/UNKD/NAN/NONE donnent None ; retire uniquement .0 final numérique.
    """
    if value is None or pd.isna(value): return None
    text = str(value).strip()
    if not text or text.upper() in {"UNKP", "UNKD", "NAN", "NONE"}: return None
    # Normaliser seulement les entiers Excel tels que 17.0, sans tronquer les ID.
    if re.fullmatch(r"[0-9]+\.0+", text): text = text.split(".")[0]
    return text

def resolve_stop(code, stops, missing):
    """Recherche stop_DRT_<code> dans l'ensemble stops des URI canoniques.
    Incrémente missing (compteur) lorsque le code manque ou n'est pas résolu.
    Retourne l'URI existante ou None, sans créer de nouvel arrêt.
    """
    if code is None:
        missing["ID manquant"] += 1; return None
    code = code.removeprefix("stop_DRT_")
    uri = make_uri(GTFS, "stop_DRT_"+code)
    if uri not in stops:
        missing[code] += 1; return None
    return uri

def load(path):
    """Charge un fichier RDF/XML dans un Graph rdflib ; échoue si le fichier manque."""
    if not path.is_file(): raise FileNotFoundError(path)
    g = Graph().parse(str(path), format="xml")
    print(f"Chargé : {path.name} ({len(g)} triplets)", flush=True)
    return g

def rename_uris(graph, mapping):
    # Remplacement ciblé des sujets et objets (pas de modification des prédicats).
    """Remplace les sujets et objets mappés dans graph, sans changer les prédicats.
    Retourne le nombre de triplets sélectionnés pour réécriture.
    """
    changes = set()
    for old in mapping:
        changes.update(graph.triples((old, None, None)))
        changes.update(graph.triples((None, None, old)))
    for t in changes: graph.remove(t)
    for s,p,o in changes: graph.add((mapping.get(s,s),p,mapping.get(o,o)))
    return len(changes)

# Les assertions DRT restent dans DRT, même quand leur sujet est importé.
DRT_CROSS_PROPERTIES = {
    DRT.make_a_trip: OWL.ObjectProperty,
    DRT.StopAt: OWL.ObjectProperty,
    DRT.has_Vehicle: OWL.ObjectProperty,
    DRT.vehicleName: OWL.DatatypeProperty,
    DRT.buslineCode: OWL.DatatypeProperty,
    DRT.buslineName: OWL.DatatypeProperty,
}

def repair_property_assertions(drt, urban, gtfs):
    """Déplace les assertions, pas les individus, et retire les faux types annotation."""
    for prop, expected in DRT_CROSS_PROPERTIES.items():
        wrong = OWL.DatatypeProperty if expected == OWL.ObjectProperty else OWL.ObjectProperty
        for graph in (drt, urban, gtfs):
            if (prop, RDF.type, wrong) in graph:
                raise ValueError(f"Type OWL contradictoire à examiner : {prop}")
        if (prop, RDF.type, expected) not in drt:
            raise ValueError(f"Déclaration DRT manquante : {prop} ({expected})")
        for graph in (drt, urban, gtfs):
            for _, _, value in graph.triples((None, prop, None)):
                if expected == OWL.ObjectProperty and not isinstance(value, URIRef):
                    raise ValueError(f"Objet non nommé à examiner : {prop} {value}")
                if expected == OWL.DatatypeProperty and not isinstance(value, Literal):
                    raise ValueError(f"Valeur non littérale : {prop} {value}")
    moved = 0
    for prop in DRT_CROSS_PROPERTIES:
        for graph in (drt, urban, gtfs):
            graph.remove((prop, RDF.type, OWL.AnnotationProperty))
        for graph in (urban, gtfs):
            for triple in list(graph.triples((None, prop, None))):
                drt.add(triple)
                graph.remove(triple)
                moved += 1
    print(f"Assertions DRT transférées vers DRT : {moved}")
    return moved

def repair_graphs(drt, urban, gtfs):
    """Harmonise les identifiants et la répartition des assertions des trois graphes.
    :param drt: Graphe des réservations ; mis à jour en place.
    :param urban: Graphe d'infrastructure contenant les navettes.
    :param gtfs: Graphe GTFS contenant les lignes et arrêts de référence.
    :return: Ensemble des URI stop_DRT_ canoniques présentes dans GTFS.
    Préserve les arrêts officiels, vérifie les imports, normalise les dates,
    déplace les assertions de navettes/lignes et contrôle les alias restants.
    """
    stops = set(gtfs.subjects(RDF.type, GTFS.Stops))
    canonical_stops = {s for s in stops if str(s).startswith(str(GTFS)+"stop_DRT_")}
    if not canonical_stops: raise ValueError("Aucun stop_DRT_ dans GTFS : vérifier le fichier")
    all_graphs = (drt,urban,gtfs)
    stop_mapping, shuttle_mapping = {}, {}
    # Uniquement les alias effectivement utilisés par des relations DRT, ou anciens
    # booking_stop_ explicites, et pour lesquels la cible GTFS normalisée existe.
    stop_props = (DRT.Departs_from, DRT.Arrives_at, DRT.wait_at, DRT.StopAt)
    old_stops = {o for g in all_graphs for prop in stop_props for o in g.objects(None, prop)}
    old_stops |= {s for s in stops if str(s).startswith(str(GTFS)+"booking_stop_")}
    for old in old_stops:
        if not isinstance(old, URIRef) or not str(old).startswith(str(GTFS)): continue
        local = str(old)[len(str(GTFS)):]
        if local.startswith("stop_DRT_"): continue
        prefix = next((p for p in ("booking_stop_", "stop_") if local.startswith(p)), None)
        if prefix is None: continue
        # Ne jamais fusionner un arrêt GTFS officiel déjà présent et non provisoire.
        if old in stops and prefix == "stop_":
            print(f"[ATTENTION] Arrêt GTFS officiel conservé : {old}"); continue
        # Un ancien ID n'est migré que si sa cible canonique existe dans GTFS.
        code = identifier(local[len(prefix):])
        target = make_uri(GTFS,"stop_DRT_"+code) if code else None
        if target in canonical_stops: stop_mapping[old] = target
        else: print(f"[ATTENTION] Arrêt non résolu, conservé pour contrôle : {old}")
    for g in all_graphs:
        for node in g.subjects(RDF.type, Infrastructure.DRT_Shuttle):
            if str(node).startswith(str(Infrastructure)+"booking_shuttle_"):
                shuttle_mapping[node] = URIRef(str(node).replace(str(Infrastructure)+"booking_shuttle_",str(Infrastructure)+"drt_shuttle_",1))
        for prop in (DRT.usesVehicle, DRT.Travels_by, DRT.has_Vehicle):
            for node in g.objects(None,prop):
                if str(node).startswith(str(Infrastructure)+"booking_shuttle_"):
                    shuttle_mapping[node] = URIRef(str(node).replace(str(Infrastructure)+"booking_shuttle_",str(Infrastructure)+"drt_shuttle_",1))
    mapping = {**stop_mapping, **shuttle_mapping}
    print(f"Alias validés par identifiant : {len(stop_mapping)} arrêts ; {len(shuttle_mapping)} navettes")
    for g in all_graphs: rename_uris(g,mapping)
    # Transférer les assertions sur les navettes et lignes depuis DRT vers leur modèle.
    # Les relations inter-ontologies conservent leurs URI ; aucune copie de schéma.
    for cls,destination in ((Infrastructure.DRT_Shuttle,urban),(GTFS.Routes,gtfs)):
        for subject in set(drt.subjects(RDF.type,cls)):
            if not isinstance(subject,URIRef): continue
            if cls == GTFS.Routes and (subject,RDF.type,cls) not in destination:
                destination.add((subject,RDFS.comment,Literal("Ligne issue des réservations DRT ; correspondance GTFS public non vérifiée",lang="fr")))
            for t in list(drt.triples((subject,None,None))):
                if t[1] in DRT_CROSS_PROPERTIES:
                    continue
                destination.add(t); drt.remove(t)
    # Les lieux GTFS déjà existants ne sont pas instanciés à nouveau dans DRT.
    for subject in canonical_stops:
        for t in list(drt.triples((subject,None,None))):
            # Ne déplacer que les assertions de type/attribut d'arrêt (pas les relations d'impact).
            if t[1] in (RDF.type,GTFS.stop_id,GTFS.stop_name,GTFS.stop_lat,GTFS.stop_lon,GTFS.address):
                if t[1] == RDF.type or not list(gtfs.objects(subject,t[1])):
                    gtfs.add(t)
                elif t not in gtfs:
                    print(f"[ATTENTION] Valeur GTFS existante conservée : {subject} {t[1]}")
                drt.remove(t)
    # Assurer les imports du modèle DRT sans copier les ontologies.
    roots = [set(g.subjects(RDF.type,OWL.Ontology)) for g in all_graphs]
    if any(len(r)!=1 for r in roots): raise ValueError("IRI d'ontologie ambiguë")
    for graph, r in zip((urban, gtfs), roots[1:]):
        root = next(iter(r))
        version = next(graph.objects(root, OWL.versionIRI), root)
        if not any(x in (root, version) for x in drt.objects(next(iter(roots[0])), OWL.imports)):
            drt.add((next(iter(roots[0])), OWL.imports, version))
    # L'ancien héritage local de Shapes ne doit plus annuler la définition importée.
    drt.remove((GTFS.Shapes,RDFS.subClassOf,geos.Geometry))
    # Convertir les dates issues de l'ancien graphe vers xsd:dateTime zoné.
    for prop in (DRT.selectedPickupTime,DRT.selectedDropoffTime,DRT.actualPickupTime,DRT.actualDropoffTime,DRT.entryDate):
        for subject,old in list(drt.subject_objects(prop)):
            dt = parse_date(str(old))
            if dt is None: raise ValueError(f"Date illisible : {subject} {prop}")
            drt.remove((subject,prop,old)); drt.add((subject,prop,Literal(dt.isoformat(),datatype=XSD.dateTime)))
    for g in (drt,urban,gtfs):
        for old in mapping:
            if any(g.triples((old,None,None))) or any(g.triples((None,None,old))):
                raise RuntimeError(f"Alias encore présent : {old}")
    referenced = set(drt.objects(None,DRT.Departs_from)) | set(drt.objects(None,DRT.Arrives_at))
    print(f"Arrêts référencés par les Trips : {len(referenced)} ; présents dans GTFS : {len(referenced & set(gtfs.subjects(RDF.type,GTFS.Stops)))}")
    repair_property_assertions(drt, urban, gtfs)
    return canonical_stops

def save_all(pairs):
    # Tous les fichiers temporaires sont sérialisés et analysés avant remplacement.
    # Sauvegardes distinctes même lors de réexécutions rapides.
    """Prépare les paires (chemin, graphe) en RDF/XML temporaire puis les contrôle.
    Crée les sauvegardes de tous les RDF existants avant de les remplacer.
    Ne garantit pas une transaction globale si un remplacement échoue en cours de route.
    """
    import xml.etree.ElementTree as ET
    prepared=[]
    try:
        for path,g in pairs:
            path = proteger_sortie(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd,name=tempfile.mkstemp(prefix=".booking_",suffix=".rdf",dir=path.parent); os.close(fd)
            tmp=Path(name); prepared.append((path,tmp))
            g.serialize(destination=str(tmp),format="xml")
            stack=[]
            for action,element in ET.iterparse(tmp,events=("start","end")):
                if action=="start": stack.append(element)
                else:
                    stack.pop()
                    if len(stack)==1: stack[0].remove(element);element.clear()
        stamp=datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        for path,_ in prepared:
            if path.exists():
                backup=path.with_name(path.name+"."+stamp+".bak")
                shutil.copy2(path,backup); print(f"Sauvegarde : {backup}")
        for path,tmp in prepared:
            os.replace(tmp,path); print(f"Enregistré : {path}")
    finally:
        for _,tmp in prepared:
            if tmp.exists():tmp.unlink()

def main():
    """Charge les trois graphes, les harmonise et importe les réservations si demandé.
    --repair-existing ignore le classeur ; --dry-run empêche toute sauvegarde.
    Les chemins de sortie doivent être distincts et situés dans instances/.
    """
    p=argparse.ArgumentParser(description="Demandes DRT : séparation des graphes et URI canoniques")
    p.add_argument("--drt",type=Path,default=None,help="Ontologie DRT source (sans instances par défaut)")
    p.add_argument("--output",type=Path,default=DRT_PATH,help="Ontologie DRT instanciée")
    p.add_argument("--urban",type=Path,default=URBAN_PATH)
    p.add_argument("--gtfs",type=Path,default=GTFS_PATH)
    p.add_argument("--excel",type=Path,default=Path(EXCEL_PATH))
    p.add_argument("--repair-existing",action="store_true",help="Migration des URI sans relire Excel")
    p.add_argument("--dry-run",action="store_true")
    args=p.parse_args()
    source = args.drt or (DRT_PATH if args.repair_existing else DRT_SOURCE)
    # Les fichiers Urban et GTFS sont des graphes d'instances modifiables, pas des
    # modèles de référence à écraser dans le dossier racine.
    paths = tuple(proteger_sortie(p) for p in (args.output,args.urban,args.gtfs))
    if len(set(paths)) != 3 or source.resolve() in set(paths[1:]):
        raise ValueError("Trois RDF distincts requis")
    g,g_urban,g_gtfs=(load(p) for p in (source,paths[1],paths[2]))
    stops=repair_graphs(g,g_urban,g_gtfs)
    if not args.repair_existing:
        df=pd.read_excel(args.excel,sheet_name=EXCEL_SHEET,dtype={"Pickup ID":str,"Dropoff ID":str})
        missing_stops=Counter()
        import_rows(g,g_urban,g_gtfs,df,stops,missing_stops)
        if missing_stops: print(f"[ATTENTION] Arrêts non résolus (aucun individu fictif créé) : {dict(missing_stops)}")
    repair_property_assertions(g, g_urban, g_gtfs)
    if args.dry_run:
        print("Mode test : aucun fichier modifié"); return
    save_all(zip(paths,(g,g_urban,g_gtfs)))

def import_rows(g,g_urban,g_gtfs,df,stops,missing_stops):
    """Transforme les lignes du classeur de réservations en assertions RDF liées.
    :param g: Graphe DRT où sont placées les réservations et assertions DRT.
    :param g_urban: Graphe des navettes DRT_Shuttle.
    :param g_gtfs: Graphe des lignes et arrêts.
    :param df: DataFrame issu de la feuille Stats.
    :param stops: Ensemble des URI stop_DRT_ reconnues.
    :param missing_stops: Counter alimenté lors des échecs de résolution d'arrêt.

    Modifie les graphes en place : types, relations, valeurs datées, distances,
    clients, passagers, conducteurs et véhicules. Les champs absents sont
    généralement omis. Les distances positives sont consolidées en fin de boucle.
    """
    # Traiter chaque réservation séparément ; les URI déterministes permettent
    # de réutiliser les individus partagés (clients, conducteurs, véhicules, rides).
    for _, row in df.iterrows():
        booking_id = safe_int(row.get("Booking ID"))
        user_id    = safe_int(row.get("User ID"))

        if not booking_id or not user_id:
            continue

        ride_id    = safe_int(row.get("Ride ID")) or booking_id
        busline_id = safe_int(row.get("Busline id"))

        pickup_id = identifier(row.get("Pickup ID"))
        dropoff_id = identifier(row.get("Dropoff ID"))

        # =========================
        # Identifiants des individus
        # =========================
        trip        = make_uri(DRT, f"trip_{booking_id}")            # Trip unique par réservation
        ride        = make_uri(DRT, f"ride_{ride_id}")
        reservation = make_uri(DRT, f"reservation_{booking_id}")
        customer    = make_uri(DRT, f"customer_{user_id}")
        passenger   = make_uri(DRT, f"passenger_{user_id}_{booking_id}")

        vehicle_str = "unknown" if pd.isna(row.get("Vehicle")) else str(row.get("Vehicle")).strip()
        vehicle = make_uri(Infrastructure, f"drt_shuttle_{vehicle_str}") if vehicle_str and vehicle_str.lower() != "unknown" else None

        route       = make_uri(GTFS, f"route_{busline_id}") if busline_id is not None else None
        stop_from = resolve_stop(pickup_id, stops, missing_stops)
        stop_to = resolve_stop(dropoff_id, stops, missing_stops)

        driver_name = "unknown_driver" if pd.isna(row.get("Driver")) else str(row.get("Driver")).strip()
        driver      = make_uri(DRT, f"driver_{driver_name}")

        # Supprimer les anciennes extrémités seulement pour le trajet réimporté.
        for pred in (DRT.hasPickupLocation, DRT.hasDropoffLocation):
            g.remove((reservation, pred, None))
        for pred in (DRT.Departs_from, DRT.Arrives_at):
            g.remove((trip, pred, None))
        # =========================
        # Types
        # =========================
        # Garder les assertions de type dans le graphe propriétaire de l'individu.
        g.add((reservation, RDF.type, DRT.Reservation))
        g.add((customer,    RDF.type, DRT.Customer))
        g.add((passenger,   RDF.type, DRT.Passenger))
        g.add((trip,        RDF.type, DRT.Trips))
        g.add((ride,        RDF.type, DRT.Ride))
        g.add((driver,      RDF.type, DRT.Driver))
        if vehicle:
            g_urban.add((vehicle, RDF.type, Infrastructure.DRT_Shuttle))

        if route:
            if (route, RDF.type, GTFS.Routes) not in g_gtfs:
                print(f"[INFO] Ligne issue des bookings, non identifiée au GTFS public : {route}")
                g_gtfs.add((route, RDF.type, GTFS.Routes))
                g_gtfs.add((route, RDFS.comment, Literal("Ligne issue des réservations DRT ; correspondance GTFS public non vérifiée", lang="fr")))

        # =========================
        # Ride
        # =========================
        g.set((trip, DRT.rideID, Literal(str(ride_id), datatype=XSD.string)))
        g.add((ride, DRT.operatedBy, driver))
        if vehicle:
            g.add((ride, DRT.usesVehicle, vehicle))
        if route:
            g.add((ride, DRT.operatesOn, route))

        # =========================
        # Trip = course de la réservation
        # =========================
        g.set((trip, DRT.belongsToRide, ride))
        g.add((ride, DRT.includesTrip, trip))

        if stop_from:
            g.set((trip, DRT.Departs_from, stop_from))
            g.set((reservation, DRT.hasPickupLocation, stop_from))
        if stop_to:
            g.set((trip, DRT.Arrives_at, stop_to))
            g.set((reservation, DRT.hasDropoffLocation, stop_to))

        g.add((trip, DRT.driven_by, driver))
        if route:
            g.add((trip, DRT.operate_on, route))

        # --- Attributs Trip
        td = safe_float(row.get("Trip distance (Km)"))
        canceled = is_canceled(row.get("Status"))

        # La propriété tripDistanceKm n'est renseignée que pour une valeur positive et non annulée.
        if (td is not None) and (td > 0) and (not canceled):
            g.set((trip, DRT.tripDistanceKm, Literal(td, datatype=XSD.float)))

        if not pd.isna(row.get("Passenger status")):
            g.set((trip, DRT.passengerStatus, Literal(str(row.get("Passenger status")).strip(), datatype=XSD.string)))

        isp = safe_bool(row.get("Is Pickup Standard"))
        if isp is not None:
            g.set((trip, DRT.isPickupStandard, Literal(isp, datatype=XSD.boolean)))

        isd = safe_bool(row.get("Is Dropoff Standard"))
        if isd is not None:
            g.set((trip, DRT.isDropoffStandard, Literal(isd, datatype=XSD.boolean)))

        trip_delay = safe_float(row.get("Delay"))
        if trip_delay is not None:
            g.set((trip, DRT.delay, Literal(trip_delay, datatype=XSD.double)))

        actual_pickup = parse_date(row.get("Actual Pickup Time"))
        if actual_pickup:
            g.set((trip, DRT.actualPickupTime, Literal(actual_pickup.isoformat(), datatype=XSD.dateTime)))

        actual_dropoff = parse_date(row.get("Actual Dropoff Time"))
        if actual_dropoff:
            g.set((trip, DRT.actualDropoffTime, Literal(actual_dropoff.isoformat(), datatype=XSD.dateTime)))

        # =========================
        # Réservation
        # =========================
        g.set((reservation, DRT.reservationNumber, Literal(booking_id, datatype=XSD.integer)))

        if not pd.isna(row.get("Status")):
            g.set((reservation, DRT.status, Literal(str(row.get("Status")).strip(), datatype=XSD.string)))

        created_at = parse_date(row.get("Created at"))
        if created_at:
            g.set((reservation, DRT.entryDate, Literal(created_at.isoformat(), datatype=XSD.dateTime)))

        selected_pickup = parse_date(row.get("Selected Pickup Time"))
        if selected_pickup:
            g.set((reservation, DRT.selectedPickupTime, Literal(selected_pickup.isoformat(), datatype=XSD.dateTime)))

        selected_dropoff = parse_date(row.get("Selected Dropoff Time"))
        if selected_dropoff:
            g.set((reservation, DRT.selectedDropoffTime, Literal(selected_dropoff.isoformat(), datatype=XSD.dateTime)))

        if not pd.isna(row.get("Cancellation Reasons")):
            g.set((reservation, DRT.cancellationReason, Literal(str(row.get("Cancellation Reasons")).strip(), datatype=XSD.string)))

        n_people = safe_int(row.get("Passengers"))
        if n_people is not None:
            g.set((reservation, DRT.numberOfPeople, Literal(n_people, datatype=XSD.integer)))

        price = safe_float(row.get("Price (VAT included)"))
        if price is not None:
            g.set((reservation, DRT.totalPrice, Literal(price, datatype=XSD.float)))

        initial_price = safe_float(row.get("Initial Price"))
        if initial_price is not None:
            g.set((reservation, DRT.initialPrice, Literal(initial_price, datatype=XSD.float)))

        vat = safe_float(row.get("VAT (20%)"))
        if vat is not None:
            g.set((reservation, DRT.vatAmount, Literal(vat, datatype=XSD.float)))

        pm = row.get("Payment mode")
        if pm is not None and not pd.isna(pm):
            g.set((reservation, DRT.paymentMode, Literal(str(pm).strip(), datatype=XSD.string)))

        booked_from = row.get("Booked From")
        if booked_from is not None and not pd.isna(booked_from):
            g.set((reservation, DRT.bookedFrom, Literal(str(booked_from).strip(), datatype=XSD.string)))


        indication_driver = row.get("Indication to driver")
        if indication_driver is not None and not pd.isna(indication_driver):
            g.set((reservation, DRT.indicationToDriver, Literal(str(indication_driver).strip(), datatype=XSD.string)))


        dtd = safe_float(row.get("Direct trip distance (meters)"))
        if dtd is not None:
            g.set((trip, DRT.directTripDistanceMeters, Literal(dtd, datatype=XSD.float)))


        shared = safe_bool(row.get("Shared trip ?"))
        if shared is not None:
            g.set((trip, DRT.isShared, Literal(shared, datatype=XSD.boolean)))


        # Audit
        # Les données de déplacement théoriques restent rattachées à la réservation.
        if td is not None:
            g.set((reservation, DRT.theoreticalTripDistanceKm, Literal(td, datatype=XSD.float)))

        pw = safe_int(row.get("Pickup Walk Time"))
        dw = safe_int(row.get("Dropoff Walk Time"))
        if pw is not None:
            g.set((reservation, DRT.pickupWalkTime, Literal(pw, datatype=XSD.int)))
        if dw is not None:
            g.set((reservation, DRT.dropoffWalkTime, Literal(dw, datatype=XSD.int)))

        # =========================
        # Customer
        # =========================
        # ATTENTION : les champs suivants peuvent identifier les clients. Ne pas
        # diffuser les graphes contenant ces valeurs dans le dépôt public.
        g.set((customer, DRT.userID, Literal(user_id, datatype=XSD.integer)))

        first_name = row.get("First Name")
        if first_name is not None and not pd.isna(first_name):
            g.set((customer, DRT.firstName, Literal(str(first_name).strip(), datatype=XSD.string)))

        last_name = row.get("Last Name")
        if last_name is not None and not pd.isna(last_name):
            g.set((customer, DRT.lastName, Literal(str(last_name).strip(), datatype=XSD.string)))

        email = row.get("Email")
        if email is not None and not pd.isna(email):
            g.set((customer, DRT.Email, Literal(str(email).strip(), datatype=XSD.string)))

        # =========================
        # Driver
        # =========================
        g.set((driver, DRT.driverName, Literal(driver_name, datatype=XSD.string)))

        driver_email = row.get("Driver Email")
        if driver_email is not None and not pd.isna(driver_email):
            g.set((driver, DRT.driverEmail, Literal(str(driver_email).strip(), datatype=XSD.string)))


        # =========================
        # Véhicule / Route
        # =========================
        # Ces attributs utilisent des prédicats DRT, y compris si le véhicule ou
        # la ligne est instancié dans un graphe d'ontologie importée.
        if vehicle:
            g.set((vehicle, DRT.vehicleName, Literal(vehicle_str, datatype=XSD.string)))

        if route:
            if busline_id is not None:
                g.set((route, DRT.buslineCode, Literal(busline_id, datatype=XSD.integer)))

            busline_name = row.get("Busline name")
            if busline_name is not None and not pd.isna(busline_name):
                g.set((route, DRT.buslineName, Literal(str(busline_name).strip(), datatype=XSD.string)))

        # =========================
        # Liens finaux
        # =========================
        g.add((reservation, DRT.assigned_to, ride))
        g.add((reservation, DRT.hasPassenger, passenger))
        g.add((reservation, DRT.hasTrip, trip))
        g.add((reservation, DRT.madeBy, customer))
        g.add((customer, DRT.Makes_a, reservation))

        if vehicle:
            g.add((passenger, DRT.Travels_by, vehicle))
        if stop_from:
            g.add((passenger, DRT.wait_at, stop_from))

        if vehicle:
            g.add((vehicle, DRT.make_a_trip, trip))
            if stop_from:
                g.add((vehicle, DRT.StopAt, stop_from))
            if stop_to:
                g.add((vehicle, DRT.StopAt, stop_to))
            if route:
                g.add((route, DRT.has_Vehicle, vehicle))

    print(f"✓ {len(df)} lignes lues ; triplets (avant consolidation) : {len(g)}")

    # =========================
    # CONSOLIDATION DES DISTANCES DE TRIP
    # =========================
    # Les valeurs numériques existantes sont regroupées par URI de trajet.
    by_trip = defaultdict(list)
    for t, _, v in g.triples((None, DRT.tripDistanceKm, None)):
        try:
            by_trip[t].append(float(v))
        except Exception:
            pass

    for t, vals in by_trip.items():
        best = max([v for v in vals if v > 0], default=0.0)
        g.remove((t, DRT.tripDistanceKm, None))
        g.set((t, DRT.tripDistanceKm, Literal(best, datatype=XSD.float)))

    print(f"✓ Consolidation des distances : {len(by_trip)} trips consolidés")
    print(f"→ Triplets totaux : {len(g)}")


if __name__ == "__main__":
    main()
