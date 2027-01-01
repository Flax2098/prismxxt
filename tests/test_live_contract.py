from studyflow.core.models import Course, Platform
from studyflow.core.platform_api import ConnectionInfo
from studyflow.services import bridge


class LiveStub:
    def connection_info(self):
        return ConnectionInfo(Platform.XUEXITONG, True, "server verified")

    def list_courses(self, *, force=False):
        return [Course(platform=Platform.XUEXITONG, course_id="771", title="服务器课程")]


def test_real_course_contract_when_adapter_succeeds(monkeypatch):
    monkeypatch.setitem(bridge.ADAPTERS, "xuexitong", LiveStub())
    reply = bridge.dispatch({"id":"one","version":1,"operation":"courses.list","platform":"xuexitong"})
    assert reply["ok"]
    assert reply["data"] == [{
        "platform": "xuexitong", "course_id": "771", "title": "服务器课程",
        "progress_percent": None, "course_type": None, "stale": False,
        "progress_evidence": None, "verified_at": None, "cover_url": "",
    }]


def test_unsupported_version_is_rejected():
    assert bridge.dispatch({"id":"x","version":0,"operation":"ping"})["error"] == "UNSUPPORTED_VERSION"
