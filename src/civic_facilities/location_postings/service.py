from dataclasses import replace

from ..contracts import FacilityNoticeMatch
from ..signboard_renames.resolution import NameRegistry, name_filter_for_query
from .contracts import FacilityNoticeRecall, FacilityNoticeIndex, checked_site_matches, index_facility_notice as index_facility_notice, permitted_sources
from .matching import site_field_presence, cap, find_facility_notices, facility_notice_sources


def _name_binding_matches(scoped_records, scoped_index):
    # A full-name lookup is authoritative: every in-scope record bound by the
    # registry is a candidate, ordered by stable key so order stays independent
    # of source batch ordering.
    matches = []
    for record in sorted(scoped_records, key=lambda item: item['id']):
        if record['id'] in scoped_index.facility_notice_records:
            matches.append(FacilityNoticeMatch(record, 0.0, ('name',)))
    return matches


def retrieve_facility_notices(site_criteria, site_edition, visible_facility_notices):
    site_scope = permitted_sources(visible_facility_notices, site_criteria, site_edition.site_rules)
    site_options = facility_notice_sources(site_scope, site_criteria.public_access_need, site_edition.site_rules)
    site_index = FacilityNoticeIndex.site_scope(site_field_presence(site_options, site_criteria.public_access_need), site_edition.postings)
    if site_criteria.write_public_directory:
        return FacilityNoticeRecall((), len(site_index.facility_notice_records), site_index.bad)
    registry = NameRegistry(site_edition.name_claims)
    name_keys, remaining_terms, allowed_items = name_filter_for_query(
        site_criteria.site_terms, registry, site_criteria.public_access_need.site_as_of)
    if allowed_items is not None:
        # Restrict recall to the time-aware name binding so a protected old
        # name only reaches its original toilet during the transition window.
        scoped_records = tuple(record for record in site_options if record['id'] in allowed_items)
        scoped_index = FacilityNoticeIndex.site_scope(
            site_field_presence(scoped_records, site_criteria.public_access_need), site_edition.postings)
        if remaining_terms:
            query = replace(site_criteria, site_terms=remaining_terms)
            site_matches = find_facility_notices(query, scoped_index, site_edition.site_rules)
        else:
            site_matches = _name_binding_matches(scoped_records, scoped_index)
        site_verified = tuple(checked_site_matches(site_matches))
        return FacilityNoticeRecall(site_verified[:cap(site_edition.site_rules)], len(site_index.facility_notice_records), site_index.bad)
    site_matches = find_facility_notices(site_criteria, site_index, site_edition.site_rules)
    site_verified = tuple(checked_site_matches(site_matches))
    return FacilityNoticeRecall(site_verified[:cap(site_edition.site_rules)], len(site_index.facility_notice_records), site_index.bad)
