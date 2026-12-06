-- The one division in this project that cannot be left out.
--
-- BLS publishes eggs per dozen and the egg contract declares each, so the published
-- price and the invoiced price are not the same quantity of the same thing. Dividing
-- by per_invoice_unit is what makes them comparable. Without it the variance reads
-- about minus ninety two percent on an item priced correctly, and no range check
-- anywhere in this framework fires, because both numbers are valid dollar amounts.
--
-- per_invoice_unit is never null and never zero in the landed table. A null would
-- silently drop the row from every downstream join and a zero would divide, so both
-- are tested in schema.yml rather than guarded here.
select
    item_code,
    series_id,
    cast(price_year as integer) as price_year,
    cast(price_month as integer) as price_month,
    cast(published_price as decimal(14, 4)) as published_price,
    published_unit,
    cast(per_invoice_unit as decimal(14, 4)) as per_invoice_unit,
    cast(published_price as decimal(14, 6)) / cast(per_invoice_unit as decimal(14, 6))
        as price_per_invoice_unit,
    per_invoice_unit <> 1 as basis_converted
from {{ source('raw', 'market_average_prices') }}
