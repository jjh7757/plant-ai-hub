from plantkb.search import Index, tokenize

CARDS = [
    {"id": "T1110", "title": "Brute Force", "area": "보안", "index_text": "T1110 Brute Force. Adversaries guess passwords. failed logon then success"},
    {"id": "T1110.001", "title": "Brute Force: Password Guessing", "area": "보안", "index_text": "T1110.001 Brute Force: Password Guessing. guess passwords"},
    {"id": "T1686", "title": "Disable or Modify System Firewall", "area": "보안", "index_text": "T1686 Disable or Modify System Firewall. firewall rules"},
    {"id": "ms/err9002:01", "title": "MSSQLSERVER_9002 — Details", "area": "운영",
     "index_text": "Event ID 9002 The transaction log is full. See log_reuse_wait_desc in sys.databases. LOG_IS_FULL"},
    {"id": "ms/err18456:01", "title": "MSSQLSERVER_18456", "area": "운영", "index_text": "Login failed for user. Error 18456 state 8"},
    {"id": "ko:01", "title": "한글 카드", "area": "운영", "index_text": "트랜잭션 로그 가득 참 백업"},
]
REDIRECTS = {"T1562.004": "T1686"}


def idx():
    return Index(CARDS, REDIRECTS)


def ids(res):
    return [r["id"] for r in res]


def test_토큰은_번호와_식별자를_살린다():
    assert tokenize("T1110.001 and error 9002; log_reuse_wait_desc, 18456.") == ["t1110.001", "error", "9002", "log_reuse_wait_desc", "18456"]
    assert tokenize("the Brute of a Force") == ["brute", "force"]
    assert tokenize("트랜잭션 로그") == ["트랜잭션", "로그"]
    assert "t1110" in tokenize("T1110.001", expand=True)
    assert "reuse" in tokenize("log_reuse_wait_desc", expand=True)


def test_번호로_찾는다():
    i = idx()
    assert ids(i.search("error 9002"))[0] == "ms/err9002:01"
    assert ids(i.search("18456"))[0] == "ms/err18456:01"
    assert ids(i.search("log_reuse_wait_desc"))[0] == "ms/err9002:01"
    assert ids(i.search("T1110.001"))[0] == "T1110.001"


def test_상위_번호로_찾으면_하위도_걸린다():
    r = idx().search("T1110", top_k=5)
    assert ids(r)[0] == "T1110" and "T1110.001" in ids(r)


def test_옛_번호는_새_카드로():
    r = idx().search("T1562.004")
    assert ids(r)[0] == "T1686" and r[0]["redirected_from"] == "T1562.004"


def test_영역과_문턱과_빈_결과():
    i = idx()
    assert all(r["area"] == "운영" for r in i.search("failed login log", area="운영"))
    assert i.search("zzzz nothing here") == []
    top = i.search("brute force")[0]["score"]
    assert i.search("brute force", min_score=top + 1) == []
    assert len(i.search("brute force", top_k=1)) == 1


def test_한글_낱말은_그대로_맞는다():
    assert ids(idx().search("트랜잭션 로그"))[0] == "ko:01"
    assert idx().search("트랜잭션을") == []  # 조사 처리는 하지 않는다


def test_접미사_정리_보호_대상():
    from plantkb.search import stem_token as st
    for t in ("t1110.001", "9002", "sha256", "log_reuse_wait_desc", "트랜잭션", "log", "run", "access", "process", "status", "analysis", "address"):
        assert st(t) == t, t


def test_접미사_정리가_질문과_글을_같은_꼴로():
    from plantkb.search import stem_token as st
    groups = [("backups", "backup"), ("deleted", "delete", "deleting", "deletes"), ("logging", "logged", "logs"),
              ("stopped", "stop", "stopping"), ("policies", "policy"), ("processes", "processed", "processing", "process"),
              ("caches", "cache", "cached"), ("failed", "fail", "failing", "fails")]
    for g in groups:
        assert len({st(w) for w in g}) == 1, g
    assert st("logging") == st("logs")  # log


def test_색인에_접미사_정리를_켜고_끈다():
    cards = [{"id": "X", "title": "t", "area": "운영", "index_text": "database backups were deleted"}]
    assert Index(cards, stem=True).search("backup delete")[0]["id"] == "X"
    assert Index(cards).search("backup delete") == []


def test_번호가_맞은_카드는_문턱과_상관없이_남는다():
    from plantkb.search import DEFAULT_MIN_SCORE
    i = idx()
    r = i.search("T1110", min_score=DEFAULT_MIN_SCORE)
    assert ids(r) == ["T1110"]  # 딸려 온 T1110.001은 문턱에 걸려 빠진다
    r = i.search("T1562.004", min_score=DEFAULT_MIN_SCORE)
    assert ids(r)[0] == "T1686" and r[0]["redirected_from"] == "T1562.004"
    assert i.search("brute force", min_score=DEFAULT_MIN_SCORE) == []
