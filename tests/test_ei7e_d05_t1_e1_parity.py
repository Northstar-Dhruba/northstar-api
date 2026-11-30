"""EI7E-D05 D05-T1: the verifier's domain facts agree with the accepted E1 read contract.

The verifier composes the EI-7C read use cases over the EI-7D readers itself,
because accepted test ``i01`` keeps E1's package private to E1. This TEST-ONLY
regression proves the two compositions stay in agreement:

- E1 side: the real dedicated E1 application (``create_equity_app`` over
  ``build_equity_runtime``), read only through its public HTTP GET contract;
- T1 side: ``read_domain_facts``, the verifier's domain-reading contract.

``_e1_facts`` re-derives T1's ``(checked, observed)`` shape from E1's JSON
bodies alone -- every overlapping authoritative fact of research, generation,
issuance, recording and declaration, every historical watermark W from 0 to N,
and lifecycle -- and the two are compared for exact equality, so any divergence
fails deterministically. It projects field names; it reimplements no rule.
Invalid evidence must be refused by both, for the same Application reason.

Every database is a disposable G2-built synthetic file in a pytest temporary
directory; tampering is TEST-ONLY raw SQL on a private copy.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from equity_api_fixtures import assert_contract_body, call
from equity_operator_fixtures import build, e1, e1_paths
from test_ei7e_d05_t1_sealed_db_verifier import _tamper

from northstar_api.equity_db_verify import profile
from northstar_api.equity_db_verify.domain import read_domain_facts
from northstar_api.equity_db_verify.outcomes import VerificationOutcome as O
from northstar_api.equity_db_verify.outcomes import VerificationRefusedError

_EXACT_KEYS = {
    "timing": ("decision_as_of", "issued_at", "eligible_from", "latest_entry_bar_opens_at",
               "modeled_exit_at", "timing_policy_version"),
    "levels": ("entry_zone", "stop", "target", "worst_entry", "risk_per_share",
               "reward_per_share"),
    "versions": ("policy_set_fingerprint", "listing_eligibility_version", "evaluator_version"),
    "reference": ("decision_as_of", "research_decision_fingerprint", "evidence_snapshot_id"),
}  # fmt: skip


@pytest.fixture(scope="module")
def journey(tmp_path_factory: pytest.TempPathFactory) -> Path:
    database = tmp_path_factory.mktemp("d05t1-parity") / "equity.sqlite3"
    assert build(database).code == 0
    return database


@pytest.fixture
def copy(journey: Path, tmp_path: Path) -> Path:
    target = tmp_path / "equity.sqlite3"
    shutil.copyfile(journey, target)
    return target


class _Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _get(app: Any, path: str, query: str = "") -> dict[str, Any]:
    response = call(app, path, query)
    body = assert_contract_body(response)
    if response.status != 200:
        raise _Refused(body["error"]["code"])
    return body  # type: ignore[no-any-return]


def _pick(body: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: body[key] for key in keys}


def _e1_facts(database: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """T1's domain-fact shape, derived only from E1's public GET bodies (same read order)."""
    app = e1(database)
    paths = e1_paths(profile.ISSUANCE_ID)
    latest = _get(app, paths["recorded"])
    position = int(latest["recording_position"])
    watermarks: dict[str, Any] = {}
    for w in range(position + 1):
        recorded = _get(app, paths["recorded"], f"watermark={w}")
        declared = _get(app, paths["declared"], f"watermark={w}")
        assert recorded["recording_watermark"] == declared["recording_watermark"] == str(w)
        assert recorded["recording_position"] == declared["recording_position"]
        assert recorded["declaration"] == declared["declaration"]
        watermarks[str(w)] = {
            "recording_position": recorded["recording_position"],
            "declaration": recorded["declaration"]["status"],
            "complete_through": recorded["declaration"]["complete_through"],
            "recorded": [
                [i["issuance_id"], i["recording_sequence"], i["covered_by_declaration"]]
                for i in recorded["items"]
            ],
            "declared": [i["issuance_id"] for i in declared["items"]],
        }
    (item,) = latest["items"]  # the issuance is found through E1, not taken from the profile
    detail = _get(app, e1_paths(item["issuance_id"])["detail"])
    research = _get(app, paths["research"])
    issuance, subject, lifecycle = detail["issuance"], detail["subject"], detail["lifecycle"]
    entries = research["timeline"]["entries"]
    checked = {
        "session": _pick(latest, ("exchange_code", "trading_date")),
        "recording_position": latest["recording_position"],
        "watermarks": watermarks,
        "issuance": {
            **_pick(
                issuance,
                (
                    "issuance_id",
                    "generation_key",
                    "recording_sequence",
                    "issuance_kind",
                    "actionable",
                ),
            ),
            **_pick(subject, ("strategy", "listing", "trading_date", "direction")),
            "issued_at": detail["timing"]["issued_at"],
        },  # fmt: skip
        "timing": _pick(detail["timing"], _EXACT_KEYS["timing"]),
        "levels": _pick(detail["levels"], _EXACT_KEYS["levels"]),
        "sizing": _pick(detail["sizing"], ("quantity", "risk_budget")),
        "versions": _pick(detail["versions"], _EXACT_KEYS["versions"]),
        "research_reference": _pick(detail["research_reference"], ("candidate_entry_fingerprint",)),
        "lifecycle": {
            **_pick(lifecycle, ("state", "is_terminal", "position")),
            "events": [[e["kind"], e["evaluated_at"]] for e in lifecycle["events"]],
        },
        "evidence_panels_available": bool(detail["evidence"])
        and all(panel["status"] == "AVAILABLE" for panel in detail["evidence"]),
        "research": {
            **_pick(research, ("strategy", "listing", "trading_date")),
            "entries": [[e["role"], e["outcome"]] for e in entries],
            "no_signal_reasons": [
                r for e in entries if e["role"] == "NO_SIGNAL" for r in e["reasons"]
            ],
            "generation_status": research["generation"]["status"],
            "generation_key": research["generation"]["generation_key"],
            "issuance_id": research["issuance"]["issuance_id"],
        },
    }
    observed = {
        **_pick(issuance, ("proposal_fingerprint", "assessment_fingerprint")),
        "research_reference": _pick(detail["research_reference"], _EXACT_KEYS["reference"]),
        "lifecycle": {
            "outcome_class": lifecycle["outcome_class"],
            "events": [
                [e["sequence"], e["from_state"], e["to_state"], e["evidence"]["snapshot_id"]]
                for e in lifecycle["events"]
            ],
        },
        "evidence_panel_snapshots": sorted(panel["snapshot_id"] for panel in detail["evidence"]),
        "research": {
            "timeline_status": research["timeline"]["status"],
            "issuance_status": research["issuance"]["status"],
            "entries": [
                [
                    e["sequence"],
                    e["decision_instant"],
                    e["snapshot_id"],
                    e["watermark"],
                    e["decision_fingerprint"],
                    e["entry_fingerprint"],
                ]
                for e in entries
            ],  # fmt: skip
        },
    }
    return checked, observed


def _t1_refusal(database: Path) -> VerificationRefusedError:
    with pytest.raises(VerificationRefusedError) as raised:
        read_domain_facts(database)
    return raised.value


def test_e01_t1_and_e1_read_identical_authoritative_facts_of_the_journey(journey: Path) -> None:
    from_e1 = _e1_facts(journey)
    from_t1 = read_domain_facts(journey)
    assert from_t1 == from_e1  # every overlapping fact, checked and observed alike
    checked, observed = from_t1
    assert set(checked) == set(profile.expected_checked_facts()) - {"row_counts"}
    assert checked == {k: v for k, v in profile.expected_checked_facts().items()
                       if k != "row_counts"}  # fmt: skip
    assert observed["proposal_fingerprint"].startswith("eirp1-sha256:")


def test_e02_every_historical_watermark_from_0_to_n_agrees(journey: Path) -> None:
    e1_watermarks = _e1_facts(journey)[0]["watermarks"]
    t1_watermarks = read_domain_facts(journey)[0]["watermarks"]
    n = str(profile.RECORDING_POSITION)
    assert sorted(t1_watermarks, key=int) == [str(w) for w in range(int(n) + 1)]
    assert {"0", n} <= set(t1_watermarks)
    for w in t1_watermarks:  # N is never confused with W: every view reports position N
        assert t1_watermarks[w] == e1_watermarks[w]
        assert t1_watermarks[w]["recording_position"] == n
    assert t1_watermarks["0"]["declaration"] == "NONE" and t1_watermarks["0"]["recorded"] == []
    assert t1_watermarks[n]["declared"] == [profile.ISSUANCE_ID]


def test_e03_a_divergence_in_any_fact_fails_the_comparison(journey: Path) -> None:
    """Exact equality is sensitive to every compared key: none is compared vacuously."""
    from_e1 = _e1_facts(journey)
    for side in (0, 1):
        for key, value in from_e1[side].items():
            assert value not in (None, "", [], {}), key
            altered = ({**from_e1[0]}, {**from_e1[1]})
            altered[side][key] = {"diverged": True}
            assert altered != read_domain_facts(journey), (side, key)


def test_e04_altered_but_readable_evidence_reads_identically_and_leaves_the_profile(
    copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The later declaration (position 3) removed: both read N = 2 and the same views."""
    _tamper(
        copy,
        ["DELETE FROM equity_recommendation_issuance_declarations WHERE recording_sequence = 3",
         "DELETE FROM equity_recommendation_issuance_ledger WHERE recording_sequence = 3"],
        bypass=["equity_recommendation_issuance_declarations_no_delete",
                "equity_recommendation_issuance_ledger_no_delete"],
    )  # fmt: skip
    assert _t1_refusal(copy).outcome is O.DOMAIN_EVIDENCE_INVALID  # the profile requires N = 3
    monkeypatch.setattr(profile, "RECORDING_POSITION", 2)  # read the altered journey as it is
    from_t1 = read_domain_facts(copy)
    assert from_t1 == _e1_facts(copy)
    watermarks = from_t1[0]["watermarks"]
    assert sorted(watermarks) == ["0", "1", "2"]
    assert watermarks["2"]["declared"] == [] and watermarks["2"]["recorded"][0][2] is False
    assert from_t1[0] != {k: v for k, v in profile.expected_checked_facts().items()
                          if k != "row_counts"}  # fmt: skip


@pytest.mark.parametrize(
    ("statement", "trigger", "code"),
    [
        ("UPDATE equity_recommendation_lifecycle_events SET evaluated_at_us = 1 "
         "WHERE event_sequence = 2",
         "equity_recommendation_lifecycle_events_no_update", "LIFECYCLE_HISTORY_INVALID"),
        ("UPDATE equity_recommendation_issuances SET issued_at_us = issued_at_us + 1",
         "equity_recommendation_issuances_no_update", "PERSISTED_AUTHORITY_INVALID"),
    ],
)  # fmt: skip
def test_e05_invalid_evidence_is_refused_by_both_for_the_same_reason(
    copy: Path, statement: str, trigger: str, code: str
) -> None:
    _tamper(copy, [statement], bypass=[trigger], checks=False)
    with pytest.raises(_Refused) as e1_refusal:
        _e1_facts(copy)
    t1 = _t1_refusal(copy)
    assert e1_refusal.value.code == code
    assert (t1.outcome, t1.detail) == (
        O.DOMAIN_EVIDENCE_INVALID,
        f"the stored authority was refused ({code}).",
    )
