"""Answer the competency questions of UMO on a knowledge graph: one CSV file per query.

    pip install pyoxigraph
    python run_cq.py DRT_instances.rdf GTFS_instances.rdf Urban_Infrastructure_instances.rdf

Give every instance file of the graph (.rdf .owl .ttl .nt). The script adds spatial_links.ttl and
applies rules_for_cq.ru, which gives the same facts as Pellet: Pellet need not be run before, and if
it has been run with the same rules, no fact is added.

Options
    --request reservation_solver_101706     another request for CQ1 and CQ2
    --all                                   CQ1 and CQ2 for all requests
    --out results                           output folder
"""
import argparse
import csv
import re
import sys
import time
from pathlib import Path

try:
    from pyoxigraph import RdfFormat, Store
except ImportError:
    sys.exit("This script needs pyoxigraph:  pip install pyoxigraph")

HERE = Path(__file__).resolve().parent
FORMATS = {".owl": RdfFormat.RDF_XML, ".rdf": RdfFormat.RDF_XML, ".xml": RdfFormat.RDF_XML,
           ".ttl": RdfFormat.TURTLE, ".nt": RdfFormat.N_TRIPLES}
PREFIXES = """PREFIX DRT: <https://w3id.org/urbanmobility/drt#>
PREFIX GTFS: <https://w3id.org/urbanmobility/gtfs#>
PREFIX Infrastructure: <https://w3id.org/urbanmobility/infrastructure#>
PREFIX sem: <http://semanticweb.cs.vu.nl/2009/11/sem/>
"""
REQUEST = re.compile(r" *VALUES \?reservation \{[^}]*\}\n")      # the parameter of CQ1 and CQ2


def select(store, query):
    result = store.query(query)
    return [v.value for v in result.variables], [["" if v is None else v.value for v in row] for row in result]


def count(store, pattern):
    return int(select(store, PREFIXES + f"SELECT (COUNT(DISTINCT ?x) AS ?n) WHERE {{ {pattern} }}")[1][0][0])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--request")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("results"))
    args = parser.parse_args()

    # 1. Load the graph
    start = time.time()
    store = Store()
    for path in [f.resolve() for f in args.files] + [HERE / "spatial_links.ttl"]:
        if not path.is_file():
            sys.exit(f"File not found: {path}")
        if path.suffix.lower() not in FORMATS:
            sys.exit(f"Unknown format: {path.name} (expected {', '.join(FORMATS)})")
        with open(path, "rb") as stream:
            store.bulk_load(stream, format=FORMATS[path.suffix.lower()], base_iri=path.as_uri(), lenient=True)
    print(f"{len(store)} triples loaded in {time.time() - start:.0f} s")

    # 2. Check what the queries need
    reservations, events = count(store, "?x a DRT:Reservation"), count(store, "?x a sem:Event")
    without_trip = reservations - count(store, "?x a DRT:Reservation ; DRT:hasTrip ?t")
    print(f"{reservations} reservations, {count(store, '?x a GTFS:StopTimes')} stop times, "
          f"{count(store, '?x a Infrastructure:Road_segment')} road segments, {events} events")
    if without_trip:
        print(f"WARNING: {without_trip} reservations have no DRT:hasTrip and are left out of the answers")
    if not events:
        print("WARNING: no event in these files, so CQ5 and CQ6 have no answer: add the file that holds the events")
    if count(store, "?x a DRT:Reservation ; DRT:selectedPickupTime ?t FILTER(REGEX(STR(?t), '(Z|[+-]00:00)$'))"):
        print("WARNING: some times are in UTC, but CQ2 compares local times with the timetable")

    # 3. Apply the rules (nothing is added when Pellet has already run with the same rules)
    before = len(store)
    store.update((HERE / "rules_for_cq.ru").read_text(encoding="utf-8"))
    print(f"rules_for_cq.ru: {len(store) - before} facts added to the graph")

    # 4. Run the queries
    request = ""
    if args.request:
        request = args.request.split(":")[-1].split("#")[-1]
        if not re.fullmatch(r"\w+", request) or not count(store, f"VALUES ?x {{ DRT:{request} }} ?x a DRT:Reservation"):
            sys.exit(f"Unknown request: {args.request}")
    args.out.mkdir(parents=True, exist_ok=True)
    print(f"\nAnswers, saved in {args.out.resolve()}")
    for path in sorted(HERE.glob("CQ*.rq")):
        query, name = path.read_text(encoding="utf-8"), path.stem
        if request:
            query = REQUEST.sub(f"VALUES ?reservation {{ DRT:{request} }}\n", query)
        elif args.all and REQUEST.search(query):
            query, name = REQUEST.sub("", query), name + "_all_requests"
        start = time.time()
        columns, rows = select(store, query)
        with open(args.out / f"{name}.csv", "w", newline="", encoding="utf-8-sig") as stream:
            csv.writer(stream).writerows([columns] + rows)
        print(f"  {name:46}{len(rows):5} rows {time.time() - start:6.1f} s" + ("" if rows else "   no answer"))


if __name__ == "__main__":
    main()
