"""승인 대상에 묶인 B 담당 임시 파일만 제공한다. URL 다운로드는 하지 않는다."""
import hashlib
import json
from pathlib import Path
from app.shared.contracts import content_hash


def review_file(snapshot, artifact_root):
    review=snapshot.get("review") or {}
    target=review.get("target") or {}
    video=snapshot["payload"].get("video_result") or {}
    if snapshot["status"]!="WAITING_VIDEO_APPROVAL" or review.get("stage")!="video":
        raise FileNotFoundError("영상 검토 대기 상태가 아닙니다")
    if target.get("video")!=video or review.get("target_hash")!=content_hash(target):
        raise ValueError("영상 검토 스냅샷 불일치")
    raw=video.get("artifact_ref") or ""
    if raw.startswith(("mock:","http:","https:","internal:")):
        raise FileNotFoundError("실제 로컬 미리보기 파일 없음")
    path=Path(raw).resolve()
    if not path.is_relative_to(Path(artifact_root).resolve()) or not path.is_file():
        raise FileNotFoundError("허용된 임시 파일 없음")
    with path.open("rb") as stream:
        if stream.read(12)[4:8]!=b"ftyp": raise ValueError("MP4 형식 불일치")
        stream.seek(0)
        if hashlib.file_digest(stream,"sha256").hexdigest()!=video.get("video_sha256"):
            raise ValueError("승인 대상 영상 파일 변경")
    return path


def quality_report(snapshot, artifact_root):
    path=review_file(snapshot,artifact_root).with_suffix(".qa.json")
    if not path.resolve().is_relative_to(Path(artifact_root).resolve()) or not path.is_file():
        raise FileNotFoundError("품질 보고서 없음")
    if path.stat().st_size>1_000_000: raise ValueError("품질 보고서 크기 초과")
    return json.loads(path.read_text(encoding="utf-8"))
