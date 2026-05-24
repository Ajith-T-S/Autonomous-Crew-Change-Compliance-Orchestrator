# House compliance rules

The orchestrator and Compliance specialist consult these at run start.
The Compliance agent's prompt embeds the live tool semantics; this file
encodes the *house* interpretation that may be tighter than IMO defaults.

## STCW certification

- Required for officer ranks: **Master, Chief Engineer, Chief Officer, Second Officer**.
- Must be valid for the entire voyage duration (not just embark date).
- **Expired = hard blocker.** Compliance autonomously chases via `notify` to `crewing@`.
- Renewal lead time is typically 4-6 weeks; do not assume same-day renewals.

## Medical certificate

- Required for all crew.
- Within 30 days of expiry: **warning**. Surface to the orchestrator but do not block.
- Within 7 days of expiry: **hard blocker**.
- For mariners changing flag-state during embark, re-validate against new flag's rules.

## Vaccinations

- **Yellow fever**: required for mariners arriving from endemic countries (Brazil, Nigeria, Angola, parts of South America/Africa). port_rules already encodes this via `attributes.applies_to_countries`.
- **COVID-19**: company policy does not currently require active boosters.
- **Hep B / Tetanus**: assumed current; not actively chased.

## Visa lead times

These are *house minimums*. Actual lead times can be longer.

| Route | Minimum lead (working days) |
|---|---|
| US C1/D (Asian nationality) | 21 |
| US C1/D (EU nationality) | 14 |
| Schengen seaman visa | 10 |
| Singapore transit pass | 5-7 |
| UAE on-arrival | 0 (same day) |

If the computed lead time can't be met, **escalate to the orchestrator**; do not proceed silently and hope for the best.

## Fatigue rules (MLC 2006)

- Minimum 30 days off-signed before re-embark for unrestricted ranks.
- Adjust the Crew Matching `available_from` filter to `>= last_assignment_at + 30 days` for any candidate.
- Document any fatigue exception in the audit log with a clear rationale.
