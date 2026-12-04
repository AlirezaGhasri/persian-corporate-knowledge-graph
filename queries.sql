-- 1. Which people appear in more than one organisation?
SELECT
    p.canonical_name,
    p.national_code,
    COUNT(DISTINCT r.object_org_id) AS org_count,
    GROUP_CONCAT(DISTINCT o.canonical_name) AS organisations,
    GROUP_CONCAT(DISTINCT r.doc_name) AS source_docs
FROM people p
JOIN relations r ON r.subject_type = 'person' AND r.subject_id = p.person_id
JOIN organisations o ON o.org_id = r.object_org_id
GROUP BY p.person_id
HAVING org_count > 1;

-- 2. Full connection graph
SELECT
    CASE WHEN r.subject_type = 'person'
         THEN (SELECT canonical_name FROM people WHERE person_id = r.subject_id)
         ELSE (SELECT canonical_name FROM organisations WHERE org_id = r.subject_id)
    END AS subject_name,
    r.subject_type,
    r.role,
    obj.canonical_name AS target_organisation,
    rep.canonical_name AS representing_organisation,
    r.event_date,
    r.doc_name
FROM relations r
JOIN organisations obj ON obj.org_id = r.object_org_id
LEFT JOIN organisations rep ON rep.org_id = r.representing_org_id
ORDER BY obj.canonical_name, r.event_date;

-- 3. Organisations appearing under multiple spellings or name changes
SELECT
    o.canonical_name,
    o.national_id,
    COUNT(DISTINCT a.raw_name) AS spelling_count,
    GROUP_CONCAT(DISTINCT a.raw_name) AS observed_spellings
FROM organisations o
JOIN organisation_aliases a ON a.org_id = o.org_id
GROUP BY o.org_id
HAVING spelling_count > 1;
