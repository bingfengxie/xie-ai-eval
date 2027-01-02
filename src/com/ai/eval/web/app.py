"""FastAPI application assembly.

Single process hosts:
- Web pages (Jinja2 + minimal JS)
- REST API under ``/api/...``
- OTLP/HTTP ingestion ``/v1/traces`` and ``/otel/v1/traces``
- four scheduled loops and the act-agent invoke thread pool
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..core.db import Database, safe_dsn
from ..core.settings import Settings
from ..core.task_models import validate_filename
from ..errors import EvalError, NotFoundError, ServiceError, TasksError
from ..ingest.service import IngestService
from ..invoke.service import InvokeService
from ..logging_setup import alarm, configure_logging
from ..otlp.decoder import OtlpDecodeError, encode_otlp_response
from ..run import service as run_service
from ..scheduler.loops import Scheduler
from ..suite import service as suite_service

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _fmt_ts(value: Any) -> str:
    if value is None:
        return "-"
    try:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except (TypeError, ValueError, OSError):
        return str(value)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    log_dir = configure_logging()
    db = Database(settings.database_url)
    app_state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        logger.info(
            "service starting host=%s port=%s database=%s log_dir=%s "
            "scheduler_enabled=%s db_init_enabled=%s invoke_workers=%d",
            settings.host,
            settings.port,
            safe_dsn(settings.database_url),
            log_dir,
            settings.scheduler_enabled,
            settings.db_init_enabled,
            settings.invoke_workers,
        )
        try:
            initialized_now = db.ensure_initialized(allow_init=settings.db_init_enabled)
        except Exception:
            alarm("database schema initialization failed", logger=logger, exc_info=True)
            raise
        if initialized_now:
            logger.info("database schema initialized on first start")
        else:
            logger.info("database schema already initialized, skip initialization")
        invoke_service = InvokeService(db, settings)
        scheduler = Scheduler(db, settings)
        app_state["invoke"] = invoke_service
        app_state["scheduler"] = scheduler
        if settings.scheduler_enabled:
            scheduler.start()
            logger.info("scheduler started")
        try:
            yield
        finally:
            scheduler.stop()
            invoke_service.shutdown(wait=False)
            logger.info("service stopped")

    app = FastAPI(title="xie-ai-eval", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.invoke = None
    app.state.ingest = IngestService(db)
    templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
    templates.env.filters["pretty"] = _pretty
    templates.env.filters["fmt_ts"] = _fmt_ts
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ------------------------------------------------------------------
    # Error handlers
    # ------------------------------------------------------------------

    @app.exception_handler(EvalError)
    async def _eval_error_handler(request: Request, exc: EvalError):
        status = 404 if isinstance(exc, NotFoundError) else 400
        logger.warning(
            "request rejected status=%d method=%s path=%s error=%s detail=%s",
            status,
            request.method,
            request.url.path,
            type(exc).__name__,
            exc,
        )
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(request: Request, exc: Exception):
        alarm(
            "unhandled error method=%s path=%s error=%s: %s",
            request.method,
            request.url.path,
            type(exc).__name__,
            exc,
            logger=logger,
            exc_info=True,
        )
        return JSONResponse(status_code=500, content={"detail": "internal server error"})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _json_body(request: Request) -> Any:
        try:
            return await request.json()
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"invalid JSON body: {exc}") from exc

    def _invoke() -> InvokeService:
        service = app_state.get("invoke") or app.state.invoke
        if service is None:
            # Test clients that bypass lifespan still get a working service.
            service = InvokeService(db, settings)
            app_state["invoke"] = service
            app.state.invoke = service
        return service

    # ------------------------------------------------------------------
    # Health / root
    # ------------------------------------------------------------------

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "xie-ai-eval"}

    @app.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse(url="/runs")

    # ------------------------------------------------------------------
    # REST API: target systems
    # ------------------------------------------------------------------

    @app.get("/api/target-systems")
    def api_list_systems() -> list[dict[str, Any]]:
        return suite_service.list_target_systems(db)

    @app.post("/api/target-systems")
    async def api_create_system(request: Request) -> dict[str, Any]:
        return suite_service.create_target_system(db, await _json_body(request))

    @app.get("/api/target-systems/{system_id}")
    def api_get_system(system_id: int) -> dict[str, Any]:
        return suite_service.get_target_system(db, system_id)

    @app.put("/api/target-systems/{system_id}")
    async def api_update_system(system_id: int, request: Request) -> dict[str, Any]:
        return suite_service.update_target_system(db, system_id, await _json_body(request))

    # ------------------------------------------------------------------
    # REST API: suites
    # ------------------------------------------------------------------

    @app.get("/api/suites")
    def api_list_suites(system_code: str | None = None) -> list[dict[str, Any]]:
        return suite_service.list_suites(db, system_code)

    @app.post("/api/suites")
    async def api_create_suite(request: Request) -> dict[str, Any]:
        return suite_service.create_suite(db, await _json_body(request))

    @app.get("/api/suites/{suite_id}")
    def api_get_suite(suite_id: int) -> dict[str, Any]:
        return suite_service.get_suite(db, suite_id)

    @app.put("/api/suites/{suite_id}")
    async def api_update_suite(suite_id: int, request: Request) -> dict[str, Any]:
        return suite_service.update_suite(db, suite_id, await _json_body(request))

    @app.delete("/api/suites/{suite_id}")
    def api_delete_suite(suite_id: int) -> dict[str, Any]:
        return suite_service.delete_suite(db, suite_id)

    # ------------------------------------------------------------------
    # REST API: tasks
    # ------------------------------------------------------------------

    @app.get("/api/tasks")
    def api_list_tasks(system_code: str | None = None) -> list[dict[str, Any]]:
        return suite_service.list_tasks(db, system_code)

    @app.post("/api/tasks/upload")
    async def api_upload_tasks(
        system_code: str = Form(...),
        files: list[UploadFile] | None = File(default=None),
        attachments: list[UploadFile] | None = File(default=None),
    ) -> dict[str, Any]:
        json_texts: list[str] = []
        atts: dict[str, str] = {}

        def _decode(raw: bytes, name: str) -> str:
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise TasksError(f"file {name!r} is not valid UTF-8 text") from exc

        for upload in list(files or []):
            name = str(upload.filename or "")
            raw = await upload.read()
            if name.lower().endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                        for info in archive.infolist():
                            if info.is_dir():
                                continue
                            entry_name = validate_filename(info.filename)
                            text = _decode(archive.read(info), entry_name)
                            if entry_name.lower().endswith(".json"):
                                json_texts.append(text)
                            else:
                                atts[entry_name] = text
                except zipfile.BadZipFile as exc:
                    raise TasksError(f"invalid zip file {name!r}: {exc}") from exc
            elif name.lower().endswith(".json"):
                json_texts.append(_decode(raw, name))
            else:
                atts[validate_filename(name)] = _decode(raw, name)
        for upload in list(attachments or []):
            name = str(upload.filename or "")
            raw = await upload.read()
            if name.lower().endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                        for info in archive.infolist():
                            if info.is_dir():
                                continue
                            entry_name = validate_filename(info.filename)
                            atts[entry_name] = _decode(archive.read(info), entry_name)
                except zipfile.BadZipFile as exc:
                    raise TasksError(f"invalid attachment zip {name!r}: {exc}") from exc
            else:
                atts[validate_filename(name)] = _decode(raw, name)
        tasks = suite_service.upload_tasks(db, system_code, json_texts, atts)
        return {"tasks": tasks, "count": len(tasks)}

    @app.get("/api/tasks/export")
    def api_export_tasks(
        system_code: str,
        ids: str | None = None,
        format: str = "json",
    ) -> Response:
        task_ids = [item.strip() for item in ids.split(",") if item.strip()] if ids else None
        tasks, attachments = suite_service.export_tasks(db, system_code, task_ids)
        if format == "zip":
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "tasks.json", json.dumps(tasks, ensure_ascii=False, indent=2)
                )
                for filename, content in attachments.items():
                    archive.writestr(filename, content)
            return Response(
                content=buffer.getvalue(),
                media_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="tasks-{system_code}.zip"'
                },
            )
        return Response(
            content=json.dumps(tasks, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="tasks-{system_code}.json"'
            },
        )

    @app.get("/api/tasks/{task_id}")
    def api_get_task(task_id: str, system_code: str) -> dict[str, Any]:
        return suite_service.get_task(db, system_code, task_id)

    @app.put("/api/tasks/{task_id}")
    async def api_update_task(
        task_id: str, system_code: str, request: Request
    ) -> dict[str, Any]:
        body = await _json_body(request)
        files = None
        if isinstance(body, dict) and set(body.keys()) == {"task", "files"}:
            files = body.get("files") or {}
            body = body.get("task")
        return suite_service.update_task(db, system_code, task_id, body, files=files)

    @app.delete("/api/tasks/{task_id}")
    def api_delete_task(task_id: str, system_code: str) -> dict[str, Any]:
        suite_service.delete_task(db, system_code, task_id)
        return {"deleted": True, "task_id": task_id}

    # ------------------------------------------------------------------
    # REST API: runs
    # ------------------------------------------------------------------

    @app.post("/api/runs")
    async def api_create_run(request: Request) -> dict[str, Any]:
        body = await _json_body(request)
        if not isinstance(body, dict) or "suite_id" not in body:
            raise ServiceError("request body must contain suite_id")
        try:
            suite_id = int(body["suite_id"])
        except (TypeError, ValueError) as exc:
            raise ServiceError("suite_id must be an integer") from exc
        created = run_service.create_run(db, suite_id)
        run = created["run"]
        trials = created["trials"]
        _invoke().submit_run(int(run["id"]), trials, created["system"])
        return {**run, "trial_count": len(trials)}

    @app.get("/api/runs")
    def api_list_runs(
        system_code: str | None = None, state: str | None = None
    ) -> list[dict[str, Any]]:
        return run_service.list_runs(db, system_code=system_code, state=state)

    @app.get("/api/runs/{run_id}")
    def api_get_run(run_id: int) -> dict[str, Any]:
        return run_service.build_report(db, run_id)

    @app.get("/api/runs/{run_id}/trials")
    def api_list_run_trials(run_id: int) -> list[dict[str, Any]]:
        return run_service.list_run_trials(db, run_id)

    @app.get("/api/runs/{run_id}/trials/{trial_id}")
    def api_get_trial(run_id: int, trial_id: int) -> dict[str, Any]:
        return run_service.get_trial_detail(db, run_id, trial_id)

    @app.post("/api/runs/{run_id}/refresh")
    def api_refresh_run(run_id: int) -> dict[str, Any]:
        run = run_service.refresh_run(db, run_id)
        return {"id": run["id"], "state": run["state"]}

    # ------------------------------------------------------------------
    # REST API: natural traces
    # ------------------------------------------------------------------

    @app.get("/api/natural-traces")
    def api_list_natural(system_code: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return app.state.ingest.list_natural_traces(system_code, limit=limit)

    @app.get("/api/natural-traces/{trace_db_id}")
    def api_get_natural(trace_db_id: int) -> dict[str, Any]:
        return app.state.ingest.get_natural_trace(trace_db_id)

    @app.get("/api/natural-traces/{trace_db_id}/task-prefill")
    def api_natural_prefill(trace_db_id: int) -> dict[str, Any]:
        return app.state.ingest.natural_trace_prefill(trace_db_id)

    # ------------------------------------------------------------------
    # OTLP ingest
    # ------------------------------------------------------------------

    async def _otlp(request: Request) -> Response:
        body = await request.body()
        if len(body) > settings.max_body_bytes:
            logger.warning(
                "otlp body too large size=%d limit=%d path=%s",
                len(body),
                settings.max_body_bytes,
                request.url.path,
            )
            return JSONResponse(status_code=413, content={"error": "body too large"})
        content_type = request.headers.get("content-type")
        content_encoding = request.headers.get("content-encoding")
        try:
            spans = app.state.ingest.decode_body(body, content_type, content_encoding)
        except OtlpDecodeError as exc:
            logger.warning(
                "otlp decode failed path=%s content_type=%s error=%s",
                request.url.path,
                content_type,
                exc,
            )
            return JSONResponse(status_code=400, content={"error": str(exc)})
        try:
            summary = app.state.ingest.ingest_spans(spans)
        except Exception as exc:  # noqa: BLE001
            alarm(
                "otlp ingest persistence failed error=%s",
                exc,
                logger=logger,
                exc_info=True,
            )
            return JSONResponse(status_code=500, content={"error": str(exc)})
        logger.info(
            "otlp ingested spans=%d suite=%d natural=%d discarded=%d",
            summary["span_count"],
            len(summary["suite"]),
            len(summary["natural"]),
            len(summary["discarded"]),
        )
        media_type = (content_type or "").split(";", 1)[0].strip().lower()
        is_json = media_type in {"application/json", "text/json"}
        payload = encode_otlp_response(json_response=is_json)
        return Response(
            content=payload,
            media_type="application/json" if is_json else "application/x-protobuf",
        )

    @app.post("/v1/traces")
    async def otlp_traces(request: Request) -> Response:
        return await _otlp(request)

    @app.post("/otel/v1/traces")
    async def otlp_alt_traces(request: Request) -> Response:
        return await _otlp(request)

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------

    def _page(name: str, request: Request, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name=name, context=context)

    @app.get("/systems", response_class=HTMLResponse)
    def page_systems(request: Request) -> HTMLResponse:
        systems = suite_service.list_target_systems(db)
        return _page("systems.html", request, systems=systems)

    @app.get("/suites", response_class=HTMLResponse)
    def page_suites(request: Request) -> HTMLResponse:
        systems = suite_service.list_target_systems(db)
        suites = suite_service.list_suites(db)
        tasks = suite_service.list_tasks(db)
        return _page(
            "suites.html", request, systems=systems, suites=suites, tasks=tasks
        )

    @app.get("/tasks", response_class=HTMLResponse)
    def page_tasks(request: Request) -> HTMLResponse:
        systems = suite_service.list_target_systems(db)
        tasks = suite_service.list_tasks(db)
        return _page(
            "tasks.html",
            request,
            systems=systems,
            tasks=tasks,
            prefill_from=request.query_params.get("prefill_from"),
        )

    @app.get("/runs", response_class=HTMLResponse)
    def page_runs(request: Request, system_code: str | None = None) -> HTMLResponse:
        systems = suite_service.list_target_systems(db)
        suites = suite_service.list_suites(db, system_code)
        runs = run_service.list_runs(db, system_code=system_code)
        return _page(
            "runs.html",
            request,
            systems=systems,
            suites=suites,
            runs=runs,
            selected_system=system_code or "",
        )

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def page_run_report(run_id: int, request: Request) -> HTMLResponse:
        report = run_service.build_report(db, run_id)
        return _page("run_report.html", request, report=report)

    @app.get("/runs/{run_id}/trials/{trial_id}", response_class=HTMLResponse)
    def page_trial_detail(run_id: int, trial_id: int, request: Request) -> HTMLResponse:
        detail = run_service.get_trial_detail(db, run_id, trial_id)
        return _page("trial_detail.html", request, trial=detail, run_id=run_id)

    @app.get("/natural", response_class=HTMLResponse)
    def page_natural(request: Request, system_code: str | None = None) -> HTMLResponse:
        systems = suite_service.list_target_systems(db)
        traces = app.state.ingest.list_natural_traces(system_code)
        return _page(
            "natural.html",
            request,
            systems=systems,
            traces=traces,
            selected_system=system_code or "",
        )

    @app.get("/natural/{trace_db_id}", response_class=HTMLResponse)
    def page_natural_detail(trace_db_id: int, request: Request) -> HTMLResponse:
        trace = app.state.ingest.get_natural_trace(trace_db_id)
        return _page("natural_detail.html", request, trace=trace)

    return app


app = create_app()
