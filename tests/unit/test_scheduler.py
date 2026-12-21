import asyncio
from datetime import UTC, datetime, timedelta, timezone

import pytest

from cloudpulse.domain.models import (
    CheckResult,
    CheckStatus,
    ErrorCode,
    ServiceConfig,
)
from cloudpulse.monitoring.scheduler import (
    Scheduler,
    current_slot,
    seconds_until_next_boundary,
)
from cloudpulse.storage.memory import InMemoryCheckRepository

UP_RESULT = CheckResult(status=CheckStatus.UP, latency_ms=5, http_status=200)


class MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class RecordingChecker:
    def __init__(self, result: CheckResult = UP_RESULT) -> None:
        self.calls: list[str] = []
        self._result = result

    async def check(self, service: ServiceConfig) -> CheckResult:
        self.calls.append(service.id)
        return self._result


def make_service(
    service_id: str,
    *,
    interval_seconds: int = 60,
    enabled: bool = True,
) -> ServiceConfig:
    return ServiceConfig(
        id=service_id,
        name=f"Service {service_id}",
        url=f"https://{service_id}.example.com/health",
        interval_seconds=interval_seconds,
        timeout_seconds=5,
        enabled=enabled,
    )


@pytest.mark.parametrize(
    ("now", "interval", "expected"),
    [
        (datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC), 60, datetime(2026, 1, 1, 12, 0, tzinfo=UTC)),
        (
            datetime(2026, 1, 1, 12, 0, 59, 999999, tzinfo=UTC),
            60,
            datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        ),
        (datetime(2026, 1, 1, 12, 1, 0, tzinfo=UTC), 60, datetime(2026, 1, 1, 12, 1, tzinfo=UTC)),
        (
            datetime(2026, 1, 1, 12, 0, 29, 999999, tzinfo=UTC),
            30,
            datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        ),
        (
            datetime(2026, 1, 1, 12, 0, 30, tzinfo=UTC),
            30,
            datetime(2026, 1, 1, 12, 0, 30, tzinfo=UTC),
        ),
    ],
)
def test_current_slot_aligns_to_utc_interval_boundaries(
    now: datetime,
    interval: int,
    expected: datetime,
) -> None:
    assert current_slot(now, interval) == expected


def test_current_slot_converts_offset_time_to_utc_bucket() -> None:
    now = datetime(2026, 1, 1, 14, 0, 10, tzinfo=timezone(timedelta(hours=2)))

    assert current_slot(now, 60) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_current_slot_rejects_naive_time_and_non_positive_interval() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        current_slot(datetime(2026, 1, 1, 12, 0), 60)
    with pytest.raises(ValueError, match="positive"):
        current_slot(datetime(2026, 1, 1, 12, 0, tzinfo=UTC), 0)


@pytest.mark.parametrize(
    ("now", "interval", "expected"),
    [
        (datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC), 60, 50.0),
        (datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC), 60, 60.0),
        (datetime(2026, 1, 1, 12, 0, 29, 500000, tzinfo=UTC), 30, 0.5),
    ],
)
def test_seconds_until_next_boundary(
    now: datetime,
    interval: int,
    expected: float,
) -> None:
    assert seconds_until_next_boundary(now, interval) == pytest.approx(expected)


def test_scheduler_runs_current_slot_then_next_aligned_slot() -> None:
    async def scenario() -> None:
        clock = MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC))
        delays: list[float] = []

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            delays.append(delay)
            await asyncio.sleep(0)
            if len(delays) == 1:
                clock.advance(50)
            else:
                stop_event.set()

        checker = RecordingChecker()
        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api")],
            checker,
            repository,
            clock=clock,
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        records = repository.records_for_service("api")
        assert [record.scheduled_at for record in records] == [
            datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 12, 1, tzinfo=UTC),
        ]
        assert checker.calls == ["api", "api"]
        assert delays == [50.0, 60.0]

    asyncio.run(scenario())


def test_scheduler_uses_earliest_boundary_across_services() -> None:
    async def scenario() -> None:
        clock = MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC))
        delays: list[float] = []

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            delays.append(delay)
            await asyncio.sleep(0)
            stop_event.set()

        checker = RecordingChecker()
        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [
                make_service("slow", interval_seconds=60),
                make_service("fast", interval_seconds=30),
            ],
            checker,
            repository,
            clock=clock,
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        assert delays == [20.0]
        assert sorted(checker.calls) == ["fast", "slow"]

    asyncio.run(scenario())


def test_scheduler_enforces_max_concurrency() -> None:
    class ConcurrencyChecker:
        def __init__(self) -> None:
            self.active = 0
            self.max_active = 0
            self.calls = 0

        async def check(self, service: ServiceConfig) -> CheckResult:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.01)
            finally:
                self.active -= 1
            return UP_RESULT

    async def scenario() -> None:
        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            await asyncio.sleep(0.1)
            stop_event.set()

        checker = ConcurrencyChecker()
        repository = InMemoryCheckRepository()
        services = [make_service(f"svc-{index}") for index in range(4)]
        scheduler = Scheduler(
            services,
            checker,
            repository,
            max_concurrency=2,
            clock=MutableClock(datetime(2026, 1, 1, 12, 0, tzinfo=UTC)),
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        assert checker.calls == 4
        assert checker.max_active == 2
        for index in range(4):
            assert len(repository.records_for_service(f"svc-{index}")) == 1

    asyncio.run(scenario())


def test_overlapping_schedulers_make_duplicate_probes_but_store_one_record() -> None:
    async def scenario() -> None:
        clock = MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC))
        repository = InMemoryCheckRepository()
        first_checker = RecordingChecker()
        second_checker = RecordingChecker()

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            await asyncio.sleep(0)
            stop_event.set()

        first = Scheduler(
            [make_service("api")],
            first_checker,
            repository,
            clock=clock,
            wait=wait,
        )
        second = Scheduler(
            [make_service("api")],
            second_checker,
            repository,
            clock=clock,
            wait=wait,
        )

        await first.run(asyncio.Event())
        await second.run(asyncio.Event())

        assert first_checker.calls == ["api"]
        assert second_checker.calls == ["api"]
        records = repository.records_for_service("api")
        assert len(records) == 1
        assert records[0].scheduled_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    asyncio.run(scenario())


def test_slow_service_skips_slot_instead_of_overlapping_or_queueing() -> None:
    async def scenario() -> None:
        clock = MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC))
        release = asyncio.Event()
        started = asyncio.Event()
        calls: list[str] = []

        class BlockingChecker:
            async def check(self, service: ServiceConfig) -> CheckResult:
                calls.append(service.id)
                started.set()
                await release.wait()
                return UP_RESULT

        delays: list[float] = []

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            delays.append(delay)
            if len(delays) == 1:
                await started.wait()
                clock.advance(50)
            else:
                release.set()
                await asyncio.sleep(0)
                stop_event.set()

        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api")],
            BlockingChecker(),
            repository,
            clock=clock,
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        assert calls == ["api"]
        assert delays == [50.0, 60.0]
        records = repository.records_for_service("api")
        assert [record.scheduled_at for record in records] == [
            datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        ]

    asyncio.run(scenario())


def test_graceful_shutdown_waits_for_in_flight_check() -> None:
    async def scenario() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        class BlockingChecker:
            async def check(self, service: ServiceConfig) -> CheckResult:
                started.set()
                await release.wait()
                return UP_RESULT

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            await started.wait()
            stop_event.set()

        async def release_soon() -> None:
            await asyncio.sleep(0.02)
            release.set()

        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api")],
            BlockingChecker(),
            repository,
            shutdown_timeout=1.0,
            clock=MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC)),
            wait=wait,
        )

        releaser = asyncio.create_task(release_soon())
        await scheduler.run(asyncio.Event())
        await releaser

        assert len(repository.records_for_service("api")) == 1

    asyncio.run(scenario())


def test_shutdown_cancels_checks_that_exceed_grace_period() -> None:
    async def scenario() -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()
        never = asyncio.Event()

        class HangingChecker:
            async def check(self, service: ServiceConfig) -> CheckResult:
                started.set()
                try:
                    await never.wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
                return UP_RESULT

        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            await started.wait()
            stop_event.set()

        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api")],
            HangingChecker(),
            repository,
            shutdown_timeout=0.05,
            clock=MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC)),
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        assert cancelled.is_set()
        assert repository.records_for_service("api") == ()

    asyncio.run(scenario())


def test_unexpected_checker_exception_is_recorded_as_internal_error() -> None:
    class RaisingChecker:
        async def check(self, service: ServiceConfig) -> CheckResult:
            raise RuntimeError("boom")

    async def scenario() -> None:
        async def wait(delay: float, stop_event: asyncio.Event) -> None:
            await asyncio.sleep(0)
            stop_event.set()

        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api")],
            RaisingChecker(),
            repository,
            clock=MutableClock(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC)),
            wait=wait,
        )

        await scheduler.run(asyncio.Event())

        records = repository.records_for_service("api")
        assert len(records) == 1
        assert records[0].result == CheckResult(
            status=CheckStatus.DOWN,
            latency_ms=0,
            error_code=ErrorCode.INTERNAL_ERROR,
        )

    asyncio.run(scenario())


def test_disabled_services_are_not_checked() -> None:
    async def scenario() -> None:
        checker = RecordingChecker()
        repository = InMemoryCheckRepository()
        scheduler = Scheduler(
            [make_service("api", enabled=False)],
            checker,
            repository,
        )
        stop_event = asyncio.Event()
        stop_event.set()

        await scheduler.run(stop_event)

        assert checker.calls == []
        assert repository.records_for_service("api") == ()

    asyncio.run(scenario())


def test_scheduler_rejects_invalid_configuration() -> None:
    service = make_service("api")
    checker = RecordingChecker()
    repository = InMemoryCheckRepository()

    with pytest.raises(ValueError, match="unique"):
        Scheduler([service, service], checker, repository)
    with pytest.raises(ValueError, match="max_concurrency"):
        Scheduler([service], checker, repository, max_concurrency=0)
    with pytest.raises(ValueError, match="shutdown_timeout"):
        Scheduler([service], checker, repository, shutdown_timeout=-1)
