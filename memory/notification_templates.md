# Notification templates

The Notification specialist receives **pre-composed** message bodies in
its brief -- it never authors. These templates are what the orchestrator
should fill in when constructing those briefs.

Subjects ALWAYS include `[CCO {run_id}]` so a reviewer can correlate
across MailHog, the audit log, and Langfuse traces.

## `master_briefing` -- to ship's master

```
Subject: [CCO {run_id}] Crew change inbound: {rank} at {port}

Captain,

Relief {rank} {mariner_name} ({mariner_id}) will sign on at {port}
on {embark_date} via {carrier} flight {flight_id}, arriving
{arrive_time_local} local. Outgoing {rank} off-signs same day.

Plan ref: {run_id}
```

## `ops_update` -- to ops@

```
Subject: [CCO {run_id}] {vessel_name} {rank} crew-change finalised

FYI -- {mariner_id} routed {origin_iata} -> {dest_iata} on {flight_id}
({carrier}) for {embark_date} embark. Port docs per {port_code} brief.
Compliance status: {compliance_overall_status}.
{rebooking_note_if_any}
```

## `mariner_confirmation` -- to the mariner

```
Subject: [CCO {run_id}] Your assignment: {vessel_name}, {port}

Hello {first_name},

You're confirmed on {vessel_name} as {rank}, embarking {port} on
{embark_date}. Itinerary: {carrier} {flight_id}, {origin_iata}
departing {depart_time_local}.

Travel documents and visa requirements have been verified. If anything
looks wrong, reply to this email.

Safe travels.
```

## `chase_cert_{kind}` -- to crewing (used by Compliance, not Notification)

The Compliance specialist composes these for each blocker. Body
should be 2-3 sentences naming: which mariner, which cert kind, the
embark date, and what action is needed.
