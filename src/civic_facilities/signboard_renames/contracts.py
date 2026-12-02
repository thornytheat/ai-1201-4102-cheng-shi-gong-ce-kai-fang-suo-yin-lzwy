from dataclasses import dataclass
import unicodedata

from ..contracts import Rejected, identifier, integer

# A signboard rename keeps the old name resolvable for one transition window.
# Windows follow the catalog convention of left-closed, right-open intervals.
DEFAULT_TRANSITION_SECONDS = 7 * 24 * 3600
MAX_TRANSITION_SECONDS = 180 * 24 * 3600
MAX_NAME_LENGTH = 200

# Publication receipts carry one of these statuses per rename row.
APPLIED = 'applied'
HELD = 'held-name-protected'


def normalize_name(value):
    """Canonical key for name matching: NFKC + casefold + interior whitespace trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise Rejected('invalid-rename-name', 'a rename name must be nonblank text')
    if len(value) > MAX_NAME_LENGTH:
        raise Rejected('invalid-rename-name', f'rename names must be at most {MAX_NAME_LENGTH} characters')
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


@dataclass(frozen=True)
class SignboardRename:
    item: str
    new_name: str
    effective_at: int
    transition_seconds: int

    @property
    def expires_at(self):
        return self.effective_at + self.transition_seconds

    @classmethod
    def from_body(cls, entry):
        if not isinstance(entry, dict):
            raise Rejected('invalid-rename-row', 'each rename entry must be an object')
        unknown = entry.keys() - {'id', 'new_name', 'effective_at', 'transition_seconds'}
        if unknown:
            raise Rejected('invalid-rename-row', 'unsupported rename fields: ' + ', '.join(sorted(unknown)))
        item = identifier(entry.get('id'), 'rename id')
        new_name = normalize_name(entry.get('new_name'))
        effective_at = integer(entry.get('effective_at'), 'effective_at')
        transition = integer(entry.get('transition_seconds', DEFAULT_TRANSITION_SECONDS),
                             'transition_seconds', 1, MAX_TRANSITION_SECONDS)
        return cls(item, new_name, effective_at, transition)


@dataclass(frozen=True)
class NameClaim:
    """A time-bounded name binding stored per publication revision."""
    name_key: str
    item: str
    effective_at: int
    expires_at: int
    kind: str  # 'current' for the live title, 'former' for a protected old name

    def active(self, at):
        return self.effective_at <= at < self.expires_at


def parse_renames(raw):
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > 1000:
        raise Rejected('invalid-rename-list', 'renames must be a list of at most 1000 entries')
    renames = tuple(SignboardRename.from_body(entry) for entry in raw)
    items = tuple(rename.item for rename in renames)
    if len(items) != len(set(items)):
        raise Rejected('overlapping-publication', 'an identifier may appear only once in a rename batch')
    targets = tuple(rename.new_name for rename in renames)
    if len(targets) != len(set(targets)):
        raise Rejected('duplicate-new-name', 'two renames in one batch cannot claim the same new name')
    return renames
