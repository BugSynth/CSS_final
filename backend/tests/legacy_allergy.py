"""Project only newly added review notices back to the frozen dishes-only wire format."""
from backend.app.orchestration.allergy import notice, warning
from backend.app.schemas.contracts import RecommendationSet, ReviewAllergyNotice


def menu_only(rec: RecommendationSet):
    old = rec.model_copy(update={"pending": []})
    for d in rec.pending:
        if isinstance(d.allergy, ReviewAllergyNotice):
            info = d.allergy
            snapshot = info.source_ref.split(":", 1)[0]
            pairs = [(a.member_id, a.allergen) for a in info.alerts]
            prior = notice(pairs, {}, snapshot, d.business_id)
            assert d.reason.startswith(warning(info) + " ")
            d = d.model_copy(update={"allergy": prior,
                                     "reason": warning(prior) + d.reason[len(warning(info)):]})
        old.pending.append(d)
    return old
