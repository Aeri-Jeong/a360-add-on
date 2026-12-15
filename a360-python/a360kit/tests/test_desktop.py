"""데스크톱 헬퍼의 후보 선택 로직 TEST. 실제 Windows 조작은 여기서 확인하지 못한다(가짜 창 사용)."""
import json

import pytest

from a360kit import desktop
from a360kit.context import TaskContext
from a360kit.selectors import SelectorEntry


class FakeEl:
    def __init__(self, crit):
        self.crit, self.actions = crit, []

    def click_input(self, **kw):
        self.actions.append("click")

    def set_edit_text(self, text):
        self.actions.append(("set", text))

    def window_text(self):
        return "저장"


class FakeSpec:
    def __init__(self, present, crit=None):
        self.present, self.crit, self.made = present, crit, {}

    def child_window(self, **crit):
        key = json.dumps(crit, sort_keys=True)
        self.made.setdefault(key, FakeEl(crit))
        child = FakeSpec(self.present, crit)
        child.made = self.made
        return child

    def exists(self, timeout=0):
        return any(all(p.get(k) == v for k, v in self.crit.items()) for p in self.present)

    def wrapper_object(self):
        return self.made[json.dumps(self.crit, sort_keys=True)]


class Provider:
    def __init__(self, entries):
        self.entries, self.reported = entries, []

    def get(self, key):
        return SelectorEntry(key, self.entries[key])

    def report(self, ev):
        self.reported.append(ev)


@pytest.fixture()
def ctx(tmp_path):
    c = TaskContext("r", "desk", tmp_path)
    yield c
    c.log.close()


def _uia(**crit):
    return {"type": "uia", "value": json.dumps(crit)}


def test_first_candidate_and_fallback(ctx):
    prov = Provider({"APP.main.save": [_uia(auto_id="btnSave"), _uia(title="저장", control_type="Button")]})
    win = desktop.Window(ctx, FakeSpec([{"auto_id": "btnSave"}]), prov)
    win.click("APP.main.save")
    assert prov.reported == []
    # auto_id가 바뀐 화면: 2순위 후보로 찾고 저장소에 알린다
    win = desktop.Window(ctx, FakeSpec([{"auto_id": "btn_9", "title": "저장", "control_type": "Button"}]), prov)
    assert win.text("APP.main.save") == "저장"
    assert prov.reported[0]["event"] == "fallback" and prov.reported[0]["detail"]["rank"] == 1


def test_all_fail_stops_without_guessing(ctx):
    prov = Provider({"APP.main.save": [_uia(auto_id="btnSave")], "APP.main.web": [{"type": "css", "value": "#x"}]})
    win = desktop.Window(ctx, FakeSpec([{"auto_id": "other"}]), prov)
    with pytest.raises(LookupError, match="모두 화면에서"):
        win.locate("APP.main.save", timeout_s=0.1)
    with pytest.raises(LookupError, match="uia\\) 후보가 없습니다"):
        win.locate("APP.main.web")


def test_direct_criteria_and_whitelist(ctx):
    win = desktop.Window(ctx, FakeSpec([{"auto_id": "amt"}]))
    win.type({"auto_id": "amt"}, "15000")
    assert win.spec.made[json.dumps({"auto_id": "amt"})].actions == [("set", "15000")]
    with pytest.raises(ValueError, match="쓸 수 없는 조건"):
        win.locate({"auto_id": "amt", "process": 1})
    with pytest.raises(ValueError):
        desktop.parse_criteria("{}")
