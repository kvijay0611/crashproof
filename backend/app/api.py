from __future__ import annotations

import asyncio
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.engine import (
    build_snapshot,
    clear_history,
    create_job,
    list_dead_letters,
    list_events,
    public_job_detail,
    replay_job,
)
from app.kafka_bus import kafka_ready, publish_task
from app.steps import STEP_NAMES
from app.errors import JobBusy, WorkerUnavailable
from app.schemas import CreateJobRequest, ReplayRequest
from app.security import enforce_rate_limit

router = APIRouter(prefix="/api")

_JOB_ID = re.compile(r"^[0-9a-f-]{36}$")


def _settings(request: Request):
    return request.app.state.settings


def _job_or_404(job_id: str) -> str:
    if not _JOB_ID.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return job_id


@router.get("/health")
def health(request: Request) -> dict:
    settings = _settings(request)
    return {
        "ok": True,
        "live_available": settings.live_available,
        "kafka_ready": kafka_ready(settings),
        "workers_enabled": settings.workers_enabled,
    }


@router.get("/snapshot")
def snapshot(request: Request) -> dict:
    return build_snapshot(_settings(request))


@router.get("/stream")
async def stream(request: Request):
    settings = _settings(request)

    async def events():
        while True:
            if await request.is_disconnected():
                break
            try:
                payload = await asyncio.to_thread(build_snapshot, settings)
            except Exception:
                payload = {"error": "snapshot failed"}
            yield f"event: snapshot\ndata: {json.dumps(payload)}\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/events")
def events(request: Request, limit: int = 40) -> dict:
    bounded = max(1, min(limit, 100))
    return {"events": list_events(_settings(request), bounded)}


@router.get("/dlq")
def dlq(request: Request) -> dict:
    return {"dead_letters": list_dead_letters(_settings(request))}


@router.post("/jobs", status_code=201)
def post_job(body: CreateJobRequest, request: Request, _: None = Depends(enforce_rate_limit)) -> dict:
    settings = _settings(request)
    if not settings.live_available:
        raise HTTPException(
            status_code=400,
            detail="The server needs OPENAI_API_KEY so the LangGraph agent can run.",
        )
    if not kafka_ready(settings):
        raise HTTPException(status_code=503, detail="Kafka is not reachable.")
    job = create_job(
        settings,
        topic=body.topic,
        mode="live",
        max_steps=body.max_steps,
        token_budget=body.token_budget,
        cost_budget_micro_usd=int(round(body.cost_budget_usd * 1_000_000)),
        config={"agent": "research"},
    )
    publish_task(settings, job["id"], 1, STEP_NAMES[1])
    return public_job_detail(settings, job["id"])


@router.get("/jobs/{job_id}")
def get_one(job_id: str, request: Request) -> dict:
    _job_or_404(job_id)
    try:
        return public_job_detail(_settings(request), job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found") from None


@router.post("/jobs/{job_id}/replay")
def post_replay(
    job_id: str,
    body: ReplayRequest,
    request: Request,
    _: None = Depends(enforce_rate_limit),
) -> dict:
    _job_or_404(job_id)
    settings = _settings(request)
    try:
        replay_job(settings, job_id, body.from_step, body.instructions)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found") from None
    except JobBusy:
        raise HTTPException(
            status_code=409,
            detail="Job is running on a live lease. Wait for it to finish or for the lease to expire.",
        ) from None
    job = public_job_detail(settings, job_id)
    publish_task(settings, job_id, body.from_step, STEP_NAMES.get(body.from_step, f"Step {body.from_step}"))
    return job


@router.post("/workers/{worker_id}/kill")
def kill_worker(worker_id: str, request: Request, _: None = Depends(enforce_rate_limit)) -> dict:
    if not re.fullmatch(r"worker-\d+", worker_id):
        raise HTTPException(status_code=404, detail="Worker not found")
    supervisor = request.app.state.supervisor
    if supervisor is None:
        raise HTTPException(status_code=503, detail="Workers are not running in this process.")
    try:
        return supervisor.kill(worker_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Worker not found") from None
    except WorkerUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post("/workers/{worker_id}/spawn")
def spawn_worker(worker_id: str, request: Request, _: None = Depends(enforce_rate_limit)) -> dict:
    if not re.fullmatch(r"worker-\d+", worker_id):
        raise HTTPException(status_code=404, detail="Worker not found")
    supervisor = request.app.state.supervisor
    if supervisor is None:
        raise HTTPException(status_code=503, detail="Workers are not running in this process.")
    try:
        return supervisor.spawn_now(worker_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Worker not found") from None
    except WorkerUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.post("/history/clear")
def clear_job_history(request: Request, _: None = Depends(enforce_rate_limit)) -> dict:
    return clear_history(_settings(request))
