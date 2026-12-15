"""RT 판독 모델 반입(`hub rt model-intake`, AI 09 3.1절, AI 04 4절·6.3절).

우리가 학습한 모델 파일 둘(용접부 찾기 `band`, 판독 `seg`)의 해시를 재고 반입 기록(`lg_model`)을 `심사중`으로 만든다.
승인은 사내 모델과 같은 절차(화면의 재인증 승인, `lg/screen_api.py`)를 그대로 쓴다. 신청자 ≠ 승인자, 시험 결과 `통과`·`경고`가 있어야 승인된다.

`artifact_sha256`은 **파일 목록 해시**다: 역할 순(band, seg)으로 `"{sha256}  {이름}\\n"`을 이어 붙인 UTF-8의 sha256(AI 04 6.3절).
허브는 판독 서버 `/v1/rt/model`이 말한 파일로 같은 방식으로 해시를 만들어 이 값과 견준다(`services.check_model`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from plant_common import clock

from ..au import services as au
from ..lg import config as lgconfig
from ..lg.intake import IntakeError, eval_result, sha256_file
from ..lg.models import MODEL_REVIEW, LgModel
from .services import listing_hash

SOURCE_REPO = "자체 학습"
SOURCE_REVISION = "local"
ARCHITECTURE = "ResNet-50+FPN / ResNet-18+FPN"
LICENSE_NAME = "자체 학습(AI 허브 자료 이용정책)"
LICENSE_NOTE = "AI 허브 자료(dataSetSn=71761)로 학습. 인공지능 학습용, 국외 반출·상업 이용 별도 협의"


@dataclass
class RtIntakeResult:
    model_cd: str
    artifact_name: str = ""
    artifact_sha256: str = ""
    artifact_bytes: int = 0
    files: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def intake(database, *, model_cd: str, seg: Path, band: Path, eval_file: Path, note: str | None = None,
           requested_by: str) -> RtIntakeResult:
    """파일 해시를 재고 `lg_model`에 `심사중`으로 넣는다. 파일·시험 결과가 잘못이면 기록을 만들지 않고 `IntakeError`."""
    try:
        try:
            lgconfig.check_model_cd(model_cd, "--model-cd")
        except lgconfig.ConfigError as e:
            raise IntakeError(e.message) from None
        paths = {"band": Path(band), "seg": Path(seg)}
        for role, p in paths.items():
            if not p.is_file():
                raise IntakeError(f"--{role} 파일이 없습니다: {p}")
        ev_path = Path(eval_file)
        if not ev_path.is_file():
            raise IntakeError(f"--eval 파일이 없습니다: {ev_path}")
        try:
            ev = json.loads(ev_path.read_text(encoding="utf-8-sig"))
        except ValueError:
            raise IntakeError("--eval 파일이 JSON이 아닙니다.") from None
        if not isinstance(ev, dict):
            raise IntakeError("--eval 파일은 JSON 객체여야 합니다.")
        res = RtIntakeResult(model_cd=model_cd)
        for role in ("band", "seg"):  # 파일 목록 해시의 순서
            p = paths[role]
            sha = sha256_file(p)
            res.files.append({"role": role, "name": p.name, "size": p.stat().st_size, "hash_kind": "sha256", "expected": sha,
                              "sha256": sha, "ok": True})
        if res.files[0]["name"] == res.files[1]["name"]:
            raise IntakeError("두 파일의 이름이 같습니다(판독 서버는 파일 이름으로 둘을 구분해 알려 준다).")
        res.artifact_sha256 = listing_hash(res.files) or ""
        res.artifact_name = f"{model_cd}(band,seg)"
        res.artifact_bytes = sum(f["size"] for f in res.files)
        ev_result = ev.get("result")
        if ev_result not in ("통과", "경고", "실패"):
            res.warnings.append("--eval JSON에 result(통과·경고·실패)가 없습니다. 이대로는 화면에서 승인할 수 없습니다(시험 없음으로 보입니다).")
        elif ev_result == "실패":
            res.warnings.append("--eval의 result가 실패입니다. 승인할 수 없습니다.")
        license_note = LICENSE_NOTE + (f" / {note.strip()}" if note and note.strip() else "")
        with database.session() as s:
            if s.get(LgModel, model_cd) is not None:
                raise IntakeError(f"반입 기록 {model_cd}이(가) 이미 있습니다. 다른 --model-cd를 쓰십시오.")
            s.add(LgModel(model_cd=model_cd, source_repo=SOURCE_REPO, source_revision=SOURCE_REVISION,
                          upstream_files=json.dumps(res.files, ensure_ascii=False), license_name=LICENSE_NAME,
                          license_sha256=None, license_note=license_note[:1000], developer="자체 학습", developer_country=None,
                          architecture=ARCHITECTURE, artifact_name=res.artifact_name[:200], artifact_sha256=res.artifact_sha256,
                          artifact_bytes=res.artifact_bytes, converter=None, eval=json.dumps(ev, ensure_ascii=False),
                          status=MODEL_REVIEW, requested_by=requested_by[:50], requested_at=clock.now()))
            au.record("모델반입", actor_kind=au.PERSON, actor_id=requested_by, target=f"사내 모델 {model_cd}", result=MODEL_REVIEW,
                      detail={"kind": "rt", "files": [{"role": f["role"], "name": f["name"], "sha256": f["sha256"]} for f in res.files],
                              "artifact": res.artifact_name, "artifact_sha256": res.artifact_sha256, "eval": ev_result}, session=s)
        return res
    except IntakeError as e:
        au.record("모델반입", actor_kind=au.PERSON, actor_id=requested_by, target=f"사내 모델 {model_cd or '(이름 없음)'}",
                  result="반입거부", detail={"kind": "rt", "message": e.message[:200]})
        raise


__all__ = ["intake", "RtIntakeResult", "eval_result"]
