# -*- coding: utf-8 -*-
"""Simulation de 10 perturbations DRT.

Les raccordements spatiaux peuvent être portés par les entités ou leurs
géométries GeoSPARQL (dont les géométries projetées des arrêts).
Aucun axiome, règle SWRL ou triplet sfIntersects n'est créé par cette correction.
Tester d'abord avec --dry-run.
"""

# Instanciation de dix événements fictifs de perturbation du DRT.
#
# Objectif
# --------
# Construire 6 scénarios de fermeture de sections routières et 4 scénarios
# concernant des arrêts, à partir de lieux raccordés spatialement au réseau
# et de réservations DRT actives. Les causes et durées sont des hypothèses
# de simulation, non des événements observés. Les individus simulés sont
# identifiables par les préfixes Ev_SIM_, Imp_SIM_, Type_SIM_, Tm_SIM_,
# Ts_SIM_ et Te_SIM_.
#
# Entrées
# -------
# - instances/DRT_instances.rdf avec réservations, dates et règles SWRL
#   S2, S7 et S17 compatibles.
# - instances/Urban_Infrastructure_instances.rdf avec segments et liens
#   spatiaux entre segments, arrêts ou leurs géométries.
# - instances/GTFS_instances.rdf (balayage XML des arrêts et de Shapes).
# - Ontologies de référence : GTFS_instances.rdf,
#   Events.rdf, transportdisruption.owl, Sem_Event.rdf, owltime.rdf et geo.rdf.
#   Certains noms d'exports alternatifs sont reconnus dans main().
#
# Sorties
# -------
# Un fichier RDF DRT instancié (--output, par défaut --drt) et un journal
# simulation_10_evenements_DRT_type_unique.csv dans le même dossier.
# Une sauvegarde .bak du RDF existant est créée avant son remplacement.

#
# Prérequis et exécution
# ----------------------
# Python 3.9+, rdflib ; base de fuseaux IANA (tzdata si nécessaire).
# Préparer préalablement les RDF compatibles de GTFS, infrastructure et DRT.
# Configurer ONTOLOGY_DIR ou employer --ontology-dir :
#     python instances_evenements_documente.py --help
#     python instances_evenements_documente.py --ontology-dir ./ontologies --dry-run
#     python instances_evenements_documente.py --ontology-dir ./ontologies
# Les sorties et le DRT de départ doivent rester dans le sous-dossier
# instances/. Utiliser --repair-stale-shapes uniquement pour autoriser la
# suppression ciblée d'un ancien axiome local incompatible dans DRT.
#


import argparse
import csv
import os
import shutil
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from rdflib import Graph, Namespace, URIRef, Literal
from rdflib.compare import isomorphic
from rdflib.namespace import RDF, RDFS, OWL, XSD

# Namespaces des ontologies de mobilité et des vocabulaires événementiels/temporaux.
# Ils servent à référencer les classes et propriétés existantes, pas à les recréer.
DRT = Namespace('https://w3id.org/urbanmobility/drt#')
EV = Namespace('https://w3id.org/urbanmobility/event#')
SEM = Namespace('http://semanticweb.cs.vu.nl/2009/11/sem/')
TD = Namespace('http://purl.org/td/transportdisruption#')
C4 = Namespace('http://purl.org/NET/c4dm/event.owl#')
INF = Namespace('https://w3id.org/urbanmobility/infrastructure#')
GTFS = Namespace('https://w3id.org/urbanmobility/gtfs#')
GEO = Namespace('http://www.opengis.net/ont/geosparql#')
TIME = Namespace('http://www.w3.org/2006/time#')
PARIS = ZoneInfo('Europe/Paris')
ONTOLOGY_DIR = Path(r"C:\Users\nelgad01\Desktop\Ontologie_data_model")
BASE_DIR = ONTOLOGY_DIR / "instances"

def proteger_sortie(path):
    """N’autorise les écritures que dans le sous-dossier instances."""
    root = Path(ONTOLOGY_DIR).resolve()
    folder = (root / "instances").resolve()
    target = Path(path).resolve()
    if folder != root / "instances" or not target.is_relative_to(folder) or target == folder:
        raise ValueError(f"Sortie interdite hors du dossier instances : {target}")
    return target


def reference_file(name, exported_name):
    """Retourne le chemin canonique si présent, sinon le chemin de l'export alternatif."""
    canonical = ONTOLOGY_DIR / name
    return canonical if canonical.is_file() else ONTOLOGY_DIR / exported_name


# Tous les scénarios spécifient EXPLICITEMENT une fermeture physique complète.
# Les durées sont des hypothèses de simulation, PAS des durées observées.
# (lieu, cause descriptive non typée, type unique, durée en minutes, description)
# Chaque tuple donne la famille de lieu, la cause, le type SEM/TD, la durée
# (en minutes) et le commentaire. Les six premières entrées sont routières.
SCENARIOS = (
    ('segment', 'RoadClosure', 'BlockadeOrBarrier', 95,
     'Fermeture intégrale de la chaussée par arrêté temporaire (simulation).'),
    ('segment', 'SeriousAccident', 'BlockadeOrBarrier', 110,
     'Accident grave neutralisant toutes les voies de ce segment (simulation).'),
    ('segment', 'ChemicalSpillageAccident', 'BlockadeOrBarrier', 135,
     'Déversement de produit chimique sur la chaussée ; fermeture totale pour intervention et décontamination (simulation).'),
    ('segment', 'BrokenDownHeavyLorry', 'BlockadeOrBarrier', 80,
     'Poids lourd immobilisé en travers du segment ; circulation interdite jusqu’au remorquage (simulation).'),
    ('segment', 'RoadWorks', 'BlockadeOrBarrier', 160,
     'Travaux avec interdiction totale de circulation sur le segment (simulation).'),
    ('segment', 'BlockadeOrBarrier', 'BlockadeOrBarrier', 65,
     'Barrière physique interdisant toute circulation sur ce segment (simulation).'),
    ('stop', 'BlockadeOrBarrier', 'RoadClosure', 55,
     "Accès de l'arrêt fermé par une barrière physique (simulation)."),
    ('stop', 'BrokenDownBus', 'RoadClosure', 90,
     "Bus immobilisé dans l’unique zone d’embarquement ; accès condamné par des barrières jusqu’au dépannage (simulation)."),
    ('stop', 'SecurityIncident', 'RoadClosure', 100,
     'Incident de sécurité à proximité immédiate du quai ; périmètre de sécurité avec barrières interdisant l’accès (simulation).'),
    ('stop', 'ConstructionWork', 'RoadClosure', 150,
     "Travaux interdisant l'accès au quai de cet arrêt (simulation)."),
)
assert len(SCENARIOS) == 10
GENERATED_PREFIXES = ('Ev_SIM_', 'Imp_SIM_', 'Type_SIM_', 'Tm_SIM_', 'Ts_SIM_', 'Te_SIM_')


def load(path):
    """Charge une ontologie RDF/XML en mémoire et journalise son nombre de triplets."""
    if not path.is_file():
        raise FileNotFoundError(f'Ontologie manquante : {path}')
    g = Graph().parse(str(path), format='xml')
    print(f'Chargé : {path.name} ({len(g)} triplets)', flush=True)
    return g


def ontology_id(g, name):
    """Retourne l'unique URI nommée de type owl:Ontology, ou lève ValueError."""
    ids = {i for i in g.subjects(RDF.type, OWL.Ontology) if isinstance(i, URIRef)}
    if len(ids) != 1:
        raise ValueError(f'{name} : IRI owl:Ontology ambiguë ou absente ({len(ids)}).')
    return next(iter(ids))


def typed(g, cls):
    """Renvoie l'ensemble des URI nommées explicitement typées cls dans le graphe g."""
    return {x for x in g.subjects(RDF.type, cls) if isinstance(x, URIRef)}


def scan_gtfs(path):
    """Balayage XML mémoire bornée : fichier GTFS de ~110 Mo.

    Attend un RDF/XML plat (rdf:RDF puis rdf:Description ou éléments typés).
    Lit aussi l'axiome de hiérarchie de Shapes afin d'éviter l'ancien conflit DRT.
    """
    rdf = '{' + str(RDF) + '}'
    rdf_type = rdf + 'type'
    rdf_resource = rdf + 'resource'
    xmlbase = '{http://www.w3.org/XML/1998/namespace}base'
    sub_class = '{' + str(RDFS) + '}subClassOf'
    stack = []
    stops, ontologies, parents = set(), set(), set()
    for action, elem in ET.iterparse(str(path), events=('start', 'end')):
        if action == 'start':
            base = urljoin(stack[-1][1] if stack else path.resolve().as_uri(), elem.get(xmlbase, ''))
            stack.append((elem, base))
            if len(stack) == 1 and elem.tag != rdf + 'RDF':
                raise ValueError('GTFS : export RDF/XML plat requis pour scan_gtfs.')
            continue
        if len(stack) == 2:
            base = stack[-1][1]
            about = elem.get(rdf + 'about')
            if about is not None:
                subject = URIRef(urljoin(base, about))
                classes = {
                    URIRef(urljoin(urljoin(base, child.get(xmlbase, '')), child.get(rdf_resource)))
                    for child in elem if child.tag == rdf_type and child.get(rdf_resource) is not None
                }
                if elem.tag != rdf + 'Description' and elem.tag.startswith('{'):
                    classes.add(URIRef(elem.tag[1:].replace('}', '', 1)))
                if GTFS.Stops in classes:
                    stops.add(subject)
                if OWL.Ontology in classes:
                    ontologies.add(subject)
                if subject == GTFS.Shapes:
                    parents.update(
                        URIRef(urljoin(base, child.get(rdf_resource)))
                        for child in elem if child.tag == sub_class and child.get(rdf_resource)
                    )
            stack[0][0].remove(elem)
            elem.clear()
        stack.pop()
    if len(ontologies) != 1 or not stops:
        raise ValueError('GTFS : ontologie non unique ou aucun arrêt déclaré.')
    print(f'GTFS : {len(stops)} arrêts ; Shapes parents = {[str(v) for v in parents]}', flush=True)
    return stops, next(iter(ontologies)), parents


def local_time(dt):
    """Convertit dt en Europe/Paris et détecte les heures ambiguës ou inexistantes."""
    if dt.tzinfo is not None and dt.utcoffset() is not None:
        return dt.astimezone(PARIS)
    candidates = [dt.replace(tzinfo=PARIS, fold=f) for f in (0, 1)]
    valid = [c for c in candidates if c.astimezone(timezone.utc).astimezone(PARIS).replace(tzinfo=None) == dt]
    if not valid or (len(valid) == 2 and valid[0].utcoffset() != valid[1].utcoffset()):
        raise ValueError(f'Heure locale ambiguë ou inexistante : {dt} (Europe/Paris)')
    return valid[0]


def parse_dt(value):
    """Lit une date ISO (Z accepté) et la convertit en heure de Paris ; sinon None."""
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return local_time(dt)
    except (ValueError, TypeError):
        return None


def timestamp(dt, datatype=XSD.dateTime):
    """Crée un littéral RDF horodaté, à la seconde, dans le fuseau Europe/Paris."""
    return Literal(local_time(dt).isoformat(timespec='seconds'), datatype=datatype)


def require_schema(schema):
    """Contrôle les classes, propriétés, types de fermeture et ranges requis.
    Le graphe schema est une vue de contrôle composée de plusieurs ontologies ;
    les déclarations y sont examinées sans être copiées dans le RDF DRT de sortie.
    """
    for cls in (SEM.Event, SEM.EventType, SEM.Time, SEM.Place, C4.Event,
                EV.PlaceImpact, TIME.Interval, TIME.Instant, INF.Road_segment, GTFS.Stops, DRT.Reservation, DRT.Trips):
        if (cls, RDF.type, OWL.Class) not in schema and (cls, RDF.type, RDFS.Class) not in schema:
            raise RuntimeError(f'Classe requise absente : {cls}')
    for prop in (EV.HasImpact, EV.HasLocation, EV.ImpactsOnPlace,
                 SEM.eventType, SEM.hasTime, TIME.hasBeginning, TIME.hasEnd, GEO.sfIntersects,
                 DRT.Departs_from, DRT.Arrives_at, DRT.hasPickupLocation, DRT.hasDropoffLocation, DRT.wait_at, DRT.StopAt):
        if (prop, RDF.type, OWL.ObjectProperty) not in schema:
            raise RuntimeError(f'ObjectProperty absente : {prop}')
    for prop in (SEM.hasBeginTimeStamp, SEM.hasEndTimeStamp, TIME.inXSDDateTimeStamp):
        if (prop, RDF.type, OWL.DatatypeProperty) not in schema:
            raise RuntimeError(f'DataProperty absente : {prop}')
    if (TIME.inXSDDateTimeStamp, RDFS.range, URIRef(str(XSD) + "dateTimeStamp")) not in schema:
        raise RuntimeError('OWL-Time : range de inXSDDateTimeStamp différent de xsd:dateTimeStamp')
    children = {c for c in schema.transitive_subjects(RDFS.subClassOf, SEM.EventType)}
    for name in {sc[2] for sc in SCENARIOS}:
        cl = TD[name]
        if cl not in children or (cl, RDF.type, OWL.Class) not in schema:
            raise RuntimeError(f'Classe de perturbation existante introuvable : {cl}')
    for prop in (INF.isBlocked, GTFS.isUnavailable):
        if (prop, RDF.type, OWL.DatatypeProperty) not in schema or (prop, RDFS.range, XSD.boolean) not in schema:
            raise RuntimeError(f'Propriété booléenne attendue : {prop}')
    for prop in (DRT.selectedPickupTime, DRT.selectedDropoffTime):
        if (prop, RDF.type, OWL.DatatypeProperty) not in schema or (prop, RDFS.range, XSD.dateTime) not in schema:
            raise RuntimeError(f'Propriété dateTime attendue : {prop}')
    print('Classes/propriétés existantes validées (aucune nouvelle classe).', flush=True)



SWRL = Namespace('http://www.w3.org/2003/11/swrl#')


def require_current_rules(g):
    """Vérifie les signatures et les liaisons de variables S2/S7/S17 de la capture.
    Ne modifie jamais les règles. Une ancienne TBox provoque un arrêt sans écriture.
    """
    from itertools import permutations
    def signature(atoms, variables):
        """Normalise les atomes SWRL selon une correspondance des variables à comparer."""
        result = set()
        for a in atoms:
            cls = g.value(a, SWRL.classPredicate)
            prop = g.value(a, SWRL.propertyPredicate)
            pred = cls if cls is not None else prop
            if pred is None:
                return None
            args = [g.value(a, SWRL.argument1)]
            if prop is not None:
                args.append(g.value(a, SWRL.argument2))
            result.add((pred, *(variables.get(v, v) for v in args)))
        return result
    common = {(SEM.Event, 'e'), (SEM.eventType, 'e', 't'),
              (EV.HasImpact, 'e', 'i'), (EV.PlaceImpact, 'i'),
              (EV.ImpactsOnPlace, 'i', 's')}
    truth = Literal(True)
    expectations = {
        'S2': (common | {(TD.RoadClosure, 't'), (GTFS.Stops, 's')},
               {(GTFS.isUnavailable, 's', truth)}, ('e','t','i','s')),
        'S7': (common | {(TD.BlockadeOrBarrier, 't'), (INF.Road_segment, 's')},
               {(INF.isBlocked, 's', truth)}, ('e','t','i','s')),
        'S17': ({(INF.Road_segment,'s'), (INF.isBlocked,'s',truth),
                 (GEO.sfIntersects,'s','a'), (GTFS.Stops,'a')},
                {(GTFS.isUnavailable,'a',truth)}, ('s','a')),
    }
    errors = []
    for label, (body_expected, head_expected, names) in expectations.items():
        matches = [r for r in g.subjects(RDF.type, SWRL.Imp)
                   if any(str(v) == label for v in g.objects(r, RDFS.label))]
        if len(matches) != 1:
            errors.append(f'{label} : règle absente ou ambiguë'); continue
        rule = matches[0]
        if any(str(p).endswith('isRuleEnabled') and str(o).lower() in ('false','0')
               for p,o in g.predicate_objects(rule)):
            errors.append(f'{label} : règle désactivée'); continue
        body = list(g.items(g.value(rule, SWRL.body)))
        head = list(g.items(g.value(rule, SWRL.head)))
        variables = sorted({v for a in body+head for p in (SWRL.argument1,SWRL.argument2)
                            for v in g.objects(a,p) if (v,RDF.type,SWRL.Variable) in g},key=str)
        if len(variables) != len(names) or not any(
            signature(body, m) == body_expected and signature(head,m) == head_expected
            for m in (dict(zip(variables, n)) for n in permutations(names))):
            errors.append(f'{label} : corps ou conclusion différents de la capture actuelle')
    if errors:
        raise RuntimeError('Règles SWRL non conformes dans DRT_instances.rdf ; aucune écriture. '
                           'Synchroniser les règles avec la version actuelle dans Protégé : '
                           + '; '.join(errors))
    print('Règles S2, S7 et S17 conformes à la capture (contrôle structurel, pas un raisonnement).')


def repair_links(g, gtfs_stops):
    """Harmonise UNIQUEMENT les anciennes références de réservation stop_N,
    lorsque stop_N est absent de GTFS et stop_DRT_N existe effectivement.
    Supprime aussi le rdf:type GTFS.Stops local des faux individus anciens.
    """
    props = (DRT.Departs_from, DRT.Arrives_at, DRT.wait_at, DRT.StopAt, DRT.hasPickupLocation, DRT.hasDropoffLocation)
    refs = {o for prop in props for o in g.objects(None, prop) if isinstance(o, URIRef)}
    old_prefix = str(GTFS) + 'stop_'
    old = {x for x in refs if str(x).startswith(old_prefix) and not str(x).startswith(str(GTFS) + 'stop_DRT_')}
    mapping = {}
    for x in old:
        if x in gtfs_stops:
            continue   # C'est un vrai arrêt GTFS, ne pas le renommer.
        suffix = str(x)[len(old_prefix):]
        new = GTFS['stop_DRT_' + suffix]
        if new not in gtfs_stops:
            raise ValueError(f'Arrêt DRT non raccordable au GTFS : {x} -> {new} (absent).')
        mapping[x] = new
    rewritten = 0
    for prop in props:
        for s, o in list(g.subject_objects(prop)):
            if o in mapping:
                g.remove((s, prop, o))
                g.add((s, prop, mapping[o]))
                rewritten += 1
    for old in mapping:
        # Supprimer uniquement l'ancienne assertion de type générée dans DRT.
        g.remove((old, RDF.type, GTFS.Stops))
    print(f'Références DRT → arrêts GTFS harmonisées : {rewritten} triplets, {len(mapping)} URI.', flush=True)
    if not rewritten:
        print('Aucune ancienne référence à corriger ; le contrôle des arrêts GTFS suit.', flush=True)
    return rewritten, mapping


def repair_shapes_axiom(g, parents):
    """Supprime UN ancien axiome local contradictoire si et seulement si GTFS
    indique Shapes ⊑ geo:Feature. Ne touche jamais au fichier GTFS importé.
    """
    incompatible = (GTFS.Shapes, RDFS.subClassOf, GEO.Geometry)
    if incompatible in g:
        if GEO.Feature not in parents or GEO.Geometry in parents:
            raise ValueError('DRT contient Shapes ⊑ Geometry ; GTFS non confirmé Feature. Correction manuelle requise.')
        g.remove(incompatible)
        print('DRT : ancien axiome local Shapes ⊑ geo:Geometry retiré (GTFS définit Shapes ⊑ Feature).', flush=True)
        return True
    return False


def booking_stop_activity(g):
    """Priorité aux relations explicites Reservation -> Stops du modèle 1.1.0.
    Repli sur les URI trip_<id> (réel) et trip_solver_<id> (solveur).
    Les annulations ne sont pas comptées ; aucun arrêt n'est créé.
    """
    uses = defaultdict(list)
    for res in sorted(typed(g, DRT.Reservation), key=str):
        local = str(res).removeprefix(str(DRT))
        trip = DRT['trip_' + local[len('reservation_'):]] if local.startswith('reservation_') else None
        if trip is not None and (trip, RDF.type, DRT.Trips) not in g:
            trip = None
        status = str(next(g.objects(res, DRT.status), '')).lower()
        if any(word in status for word in ('cancel', 'annul')):
            continue
        for resprop, tripprop, timeprop in (
            (DRT.hasPickupLocation, DRT.Departs_from, DRT.selectedPickupTime),
            (DRT.hasDropoffLocation, DRT.Arrives_at, DRT.selectedDropoffTime)):
            direct = set(g.objects(res, resprop))
            via_trip = set(g.objects(trip, tripprop)) if trip is not None else set()
            if direct and via_trip and direct != via_trip:
                raise ValueError(f'Arrêts contradictoires entre réservation et trajet : {res} {resprop}')
            refs = direct or via_trip
            if len(refs) > 1:
                raise ValueError(f'Plusieurs arrêts pour {res} {resprop}')
            date = parse_dt(next(g.objects(res, timeprop), None))
            if date is None:
                continue
            for stop in refs:
                if isinstance(stop, URIRef):
                    uses[stop].append((date, str(res), str(trip) if trip is not None else ''))
    return uses


def road_base(uri):
    """Regroupe les segments OSM _F et _B sous la même clé de section physique."""
    name = str(uri)
    return name[:-2] if name.endswith(('_F', '_B')) and name.startswith(str(INF) + 'OSM_seg_') else name


def spatial_links(urban, segments, stops, uses):
    """Retrouve les raccordements utiles à la simulation.

    Accepte les relations sfIntersects entre entités ou entre leurs géométries
    (hasGeometry / hasDefaultGeometry), dans les deux orientations.
    Il s'agit de la lecture des raccordements existants pour la simulation,
    pas d'une inférence GeoSPARQL ni d'une matérialisation de triplets OWL.

    Retourne également les liens directs au niveau des entités afin de
    distinguer les raccordements géométriques des prémisses de S17.
    """
    active_stops = stops & {stop for stop, activities in uses.items() if activities}
    relevant = segments | active_stops
    owners = defaultdict(set)
    for prop in (GEO.hasGeometry, GEO.hasDefaultGeometry):
        for entity, geometry in urban.subject_objects(prop):
            if entity in relevant:
                owners[geometry].add(entity)

    direct_pairs, geometry_pairs, s17_pairs = set(), set(), set()
    for left, right in urban.subject_objects(GEO.sfIntersects):
        # S17 telle qu'elle existe : sfIntersects(segment, arrêt).
        if left in segments and right in active_stops:
            direct_pairs.add((left, right))
            s17_pairs.add((left, right))
        elif right in segments and left in active_stops:
            direct_pairs.add((right, left))

        left_entities = owners.get(left, set()) | ({left} if left in relevant else set())
        right_entities = owners.get(right, set()) | ({right} if right in relevant else set())
        for entity_a in left_entities:
            for entity_b in right_entities:
                if entity_a in segments and entity_b in active_stops:
                    pair = (entity_a, entity_b)
                elif entity_b in segments and entity_a in active_stops:
                    pair = (entity_b, entity_a)
                else:
                    continue
                if (left, right) != pair and (right, left) != pair:
                    geometry_pairs.add(pair)

    links = defaultdict(set)
    for segment, stop in direct_pairs | geometry_pairs:
        links[segment].add(stop)
    print(f'Raccordements segment-arrêt directs : {len(direct_pairs)} ; '
          f'via les géométries : {len(geometry_pairs)} ; '
          f'distincts : {len(direct_pairs | geometry_pairs)}.', flush=True)
    print(f'Arrêts actifs raccordés avant regroupement des sens : '
          f'{len({stop for linked in links.values() for stop in linked})}.', flush=True)
    return links, s17_pairs


def rank_places(urban, segments, stops, uses):
    """Sélectionne 6 sections routières distinctes et 4 arrêts actifs.
    Classe les lieux par nombre d'activités associées et par URI en cas d'égalité.
    Retourne (segments sélectionnés, arrêts sélectionnés, liens, paires S17 directes).
    Lève RuntimeError si le nombre de lieux liés aux réservations est insuffisant.
    """
    links, s17_pairs = spatial_links(urban, segments, stops, uses)
    # Le choix privilégie un lien spatial réellement présent ET une réservation.
    # Regrouper les arrêts liés aux deux sens d'une même section physique.
    grouped = defaultdict(set)
    for seg, linked in links.items():
        grouped[road_base(seg)].update(linked)
    for seg in segments:
        if road_base(seg) in grouped:
            links[seg].update(grouped[road_base(seg)])
    candidate_segments = sorted(links, key=lambda s: (-sum(len(uses[st]) for st in links[s]), str(s)))
    candidate_stops = sorted({st for stset in links.values() for st in stset},
                             key=lambda st: (-len(uses[st]), str(st)))
    if len(candidate_segments) < 6 or len(candidate_stops) < 10:
        raise RuntimeError(
            f'Pas assez de lieux réellement liés aux réservations : {len(candidate_segments)} segments, '
            f'{len(candidate_stops)} arrêts. Vérifier les dates des réservations et les liens GeoSPARQL du fichier Urban.'
        )
    selected_segments, anchors, road_bases = [], set(), set()
    # Le suffixe OSM *_F ou *_B représente deux sens d'une même section physique.
    # On évite de simuler deux incidents sur les deux sens de la même section.

    for seg in candidate_segments:
        if len(selected_segments) == 6:
            break
        if road_base(seg) in road_bases:
            continue
        stops_for_seg = sorted(links[seg], key=lambda st: (-len(uses[st]), str(st)))
        if any(st not in anchors for st in stops_for_seg):
            selected_segments.append(seg)
            road_bases.add(road_base(seg))
            anchors.add(next(st for st in stops_for_seg if st not in anchors))
    for seg in candidate_segments:
        if len(selected_segments) == 6:
            break
        if road_base(seg) not in road_bases:
            selected_segments.append(seg)
            road_bases.add(road_base(seg))
    if len(selected_segments) < 6:
        raise RuntimeError('Moins de six sections routières distinctes sont liées aux réservations.')
    selected_stops = sorted([s for s in candidate_stops if s not in anchors],
                            key=lambda s: (-len(uses[s]), str(s)))[:4]
    if len(selected_stops) < 4:
        raise RuntimeError('Impossible de sélectionner quatre arrêts distincts.')
    return selected_segments, selected_stops, links, s17_pairs


def event_time(family, target, links, uses, minutes):
    """Calcule la période fictive autour de l'activité médiane du lieu affecté.
    Début = activité médiane moins 10 min ; fin = début + minutes. Les additions
    sont réalisées en UTC, puis reconverties à Paris. Retourne début, fin,
    heure de référence, nombre de réservations distinctes et URI de réservation/trajet.
    """
    affected_stops = links[target] if family == 'segment' else {target}
    activities = sorted(
        (datum for stop in affected_stops for datum in uses.get(stop, [])),
        key=lambda data: (data[0], data[1])
    )
    if not activities:
        raise ValueError(f'Aucune réservation horaire pour {target}')
    # La médiane évite un événement calé systématiquement sur la toute première demande.
    center, reservation, trip = activities[len(activities)//2]
    begin = (center.astimezone(timezone.utc) - timedelta(minutes=10)).astimezone(PARIS)
    end = (begin.astimezone(timezone.utc) + timedelta(minutes=minutes)).astimezone(PARIS)
    return begin, end, center, len({r for _, r, _ in activities}), reservation, trip


def generated(node):
    """Indique si une URI du namespace DRT porte un préfixe réservé aux simulations."""
    if not isinstance(node, URIRef) or not str(node).startswith(str(DRT)):
        return False
    name = str(node)[len(str(DRT)):]
    return name.startswith(GENERATED_PREFIXES)


def purge(g):
    """Supprime les individus simulés précédents et leurs liens entrants/sortants.
    Refuse de supprimer un élément du schéma ou un prédicat ; retourne le nombre
    d'URI sélectionnées. Le graphe g est modifié en place.
    """
    victims = {s for s in g.subjects() if generated(s)} | {o for o in g.objects() if generated(o)}
    for s in victims:
        if any((s, RDF.type, kind) in g for kind in (OWL.Class, RDFS.Class, OWL.Ontology, OWL.ObjectProperty, OWL.DatatypeProperty, OWL.AnnotationProperty, RDFS.Datatype)) or any(g.triples((None, s, None))):
            raise RuntimeError(f'Purge refusée sur classe/ontologie : {s}')
        g.remove((s, None, None))
        g.remove((None, None, s))
    return len(victims)


def create_event(g, index, family, cause, closure_type, target, start, end, description, targets=None):
    """Crée les assertions d'un événement fictif, de son impact, de son type et du temps.
    :param g: Graphe DRT modifié en place.
    :param index: Numéro du scénario utilisé pour former les URI.
    :param family: 'segment' ou 'stop'.
    :param cause: Cause descriptive du scénario (non utilisée pour typer l'événement).
    :param closure_type: Unique type SEM/TD compatible avec le lieu.
    :param target: Lieu principal affecté.
    :param start: Début de la perturbation.
    :param end: Fin de la perturbation.
    :param description: Texte de scénario ajouté comme commentaire.
    :param targets: Liste optionnelle des lieux (par ex. deux sens d'une section).
    :return: URI de l'événement, URI de l'impact, liste à un élément du type SEM.
    Les assertions isBlocked, isUnavailable et sfIntersects ne sont pas créées ici.
    """
    expected = {'segment': 'BlockadeOrBarrier', 'stop': 'RoadClosure'}
    if closure_type != expected.get(family):
        raise ValueError(f'Type de fermeture incompatible avec S2/S7 : {family}, {closure_type}')
    ix = f'{index:03d}'
    event, impact = DRT['Ev_SIM_' + ix], DRT['Imp_SIM_' + ix]
    interval, instant_start, instant_end = (
        DRT[p + ix] for p in ('Tm_SIM_', 'Ts_SIM_', 'Te_SIM_')
    )
    for ind, cls in ((event, SEM.Event), (event, C4.Event),
                     (impact, EV.PlaceImpact),
                     (interval, SEM.Time), (interval, TIME.Interval),
                     (instant_start, TIME.Instant), (instant_end, TIME.Instant)):
        g.add((ind, RDF.type, OWL.NamedIndividual))
        g.add((ind, RDF.type, cls))
    g.add((event, RDFS.label, Literal(f'SIMULATION {index:02d} — {closure_type} — {family}', lang='fr')))
    g.add((event, RDFS.comment, Literal(description, lang='fr')))
    g.add((event, EV.HasImpact, impact))
    for place in (targets if targets is not None else (target,)):
        g.add((event, EV.HasLocation, place))
        g.add((impact, EV.ImpactsOnPlace, place))
    g.add((event, SEM.hasTime, interval))
    g.add((event, SEM.hasBeginTimeStamp, timestamp(start)))
    g.add((event, SEM.hasEndTimeStamp, timestamp(end)))
    g.add((interval, TIME.hasBeginning, instant_start))
    g.add((interval, TIME.hasEnd, instant_end))
    g.add((instant_start, TIME.inXSDDateTimeStamp, timestamp(start, URIRef(str(XSD) + "dateTimeStamp"))))
    g.add((instant_end, TIME.inXSDDateTimeStamp, timestamp(end, URIRef(str(XSD) + "dateTimeStamp"))))
    # Un seul lien sem:eventType par événement ; aucun type ajouté pour la cause.
    t = DRT['Type_SIM_' + closure_type]
    g.add((t, RDF.type, OWL.NamedIndividual))
    g.add((t, RDF.type, TD[closure_type]))
    g.add((event, SEM.eventType, t))
    if set(g.objects(event, SEM.eventType)) != {t}:
        raise RuntimeError(f'Type unique non respecté : {event}')
    return event, impact, [t]


def save_safely(g, out, readonly_paths, dry_run, manifest):
    """Enregistre le graphe DRT après comparaison RDF isomorphe et sauvegarde .bak.
    Écrit aussi le journal CSV manifest ; les références readonly_paths ne peuvent
    pas être remplacées. En dry_run, aucune écriture n'est effectuée.
    """
    if dry_run:
        print('Mode --dry-run : aucun fichier modifié.', flush=True)
        return
    if out.resolve() in {p.resolve() for p in readonly_paths}:
        raise ValueError('Interdit de sauvegarder DRT dans une ontologie importée.')
    log = proteger_sortie(out.with_name('simulation_10_evenements_DRT_type_unique.csv'))
    out.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    fd, name = tempfile.mkstemp(prefix='.events_', suffix='.rdf', dir=out.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        g.serialize(destination=str(tmp), format='xml')
        check = Graph().parse(str(tmp), format='xml')
        if not isomorphic(g, check):
            raise RuntimeError('Le RDF/XML sauvegardé ne correspond pas au graphe en mémoire.')
        if out.exists():
            backup = out.with_name(out.name + '.' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.bak')
            shutil.copy2(out, backup)
            print(f'Sauvegarde créée : {backup}', flush=True)
        os.replace(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink()
    with log.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(manifest[0]))
        writer.writeheader()
        writer.writerows(manifest)
    print(f'Fichier DRT écrit : {out}\nJournal CSV : {log}', flush=True)


def main():
    """Exécute le pipeline de validation, sélection, purge et création des 10 scénarios.
    Contrôle les règles et imports, l'activité DRT et la disponibilité des lieux,
    puis prépare le manifeste CSV. Ne lance pas les inférences SWRL.
    """
    global ONTOLOGY_DIR, BASE_DIR
    # Permet de conserver les chemins Windows d'origine ou de spécifier une
    # autre copie locale de l'ontologie, sans toucher au dossier initial.
    # Les fichiers de modèle et les instances sont séparés ; le dossier racine
    # peut être passé en ligne de commande avec --ontology-dir.
    root_parser = argparse.ArgumentParser(add_help=False)
    root_parser.add_argument('--ontology-dir', type=Path, default=ONTOLOGY_DIR)
    root_args, _ = root_parser.parse_known_args()
    ONTOLOGY_DIR = root_args.ontology_dir
    BASE_DIR = ONTOLOGY_DIR / 'instances'
    p = argparse.ArgumentParser(description=__doc__, parents=[root_parser])
    p.add_argument('--drt', type=Path, default=BASE_DIR / 'DRT_instances.rdf')
    p.add_argument('--urban', type=Path, default=BASE_DIR / 'Urban_Infrastructure_instances.rdf')
    p.add_argument('--gtfs', type=Path, default=BASE_DIR / 'GTFS_instances.rdf')
    p.add_argument('--gtfs-schema', type=Path, default=reference_file('GTFS_sans_instances.rdf', 'GTFS.rdf'))
    p.add_argument('--events', type=Path, default=reference_file('Events.rdf', 'Events(2).rdf'))
    p.add_argument('--td', type=Path, default=reference_file('transportdisruption.owl', 'transportdisruption(2).owl'))
    p.add_argument('--sem', type=Path, default=ONTOLOGY_DIR / 'Sem_Event.rdf')
    p.add_argument('--time', type=Path, default=reference_file('owltime.rdf', 'owltime(20261128-195528).rdf'))
    p.add_argument('--geo', type=Path, default=reference_file('geo.rdf', 'geo(20261128-195528).rdf'))
    p.add_argument('--output', type=Path, help='Sortie DRT ; par défaut le fichier --drt (avec .bak).')
    p.add_argument('--no-repair-stop-links', action='store_true',
                   help='Ne pas migrer les anciennes références stop_N vers stop_DRT_N.')
    p.add_argument('--no-repair-stale-shapes', action='store_true',
                   help='Option conservée pour compatibilité : aucune correction de TBox.')
    p.add_argument('--repair-stale-shapes', action='store_true',
                   help='Autoriser explicitement le retrait de l’ancien axiome local Shapes ⊑ geo:Geometry (DRT instancié seulement).')
    p.add_argument('--dry-run', action='store_true', help='Afficher les 10 scénarios sans écrire.')
    a = p.parse_args()
    a.output = proteger_sortie(a.output or a.drt)
    a.drt = proteger_sortie(a.drt)
    if a.output.suffix.lower() != '.rdf':
        raise ValueError('La sortie DRT doit être un fichier .rdf.')
    readonly = [a.events, a.td, a.sem, a.time, a.geo, a.urban, a.gtfs, a.gtfs_schema]
    if a.output in {p.resolve() for p in readonly}:
        raise ValueError('La sortie DRT ne peut pas écraser une ontologie de référence.')
    if a.output.exists() and a.output != a.drt and ontology_id(load(a.output), 'Sortie existante') != URIRef(str(DRT).rstrip('#')):
        raise ValueError('La sortie existante ne correspond pas à DRT.')
    g = load(a.drt)
    # Contrôles structurels préalables : les signatures SWRL sont comparées,
    # mais aucune règle n'est exécutée par un moteur de raisonnement.
    require_current_rules(g)
    urban = load(a.urban)
    stops, gtfs_iri, shape_parents = scan_gtfs(a.gtfs)
    egraph, tdgraph, semgraph, timegraph, geograph = (
        load(f) for f in (a.events, a.td, a.sem, a.time, a.geo)
    )
    # Contrôler les schémas sur un petit graphe, sans importer les données GTFS de 110 Mo.
    gtfs_schema = load(a.gtfs_schema)
    schema = egraph + tdgraph + semgraph + timegraph + geograph + gtfs_schema
    # Ne pas recopier les axiomes dans DRT. Valider les déclarations locales nécessaires.
    for local_graph in (g, urban):
        for kind in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty):
            for term in local_graph.subjects(RDF.type, kind):
                schema.add((term, RDF.type, kind))
                for pred in (RDFS.range, RDFS.domain):
                    for value in local_graph.objects(term, pred):
                        schema.add((term, pred, value))
    require_schema(schema)
    if (INF.isBlocked, RDF.type, OWL.DatatypeProperty) not in urban or (INF.isBlocked, RDFS.range, XSD.boolean) not in urban:
        raise RuntimeError('Urban : inf:isBlocked n’est pas une DatatypeProperty xsd:boolean.')
    drt_iri = ontology_id(g, 'DRT')
    expected_roots = ((drt_iri, str(DRT).rstrip('#')), (gtfs_iri, str(GTFS).rstrip('#')),
                      (ontology_id(gtfs_schema, 'GTFS source'), str(GTFS).rstrip('#')),
                      (ontology_id(urban, 'Urban'), str(INF).rstrip('#')),
                      (ontology_id(egraph, 'Events'), str(EV).rstrip('#')),
                      (ontology_id(tdgraph, 'TD'), str(TD).rstrip('#')),
                      (ontology_id(timegraph, 'OWL-Time'), str(TIME).rstrip('#')),
                      (ontology_id(geograph, 'GeoSPARQL'), str(GEO).rstrip('#')))
    for actual, expected in expected_roots:
        if actual != URIRef(expected):
            raise ValueError(f'IRI ontologique inattendue : {actual} ; attendu : {expected}')
    # Les imports du modèle 1.1.0 existent déjà. Ne pas les changer.
    imported = set(g.objects(drt_iri, OWL.imports))
    for graph in (egraph, urban, gtfs_schema, tdgraph, timegraph, geograph):
        root = ontology_id(graph, 'Import')
        accepted = {root, *graph.objects(root, OWL.versionIRI)}
        if not accepted & imported:
            raise ValueError(f'Import absent de DRT : {root}. Corriger le modèle avant instanciation.')
    print('Imports OWL existants conservés. SEM lu localement sans déclaration owl:Ontology requise.')
    for prefix, ns in [('drt', DRT), ('evt', EV), ('sem', SEM), ('td', TD),
                       ('inf', INF), ('gtfs', GTFS), ('geo', GEO), ('time', TIME)]:
        g.bind(prefix, ns)
    if GEO.Feature not in shape_parents or GEO.Geometry in shape_parents:
        raise ValueError('GTFS instancié non conforme : Shapes doit être une Feature et non une Geometry.')
    if (GTFS.Shapes, RDFS.subClassOf, GEO.Geometry) in g:
        if a.repair_stale_shapes and not a.no_repair_stale_shapes:
            repair_shapes_axiom(g, shape_parents)
        else:
            raise ValueError('Ancien axiome Shapes ⊑ Geometry dans DRT. Corriger ou utiliser --repair-stale-shapes.')
    if not a.no_repair_stop_links:
        repair_links(g, stops)
    else:
        print('ATTENTION : aucune réparation des URI des arrêts demandée.')
    all_refs = {o for p in (DRT.Departs_from, DRT.Arrives_at, DRT.hasPickupLocation, DRT.hasDropoffLocation, DRT.wait_at, DRT.StopAt) for o in g.objects(None, p)}
    if all_refs - stops:
        raise RuntimeError(f'{len(all_refs-stops)} arrêts de trajets DRT ne sont pas dans GTFS ; '
                           'aucune simulation sûre possible. Retire --no-repair-stop-links si besoin.')
    print(f'Contrôle DRT/GTFS : {len(all_refs)} arrêts référencés, 0 absent de GTFS.', flush=True)
    # Les activités datées de réservation servent de base à la sélection des lieux.
    uses = booking_stop_activity(g)
    if not uses:
        raise ValueError('Aucune réservation active avec date et arrêt : vérifier les instances DRT et les nouvelles IRI.')
    segments = {s for s in typed(urban, INF.Road_segment) if str(s).startswith(str(INF))}
    directions = defaultdict(set)
    for seg in segments:
        directions[road_base(seg)].add(seg)
    segs, targets_stop, links, s17_pairs = rank_places(urban, segments, stops, uses)
    print(f'Segments : {len(segments)} ; arrêts GTFS : {len(stops)} ; '
          f'arrêts de réservation actifs : {len(uses)} ; segments raccordés : {len(links)}', flush=True)
    # Ne pas confondre le raccordement utilisé pour choisir une perturbation
    # avec la relation directe requise dans le corps de la règle SWRL S17.
    for seg in segs:
        direct_s17 = {stop for direction, stop in s17_pairs
                      if direction in directions[road_base(seg)]}
        missing = links[seg] - direct_s17
        if missing:
            print(f'ATTENTION S17 : {str(seg).rsplit("#", 1)[-1]} : '
                  f'{len(missing)} arrêt(s) raccordé(s) sans prémisse directe '
                  'sfIntersects(segment, arrêt) constatée dans Urban. '
                  'Leur indisponibilité via S17 n’est pas garantie.', flush=True)
    # La purge ciblée est limitée aux individus générés par simulation.
    # Le jeu de triplets précédent est conservé pour le contrôle final.
    purge_count = purge(g)
    previous = set(g)
    manifest = []
    for ix, ((family, cause, closure_type, minutes, description), target) in enumerate(
        zip(SCENARIOS, segs + targets_stop), 1
    ):
        # Hypothèse de simulation : fermeture matérialisée par des barrières pour S7,
        # fermeture de l’accès routier de l’arrêt pour S2.
        description += (' Barrières de fermeture sur la section (simulation).' if family == 'segment'
                        else ' Fermeture de l’accès routier à cet arrêt (simulation).')
        start, end, reference_time, booking_count, reservation, trip = event_time(
            family, target, links, uses, minutes
        )
        targets = sorted(directions[road_base(target)], key=str) if family == 'segment' else [target]
        event, impact, type_inds = create_event(
            g, ix, family, cause, closure_type, target, start, end, description, targets
        )
        row = dict(
            n=ix, event=str(event), scenario='FICTIF / BLOCAGE TOTAL',
            cause=cause, fermeture=closure_type, regle_attendue='S7' if family == 'segment' else 'S2', type_de_lieu=family,
            lieu=str(target), lieux_effectivement_impactes=';'.join(map(str, targets)),
            types_sem=';'.join(str(t) for t in type_inds), arrets_spatialement_lies=';'.join(sorted(map(str, links[target])))
            if family == 'segment' else str(target),
            arrets_avec_premisse_directe_S17=';'.join(sorted(
                str(stop) for stop in links[target] if any(
                    (direction, stop) in s17_pairs for direction in targets
                )
            )) if family == 'segment' else '',
            debut_paris=start.isoformat(), fin_paris=end.isoformat(), duree_minutes=minutes,
            reference_horaire_reservation=reference_time.isoformat(),
            reservations_referencees_sur_lieu=booking_count,
            reservation_exemple=reservation, trajet_exemple=trip,
            description=description,
        )
        manifest.append(row)
        print(f'{ix:02d} | {cause:20s} | {family:7s} | {str(target).rsplit("#",1)[-1]:31s} '
              f'| {start.isoformat()} | {booking_count} réservation(s)', flush=True)
        for statement in (
            (event, EV.HasImpact, impact), (impact, EV.ImpactsOnPlace, target),
            (event, SEM.eventType, DRT['Type_SIM_' + closure_type])
        ):
            if statement not in g:
                raise AssertionError(f'Assertion absente : {statement}')
    # Vérification globale avant toute écriture, après purge et régénération.
    for row in manifest:
        event = URIRef(row['event'])
        expected_type = DRT['Type_SIM_' + row['fermeture']]
        if set(g.objects(event, SEM.eventType)) != {expected_type}:
            raise RuntimeError(f'Type unique non respecté : {event}')
    print('Contrôle : exactement un sem:eventType pour chacun des 10 événements.')
    if len(manifest) != 10:
        raise AssertionError('La simulation ne contient pas exactement dix événements.')
    if not previous <= set(g):
        raise AssertionError('Des assertions non simulées ont été perdues.')
    if not imported <= set(g.objects(drt_iri, OWL.imports)):
        raise AssertionError('Imports OWL non préservés.')
    print(f'Purge : {purge_count} anciennes entités SIM ; génération : 6 segments + 4 arrêts.', flush=True)
    save_safely(g, a.output or a.drt, readonly, a.dry_run, manifest)
    print('À inférer via SWRL : inf:isBlocked (S7) et gtfs:isUnavailable (S2) ; '
          'S17 seulement si ses prémisses sont satisfaites. '
          'Aucun résultat de raisonnement n’est affirmé dans le RDF.', flush=True)
    print('ATTENTION : ces règles ne filtrent pas les événements par date. Le filtrage temporel doit être fait en amont du raisonnement dynamique.', flush=True)


if __name__ == '__main__':
    main()
