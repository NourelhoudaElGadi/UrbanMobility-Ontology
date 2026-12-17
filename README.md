# Urban-Mobility-Ontology
https://w3id.org/urbanmobility/ · documentation: https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/

A semantic knowledge base for urban mobility and public transportation, with a specific focus on Demand-Responsive Transport (DRT) services.

This repository holds the ontology (version 1.1.0), its documentation website, the SPARQL queries of its competency questions, the scripts that populate it and local copies of the ontologies that it reuses. Open `index.html`, or the GitHub Pages address of this repository.

## Contents

```
index.html, drt.html, gtfs.html,     documentation website (GitHub Pages)
infrastructure.html, event.html,
rules.html, assets/, diagrams/
ontology/                            the four modules and the ontologies they reuse
  drt.rdf, drt.ttl                     DRT core
  gtfs.rdf, gtfs.ttl                   GTFS service
  infrastructure.rdf, infrastructure.ttl   Urban infrastructure
  event.rdf, event.ttl                 Events and impacts
  geo.rdf                              GeoSPARQL 1.1
  owltime.rdf                          OWL-Time
  Sem_Event.rdf                        Simple Event Model (SEM)
  transportdisruption.owl              Transport Disruption ontology
  catalog-v001.xml                     catalog for Protégé
queries/                             SPARQL queries of the competency questions, with the script that runs them
instantiation scripts/               Python scripts that populate the modules
  instances_gtfs.py                    GTFS feed and stops of the on-demand service
  instances_osm_multiscale.py          OpenStreetMap, neighbourhoods and municipalities
  instances_bookings_drt.py            bookings of the on-demand service
  instances_evenements.py              simulated disruption events
```

## Modules

| Module | Prefix | Ontology IRI | Namespace | Files (without instances) |
|---|---|---|---|---|
| [DRT core](drt.html) | `DRT:` | `https://w3id.org/urbanmobility/drt` | `https://w3id.org/urbanmobility/drt#` | `ontology/drt.rdf`, `ontology/drt.ttl` |
| [GTFS service](gtfs.html) | `GTFS:` | `https://w3id.org/urbanmobility/gtfs` | `https://w3id.org/urbanmobility/gtfs#` | `ontology/gtfs.rdf`, `ontology/gtfs.ttl` |
| [Urban infrastructure](infrastructure.html) | `Infrastructure:` | `https://w3id.org/urbanmobility/infrastructure` | `https://w3id.org/urbanmobility/infrastructure#` | `ontology/infrastructure.rdf`, `ontology/infrastructure.ttl` |
| [Events and impacts](event.html) | `Events:` | `https://w3id.org/urbanmobility/event` | `https://w3id.org/urbanmobility/event#` | `ontology/event.rdf`, `ontology/event.ttl` |

The `.rdf` files (RDF/XML) are the reference files: the DRT file contains the SWRL rules. The `.ttl` files contain the same triples in Turtle, with the same prefixes.

The IRIs are persistent and dereferenceable through [w3id.org](https://w3id.org): a browser is redirected to the documentation page of the term, an RDF client (`Accept: text/turtle` or `application/rdf+xml`) to the ontology file. Version IRIs follow the pattern `https://w3id.org/urbanmobility/drt/1.1.0`.

## Imported ontologies

The folder `ontology/` also holds copies of the ontologies that the modules reuse:

| File | Ontology | Ontology IRI | Used by | Licence or rights |
|---|---|---|---|---|
| `geo.rdf` | [GeoSPARQL 1.1](https://docs.ogc.org/is/22-047r1/22-047r1.html) (`geosparql:`), OGC | `http://www.opengis.net/ont/geosparql` | DRT, GTFS, Infrastructure | [OGC licence](https://www.ogc.org/license), © 2021 Open Geospatial Consortium |
| `owltime.rdf` | [OWL-Time](https://www.w3.org/TR/owl-time/) (`time:`), W3C and OGC | `http://www.w3.org/2006/time` | DRT | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), © 2006-2017 W3C, OGC |
| `Sem_Event.rdf` | [Simple Event Model (SEM)](https://semanticweb.cs.vu.nl/2009/11/sem/) (`sem:`), VU Amsterdam | `http://semanticweb.cs.vu.nl/2009/11/sem/` | Events | © 2009 VU Semantic Web group, Web & Media |
| `transportdisruption.owl` | [Transport Disruption ontology](https://transportdisruption.github.io/transportdisruption.html) (`Dtx:`), D. Corsar, M. Markovic | `http://purl.org/td/transportdisruption` | DRT, Events | [LGPL 2.1](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html) |

The Transport Disruption ontology itself imports the [Event Ontology](http://motools.sourceforge.net/event/event.html) (`http://purl.org/NET/c4dm/event.owl`) and [FOAF](http://xmlns.com/foaf/0.1/). These two are not copied here: Protégé loads them from the web.

Two remarks on these copies:

- `event.rdf` includes the terms of SEM, so it does not import SEM: `Sem_Event.rdf` is provided for reference.
- In `transportdisruption.owl`, the classes `Dtx:TrafficElementEvent`, `Dtx:OperatorAction` and `Dtx:PublicTransportEvent` are subclasses of `sem:EventType`, and no longer of `event:Event`: an event of the knowledge graph is a `sem:Event`, linked with `sem:eventType` to an individual of one of these classes. The other axioms are unchanged.

## Opening the ontology in Protégé

Open `ontology/drt.rdf`. The catalog `ontology/catalog-v001.xml`, in the same folder, makes Protégé load the four modules and the imported ontologies from this folder, under their IRIs and version IRIs. Only the Event Ontology and FOAF are loaded from the web.

## SWRL rules of the YeloFlex application

The DRT module contains 16 SWRL rules written for the YeloFlex project, an on-demand transport service operated by autonomous shuttles in La Rochelle (France). They infer the physical state of road segments (comfortable or not), the road segments and stops blocked by events, and the categories of sensitive requests used by the route optimiser. Their thresholds are choices of that application, and the types of events that they test are examples taken from the Transport Disruption ontology. See the [rules page](rules.html).

Run them with a reasoner that supports SWRL built-ins (Pellet, or the SWRLTab of Protégé). HermiT does not accept SWRL built-ins.

## Competency questions

The folder [`queries/`](queries/) holds the SPARQL queries that answer the six competency questions of the ontology, the links between stops and places that they need, and a script that runs them on the files of the knowledge graph. The [documentation](https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/#cqs) shows each question with its query and an example of result.

## Knowledge graph

The knowledge graphs, that is the modules populated with their instances, are not in this repository: they are published on Zenodo under the Open Database License (ODbL 1.0). https://doi.org/10.5281/zenodo.25338039

The real requests of the on-demand service (August 2025) are not released yet, for lack of permission; the simulated requests are.

The documentation gives the [number of instances per class](https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/#kg) and the [data sources](https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/#data). The folder `instantiation scripts/` holds the Python scripts that create the instances; set the paths at the top of each script before running it.

## How to cite

Nourelhouda El Gadi, Esma Talhi, Alain Bouju (2026). *Urban-Mobility-Ontology* (version 1.1.0). Zenodo. https://doi.org/10.5281/zenodo.25338039

## Licence

The four modules of the Urban-Mobility-Ontology, the website and the queries: Creative Commons Attribution 4.0 (CC BY 4.0), https://creativecommons.org/licenses/by/4.0/

The file `queries/spatial_links.ttl` derives from the knowledge graph: Open Database License (ODbL 1.0), https://opendatacommons.org/licenses/odbl/1-0/

The imported ontologies of `ontology/` keep their own licences (see [Imported ontologies](#imported-ontologies)).
