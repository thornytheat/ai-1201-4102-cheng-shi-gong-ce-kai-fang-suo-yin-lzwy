from dataclasses import dataclass

from ..contracts import Rejected, integer
from .contracts import NameClaim, normalize_name


@dataclass(frozen=True)
class NameRegistry:
    """All name claims visible in one publication revision.

    Lookups are time-aware: a name only resolves while one of its claims is
    active at the request moment. During a transition window the full old name
    resolves exclusively to the original toilet.
    """

    claims: tuple[NameClaim, ...]

    @classmethod
    def from_rows(cls, rows):
        claims = []
        for row in rows:
            name_key = row['name_key']
            claims.append(NameClaim(name_key, row['item'], row['effective_at'], row['expires_at'], row['kind']))
        return cls(tuple(claims))

    def active_for(self, name_key, at):
        for claim in self.claims:
            if claim.name_key == name_key and claim.active(at):
                return claim
        return None

    def known_name_keys(self):
        return frozenset(claim.name_key for claim in self.claims)

    def resolve(self, name_key, at):
        """Return the item owning a full name at time ``at`` or None."""
        claim = self.active_for(name_key, at)
        return claim.item if claim is not None else None

    def filter_by_name(self, name_keys, at):
        """Items bound to every given full name at time ``at`` (set intersection)."""
        owners = None
        for name_key in name_keys:
            item = self.resolve(name_key, at)
            if item is None:
                return frozenset()
            owners = frozenset((item,)) if owners is None else owners & frozenset((item,))
            if not owners:
                return frozenset()
        return owners or frozenset()


def detect_name_phrases(query_terms, registry):
    """Find the longest query token runs that form a complete registered name.

    Returns (name_keys, remaining_terms). A name phrase is only consumed when
    every token matches one canonical name, so generic keyword queries keep
    their ordinary lexical behavior and partial names never hard-filter.
    """
    known = registry.known_name_keys()
    name_keys = []
    consumed = [False] * len(query_terms)
    i = 0
    while i < len(query_terms):
        matched = None
        for width in range(min(8, len(query_terms) - i), 0, -1):
            candidate = normalize_name(' '.join(query_terms[i:i + width]))
            if candidate in known:
                matched = (candidate, width)
                break
        if matched is not None:
            name_keys.append(matched[0])
            for position in range(i, i + matched[1]):
                consumed[position] = True
            i += matched[1]
        else:
            i += 1
    remaining = tuple(term for position, term in enumerate(query_terms) if not consumed[position])
    return tuple(name_keys), remaining


def name_filter_for_query(query_terms, registry, at):
    """Resolve full-name phrases in a query.

    Returns (name_keys, remaining_terms, allowed_items). ``allowed_items`` is
    None when the query carries no full name, leaving lexical recall untouched.
    """
    name_keys, remaining = detect_name_phrases(query_terms, registry)
    if not name_keys:
        return (), query_terms, None
    allowed = registry.filter_by_name(name_keys, at)
    return name_keys, remaining, allowed


def title_name(record):
    """Canonical trailing name of a facility title, or None when unparsable."""
    title = record.get('facility_title')
    if not isinstance(title, str) or not title.strip():
        return None
    return normalize_name(title.rsplit('·', 1)[-1])


def claims_for_record(record):
    """Build the claim set implied by a stored record's title and history.

    Every name a toilet has held is bound continuously across its lifetime:
    each former name has a ``current`` claim up to the rename instant followed
    by a ``former`` claim for the transition window, while the live title keeps
    an open-ended ``current`` claim. This guarantees the full old name always
    resolves to the original toilet until the transition window expires.
    """
    claims = []
    current = title_name(record)
    if current is None:
        return claims
    changes = record.get('name_changes', ())
    notice_start = integer(record.get('facility_notice_live_from'), 'facility_notice_live_from')
    if not changes:
        claims.append(NameClaim(current, record['id'], notice_start, 4_102_444_800, 'current'))
        return claims

    cursor = notice_start
    for change in changes:
        old_name = normalize_name(change['old_name']) if isinstance(change, dict) else None
        if old_name is None:
            raise Rejected('invalid-name-history', 'name_changes entries require an old_name')
        start = integer(change.get('effective_at'), 'name change effective_at')
        end = integer(change.get('expires_at'), 'name change expires_at')
        if start >= end:
            raise Rejected('invalid-name-history', 'a transition window must increase')
        if cursor < start:
            claims.append(NameClaim(old_name, record['id'], cursor, start, 'current'))
        claims.append(NameClaim(old_name, record['id'], start, end, 'former'))
        cursor = start
    latest_start = integer(changes[-1].get('effective_at'), 'name change effective_at')
    claims.append(NameClaim(current, record['id'], latest_start, 4_102_444_800, 'current'))
    return claims
