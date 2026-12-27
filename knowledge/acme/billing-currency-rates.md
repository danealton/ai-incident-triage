---
title: Stale currency rates
service: billing
type: runbook
---
# Symptoms
Invoices in euro and yen differ from the price on the site. The metric `billing_rates_age_hours` is above 24, and the
log says `ERR_RATES_STALE`.

# Diagnosis
The job `rates-sync` downloads rates every morning from `https://rates.example.com/daily`. Check the last run: an empty
response is stored as success, so look at the number of saved rates and not at the status of the job.

# Recovery
## Load the rates again
Run `rates-sync --date today`. If the source is still empty, load yesterday's file from the archive bucket.
This is a temporary measure: do not reissue invoices until today's rates are loaded.

## Fix wrong invoices
When today's rates are loaded, collect invoices issued since the last good sync and pass their numbers to
`invoice-reissue`. Customers receive a corrected document, and the original one is cancelled automatically.

# Verification
After today's rates are loaded, `billing_rates_age_hours` is below 1. Compare one new invoice in euro with the price
on the site.
