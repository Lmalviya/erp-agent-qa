"""Dataset adapters: schema checks on tiny synthetic fixtures (always run) and on the
real pinned subsets in data/external (skipped if not fetched)."""
import json
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from benchmarks.datasets import screenspot_pro
from benchmarks.datasets.ocel import OcelLog, load_ocel_json
from benchmarks.datasets.rcaeval import RCAEvalArchive

EXT = Path(__file__).resolve().parents[2] / "data" / "external"
OCEL_MIN = {
    "objectTypes": [{"name": "orders", "attributes": []}, {"name": "items", "attributes": []}],
    "eventTypes": [{"name": "place order", "attributes": []}, {"name": "pick item", "attributes": []}],
    "objects": [{"id": "o1", "type": "orders", "relationships": [{"objectId": "i1", "qualifier": "comprises"}]},
                {"id": "i1", "type": "items"}],
    "events": [{"id": "e1", "type": "place order", "time": "2024-01-01T10:00:00Z",
                "relationships": [{"objectId": "o1", "qualifier": "order"}, {"objectId": "i1", "qualifier": "item"}]},
               {"id": "e2", "type": "pick item", "time": "2024-01-01T11:00:00Z",
                "relationships": [{"objectId": "i1", "qualifier": "item"}]}],
}


def test_ocel_minimal_valid_and_graphs():
    log = OcelLog.model_validate(OCEL_MIN)
    assert log.integrity_errors() == []
    assert log.object_centric_dfg()["items"][("place order", "pick item")] == 1
    assert log.activity_object_matrix()["place order"]["orders"] == 1


def test_ocel_integrity_catches_dangling_reference():
    bad = json.loads(json.dumps(OCEL_MIN))
    bad["events"][1]["relationships"][0]["objectId"] = "ghost"
    assert any("ghost" in e for e in OcelLog.model_validate(bad).integrity_errors())


def test_screenspot_bbox_outside_image_rejected():
    s = dict(id="x", img_filename="a.png", bbox=[10, 10, 20, 20], instruction="click", application="app",
             platform="macos", img_size=[100, 100], ui_type="icon", group="Dev")
    assert screenspot_pro.GroundingSample.model_validate(s).hit(15, 15)
    with pytest.raises(ValidationError):
        screenspot_pro.GroundingSample.model_validate({**s, "bbox": [10, 10, 200, 20]})


def test_rcaeval_minimal_archive(tmp_path):
    z = tmp_path / "RE9-XX.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("RE9-XX/cartservice_f1/1/inject_time.txt", "1700000000")
        zf.writestr("RE9-XX/cartservice_f1/1/traces.csv",
                    "time,traceID,spanID,serviceName,methodName,operationName,startTimeMillis,startTime,duration,statusCode,parentSpanID\n"
                    "0,t1,s1,frontend,GET,/cart,1,1000,50,,\n0,t1,s2,cartservice,GetCart,GetCart,1,1010,30,2,s1\n")
    a = RCAEvalArchive(z)
    (case,) = a.cases()
    assert (case.root_cause_service, case.fault, case.inject_time) == ("cartservice", "f1", 1700000000)
    spans = list(a.traces(case))
    assert spans[1].parent_span_id == "s1" and spans[0].parent_span_id is None


@pytest.mark.skipif(not (EXT / "ocel" / "order_management.json").exists(), reason="run benchmarks.datasets.fetch")
def test_real_ocel_logs_validate():
    for p in (EXT / "ocel" / "order_management.json", EXT / "ocel" / "3_o2c_json.zip"):
        log = load_ocel_json(p)
        assert log.events and log.objects and log.integrity_errors() == []


@pytest.mark.skipif(not (EXT / "rcaeval" / "RE3-OB.zip").exists(), reason="run benchmarks.datasets.fetch")
def test_real_rcaeval_cases_parse():
    for name in ("RE1-OB.zip", "RE3-SS.zip", "RE3-OB.zip"):
        a = RCAEvalArchive(EXT / "rcaeval" / name)
        cases = a.cases()
        assert cases
        for c in cases[:: max(1, len(cases) // 5)]:
            assert a.metric_columns(c)
            if c.has_logs:
                assert next(a.logs(c, 1)).service
    ob = RCAEvalArchive(EXT / "rcaeval" / "RE3-OB.zip")
    c = next(c for c in ob.cases() if c.has_traces)
    assert len(list(ob.traces(c, 100))) == 100


@pytest.mark.skipif(not (EXT / "screenspot_pro" / "annotations").exists(), reason="run benchmarks.datasets.fetch")
def test_real_screenspot_annotations_validate():
    samples = screenspot_pro.load_annotations(EXT / "screenspot_pro" / "annotations")
    assert len(samples) > 100 and {s.ui_type for s in samples} == {"text", "icon"}
