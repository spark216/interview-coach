from __future__ import annotations

import asyncio
import secrets
import tempfile
import uuid
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from interview_data_factory.common import ensure_local_path
from interview_data_factory.asr_context_transport import CONTEXT_VERSION, effective_context_hash, encode_context_header, validate_wire_context
from starlette.concurrency import run_in_threadpool

from .audio import AudioValidationError, audio_file_response, save_audio_upload, save_upload_to_directory
from .content import ContentNotFound, get_library
from .database import Database
from .follow_up import PROJECT_FOLLOW_UP, LocalModelFollowUp, fixture_follow_up, fixture_question_audio
from .follow_up_v2 import POLICY as PERSONAL_EVIDENCE_POLICY, PersonalEvidenceFollowUp
from .model_adapters import ASRIntegrationError, ModelRegistry, ModelUnavailable
from .noise_lab import LabBusy, LabUnavailable, NoiseLab
from .repository import Repository, RepositoryError
from .question_audio import LocalQuestionAudio, QuestionAudioUnavailable
from .schemas import (
    ASRInvokeInput,
    ASRContextInput,
    ASRTermCandidateInput,
    LLMInvokeInput,
    PracticeAttemptInput,
    ReviewInput,
    SessionAdvanceInput,
    SessionAnswerInput,
    SessionCreateInput,
    TTSInvokeInput,
)
from .settings import Settings


def _loopback_host(value: str) -> bool:
    try:
        return urlsplit(f"//{value}").hostname in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if settings.agent_fixture and settings.agent_model_experiment:
        raise ValueError("Choose one Agent experiment mode")
    if settings.follow_up_policy not in {"v1", PERSONAL_EVIDENCE_POLICY}:
        raise ValueError("Unknown experimental follow-up policy")
    agent_mode = "fixture" if settings.agent_fixture else "model" if settings.agent_model_experiment else ""
    select_follow_up = None
    if settings.agent_fixture:
        select_follow_up = fixture_follow_up
    elif settings.agent_model_experiment:
        upstream = LocalModelFollowUp(settings.llm_url, settings.llm_token)
        select_follow_up = PersonalEvidenceFollowUp(upstream) if settings.follow_up_policy == PERSONAL_EVIDENCE_POLICY else upstream
    render_question = (LocalQuestionAudio(settings.tts_url, settings.tts_token)
                       if settings.agent_model_experiment and settings.tts_url else None)
    library = get_library("demo" if agent_mode else settings.content_profile)
    repository = Repository(Database(settings.runtime_dir), library, agent_mode=agent_mode,
                            question_audio=render_question is not None)
    models = ModelRegistry(settings)
    noise_lab = NoiseLab(settings.noise_lab_dir if settings.content_profile == "demo" else None)
    asr_slots = asyncio.Semaphore(2)
    # Only selected terminology is cached. Original resumes and evidence stay in
    # the preview request/response and are never attached to a saved answer.
    context_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
    context_lock = threading.Lock()
    context_ttl_s = 2 * 60 * 60

    def get_context(context_id: str | None):
        if context_id is None:
            return None
        if not isinstance(context_id, str) or len(context_id) != 32:
            raise ASRIntegrationError("asr_context_expired", 409, "术语上下文已失效，请重新预览简历术语后生成草稿")
        with context_lock:
            entry = context_cache.get(context_id)
            if entry is None or entry[0] <= time.monotonic():
                context_cache.pop(context_id, None)
                raise ASRIntegrationError("asr_context_expired", 409, "术语上下文已过期或服务已重启，请重新预览简历术语")
            context_cache.move_to_end(context_id)
            return validate_wire_context(entry[1])
    app = FastAPI(title="Retest Coach MVP", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_guard(request: Request, call_next):
        if not _loopback_host(request.headers.get("host", "")):
            return JSONResponse(status_code=403, content={"detail": "loopback_host_required"})
        origin = request.headers.get("origin")
        if origin and not _loopback_host(urlsplit(origin).netloc):
            return JSONResponse(status_code=403, content={"detail": "cross_origin_rejected"})
        if request.url.path != "/api/health":
            supplied = request.headers.get("x-interview-token", "")
            if not supplied or not secrets.compare_digest(supplied, settings.api_token):
                return JSONResponse(status_code=403, content={"detail": "local_token_required"})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RepositoryError)
    async def repository_error(_: Request, exc: RepositoryError):
        return JSONResponse(status_code=exc.status, content={"detail": exc.code})

    @app.exception_handler(ContentNotFound)
    async def content_error(_: Request, exc: ContentNotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(AudioValidationError)
    async def audio_error(_: Request, exc: AudioValidationError):
        code = str(exc)
        status = {
            "audio_not_found": 404,
            "audio_too_large": 413,
            "unsupported_audio_type": 415,
        }.get(code, 400)
        return JSONResponse(status_code=status, content={"detail": code})

    @app.exception_handler(ASRIntegrationError)
    async def asr_integration_error(_: Request, exc: ASRIntegrationError):
        return JSONResponse(
            status_code=exc.status,
            content={
                "error": {
                    "code": exc.code,
                    "capability": "asr",
                    "message": exc.message,
                    "retryable": exc.retryable,
                }
            },
        )

    @app.exception_handler(ModelUnavailable)
    async def model_error(_: Request, exc: ModelUnavailable):
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": exc.code,
                    "capability": exc.capability,
                    "message": "本地模型尚未接入，未生成任何结果",
                }
            },
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "retest-mvp", "version": "0.1.0", "privacy": "loopback_only"}

    @app.get("/api/models/status")
    def model_status():
        return models.status(probe_asr=True)

    @app.get("/api/benchmarks/noise")
    def noise_availability():
        return {"configured": noise_lab.root is not None}

    @app.post("/api/benchmarks/noise/run")
    def run_noise_experiment(request: Request):
        if (request.query_params or request.headers.get("transfer-encoding")
                or request.headers.get("content-length", "0") != "0"):
            return JSONResponse(status_code=400, content={"detail": "noise_lab_requires_empty_request"})
        try:
            return noise_lab.run()
        except LabBusy:
            return JSONResponse(status_code=429, content={"detail": "noise_lab_busy"})
        except LabUnavailable:
            return JSONResponse(status_code=503, content={"detail": "noise_lab_unavailable"})

    @app.get("/api/dashboard")
    def dashboard():
        return repository.dashboard()

    @app.get("/api/topics")
    def topics():
        progress = repository.topic_progress()
        return {
            "version": library.data["version"],
            "topics": [{**topic, "progress": progress.get(topic["id"], {"attempts": 0})} for topic in library.list_topics()],
        }

    @app.get("/api/topics/{topic_id}")
    def topic(topic_id: str):
        return library.topic(topic_id)

    @app.get("/api/attempts")
    def attempts(
        scope: Literal["practice", "review", "answers"] = "practice",
        offset: int = Query(default=0, ge=0, le=2_147_483_647),
        limit: int = Query(default=12, ge=1, le=50),
    ):
        return repository.attempt_history(scope, offset, limit)

    @app.post("/api/practice/attempts", status_code=201)
    def create_practice(payload: PracticeAttemptInput):
        library.validate_topic_question(payload.topic_id, payload.question_id)
        return repository.create_practice(payload.model_dump())

    @app.post("/api/attempts/{attempt_id}/audio", status_code=201)
    async def upload_audio(attempt_id: str, file: UploadFile = File(...)):
        repository.get_attempt(attempt_id)
        relative_path, mime, sha256, size = await save_audio_upload(
            file, attempt_id, settings.runtime_dir, settings.max_audio_bytes
        )
        attached = False
        try:
            attempt, attached = repository.attach_audio(attempt_id, relative_path, mime, sha256, size)
            return attempt
        finally:
            if not attached:
                ensure_local_path(settings.runtime_dir, relative_path).unlink(missing_ok=True)

    @app.get("/api/attempts/{attempt_id}/audio")
    def get_audio(attempt_id: str, request: Request):
        relative_path, mime = repository.audio_location(attempt_id)
        return audio_file_response(settings.runtime_dir, relative_path, mime, request.headers.get("range"))

    @app.post("/api/attempts/{attempt_id}/review")
    def review(attempt_id: str, payload: ReviewInput):
        return repository.mark_review(attempt_id, payload.resolved)

    @app.post("/api/sessions", status_code=201)
    def create_session(payload: SessionCreateInput):
        return repository.create_session(payload.mode)

    @app.get("/api/sessions")
    def sessions():
        return {"sessions": repository.list_sessions()}

    @app.get("/api/sessions/{session_id}")
    def session(session_id: str):
        return repository.get_session(session_id)

    @app.post("/api/sessions/{session_id}/answers", status_code=201)
    def answer_session(session_id: str, payload: SessionAnswerInput):
        return repository.answer_session(session_id, payload.model_dump())

    @app.post("/api/sessions/{session_id}/advance")
    def advance_session(session_id: str, payload: SessionAdvanceInput):
        follow_up = None
        if payload.use_evidence_follow_up:
            if select_follow_up is None:
                raise RepositoryError("follow_up_not_available", 404)
            attempt = repository.project_follow_up_input(session_id, payload.expected_revision)
            follow_up = select_follow_up(attempt)
        return repository.advance_session(session_id, payload.expected_revision, follow_up)

    @app.get("/api/fixtures/question-audio")
    def question_audio():
        if not settings.agent_fixture:
            raise RepositoryError("follow_up_not_available", 404)
        return Response(fixture_question_audio(), media_type="audio/wav")

    @app.get("/api/sessions/{session_id}/question-audio")
    def session_question_audio(session_id: str, question_id: str):
        if render_question is None:
            raise RepositoryError("question_audio_unavailable", 404)
        snapshot = repository.get_session(session_id)
        question = snapshot["current_question"]
        if not question or question["id"] != PROJECT_FOLLOW_UP or question["id"] != question_id:
            raise RepositoryError("question_audio_not_current")
        try:
            audio = render_question.synthesize(question["prompt"])
        except QuestionAudioUnavailable as exc:
            status = 504 if str(exc) == "question_audio_timeout" else 503
            raise RepositoryError(str(exc), status) from exc
        return Response(audio, media_type="audio/wav")

    @app.get("/api/sessions/{session_id}/report")
    def report(session_id: str):
        return repository.report(session_id)

    @app.post("/api/asr/context")
    def preview_asr_context(payload: ASRContextInput):
        from interview_data_factory.asr_context import DEMO_CATALOG, build_context
        candidates = [candidate.model_dump(exclude_none=True) for candidate in payload.llm_candidates]
        agent_status = "catalog_only"
        if settings.term_agent_url:
            from .context_agent import TermProposalAgent
            try:
                proposed = TermProposalAgent(settings.term_agent_url, settings.term_agent_token).propose(
                    payload.resume_text, payload.question_text)
                agent_status = proposed.get("status", "catalog_fallback")
                for candidate in proposed.get("candidates", [])[:32]:
                    try:
                        validated = ASRTermCandidateInput.model_validate(candidate).model_dump(exclude_none=True)
                    except ValueError:
                        continue
                    if len(candidates) < 32:
                        candidates.append(validated)
            except Exception:
                # A term proposal outage never blocks the deterministic catalog.
                agent_status = "unavailable_catalog_fallback"
        try:
            profile = build_context(payload.resume_text, payload.question_text, payload.confirmed_terms, candidates,
                                    catalog_path=DEMO_CATALOG if settings.content_profile == "demo" else None)
            words = profile["hotwords"]
            wire = validate_wire_context({
                "version": CONTEXT_VERSION, "profile_hash": profile["profile_hash"],
                "hotwords": words, "whisper_prompt": ", ".join(words), "language_policy": payload.language_policy,
            })
            encode_context_header(wire)
        except (ValueError, TypeError, KeyError) as exc:
            raise ASRIntegrationError("asr_context_invalid", 400, "术语上下文不符合要求，请缩短简历或调整确认词") from exc
        context_id = uuid.uuid4().hex
        with context_lock:
            now = time.monotonic()
            for key, (expiry, _) in list(context_cache.items()):
                if expiry <= now:
                    context_cache.pop(key)
            while len(context_cache) >= 128:
                context_cache.popitem(last=False)
            context_cache[context_id] = (now + context_ttl_s, wire)
        return {"context_id": context_id, "expires_in_s": context_ttl_s, "profile": profile,
                "language_policy": payload.language_policy, "agent_status": agent_status,
                "context_effective_hash": effective_context_hash(wire)}

    async def run_asr_draft(file: UploadFile, *, segmented: bool = False, segment_id: str | None = None,
                            context_id: str | None = None, engine: str | None = None):
        adapter = models.draft_adapter(engine, with_context=context_id is not None, retry_id=segment_id)
        context = get_context(context_id)
        upload_root = settings.runtime_dir / "uploads"
        upload_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=upload_root) as temporary:
            audio_path, _, _, _ = await save_upload_to_directory(
                file, Path(temporary), settings.max_audio_bytes
            )
            async with asr_slots:
                kwargs = {"context": context} if context is not None else {}
                if segment_id is not None:
                    result = await run_in_threadpool(adapter.retry_segment, audio_path, uuid.uuid4().hex, segment_id, **kwargs)
                else:
                    result = await run_in_threadpool(adapter.transcribe, audio_path, uuid.uuid4().hex, segmented=segmented, **kwargs)
                if models.sensevoice:
                    result["engine"] = "sensevoice" if adapter is models.sensevoice else "whisper"
                if context_id is not None:
                    result["context_id"] = context_id
                return result

    @app.post("/api/asr/draft")
    async def asr_draft(file: UploadFile = File(...), segmented: bool = False, context_id: str | None = Form(None),
                        engine: Literal["whisper", "sensevoice"] | None = Form(None)):
        return await run_asr_draft(file, segmented=segmented, context_id=context_id, engine=engine)

    @app.post("/api/asr/draft/segments/{segment_id}/retry")
    async def retry_draft_segment(segment_id: str, file: UploadFile = File(...), context_id: str | None = Form(None),
                                  engine: Literal["whisper", "sensevoice"] | None = Form(None)):
        return await run_asr_draft(file, segment_id=segment_id, context_id=context_id, engine=engine)

    @app.post("/api/models/asr/transcribe")
    def invoke_asr(payload: ASRInvokeInput):
        relative_path, _ = repository.audio_location(payload.attempt_id)
        audio_path = ensure_local_path(settings.runtime_dir, relative_path)
        return models.asr.transcribe(audio_path, uuid.uuid4().hex)

    @app.post("/api/models/llm/follow-up")
    def invoke_llm(payload: LLMInvokeInput):
        attempt = repository.get_attempt_with_content(payload.attempt_id)
        return models.llm.follow_up(attempt, uuid.uuid4().hex)

    @app.post("/api/models/tts/synthesize")
    def invoke_tts(payload: TTSInvokeInput):
        return models.tts.synthesize(payload.text, uuid.uuid4().hex)

    return app
