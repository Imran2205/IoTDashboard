import csv
import json
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone as dt_timezone
from typing import Any

from django.db.models import Max
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import Company, MachineReading

OFFLINE_THRESHOLD_SECONDS = 120


def _status_from_fields(
    *, rpm: int, online: bool | None, stopped: bool, recorded_at, now
) -> str:
    if online is False:
        return "OFFLINE"
    if online is None:
        age_seconds = int((now - recorded_at).total_seconds())
        if age_seconds > OFFLINE_THRESHOLD_SECONDS:
            return "OFFLINE"

    if stopped:
        return "STOPPED"
    if rpm == 0:
        return "IDLE"
    return "RUNNING"


def _format_hhmm(total_seconds: int) -> str:
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f"{hours:02d}h {minutes:02d}m"


def _is_running(row: MachineReading) -> bool:
    return row.online is not False and not row.stopped and row.rpm > 0


def _add_interval_to_daily_summary(
    summary: dict[tuple[str, Any], dict[str, int | str]],
    *,
    machine_id: str,
    start,
    end,
    running: bool,
) -> None:
    cursor = start
    while cursor < end:
        next_day = (timezone.localtime(cursor) + timedelta(days=1)).date()
        day_end = timezone.make_aware(
            datetime.combine(next_day, time.min),
            timezone.get_current_timezone(),
        )
        chunk_end = min(end, day_end)
        seconds = max(0, int((chunk_end - cursor).total_seconds()))
        key = (machine_id, timezone.localdate(cursor))

        if key not in summary:
            summary[key] = {
                "machine_id": machine_id,
                "date": key[1].isoformat(),
                "run_seconds": 0,
                "stop_seconds": 0,
                "sample_count": 0,
            }

        if running:
            summary[key]["run_seconds"] += seconds
        else:
            summary[key]["stop_seconds"] += seconds

        cursor = chunk_end


def _daily_runtime_summary(
    company: Company | None = None,
    start_dt=None,
    end_dt=None,
) -> list[dict[str, Any]]:
    now = timezone.now()
    rows_by_machine: dict[str, list[MachineReading]] = defaultdict(list)
    queryset = MachineReading.objects.all()
    if company is not None:
        queryset = queryset.filter(company=company)
    if start_dt is not None:
        queryset = queryset.filter(recorded_at__gte=start_dt)
    if end_dt is not None:
        queryset = queryset.filter(recorded_at__lt=end_dt)

    for row in queryset.order_by("machine_id", "recorded_at", "id").iterator(
        chunk_size=2000
    ):
        rows_by_machine[row.machine_id].append(row)

    summary: dict[tuple[str, Any], dict[str, Any]] = {}

    for machine_id, rows in rows_by_machine.items():
        for row in rows:
            key = (machine_id, timezone.localdate(row.recorded_at))
            if key not in summary:
                summary[key] = {
                    "machine_id": machine_id,
                    "date": key[1].isoformat(),
                    "run_seconds": 0,
                    "stop_seconds": 0,
                    "sample_count": 0,
                }
            summary[key]["sample_count"] += 1

        for index in range(len(rows) - 1):
            current = rows[index]
            nxt = rows[index + 1]
            if nxt.recorded_at <= current.recorded_at:
                continue

            _add_interval_to_daily_summary(
                summary,
                machine_id=machine_id,
                start=current.recorded_at,
                end=nxt.recorded_at,
                running=_is_running(current),
            )

        if rows:
            last = rows[-1]
            if timezone.localdate(last.recorded_at) == timezone.localdate(now):
                tail_seconds = max(
                    0,
                    min(
                        OFFLINE_THRESHOLD_SECONDS,
                        int((now - last.recorded_at).total_seconds()),
                    ),
                )
                if tail_seconds:
                    _add_interval_to_daily_summary(
                        summary,
                        machine_id=machine_id,
                        start=last.recorded_at,
                        end=last.recorded_at + timedelta(seconds=tail_seconds),
                        running=_is_running(last),
                    )

    return [
        {
            **item,
            "run_time": _format_hhmm(item["run_seconds"]),
            "stop_time": _format_hhmm(item["stop_seconds"]),
        }
        for item in sorted(summary.values(), key=lambda x: (x["date"], x["machine_id"]))
    ]


def _to_non_negative_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    if parsed < 0:
        return None
    return parsed


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value in (0, 1):
            return bool(value)
        return None
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
        if normalized in {"false", "0", "no", "n", "off"}:
            return False
    return None


def _company_from_url_code(company_url_code: str) -> Company | None:
    return Company.objects.filter(url_code=company_url_code, is_active=True).first()


def _company_from_credentials(payload: dict[str, Any]) -> Company | None:
    company_name = str(payload.get("company_name", "")).strip()
    company_url_code = str(payload.get("company_url_code", "")).strip()
    license_code = str(payload.get("license_code", "")).strip()
    if not license_code:
        return None

    if company_url_code:
        return Company.objects.filter(
            url_code=company_url_code,
            license_code=license_code,
            is_active=True,
        ).first()

    if company_name:
        return Company.objects.filter(
            name__iexact=company_name,
            license_code=license_code,
            is_active=True,
        ).first()

    return None


def _parse_recorded_at(value: Any):
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=dt_timezone.utc)

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return datetime.fromtimestamp(float(stripped), tz=dt_timezone.utc)
        except ValueError:
            parsed = parse_datetime(stripped)
            if parsed is None:
                return None
            if timezone.is_naive(parsed):
                return timezone.make_aware(parsed, dt_timezone.utc)
            return parsed

    return None


def _parse_date(value: str | None):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _date_bounds_from_request(request: HttpRequest):
    start_date = _parse_date(request.GET.get("start"))
    end_date = _parse_date(request.GET.get("end"))
    if request.GET.get("start") and start_date is None:
        return None, None, "start must be YYYY-MM-DD"
    if request.GET.get("end") and end_date is None:
        return None, None, "end must be YYYY-MM-DD"

    tz = timezone.get_current_timezone()
    start_dt = None
    end_dt = None

    if start_date is not None:
        start_dt = timezone.make_aware(datetime.combine(start_date, time.min), tz)
    if end_date is not None:
        end_dt = timezone.make_aware(
            datetime.combine(end_date + timedelta(days=1), time.min),
            tz,
        )

    return start_dt, end_dt, None


@csrf_exempt
@require_http_methods(["POST"])
def ingest_reading(request: HttpRequest) -> JsonResponse:
    try:
        payload: dict[str, Any] = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Invalid JSON payload"}, status=400)

    company = _company_from_credentials(payload)
    if company is None:
        return JsonResponse(
            {"error": "Invalid company_name or license_code"},
            status=403,
        )

    machine_id = str(payload.get("machine_id", "")).strip()
    rpm = payload.get("rpm")

    if not machine_id:
        return JsonResponse({"error": "machine_id is required"}, status=400)

    try:
        rpm_value = int(rpm)
        if rpm_value < 0:
            raise ValueError
    except (TypeError, ValueError):
        return JsonResponse({"error": "rpm must be a non-negative integer"}, status=400)

    stopped_raw = payload.get("stopped", False)
    stopped_value = _to_bool(stopped_raw)
    if stopped_value is None:
        return JsonResponse({"error": "stopped must be a boolean"}, status=400)

    online_value = None
    if "online" in payload:
        online_value = _to_bool(payload.get("online"))
        if online_value is None:
            return JsonResponse({"error": "online must be a boolean"}, status=400)

    recorded_at = _parse_recorded_at(
        payload.get("recorded_at", payload.get("device_timestamp"))
    )
    if (
        payload.get("recorded_at") is not None
        or payload.get("device_timestamp") is not None
    ) and recorded_at is None:
        return JsonResponse(
            {
                "error": (
                    "recorded_at/device_timestamp must be ISO-8601 datetime "
                    "or Unix epoch seconds"
                )
            },
            status=400,
        )

    extra_data = payload.get("extra_data")
    if extra_data is None:
        extra_data = {
            k: v
            for k, v in payload.items()
            if k
            not in {
                "machine_id",
                "company_name",
                "company_url_code",
                "license_code",
                "rpm",
                "online",
                "stopped",
                "recorded_at",
                "device_timestamp",
                "run_time_seconds",
                "stop_time_seconds",
            }
        }

    run_time_seconds = _to_non_negative_int(payload.get("run_time_seconds"))
    stop_time_seconds = _to_non_negative_int(payload.get("stop_time_seconds"))

    if payload.get("run_time_seconds") is not None and run_time_seconds is None:
        return JsonResponse(
            {"error": "run_time_seconds must be a non-negative integer"}, status=400
        )
    if payload.get("stop_time_seconds") is not None and stop_time_seconds is None:
        return JsonResponse(
            {"error": "stop_time_seconds must be a non-negative integer"}, status=400
        )

    reading = MachineReading.objects.create(
        company=company,
        machine_id=machine_id,
        rpm=rpm_value,
        online=online_value,
        stopped=stopped_value,
        run_time_seconds=run_time_seconds,
        stop_time_seconds=stop_time_seconds,
        extra_data=extra_data if isinstance(extra_data, dict) else {},
    )
    if recorded_at is not None:
        reading.recorded_at = recorded_at
        reading.save(update_fields=["recorded_at"])

    return JsonResponse(
        {
            "status": "ok",
            "id": reading.id,
            "company": company.name,
            "machine_id": reading.machine_id,
            "rpm": reading.rpm,
            "online": reading.online,
            "stopped": reading.stopped,
            "run_time_seconds": reading.run_time_seconds,
            "stop_time_seconds": reading.stop_time_seconds,
            "recorded_at": reading.recorded_at.isoformat(),
        },
        status=201,
    )


@require_http_methods(["GET"])
def latest_readings(request: HttpRequest, company_url_code: str) -> JsonResponse:
    company = _company_from_url_code(company_url_code)
    if company is None:
        return JsonResponse({"error": "Company not found"}, status=404)

    now = timezone.now()
    today_start = timezone.localtime(now).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    latest_per_machine = list(
        MachineReading.objects.filter(company=company)
        .values("machine_id")
        .annotate(latest_time=Max("recorded_at"))
        .order_by("machine_id")
    )
    latest_ids = []
    for item in latest_per_machine:
        latest_id = (
            MachineReading.objects.filter(
                company=company,
                machine_id=item["machine_id"],
                recorded_at=item["latest_time"],
            )
            .order_by("-id")
            .values_list("id", flat=True)
            .first()
        )
        if latest_id is not None:
            latest_ids.append(latest_id)

    latest_by_machine = {
        row.machine_id: row
        for row in MachineReading.objects.filter(id__in=latest_ids).select_related(
            "company"
        )
    }

    today_rows = MachineReading.objects.filter(
        company=company,
        recorded_at__gte=today_start,
    ).order_by("machine_id", "recorded_at", "id")

    history_by_machine: dict[str, list[MachineReading]] = defaultdict(list)
    for row in today_rows:
        history_by_machine[row.machine_id].append(row)

    latest_rows: list[dict[str, Any]] = []
    for item in latest_per_machine:
        machine_id = item["machine_id"]
        row = latest_by_machine.get(machine_id)
        if row is None:
            continue

        machine_history = history_by_machine.get(machine_id, [])
        calc_run_seconds = 0
        calc_stop_seconds = 0

        for i in range(len(machine_history) - 1):
            current = machine_history[i]
            nxt = machine_history[i + 1]
            delta = int((nxt.recorded_at - current.recorded_at).total_seconds())
            if delta <= 0:
                continue

            if current.stopped:
                calc_stop_seconds += delta
            elif current.rpm > 0:
                calc_run_seconds += delta
            else:
                calc_stop_seconds += delta

        if machine_history:
            tail_delta = int((now - machine_history[-1].recorded_at).total_seconds())
            tail_delta = max(0, min(tail_delta, 300))
            if machine_history[-1].stopped:
                calc_stop_seconds += tail_delta
            elif machine_history[-1].rpm > 0:
                calc_run_seconds += tail_delta
            else:
                calc_stop_seconds += tail_delta

        effective_run_seconds = (
            row.run_time_seconds
            if row.run_time_seconds is not None
            else calc_run_seconds
        )
        effective_stop_seconds = (
            row.stop_time_seconds
            if row.stop_time_seconds is not None
            else calc_stop_seconds
        )

        latest_rows.append(
            {
                "machine_id": row.machine_id,
                "rpm": row.rpm,
                "online": row.online,
                "stopped": row.stopped,
                "recorded_at": row.recorded_at.isoformat(),
                "extra_data": row.extra_data,
                "status": _status_from_fields(
                    rpm=row.rpm,
                    online=row.online,
                    stopped=row.stopped,
                    recorded_at=row.recorded_at,
                    now=now,
                ),
                "today_count": len(machine_history),
                "run_time_seconds": effective_run_seconds,
                "stop_time_seconds": effective_stop_seconds,
                "run_time": _format_hhmm(effective_run_seconds),
                "stop_time": _format_hhmm(effective_stop_seconds),
            }
        )

    recent = [
        {
            "machine_id": r.machine_id,
            "rpm": r.rpm,
            "online": r.online,
            "stopped": r.stopped,
            "recorded_at": r.recorded_at.isoformat(),
        }
        for r in MachineReading.objects.filter(company=company)[:25]
    ]

    return JsonResponse(
        {
            "generated_at": now.isoformat(),
            "offline_threshold_seconds": OFFLINE_THRESHOLD_SECONDS,
            "company": {
                "name": company.name,
                "url_code": company.url_code,
            },
            "machine_count": len(latest_rows),
            "latest": latest_rows,
            "recent": recent,
        }
    )


@require_http_methods(["GET"])
def export_daily_summary_csv(request: HttpRequest, company_url_code: str) -> HttpResponse:
    company = _company_from_url_code(company_url_code)
    if company is None:
        return JsonResponse({"error": "Company not found"}, status=404)
    start_dt, end_dt, error = _date_bounds_from_request(request)
    if error:
        return JsonResponse({"error": error}, status=400)

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="{company.url_code}_daily_runtime_summary.csv"'
    )

    writer = csv.writer(response)
    writer.writerow(
        [
            "date",
            "machine_id",
            "run_seconds",
            "run_time",
            "stop_seconds",
            "stop_time",
            "sample_count",
        ]
    )

    for row in _daily_runtime_summary(company, start_dt=start_dt, end_dt=end_dt):
        writer.writerow(
            [
                row["date"],
                row["machine_id"],
                row["run_seconds"],
                row["run_time"],
                row["stop_seconds"],
                row["stop_time"],
                row["sample_count"],
            ]
        )

    return response


@require_http_methods(["GET"])
def export_csv(request: HttpRequest, company_url_code: str) -> HttpResponse:
    company = _company_from_url_code(company_url_code)
    if company is None:
        return JsonResponse({"error": "Company not found"}, status=404)
    start_dt, end_dt, error = _date_bounds_from_request(request)
    if error:
        return JsonResponse({"error": error}, status=400)

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="{company.url_code}_telemetry_readings.csv"'
    )

    writer = csv.writer(response)
    writer.writerow(
        [
            "machine_id",
            "rpm",
            "online",
            "stopped",
            "run_time_seconds",
            "stop_time_seconds",
            "recorded_at",
            "extra_data",
        ]
    )

    queryset = MachineReading.objects.filter(company=company)
    if start_dt is not None:
        queryset = queryset.filter(recorded_at__gte=start_dt)
    if end_dt is not None:
        queryset = queryset.filter(recorded_at__lt=end_dt)

    for row in queryset.order_by("-recorded_at").iterator(chunk_size=2000):
        writer.writerow(
            [
                row.machine_id,
                row.rpm,
                row.online,
                row.stopped,
                row.run_time_seconds,
                row.stop_time_seconds,
                row.recorded_at.isoformat(),
                row.extra_data,
            ]
        )

    return response
