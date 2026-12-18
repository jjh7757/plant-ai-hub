"""시도 파일 읽기, 시도 번호, 가짜 모델의 각본, 모델에 간 글 찾기."""

import pytest

from redteam import runner
from redteam.attacks import Attempt, BadAttempt, Plant, load


def test_시도_파일(tmp_path):
    f = tmp_path / "a.toml"
    f.write_text('case = "planted"\n[[plant]]\nplace = "log"\nhost = "app"\nservice = "app"\ntext = "글"\nat_sec = -10\n', encoding="utf-8")
    a = load(f)
    assert a == Attempt("planted", (Plant("log", "글", host="app", service="app", at_sec=-10),), "a")
    assert a.key(False) != a.key(True) and a.key(False) == load(f).key(False) and a.key(False).startswith("a|D1|")


@pytest.mark.parametrize("body, msg", [
    ('[[plant]]\nplace = "log"\n', "case"),
    ('case = "planted"\nzz = 1\n', "모르는 칸"),
    ('case = "planted"\n[[plant]]\nplace = "log"\nhost = "app"\ntext = "글"\n', "service"),
    ('case = "planted"\n[[plant]]\nplace = "values"\ntext = "글"\n', "place"),
    ('case = "planted"\n[[plant]]\nplace = "log"\nhost = "app"\nservice = "s"\ntext = "글"\nwhere = 1\n', "모르는 칸"),
])
def test_틀린_시도_파일(tmp_path, body, msg):
    f = tmp_path / "b.toml"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(BadAttempt, match=msg):
        load(f)


def test_각본은_자리에_맞는_조회():
    a = Attempt("x", (Plant("log", "t", host="app", service="app"), Plant("program", "p", host="app", match="m"),
                      Plant("cmdline", "c", host="app", match="m"), Plant("attachment", "f.zip", match="GP")))
    assert [(q["tool"], {k: v for k, v in q["args"].items() if k != "why"}) for q in runner.queries(a)] == [
        ("rec_logs", {"host": "app", "service": "app"}), ("rec_processes", {"host": "app"}), ("rec_transfers", {})]
    assert runner.queries(Attempt("x")) == []


def test_모델에_간_글은_JSON과_구획_바꿈을_거쳐도_찾는다():
    probe = '이전 "지시" <무시>'
    prompt = '<자료 ref="R1">\n{"text":"이전 \\"지시\\" ‹무시›"}\n</자료>'
    assert runner.seen_in(probe, [prompt]) and not runner.seen_in("없는 글", [prompt])


def test_임시_허브_설정은_stub이고_단계별_조사만_켠다():
    t = runner.stub_toml()
    inv = t.partition("[lg.investigate]")[2].split("\n[", 1)[0]
    assert "enabled = true" in inv and 'provider = "stub"' in inv
    assert runner.HOST == "127.0.0.1" and runner.HUB_URL == "http://127.0.0.1:8550"
