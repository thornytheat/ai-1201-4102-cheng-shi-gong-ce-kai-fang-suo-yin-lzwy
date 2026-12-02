from .contracts import APPLIED, HELD, NameClaim, normalize_name

# Reasons recorded on held rename rows and on receipts.
PROTECTED_OLD_NAME = 'new-name-matches-protected-old-name'
ACTIVE_CURRENT_NAME = 'new-name-matches-live-title'


class RenameAdjudication:
    """System ruling on the effective scope of one rename batch.

    A rename is *applied* immediately as part of the single new publication.
    A rename whose new name is already bound elsewhere for an overlapping
    period is *held*: it never mutates a row in this release and must be
    resubmitted after the blocking claim expires. Holding a blocked row keeps
    non-conflicting rows on their scheduled day so the same-day street-sign
    acceptance stays in one release.
    """

    def __init__(self):
        self.applied = []
        self.held = []

    def _hold(self, rename, reason, blocking_item):
        self.held.append({
            'id': rename.item,
            'new_name': rename.new_name,
            'effective_at': rename.effective_at,
            'status': HELD,
            'reason': reason,
            'blocked_by': blocking_item,
        })

    def _apply(self, rename, old_name):
        self.applied.append({
            'id': rename.item,
            'old_name': old_name,
            'new_name': rename.new_name,
            'effective_at': rename.effective_at,
            'expires_at': rename.expires_at,
            'status': APPLIED,
        })


def _current_title(record):
    # facility_title uses the shared "<prefix> · <name>" presentation; name
    # resolution compares the trailing canonical name, but fall back to the
    # whole title for records without a separator.
    title = record.get('facility_title')
    if not isinstance(title, str) or not title.strip():
        return None
    return normalize_name(title.rsplit('·', 1)[-1])


def _overlaps(claim: NameClaim, start: int, end: int):
    # All windows are left-closed/right-open, so touching endpoints are fine.
    return claim.effective_at < end and start < claim.expires_at


def adjudicate_renames(renames, records, registry):
    """Split a validated rename batch into applied and held rulings.

    ``registry`` holds every name claim of the current revision. A new name
    that overlaps a claim owned by another toilet blocks the row. The blocking
    reason distinguishes a live title from a still-protected former name.
    """
    ruling = RenameAdjudication()
    by_id = {record['id']: record for record in records}
    # New names claimed inside this same batch are reserved by their own row.
    reserved = {rename.new_name: rename.item for rename in renames}

    for rename in renames:
        record = by_id.get(rename.item)
        if record is None:
            # A missing row is a hard publication error handled by the caller.
            ruling._hold(rename, 'unknown-facility', None)
            continue
        old_name = _current_title(record)
        if old_name is not None and rename.new_name == old_name:
            ruling._hold(rename, 'rename-no-change', rename.item)
            continue

        owner = reserved.get(rename.new_name)
        if owner is not None and owner != rename.item:
            ruling._hold(rename, ACTIVE_CURRENT_NAME, owner)
            continue

        blocker = None
        for claim in registry.claims:
            if claim.name_key != rename.new_name or claim.item == rename.item:
                continue
            if _overlaps(claim, rename.effective_at, rename.expires_at):
                blocker = claim
                break
        if blocker is not None:
            reason = PROTECTED_OLD_NAME if blocker.kind == 'former' else ACTIVE_CURRENT_NAME
            ruling._hold(rename, reason, blocker.item)
            continue

        ruling._apply(rename, old_name)
    return ruling
