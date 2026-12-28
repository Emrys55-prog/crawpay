"""Safaricom posts results here. No login: the unguessable token in the URL names the payment.

Every call gets the same answer, so the route reveals nothing about which tokens exist.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.api.security import client_ip, settings_of
from app.db.session import get_engine
from app.services.payments import callbacks

logger = logging.getLogger("app.payments")
router = APIRouter(prefix="/callbacks", tags=["callbacks"])
_ACK = {"ResultCode": 0, "ResultDesc": "Accepted"}


def _source(request: Request) -> str:
    """Recorded, never used to refuse."""
    if settings_of(request).trust_cf_connecting_ip:
        return request.headers.get("cf-connecting-ip", client_ip(request))[:45]
    return client_ip(request)


def _store(environment: str, token: str, body: bytes, ip: str) -> int | None:
    with Session(get_engine()) as db:
        return callbacks.store(db, environment, token, body, ip)


def _process(callback_id: int) -> None:
    try:
        with Session(get_engine()) as db:
            callbacks.process(db, callback_id)
    except Exception:  # it stays RECEIVED, and the worker retries it
        logger.exception("Callback %s could not be processed", callback_id)


@router.post("/stk/{token}")
async def stk_result(token: str, request: Request, tasks: BackgroundTasks) -> dict:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > callbacks.MAX_BODY:
            return _ACK
    # A database error here becomes a 500, which is right: we have not kept the result.
    callback_id = await run_in_threadpool(_store, settings_of(request).payment_environment, token,
                                          bytes(body), _source(request))
    if callback_id is not None:
        tasks.add_task(_process, callback_id)
    return _ACK
