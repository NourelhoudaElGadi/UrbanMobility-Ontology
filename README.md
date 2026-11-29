# Urban-Mobility-Ontology
https://w3id.org/urbanmobility/ · documentation: https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/

A semantic knowledge base for urban mobility and public transportation, with a specific focus on Demand-Responsive Transport (DRT) services.

This repository holds the ontology (version 1.1.0), its documentation website, local copies of the ontologies that it imports, and the knowledge graph (the modules populated with their instances). Open `index.html`, or the GitHub Pages address of this repository.

## Contents

```
index.html, drt.html, gtfs.html,     documentation website (GitHub Pages)
infrastructure.html, event.html,
rules.html, assets/, diagrams/
ontology/                            the four modules and the ontologies they import
  drt.rdf, drt.ttl                     DRT core
  gtfs.rdf, gtfs.ttl                   GTFS service
  infrastructure.rdf, infrastructure.ttl   Urban infrastructure
  event.rdf, event.ttl                 Events and impacts
  geo.rdf                              GeoSPARQL 1.1
  owltime.rdf                          OWL-Time
  Sem_Event.rdf                        Simple Event Model (SEM)
  transportdisruption.owl              Transport Disruption ontology
  catalog-v001.xml                     catalog for Protégé
instances/                           knowledge graph
  DRT_instances.rdf
  GTFS_instances.rdf.zip
  Urban_Infrastructure_instances.rdf.zip
  catalog-v001.xml
```

## Modules

| Module | Prefix | Ontology IRI | Namespace | Files (without instances) |
|---|---|---|---|---|
| [DRT core](drt.html) | `DRT:` | `https://w3id.org/urbanmobility/drt` | `https://w3id.org/urbanmobility/drt#` | `ontology/drt.rdf`, `ontology/drt.ttl` |
| [GTFS service](gtfs.html) | `GTFS:` | `https://w3id.org/urbanmobility/gtfs` | `https://w3id.org/urbanmobility/gtfs#` | `ontology/gtfs.rdf`, `ontology/gtfs.ttl` |
| [Urban infrastructure](infrastructure.html) | `Infrastructure:` | `https://w3id.org/urbanmobility/infrastructure` | `https://w3id.org/urbanmobility/infrastructure#` | `ontology/infrastructure.rdf`, `ontology/infrastructure.ttl` |
| [Events and impacts](event.html) | `Events:` | `https://w3id.org/urbanmobility/event` | `https://w3id.org/urbanmobility/event#` | `ontology/event.rdf`, `ontology/event.ttl` |

The `.rdf` files (RDF/XML) are the reference files. The `.ttl` files contain the same triples in Turtle, with the same prefixes.

The IRIs are persistent and dereferenceable through [w3id.org](https://w3id.org): a browser is redirected to the documentation page of the term, an RDF client (`Accept: text/turtle` or `application/rdf+xml`) to the ontology file. Version IRIs follow the pattern `https://w3id.org/urbanmobility/drt/1.1.0`.

## Imported ontologies

The folder `ontology/` also holds unchanged copies of the ontologies imported by the modules:

| File | Ontology | Ontology IRI | Imported by | Licence or rights |
|---|---|---|---|---|
| `geo.rdf` | [GeoSPARQL 1.1](https://docs.ogc.org/is/22-047r1/22-047r1.html) (`geosparql:`), OGC | `http://www.opengis.net/ont/geosparql` | DRT, GTFS, Infrastructure | [OGC licence](https://www.ogc.org/license), © 2021 Open Geospatial Consortium |
| `owltime.rdf` | [OWL-Time](https://www.w3.org/TR/owl-time/) (`time:`), W3C and OGC | `http://www.w3.org/2006/time` | DRT | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), © 2006-2017 W3C, OGC |
| `Sem_Event.rdf` | [Simple Event Model (SEM)](https://semanticweb.cs.vu.nl/2009/11/sem/) (`sem:`), VU Amsterdam | `http://semanticweb.cs.vu.nl/2009/11/sem/` | Events | © 2009 VU Semantic Web group, Web & Media |
| `transportdisruption.owl` | [Transport Disruption ontology](https://transportdisruption.github.io/transportdisruption.html) (`Dtx:`), D. Corsar, M. Markovic | `http://purl.org/td/transportdisruption` | DRT, Events | [LGPL 2.1](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html) |

The Transport Disruption ontology itself imports the [Event Ontology](http://motools.sourceforge.net/event/event.html) (`http://purl.org/NET/c4dm/event.owl`) and [FOAF](http://xmlns.com/foaf/0.1/). These two are not copied here: Protégé loads them from the web.

## Opening the ontology in Protégé

Open `ontology/drt.rdf`. The catalog `ontology/catalog-v001.xml`, in the same folder, makes Protégé load the four modules and the imported ontologies from this folder, under their IRIs and version IRIs. Only the Event Ontology and FOAF are loaded from the web.

## SWRL rules of the YeloFlex application

The DRT module contains 17 SWRL rules written for the YeloFlex project, an on-demand transport service operated by autonomous shuttles in La Rochelle (France). They infer the physical state of road segments (comfortable or not), the road segments and stops blocked by events, and the categories of sensitive requests used by the route optimiser. Their thresholds are choices of that application. See [rules.html](rules.html).

Run them with a reasoner that supports SWRL built-ins (Pellet, or the SWRLTab of Protégé). HermiT does not accept SWRL built-ins.

## Knowledge graph

The folder `instances/` holds the knowledge graph of version 1.1.0, that is the modules populated with their instances:

| File | Content |
|---|---|
| `DRT_instances.rdf` | DRT module with the customers, reservations, passengers, rides and trips, and 10 simulated events (`Ev_SIM_001` to `Ev_SIM_010`) and their impacts |
| `GTFS_instances.rdf.zip` | GTFS module with the public transport network: agency, routes, trips, stops, stop times, calendars, calendar dates and shapes |
| `Urban_Infrastructure_instances.rdf.zip` | Infrastructure module with the road network: road segments, intersections, streets, roundabouts, traffic signs and lights, neighbourhoods, municipalities and the DRT shuttles |

`GTFS_instances.rdf` (105 MB) and `Urban_Infrastructure_instances.rdf` (33 MB) are compressed, because GitHub refuses files over 100 MB. Unzip both in `instances/`, then open `instances/DRT_instances.rdf` in Protégé: the catalog `instances/catalog-v001.xml` links the GTFS and Infrastructure modules to their instance files, and the other imports to `ontology/`.

`Urban_Infrastructure_instances.rdf` contains data derived from OpenStreetMap, © OpenStreetMap contributors, available under the [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/).

Version 1.0.0 of the knowledge graph, with the former namespaces and names, is published on Zenodo: https://doi.org/10.5281/zenodo.20054329

## Changes in version 1.1.0

- Persistent w3id.org IRIs replace the `http://www.semanticweb.org/...` namespaces of version 1.0.0.
- Every class, property and individual has an English `rdfs:label` and `rdfs:comment`; the website shows the same text.
- Ontology metadata (title, description, creators, licence, version, citation, preferred prefix).
- Infrastructure: the 28 latitude and longitude properties are replaced by one property `Infrastructure:point`, a GeoSPARQL WKT point (`"POINT(longitude latitude)"^^geosparql:wktLiteral`).
- GTFS: datatypes aligned with the GTFS reference (identifiers, codes, languages, phone numbers and times as text; dates as `xsd:date`; sequences as non-negative integers).
- Corrections: links from DRT to GTFS restored, direction of `GTFS:hasException`, granularity individuals typed.
- Removed: `DRT:maxRideFactor`, `DRT:requestID`, `GTFS:coversArea`, `GTFS:operatesOnRoute` (same meaning as `GTFS:hasRoute`).
- Renamed (accents, apostrophe or spelling in the IRI):

| Version 1.0.0 | Version 1.1.0 |
|---|---|
| `DRT:Capacité` | `DRT:capacity` |
| `DRT:Cout` | `DRT:cost` |
| `DRT:duréeTrajet` | `DRT:journeyDuration` |
| `GTFS:adress` | `GTFS:address` |
| `GTFS:offersupportTo` | `GTFS:offersSupportTo` |
| `GTFS:appliesTotrip` | `GTFS:bookingRuleAppliesToTrip` |
| `Infrastructure:Type_d'activité` | `Infrastructure:activityType` |
| `Infrastructure:sinuosité` | `Infrastructure:segmentSinuosity` |
| `Infrastructure:Longeursegment` | `Infrastructure:LongueurSegment` |
| `Infrastructure:courvaturemax` | `Infrastructure:curvatureMax` |
| `Infrastructure:RondAbout` | `Infrastructure:Roundabout` |
| `Infrastructure:IdRondAbout` | `Infrastructure:IdRoundabout` |
| `Infrastructure:RondAboutEquippedBy` | `Infrastructure:RoundaboutEquippedBy` |

## How to cite

Nourelhouda El Gadi, Esma Talhi, Alain Bouju (2026). *Urban-Mobility-Ontology* (version 1.1.0). Zenodo. https://doi.org/10.5281/zenodo.20054329

## Licence

The four modules of the Urban-Mobility-Ontology and the website: Creative Commons Attribution 4.0 (CC BY 4.0), https://creativecommons.org/licenses/by/4.0/

The imported ontologies of `ontology/` keep their own licences (see [Imported ontologies](#imported-ontologies)).
