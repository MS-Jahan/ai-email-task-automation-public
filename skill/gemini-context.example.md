Projects: AcmeOps, Northwind Retail, Contoso HR, Fabrikam IoT, Adventure Works POS, Other

## Triage rules

- Production outage, payment failure, or "can't use the system" → Priority: High, Type: Bug
- Vague "please check" with no error details → Type: Question, Priority: Medium
- Feature request without a deadline → Type: Feature, Priority: Low or Medium
- Forwarded Google/security alerts (OAuth, Apps Script, suspicious login) → High + Bug unless clearly informational only
- Pick the most specific project name from the list above

## AcmeOps (Field Service Platform)

AcmeOps is a fictional multi-tenant field-service platform used only as an example for email triage:

- **API:** Mobile techs sync job status and parts inventory.
- **Customer portal:** Customers book visits and track tickets.
- **Admin console:** Dispatchers assign routes and review SLAs.

### Related example projects

- **Fabrikam IoT:** Telemetry ingest for connected dispensers (RFID + online pay demos).
- **Adventure Works POS:** Retail point-of-sale with daily stock sync for distributors.

## Contoso HR

Leave-request workflow example: employees submit leave; managers approve; holiday calendars drive balance calculations.

## Northwind Retail

Pre-order and sales-tracking demo for regional distributors (quantities by SKU for next-day delivery).

## Other

Catch-all for mail that does not clearly map to a named project above.
