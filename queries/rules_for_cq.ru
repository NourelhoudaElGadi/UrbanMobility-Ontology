# The SWRL rules used by CQ1, CQ5 and CQ6, written as SPARQL updates.
# run_cq.py applies them. They give the same facts as the rules of ontology/drt.rdf run with Pellet,
# and add nothing if Pellet has already been run.

PREFIX DRT:            <https://w3id.org/urbanmobility/drt#>
PREFIX GTFS:           <https://w3id.org/urbanmobility/gtfs#>
PREFIX Infrastructure: <https://w3id.org/urbanmobility/infrastructure#>
PREFIX Events:         <https://w3id.org/urbanmobility/event#>
PREFIX sem:            <http://semanticweb.cs.vu.nl/2009/11/sem/>
PREFIX Dtx:            <http://purl.org/td/transportdisruption#>
PREFIX geosparql:      <http://www.opengis.net/ont/geosparql#>

# S10: pick-up slack of at most 20 minutes
INSERT { ?r a DRT:TightPickupWindowReservation }
WHERE { ?r a DRT:Reservation ; DRT:pickupSlackSec ?s . FILTER(?s <= 1200) } ;

# S11: notice of at most 20 minutes
INSERT { ?r a DRT:ShortNoticeReservation }
WHERE { ?r a DRT:Reservation ; DRT:noticeSec ?s . FILTER(?s > 0 && ?s <= 1200) } ;

# S13: drop-off slack of at most 30 minutes
INSERT { ?r a DRT:TightDropWindowReservation }
WHERE { ?r a DRT:Reservation ; DRT:dropoffSlackSec ?s . FILTER(?s > 0 && ?s <= 1800) } ;

# S12 and S14: elderly passenger or passenger with reduced mobility
INSERT { ?r a DRT:ComfortSensitiveReservation }
WHERE { ?r a DRT:Reservation ; DRT:hasPassenger/DRT:userProfile ?p . FILTER(STR(?p) IN ("elderly", "PMR")) } ;

# S7 and S9: road segment hit by a barrier or by a road closure
INSERT { ?place Infrastructure:isBlocked true }
WHERE {
  VALUES ?class { Dtx:BlockadeOrBarrier Dtx:RoadClosure }
  ?event a sem:Event ; sem:eventType/a ?class ; Events:HasImpact/Events:ImpactsOnPlace ?place .
  ?place a Infrastructure:Road_segment .
} ;

# S2 and S5: stop hit by a road closure or by an obstruction
INSERT { ?place GTFS:isUnavailable true }
WHERE {
  VALUES ?class { Dtx:RoadClosure Dtx:Obstruction }
  ?event a sem:Event ; sem:eventType/a ?class ; Events:HasImpact/Events:ImpactsOnPlace ?place .
  ?place a GTFS:Stops .
} ;

# S17: stop on a blocked road segment
INSERT { ?stop GTFS:isUnavailable true }
WHERE { ?segment a Infrastructure:Road_segment ; Infrastructure:isBlocked true ; geosparql:sfIntersects ?stop . ?stop a GTFS:Stops }
