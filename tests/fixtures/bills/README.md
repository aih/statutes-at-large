# Enrolled-bill fixtures

`BILLS-116hr2157enr.xml` is GPO's enrolled H.R. 2157 of the 116th Congress in
USLM, verbatim: `bill-version-samples-september-2024/h2157_enr.XML` in
https://github.com/usgpo/uslm (commit `808720857a753134bbba02a30a6423f735472634`),
renamed to GovInfo's package id. Its `meta` says `GPO XPub Bill to USLM
Generator, version 0.5 + manual changes`, processed 2024-09-09. The bill became
Public Law 116-20 (the Additional Supplemental Appropriations for Disaster
Relief Act, 2019), approved June 6, 2019.

The shape the loader relies on: root `bill` in the USLM namespace,
`meta/docStage` `Enrolled Bill`, no law number and no Statutes at Large page
anywhere, an unnumbered first section with no identifier, and nine titles whose
sections carry GPO's bill identifiers (`/us/bill/116/hr/2157/tI/s101`).

GovInfo serves the same form for the 119th Congress at
`https://www.govinfo.gov/content/pkg/BILLS-119hr10167enr/uslm/BILLS-119hr10167enr.xml`
(checked 2026-12-01: root `bill` in the USLM namespace, `citableAs`
`119 HR 10167 ENR`). That file was not fetched into this repository.

`BILLS-119hr2347ih.xml` is GovInfo's bill XML (bill.dtd) of H.R. 2347 of the
119th Congress as introduced in the House on March 25, 2025, verbatim from
`https://www.govinfo.gov/content/pkg/BILLS-119hr2347ih/xml/BILLS-119hr2347ih.xml`
(fetched 2026-12-09, 6,577 characters). The bill was enacted as Public Law
119-155 with a different text and the same long title; this is the version
`title-origins` compares (ADR-0045).
