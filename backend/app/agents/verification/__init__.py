"""Agent 4. Never call Agent 3 or its scoring helpers to validate its output."""
import sqlite3
from collections import defaultdict
from contextlib import closing
from types import SimpleNamespace
from math import fsum, isclose

from backend.app.agents.verification.hybrid import TieAudit
from backend.app.orchestration.criteria import QUALITY, VERSION as HYBRID
from backend.app.agents.verification.evidence import FIELDS, audit_evidence, distance
from backend.app.orchestration.allergy import allergies, warning
from backend.app.agents.verification.allergy import audit_notice
from backend.app.orchestration.routing import after_verification
from backend.app.schemas.contracts import (
    AgentResult, GroupRequest, Issue, RecommendationSet, RestaurantInsights, TaskContext, VerificationReport,
)
from backend.app.services.dianping import DianpingSnapshotProvider

VERSION = "equal-mean-min-v1"


def constraints(req, shop):
    checks = {"city": "PASS" if req.city == shop.city else "FAIL"}
    if req.required_cuisines:
        ok = (shop.cuisine in req.required_cuisines or
              "火锅" in req.required_cuisines and shop.cuisine.endswith("火锅"))
        checks["required_cuisines"] = "PASS" if ok else "FAIL"
    for field, value in (("max_avg_cost_cny", shop.avg_cost_cny), ("max_distance_m", shop.distance_m)):
        limit = getattr(req, field)
        if limit is not None:
            checks[field] = "UNKNOWN" if value is None else "FAIL" if value > limit else "PASS"
    if any(m.restrictions for m in req.members):
        checks["restrictions"] = "UNKNOWN"
    return checks


def member_scores(req, key, matches, refs):
    values, explanations = {}, []
    for m in req.members:
        if not m.preferences:
            continue
        votes, labels = [], []
        highest = max(m.preferences.values())
        for pref, weight in m.preferences.items():
            if weight <= 0:
                continue
            match = matches[key, m.member_id, pref]
            refs.update(match.evidence_refs)
            votes.append((weight / highest, match.verdict))
            label = {"PASS": "支持", "FAIL": "冲突", "UNKNOWN": "未知"}[match.verdict]
            labels.append(f"{pref}（{label}）")
        total = fsum(w for w, _ in votes)

        def share(exclude):
            return fsum(w for w, v in votes if v not in exclude) / total

        lower = 100 * share({"FAIL", "UNKNOWN"})
        upper = 100 * share({"FAIL"})
        coverage = share({"UNKNOWN"})
        values[m.member_id] = (lower, upper, coverage)
        explanations.append(f"{m.member_id} {'、'.join(labels)}，匹配区间 {lower:.2f}–{upper:.2f}，覆盖率 {coverage:.1%}")
    return values, explanations


def check_decisions(req, data, rec, matches, issue, provider):
    pairs = allergies(req)
    other_restrictions = any(not r.endswith("过敏") for m in req.members for r in m.restrictions)
    pending_scores = {}
    audit = TieAudit(req, data, matches, provider) if rec.scoring_config_version == HYBRID else None
    if not audit and rec.scoring_config_version != VERSION:
        issue("scoring_config_version", None, VERSION, rec.scoring_config_version)
    decisions = {}
    for bucket in ("ranking", "pending", "rejected"):
        for d in getattr(rec, bucket):
            if d.business_id in decisions:
                issue("decision", d.business_id, "one decision", "duplicate", d.evidence_refs)
            decisions[d.business_id] = bucket, d
    refs = defaultdict(set)
    secondary_refs = defaultdict(set)
    for e in data.evidence:
        if audit and e.field in QUALITY:
            secondary_refs[e.business_id].add(e.evidence_id)
        if e.field in FIELDS:
            refs[e.business_id].add(e.evidence_id)
    ranking = {}
    shops = {c.business_id: c for c in data.candidates}
    for key in sorted(set(data.pending_ids) | set(shops)):
        scores, labels, group = {}, [], None
        checks = constraints(req, shops[key]) if key in shops else {"eligibility": "UNKNOWN"}
        score_pending = bool(pairs and key in shops and not other_restrictions and
                             all(v == "PASS" for k, v in checks.items() if k != "restrictions"))
        if "FAIL" in checks.values():
            expected = "rejected"
        elif "UNKNOWN" in checks.values() and not score_pending:
            expected = "pending"
        else:
            scores, labels = member_scores(req, key, matches, refs[key])
            expected = "pending" if any(v[2] == 0 for v in scores.values()) else "ranking"
            if expected == "ranking":
                if scores:
                    lowers = [v[0] for v in scores.values()]
                    group = 0.5 * min(lowers) + 0.5 * (fsum(lowers) / len(lowers))
                ranking[key] = group or 0
        if pairs and expected != "rejected":
            ranking.pop(key, None)
            expected = "pending"
            checks["restrictions"] = "UNKNOWN"
            pending_scores[key] = group
        if key not in decisions:
            issue("decision", key, expected, "missing", sorted(refs[key]))
            continue
        actual, d = decisions.pop(key)

        def compare(field, want, got):
            if isinstance(want, float) and got is not None and isclose(want, got, abs_tol=1e-9, rel_tol=0):
                return
            if want != got:
                issue(field, key, want, got, d.evidence_refs)

        compare("bucket", expected, actual)
        compare("constraints", checks, d.constraints)
        if audit and (expected == "ranking" or (score_pending and group is not None)):
            refs[key].update(secondary_refs[key])
        compare("evidence_refs", sorted(refs[key]), sorted(d.evidence_refs))
        compare("scores", sorted(scores), sorted(s.member_id for s in d.scores))
        for s in d.scores:
            if s.member_id in scores:
                for field, value in zip(("lower", "upper", "coverage"), scores[s.member_id]):
                    compare(f"scores.{s.member_id}.{field}", value, getattr(s, field))
        compare("group_score", group, d.group_score)
        info = None
        if key in pending_scores:
            version = data.sampling_manifest.snapshot_id
            info = audit_notice(pairs, provider.get_business(version, key), version, key)
        compare("allergy", info, d.allergy)
        if key not in shops:
            reason = "检索阶段缺少硬约束依据"
        elif expected == "ranking" or score_pending or scores:
            uncovered = [name for name, values in scores.items() if not values[2]]
            if uncovered:
                reason = "缺少偏好证据的成员为 " + "、".join(uncovered)
            else:
                reason = "。".join(labels) or ("全员未设置软偏好" if info else "硬约束通过，全员未设置软偏好")
        else:
            status, prefix = ("FAIL", "未满足硬约束 ") if expected == "rejected" else ("UNKNOWN", "硬约束待核实 ")
            reason = prefix + "、".join(k for k, v in checks.items() if v == status and
                                     not (info and k == "restrictions" and not other_restrictions))
        if audit and expected != "rejected":
            reason += audit.check(key, group, expected == "ranking")
        compare("reason", (warning(info) + " " if info else "") + reason, d.reason)
    if pairs or audit:
        if audit:
            ordered = sorted((key for key in audit.keys if key not in ranking), key=audit.keys.get)
        else:
            ordered = sorted(pending_scores, key=lambda k: (pending_scores[k] is None, -(pending_scores[k] or 0), k))
        actual = [d.business_id for d in rec.pending]
        if actual != ordered:
            issue("pending.order", None, ordered, actual)
    for key in decisions:
        issue("decision", key, "in sample", "unexpected")
    wanted = sorted(ranking, key=audit.keys.get if audit else lambda k: (-ranking[k], k))
    actual = [d.business_id for d in rec.ranking]
    if actual != wanted:
        issue("ranking", next((a for a, b in zip(actual, wanted) if a != b), None), wanted, actual)


class SnapshotReader:
    """Use one read transaction for the entire audit, even with thousands of pending shops."""
    def __init__(self, db, version):
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (version,):
            raise ValueError("Snapshot version mismatch")
        db.row_factory = sqlite3.Row
        self.db = db

    def get_business(self, version, key):
        row = self.db.execute("SELECT * FROM business WHERE business_id=?", (key,)).fetchone()
        return dict(row) if row else None

    def get_review(self, version, line):
        row = self.db.execute("SELECT * FROM review WHERE review_id=?", (line,)).fetchone()
        return dict(row) if row else None


def verify(request: GroupRequest, insights: RestaurantInsights, recommendation: RecommendationSet,
           provider) -> VerificationReport:
    version = insights.sampling_manifest.snapshot_id
    if type(provider) is DianpingSnapshotProvider:
        with closing(sqlite3.connect(provider.path.as_uri() + "?mode=ro", uri=True)) as db:
            return verify(request, insights, recommendation, SnapshotReader(db, version))
    issues = []
    role = "restaurant"

    def issue(field, key, expected, actual, refs=()):
        issues.append(Issue(field=field, business_id=key, expected=str(expected), actual=str(actual),
                            evidence_refs=list(refs), repair_role=role,
                            action="回查原始快照并修正证据" if role == "restaurant" else "复算约束、评分及排序"))

    keys = [c.business_id for c in insights.candidates] + insights.pending_ids
    if len(keys) != len(set(keys)):
        issue("pending_ids", None, "unique, disjoint", "overlap or duplicates")
    for key in insights.pending_ids:
        row = provider.get_business(version, key)
        if not row or row["business_id"] != key:
            issue("pending_ids", key, "existing shop", "missing")
            continue
        price = row["avg_cost_cny"]
        shop = SimpleNamespace(city=row["city"], cuisine=row["cuisine"],
                               avg_cost_cny=price if price and price > 0 else None,
                               distance_m=distance(request.origin, version, row))
        checks = constraints(request, shop)
        if "FAIL" in checks.values() or "UNKNOWN" not in checks.values():
            issue("pending_ids", key, "unknown eligibility", checks)
    matches = audit_evidence(request, insights, provider, issue, hybrid=recommendation.scoring_config_version == HYBRID)
    # Do not attribute cascading scoring differences to Agent 3 when inputs are untrustworthy.
    if not issues:
        role = "recommendation"
        check_decisions(request, insights, recommendation, matches, issue, provider)
    return VerificationReport(verdict="FAIL" if issues else "PASS", issues=issues)


def run(context: TaskContext, request: GroupRequest, insights: RestaurantInsights,
        recommendation: RecommendationSet, *, provider=None) -> AgentResult[VerificationReport]:
    result = AgentResult[VerificationReport]
    meta = context.model_dump(exclude={"session_id", "snapshot_id"})
    meta["agent_name"] = "verification"
    if request.required_inputs() or request.pending_questions:
        return result(**meta, success=False, errors=["需求待补充"], missing_fields=request.required_inputs(),
                      next_actions=["ask_user"])
    if context.snapshot_id != insights.sampling_manifest.snapshot_id:
        return result(**meta, success=False, errors=["快照版本不一致"], next_actions=["restaurant"])
    try:
        report = verify(request, insights, recommendation, provider or DianpingSnapshotProvider())
    except (sqlite3.Error, OSError, ValueError, OverflowError):
        return result(**meta, success=False, errors=["快照读取或版本校验失败"], next_actions=["unresolved"])
    refs = {r for i in report.issues for r in i.evidence_refs}
    if report.verdict == "PASS":
        refs = {e.evidence_id for e in insights.evidence}
    return result(**meta, success=True, data=report, evidence_refs=sorted(refs),
                  next_actions=[after_verification(report)])
