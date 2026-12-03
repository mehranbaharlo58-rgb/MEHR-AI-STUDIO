"""Regression tests for the approval-gated Hoosha MCP boundary."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from mehr_ai_studio.hoosha_mcp import (
    EXPECTED_TOOLS,
    ApprovalAuthority,
    ApprovalRequiredError,
    DuplicateOrAmbiguousJobError,
    HooshaMCPConnector,
    MediaJob,
    SQLiteDurableJobStore,
    ToolContractError,
    TrustedCostQuote,
)
from mehr_ai_studio.hoosha_spend import (
    HooshaSpendError,
    HooshaSpendLimits,
    SQLiteHooshaSpendBudget,
    TrustedUsdQuote,
)


def tool(name):
    properties = {
        "media_type": {"type": "string", "minLength": 1, "maxLength": 20},
        "prompt": {"type": "string", "minLength": 1, "maxLength": 1000},
        "model": {"type": "string", "enum": ["hoosha-v1", "hoosha-v2"]},
        "count": {"type": "integer", "minimum": 1, "maximum": 10},
        "labels": {"type": "array", "items": {"type": "string", "maxLength": 5}, "maxItems": 2},
        "options": {
            "type": "object",
            "properties": {"quality": {"type": "string", "enum": ["standard", "hd"]}},
            "required": ["quality"],
            "additionalProperties": False,
        },
    }
    required = ["media_type"] if name in {"list_models", "list_generations"} else []
    if name == "generate_image":
        required = ["prompt", "model"]
    return {"name": name, "inputSchema": {
        "type": "object", "properties": properties, "required": required,
        "additionalProperties": False,
    }}


class FakeSession:
    def __init__(self, names=None, response=None, error=None):
        self.tools = [tool(name) for name in (names or sorted(EXPECTED_TOOLS))]
        self.response = response or {"id": "gen-123", "credits_charged": 5}
        self.error = error
        self.calls = []

    async def list_tools(self):
        return {"tools": self.tools}

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error:
            raise self.error
        return self.response


class MemoryJobStore:
    def __init__(self):
        self.jobs = {}

    async def reserve(self, job, *, usd_quote=None, spend_budget=None):
        key = (job.tenant_id, job.idempotency_key)
        if key in self.jobs or any(
            existing.approval_id == job.approval_id for existing in self.jobs.values()
        ):
            return False
        self.jobs[key] = job
        return True

    async def update(self, job):
        self.jobs[(job.tenant_id, job.idempotency_key)] = job

    async def get(self, tenant_id, idempotency_key):
        return self.jobs.get((tenant_id, idempotency_key))


class SharedSpendJobStore(MemoryJobStore):
    manages_usd_spend = True

    async def reserve(self, job, *, usd_quote=None, spend_budget=None):
        assert spend_budget is self
        return await super().reserve(job, usd_quote=usd_quote, spend_budget=spend_budget)



def test_connector_rejects_split_d1_job_and_spend_store():
    store = SharedSpendJobStore()
    with pytest.raises(ValueError, match="shared_job_store_must_also_be_spend_budget"):
        HooshaMCPConnector(
            FakeSession(),
            store,
            approval_authority=TEST_AUTHORITY,
            usd_quote_provider=FixedUsdQuoteProvider(),
            spend_budget=make_budget(),
        )



def test_connector_passes_same_store_as_job_and_d1_spend_capability():
    session = FakeSession()
    store = SharedSpendJobStore()
    connector = HooshaMCPConnector(
        session,
        store,
        approval_authority=TEST_AUTHORITY,
        paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(),
        spend_budget=store,
    )
    payload = {"prompt": "shared D1 store contract", "model": "hoosha-v1"}

    async def run():
        await connector.discover_tools()
        job = await connector.generate(
            tenant_id="t1",
            user_id="u1",
            tool_name="generate_image",
            arguments=payload,
            idempotency_key="shared-store-job",
            expected_credits=5,
            approval=approval(payload),
        )
        assert job.status == "submitted"
        assert len(session.calls) == 1

    asyncio.run(run())


TEST_AUTHORITY = ApprovalAuthority(b"test-hoosha-approval-signing-secret-32-bytes")


def usd_quote(tool_name="generate_image", model_id="hoosha-v1"):
    return TrustedUsdQuote(
        quote_id=f"usd-{tool_name}-{model_id}-v1",
        tool_name=tool_name,
        provider_id="hoosha",
        model_id=model_id,
        pricing_version="2026-12-03-v1",
        pricing_source="owner-verified-test-price-table",
        max_usd_micros=25000,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


class FixedUsdQuoteProvider:
    def quote(self, *, tool_name, model_id):
        return usd_quote(tool_name, model_id)


def make_budget():
    return SQLiteHooshaSpendBudget(HooshaSpendLimits(
        max_request_usd_micros=50000,
        tenant_daily_usd_micros=100000,
        tenant_monthly_usd_micros=500000,
        global_daily_usd_micros=1000000,
        global_monthly_usd_micros=5000000,
    ))


def approval(payload, *, credits=5, tool_name="generate_image", tenant="t1", user="u1"):
    now = datetime.now(UTC)
    quote = TrustedCostQuote(
        tool_name=tool_name,
        credits=credits,
        quote_id=f"test-quote-{credits}",
        expires_at=now + timedelta(minutes=5),
    )
    return TEST_AUTHORITY.issue(
        tenant_id=tenant,
        user_id=user,
        tool_name=tool_name,
        arguments=payload,
        quote=quote,
        usd_quote=usd_quote(tool_name, payload.get("model", "hoosha-v1")),
    )


def test_discovery_requires_all_eight_expected_tools():
    connector = HooshaMCPConnector(FakeSession(), MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    schemas = asyncio.run(connector.discover_tools())
    assert set(schemas) == EXPECTED_TOOLS


def test_discovery_rejects_missing_provider_tool():
    session = FakeSession(names=sorted(EXPECTED_TOOLS - {"generate_video"}))
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    with pytest.raises(ToolContractError, match="required_hoosha_tools_missing"):
        asyncio.run(connector.discover_tools())


def test_read_only_call_works_and_paid_call_is_not_exposed_as_read():
    session = FakeSession(response={"credits": 20})
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    async def run():
        await connector.discover_tools()
        result = await connector.read("get_credits")
        assert result == {"credits": 20}
        with pytest.raises(Exception, match="operation_not_read_only"):
            await connector.read("generate_image", {"prompt": "x", "model": "m"})
    asyncio.run(run())


def test_paid_generation_requires_exact_current_approval_and_persists_job():
    session, store = FakeSession(), MemoryJobStore()
    connector = HooshaMCPConnector(session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True, usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget())
    payload = {"prompt": "A test image", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        with pytest.raises(ApprovalRequiredError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="job-1", expected_credits=5,
                approval=None,
            )
        job = await connector.generate(
            tenant_id="t1", user_id="u1", tool_name="generate_image",
            arguments=payload, idempotency_key="job-1", expected_credits=5,
            approval=approval(payload),
        )
        assert job.status == "submitted"
        assert job.provider_generation_id == "gen-123"
        assert job.credits_charged == 5
        assert len(session.calls) == 1
        assert await store.get("t1", "job-1") == job
    asyncio.run(run())



def test_paid_hoosha_operation_is_disabled_even_with_valid_approval():
    session, store = FakeSession(), MemoryJobStore()
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget(),
    )
    payload = {"prompt": "must stay blocked", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        with pytest.raises(ApprovalRequiredError, match="paid_hoosha_operations_disabled"):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="disabled-paid-job", expected_credits=5,
                approval=approval(payload),
            )
        assert session.calls == []
        assert await store.get("t1", "disabled-paid-job") is None
    asyncio.run(run())


def test_paid_generation_rejects_changed_payload_or_cost():
    session = FakeSession()
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    payload = {"prompt": "original", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        with pytest.raises(ApprovalRequiredError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments={**payload, "prompt": "changed"}, idempotency_key="job-x",
                expected_credits=5, approval=approval(payload),
            )
        with pytest.raises(ApprovalRequiredError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="job-y", expected_credits=6,
                approval=approval(payload),
            )
        assert session.calls == []
    asyncio.run(run())


def test_duplicate_idempotency_key_never_submits_twice():
    session, store = FakeSession(), MemoryJobStore()
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget(),
    )
    payload = {"prompt": "once", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        await connector.generate(
            tenant_id="t1", user_id="u1", tool_name="generate_image",
            arguments=payload, idempotency_key="same-key", expected_credits=5,
            approval=approval(payload),
        )
        with pytest.raises(DuplicateOrAmbiguousJobError, match="job_already_exists"):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="same-key", expected_credits=5,
                approval=approval(payload),
            )
        assert len(session.calls) == 1
    asyncio.run(run())


def test_transport_error_marks_job_unknown_and_prevents_retry():
    session, store = FakeSession(error=TimeoutError("simulated disconnect")), MemoryJobStore()
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget(),
    )
    payload = {"prompt": "possibly accepted", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        with pytest.raises(TimeoutError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="uncertain", expected_credits=5,
                approval=approval(payload),
            )
        job = await store.get("t1", "uncertain")
        assert job.status == "unknown"
        assert job.failure_code == "provider_response_unknown"
        with pytest.raises(DuplicateOrAmbiguousJobError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="uncertain", expected_credits=5,
                approval=approval(payload),
            )
        assert len(session.calls) == 1
    asyncio.run(run())


def test_argument_validation_rejects_wrong_types_and_bool_as_integer():
    session = FakeSession()
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)

    async def run():
        await connector.discover_tools()
        payloads = [
            {"prompt": "x", "model": "hoosha-v1", "count": True},
            {"prompt": "x", "model": "hoosha-v1", "count": 11},
            {"prompt": "x", "model": "unknown-model"},
            {"prompt": "x", "model": "hoosha-v1", "labels": ["valid", "too-long"]},
            {"prompt": "x", "model": "hoosha-v1", "options": {"quality": "ultra"}},
            {"prompt": "x", "model": "hoosha-v1", "options": {"quality": "hd", "extra": 1}},
        ]
        for index, payload in enumerate(payloads):
            with pytest.raises(ToolContractError):
                await connector.generate(
                    tenant_id="t1", user_id="u1", tool_name="generate_image",
                    arguments=payload, idempotency_key=f"invalid-{index}",
                    expected_credits=5, approval=approval(payload),
                )
        assert session.calls == []

    asyncio.run(run())


def test_discovery_rejects_unsupported_schema_keywords():
    session = FakeSession()
    session.tools[0]["inputSchema"]["properties"]["unsafe"] = {
        "type": "string", "$ref": "#/$defs/unsafe"
    }
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)

    with pytest.raises(ToolContractError, match="unsupported_schema_keyword"):
        asyncio.run(connector.discover_tools())


def test_discovery_rejects_malformed_type_and_inverted_bounds():
    session = FakeSession()
    session.tools[0]["inputSchema"]["properties"]["bad"] = {"type": ["string", "integer"]}
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    with pytest.raises(ToolContractError, match="unsupported_schema_type"):
        asyncio.run(connector.discover_tools())

    session = FakeSession()
    session.tools[0]["inputSchema"]["properties"]["bad"] = {
        "type": "string", "minLength": 10, "maxLength": 2
    }
    connector = HooshaMCPConnector(session, MemoryJobStore(), approval_authority=TEST_AUTHORITY)
    with pytest.raises(ToolContractError, match="invalid_schema_bound"):
        asyncio.run(connector.discover_tools())



def test_signed_receipt_rejects_tampering_and_cross_tenant_replay():
    session = FakeSession()
    connector = HooshaMCPConnector(
        session, MemoryJobStore(), approval_authority=TEST_AUTHORITY
    )
    payload = {"prompt": "signed", "model": "hoosha-v1"}
    valid = approval(payload)

    async def run():
        await connector.discover_tools()
        tampered = type(valid)(("A" if valid.token[0] != "A" else "B") + valid.token[1:])
        with pytest.raises(ApprovalRequiredError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="tampered", expected_credits=5,
                approval=tampered,
            )
        with pytest.raises(ApprovalRequiredError):
            await connector.generate(
                tenant_id="tenant-other", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="cross-tenant", expected_credits=5,
                approval=valid,
            )
        assert session.calls == []

    asyncio.run(run())


def test_one_signed_receipt_cannot_be_consumed_twice():
    session, store = FakeSession(), MemoryJobStore()
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget(),
    )
    payload = {"prompt": "one use", "model": "hoosha-v1"}
    receipt = approval(payload)

    async def run():
        await connector.discover_tools()
        await connector.generate(
            tenant_id="t1", user_id="u1", tool_name="generate_image",
            arguments=payload, idempotency_key="receipt-use-1", expected_credits=5,
            approval=receipt,
        )
        with pytest.raises(DuplicateOrAmbiguousJobError):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="receipt-use-2", expected_credits=5,
                approval=receipt,
            )
        assert len(session.calls) == 1

    asyncio.run(run())


def test_paid_generation_fails_closed_without_server_approval_authority():
    session = FakeSession()
    connector = HooshaMCPConnector(session, MemoryJobStore())
    payload = {"prompt": "blocked", "model": "hoosha-v1"}

    async def run():
        await connector.discover_tools()
        with pytest.raises(ApprovalRequiredError, match="server_approval_authority_not_configured"):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="no-authority", expected_credits=5,
                approval=approval(payload),
            )
        assert session.calls == []

    asyncio.run(run())



def durable_job(*, tenant="t1", key="job-1", approval_id="approval-1"):
    return MediaJob(
        tenant_id=tenant,
        user_id="u1",
        idempotency_key=key,
        tool_name="generate_image",
        request_sha256="a" * 64,
        expected_credits=5,
        approval_id=approval_id,
        quote_id="quote-1",
    )


def test_sqlite_job_store_persists_jobs_and_recovery_states(tmp_path):
    database = tmp_path / "hoosha.sqlite"
    first = SQLiteDurableJobStore(database)

    async def run():
        job = durable_job()
        assert await first.reserve(job)
        await first.update(type(job)(**{**job.__dict__, "status": "submitting"}))
        restarted = SQLiteDurableJobStore(database)
        saved = await restarted.get("t1", "job-1")
        assert saved is not None
        assert saved.status == "submitting"
        assert saved.approval_id == "approval-1"
        candidates = await restarted.list_reconciliation_candidates()
        assert [item.idempotency_key for item in candidates] == ["job-1"]

    asyncio.run(run())


def test_sqlite_reconciliation_limit_matches_d1_worker_contract(tmp_path):
    store = SQLiteDurableJobStore(tmp_path / "hoosha.sqlite")

    async def run():
        for invalid in (0, 101):
            try:
                await store.list_reconciliation_candidates(invalid)
            except ValueError as exc:
                assert str(exc) == "limit must be between 1 and 100"
            else:
                raise AssertionError("invalid reconciliation limit was accepted")

        for invalid in (True, "25", None):
            try:
                await store.list_reconciliation_candidates(invalid)
            except TypeError as exc:
                assert str(exc) == "limit must be an integer"
            else:
                raise AssertionError("non-integer reconciliation limit was accepted")

        assert await store.list_reconciliation_candidates(100) == []

    asyncio.run(run())


def test_sqlite_job_store_atomically_consumes_approval_receipt(tmp_path):
    database = tmp_path / "hoosha.sqlite"
    store_a = SQLiteDurableJobStore(database)
    store_b = SQLiteDurableJobStore(database)

    async def run():
        assert await store_a.reserve(durable_job(key="first", approval_id="one-time"))
        assert not await store_b.reserve(durable_job(key="second", approval_id="one-time"))
        assert await store_b.get("t1", "second") is None

    asyncio.run(run())


def test_sqlite_job_store_serializes_concurrent_idempotency_reservations(tmp_path):
    database = tmp_path / "hoosha.sqlite"
    store_a = SQLiteDurableJobStore(database)
    store_b = SQLiteDurableJobStore(database)

    async def run():
        results = await asyncio.gather(
            asyncio.to_thread(
                lambda: asyncio.run(store_a.reserve(durable_job(key="same", approval_id="receipt-a")))
            ),
            asyncio.to_thread(
                lambda: asyncio.run(store_b.reserve(durable_job(key="same", approval_id="receipt-b")))
            ),
        )
        assert sorted(results) == [False, True]

    asyncio.run(run())


def test_sqlite_job_and_usd_budget_reservation_are_atomic(tmp_path):
    store = SQLiteDurableJobStore(tmp_path / "atomic-hoosha.sqlite")
    budget = SQLiteHooshaSpendBudget(HooshaSpendLimits(
        max_request_usd_micros=100, tenant_daily_usd_micros=100,
        tenant_monthly_usd_micros=200, global_daily_usd_micros=300,
        global_monthly_usd_micros=400,
    ))
    quote = TrustedUsdQuote(
        quote_id="atomic-quote", tool_name="generate_image", provider_id="hoosha",
        model_id="hoosha-v1", pricing_version="v1", pricing_source="test-invoice",
        max_usd_micros=80, expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    too_expensive = TrustedUsdQuote(
        **{**quote.__dict__, "quote_id": "over-limit", "max_usd_micros": 120}
    )
    async def run():
        assert await store.reserve(durable_job(key="accepted"), usd_quote=quote, spend_budget=budget)
        with pytest.raises(HooshaSpendError, match="per_request"):
            await store.reserve(durable_job(key="rejected", approval_id="approval-2"),
                                usd_quote=too_expensive, spend_budget=budget)
        assert await store.get("t1", "rejected") is None
        with store._connect() as db:
            rows = db.execute("SELECT job_id,amount_usd_micros FROM hoosha_usd_reservations").fetchall()
        assert [(row["job_id"], row["amount_usd_micros"]) for row in rows] == [("accepted", 80)]
    asyncio.run(run())


def test_usd_budget_enforces_tenant_and_global_monthly_ceilings(tmp_path):
    store = SQLiteDurableJobStore(tmp_path / "monthly-hoosha.sqlite")
    budget = SQLiteHooshaSpendBudget(HooshaSpendLimits(
        max_request_usd_micros=100, tenant_daily_usd_micros=200,
        tenant_monthly_usd_micros=100, global_daily_usd_micros=200,
        global_monthly_usd_micros=150,
    ))
    quote = TrustedUsdQuote(
        quote_id="monthly-quote", tool_name="generate_image", provider_id="hoosha",
        model_id="hoosha-v1", pricing_version="v1", pricing_source="test-invoice",
        max_usd_micros=80, expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    async def run():
        assert await store.reserve(durable_job(key="one"), usd_quote=quote, spend_budget=budget)
        with pytest.raises(HooshaSpendError, match="tenant_monthly"):
            await store.reserve(durable_job(key="two", approval_id="approval-2"), usd_quote=quote, spend_budget=budget)
        with pytest.raises(HooshaSpendError, match="global_monthly"):
            await store.reserve(durable_job(tenant="t2", key="three", approval_id="approval-3"), usd_quote=quote, spend_budget=budget)
        assert await store.get("t1", "two") is None
        assert await store.get("t2", "three") is None
    asyncio.run(run())



def test_hoosha_spend_settlement_requires_evidence_and_is_idempotent(tmp_path):
    store = SQLiteDurableJobStore(tmp_path / "settlement-hoosha.sqlite")
    budget = make_budget()
    quote = usd_quote()
    async def run():
        assert await store.reserve(durable_job(), usd_quote=quote, spend_budget=budget)
        pending = store.list_spend_reconciliation()
        assert len(pending) == 1 and pending[0]["state"] == "reserved"
        with pytest.raises(HooshaSpendError, match="verified_cost_evidence_and_actor_required"):
            store.settle_spend(
                tenant_id="t1", job_id="job-1", actual_usd_micros=100,
                evidence_reference="", actor_id="",
            )
        settled = store.settle_spend(
            tenant_id="t1", job_id="job-1", actual_usd_micros=120,
            evidence_reference="provider-invoice:2026-12:line-9",
            actor_id="owner:operator-1",
        )
        assert settled["state"] == "settled"
        assert settled["amount_usd_micros"] == 120
        replay = store.settle_spend(
            tenant_id="t1", job_id="job-1", actual_usd_micros=120,
            evidence_reference="provider-invoice:2026-12:line-9",
            actor_id="owner:operator-1",
        )
        assert replay["state"] == "settled"
        with pytest.raises(HooshaSpendError, match="idempotency_conflict"):
            store.settle_spend(
                tenant_id="t1", job_id="job-1", actual_usd_micros=121,
                evidence_reference="provider-invoice:2026-12:line-10",
                actor_id="owner:operator-1",
            )
        assert store.list_spend_reconciliation() == []
    asyncio.run(run())


def test_successful_provider_response_keeps_usd_reservation_unknown(tmp_path):
    store = SQLiteDurableJobStore(tmp_path / "unknown-hoosha.sqlite")
    budget = make_budget()
    quote = usd_quote()
    async def run():
        assert await store.reserve(durable_job(), usd_quote=quote, spend_budget=budget)
        job = await store.get("t1", "job-1")
        await store.update(type(job)(**{**job.__dict__, "status": "submitted"}))
        pending = store.list_spend_reconciliation()
        assert pending[0]["state"] == "unknown"
    asyncio.run(run())



def test_paid_connector_atomically_reserves_usd_and_keeps_success_unknown(tmp_path):
    session = FakeSession()
    store = SQLiteDurableJobStore(tmp_path / "connector-paid.sqlite")
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=make_budget(),
    )
    payload = {"prompt": "integration", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        result = await connector.generate(
            tenant_id="t1", user_id="u1", tool_name="generate_image",
            arguments=payload, idempotency_key="integrated", expected_credits=5,
            approval=approval(payload),
        )
        assert result.status == "submitted"
        assert len(session.calls) == 1
        pending = store.list_spend_reconciliation()
        assert len(pending) == 1
        assert pending[0]["state"] == "unknown"
        assert pending[0]["amount_usd_micros"] == 25000
    asyncio.run(run())


def test_budget_rejection_happens_before_provider_submission(tmp_path):
    session = FakeSession()
    store = SQLiteDurableJobStore(tmp_path / "budget-block.sqlite")
    tiny_budget = SQLiteHooshaSpendBudget(HooshaSpendLimits(
        max_request_usd_micros=100, tenant_daily_usd_micros=100,
        tenant_monthly_usd_micros=100, global_daily_usd_micros=100,
        global_monthly_usd_micros=100,
    ))
    connector = HooshaMCPConnector(
        session, store, approval_authority=TEST_AUTHORITY, paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(), spend_budget=tiny_budget,
    )
    payload = {"prompt": "budget must block", "model": "hoosha-v1"}
    async def run():
        await connector.discover_tools()
        with pytest.raises(HooshaSpendError, match="per_request"):
            await connector.generate(
                tenant_id="t1", user_id="u1", tool_name="generate_image",
                arguments=payload, idempotency_key="over-budget", expected_credits=5,
                approval=approval(payload),
            )
        assert session.calls == []
        assert await store.get("t1", "over-budget") is None
    asyncio.run(run())

def test_provider_is_not_called_when_durable_submitting_transition_fails(tmp_path):
    class RejectSubmittingTransitionStore(SQLiteDurableJobStore):
        async def update(self, job):
            if job.status == "submitting":
                raise RuntimeError("simulated durable transition failure")
            await super().update(job)

    session = FakeSession()
    store = RejectSubmittingTransitionStore(tmp_path / "transition-failure.sqlite")
    connector = HooshaMCPConnector(
        session,
        store,
        approval_authority=TEST_AUTHORITY,
        paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(),
        spend_budget=make_budget(),
    )
    payload = {"prompt": "must not submit before durable state", "model": "hoosha-v1"}

    async def run():
        await connector.discover_tools()
        with pytest.raises(RuntimeError, match="simulated durable transition failure"):
            await connector.generate(
                tenant_id="t1",
                user_id="u1",
                tool_name="generate_image",
                arguments=payload,
                idempotency_key="transition-failure",
                expected_credits=5,
                approval=approval(payload),
            )

        saved = await store.get("t1", "transition-failure")
        assert saved is not None
        assert saved.status == "prepared"
        assert session.calls == []
        pending = store.list_spend_reconciliation()
        assert len(pending) == 1
        assert pending[0]["state"] == "reserved"

    asyncio.run(run())

def test_accepted_provider_result_remains_reconcilable_when_submitted_write_fails(tmp_path):
    class RejectSubmittedTransitionStore(SQLiteDurableJobStore):
        async def update(self, job):
            if job.status == "submitted":
                raise RuntimeError("simulated submitted persistence failure")
            await super().update(job)

    session = FakeSession(response={"id": "provider-accepted-123", "credits_charged": 5})
    store = RejectSubmittedTransitionStore(tmp_path / "submitted-transition-failure.sqlite")
    connector = HooshaMCPConnector(
        session,
        store,
        approval_authority=TEST_AUTHORITY,
        paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(),
        spend_budget=make_budget(),
    )
    payload = {"prompt": "provider accepted but local write failed", "model": "hoosha-v1"}

    async def run():
        await connector.discover_tools()
        with pytest.raises(RuntimeError, match="simulated submitted persistence failure"):
            await connector.generate(
                tenant_id="t1",
                user_id="u1",
                tool_name="generate_image",
                arguments=payload,
                idempotency_key="submitted-write-failure",
                expected_credits=5,
                approval=approval(payload),
            )

        saved = await store.get("t1", "submitted-write-failure")
        assert saved is not None
        assert saved.status == "submitting"
        assert saved.provider_generation_id is None
        assert len(session.calls) == 1
        candidates = await store.list_reconciliation_candidates()
        assert [candidate.idempotency_key for candidate in candidates] == [
            "submitted-write-failure"
        ]
        pending = store.list_spend_reconciliation()
        assert len(pending) == 1
        assert pending[0]["state"] == "reserved"

    asyncio.run(run())



def test_cancellation_during_provider_call_keeps_job_submitting_and_blocks_retry(tmp_path):
    class BlockingSession(FakeSession):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def call_tool(self, name, arguments):
            self.calls.append((name, arguments))
            self.started.set()
            await self.release.wait()
            return self.response

    session = BlockingSession()
    store = SQLiteDurableJobStore(tmp_path / "cancelled-provider-call.sqlite")
    connector = HooshaMCPConnector(
        session,
        store,
        approval_authority=TEST_AUTHORITY,
        paid_operations_enabled=True,
        usd_quote_provider=FixedUsdQuoteProvider(),
        spend_budget=make_budget(),
    )
    payload = {"prompt": "cancel while provider is pending", "model": "hoosha-v1"}

    async def run():
        await connector.discover_tools()
        task = asyncio.create_task(connector.generate(
            tenant_id="t1",
            user_id="u1",
            tool_name="generate_image",
            arguments=payload,
            idempotency_key="cancelled-provider-call",
            expected_credits=5,
            approval=approval(payload),
        ))
        await session.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        saved = await store.get("t1", "cancelled-provider-call")
        assert saved is not None
        assert saved.status == "submitting"
        assert len(session.calls) == 1

        with pytest.raises(DuplicateOrAmbiguousJobError):
            await connector.generate(
                tenant_id="t1",
                user_id="u1",
                tool_name="generate_image",
                arguments=payload,
                idempotency_key="cancelled-provider-call",
                expected_credits=5,
                approval=approval(payload),
            )
        assert len(session.calls) == 1
        candidates = await store.list_reconciliation_candidates()
        assert [candidate.idempotency_key for candidate in candidates] == [
            "cancelled-provider-call"
        ]

    asyncio.run(run())
