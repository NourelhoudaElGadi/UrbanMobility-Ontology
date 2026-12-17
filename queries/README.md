# Competency questions

SPARQL queries that answer the six competency questions of the Urban-Mobility-Ontology. The [documentation](https://nourelhoudaelgadi.github.io/UrbanMobility-Ontology/#cqs) shows the terms involved and an example of result for each question.

| File | Question |
|---|---|
| `CQ1_request_constraints.rq` | What are the passenger requirements and spatio-temporal constraints associated with a given on-demand transport request? |
| `CQ2a_scheduled_alternatives.rq`, `CQ2b_scheduled_connections.rq` | Which scheduled routes or services can potentially complement or provide alternatives to a given on-demand transport trip? |
| `CQ3_spatial_demand.rq` | In which neighbourhoods and municipalities is demand for on-demand transport concentrated over a given period? |
| `CQ4_shared_rides.rq` | Which reservations are grouped within the same ride, and which transport resources are assigned to their fulfilment? |
| `CQ5_unavailable_infrastructure.rq` | Which road segments and stops become unavailable following a disruption, and which events are responsible for their unavailability? |
| `CQ6_affected_reservations.rq` | Which reservations potentially require replanning due to a disruptive event affecting their pick-up or drop-off location at the scheduled time? |

Two other files complete the knowledge graph before the queries are run:

- `spatial_links.ttl`: neighbourhood and municipality of each stop of the area (`geosparql:sfWithin`), and stops located on each road segment (`geosparql:sfIntersects`). CQ2, CQ3, CQ5 and CQ6 need it.
- `rules_for_cq.ru`: the SWRL rules used by CQ1, CQ5 and CQ6, written as SPARQL updates. They replace a run of Pellet.

## Run the queries

Download the files of the knowledge graph from [Zenodo](https://doi.org/10.5281/zenodo.25338039), then give them to the script:

```
pip install pyoxigraph
python run_cq.py DRT_instances.rdf GTFS_instances.rdf Urban_Infrastructure_instances.rdf
```

The script loads the files and `spatial_links.ttl`, applies `rules_for_cq.ru`, then writes one CSV file per query in the folder `results/`. CQ1 and CQ2 are about one request: `--request reservation_solver_101706` chooses another one, `--all` answers for all the requests.

The results shown in the documentation are those of the complete knowledge graph. The real requests of August 2025 are not released yet: without them, CQ3 counts 230 requests instead of 452, CQ4 has no answer and CQ6 finds 14 reservations instead of 29. The answers to CQ1, CQ2 and CQ5 are the same.

To use another SPARQL engine, load the same files, run Pellet or `rules_for_cq.ru`, then run the queries.
