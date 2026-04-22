# CTL Knowledge Base Intake Questionnaire

Use this checklist at project start to size ingestion and tune version resolution.

## Core Sizing Inputs

1. Roughly how many distinct deals/properties does CGA have historical documents for?
   - Under 50 deals
   - 50-150 deals
   - 150-500 deals
   - 500+ deals
   - Unknown

2. How many total document files (PDFs, Word docs, scans) exist across all deals?
   - Under 500
   - 500-2,000
   - 2,000-10,000
   - 10,000+
   - Unknown

3. Where do documents physically live today?
   - Primarily SharePoint / M365
   - Primarily local/network drive
   - Mixed SharePoint + email + personal drives
   - Paper/scanned image-only PDFs still present
   - Multiple disconnected systems

4. What signal most often identifies the "right" executed version today?
   - Folder/file last-modified timestamp
   - Email chain with FINAL/EXECUTED
   - Signature page date inside document
   - Team institutional memory
   - Inconsistent combination of the above

## Design Assumptions to Confirm

- Tenant names are expected to vary; fuzzy matching with manual review is acceptable.
- Property addresses are often inconsistent; address normalization can rely on US address parsing.
- 10-15% manual lineage review is budgeted and acceptable.
- Canonical-answer behavior should exclude superseded drafts by default.
- All processing must remain MNPI-safe in Azure tenant boundaries.

## Signals Needed from Business Team

- Top 20 "ground truth" documents spanning edge cases (drafts, amendments, scanned docs).
- Priority document classes for phase 1 (lease vs loan vs ancillary docs).
- Named owners for manual review queue and SLA expectations.
- Approval threshold for confidence gating (e.g., auto-publish only when confidence >= high).
